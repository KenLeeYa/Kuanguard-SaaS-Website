"""Read-only handoff of explicitly granted reports from the local SEA tenant cell."""
import base64
import binascii
import hashlib
import json
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from .config import settings
from .parsers import ImportRejected
from .project_routes import Input
from .security import Context, context, fail
from .social_report_routes import _generation, local_scope
from .social_reports import MAX_BYTES, analyze, bundle

PROTOCOL = "kuanguard.sea-report-bridge/1"
router = APIRouter()


class LinkedReportInput(Input):
    project_id: str = Field(min_length=1, max_length=36)
    report_id: str = Field(pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")


class LinkedDownloadInput(LinkedReportInput):
    analysis_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


def bridge_configured():
    config = settings()
    try:
        url = urlsplit(config.awareness_bridge_url)
        return (config.app_env in {"development", "test"} and config.deployment_surface == "local"
                and url.scheme == "http" and url.hostname == "127.0.0.1" and bool(url.port)
                and not (url.username or url.password or url.query or url.fragment or url.path)
                and 32 <= len(config.awareness_bridge_token) <= 256
                and all((config.awareness_bridge_tenant_id, config.awareness_bridge_project_id, config.awareness_bridge_cell_id)))
    except ValueError:
        return False


def scope(project_id, request, ctx):
    local_scope(SimpleNamespace(project_id=project_id, filename="sea-report.json"), request, ctx, "SE")
    config = settings()
    if not bridge_configured():
        fail(503, "AWARENESS_NOT_CONFIGURED", "SEA 報告連接尚未設定，仍可使用檔案匯入。")
    if (ctx.tenant_id, project_id) != (config.awareness_bridge_tenant_id, config.awareness_bridge_project_id):
        fail(404, "AWARENESS_SCOPE", "此專案尚未授權 SEA 報告連接。")
    return config


def source(config, report_id=None):
    url = config.awareness_bridge_url + "/api/integrations/kuanguard/reports" + ("/" + report_id if report_id else "")
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            with client.stream("GET", url, headers={"Authorization": "Bearer " + config.awareness_bridge_token,
                    "X-KuanGuard-Tenant": config.awareness_bridge_tenant_id,
                    "X-KuanGuard-Project": config.awareness_bridge_project_id}) as response:
                if response.status_code != 200:
                    raise ValueError("source status")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 6 * 1024 * 1024:
                        raise ValueError("source size")
        result = json.loads(data)
        expected = {"protocol": PROTOCOL, "cellId": config.awareness_bridge_cell_id,
                    "kuanguardTenantId": config.awareness_bridge_tenant_id,
                    "kuanguardProjectId": config.awareness_bridge_project_id}
        if not isinstance(result, dict) or any(result.get(key) != value for key, value in expected.items()):
            raise ValueError("source binding")
        return result
    except (httpx.HTTPError, ValueError, TypeError, RecursionError):
        fail(502, "AWARENESS_SOURCE_UNAVAILABLE", "SEA 來源無法驗證，請確認連線及報告授權後重試。")


@router.get("/internal/social-link/reports")
def list_reports(project_id: str, request: Request, ctx: Context = Depends(context)):
    config = scope(project_id, request, ctx)
    result = source(config)
    reports = result.get("reports")
    if not isinstance(reports, list) or len(reports) > 100:
        fail(502, "AWARENESS_SOURCE_INVALID", "SEA 報告清單格式無效。")
    try:
        items = []
        for report in reports:
            LinkedReportInput(project_id=project_id, report_id=report["id"])
            if not isinstance(report["fileName"], str) or len(report["fileName"]) > 240:
                raise ValueError("filename")
            items.append({"id": report["id"], "name": report["fileName"]})
    except (ValueError, KeyError, TypeError):
        fail(502, "AWARENESS_SOURCE_INVALID", "SEA 報告清單格式無效。")
    ctx.audit("social_link.list", project_id, f"reports={len(items)}")
    return {"items": items, "cell_id": config.awareness_bridge_cell_id, "status": "connected"}


def prepare(payload, request, ctx):
    config = scope(payload.project_id, request, ctx)
    result = source(config, payload.report_id)
    try:
        raw = base64.b64decode(result["contentBase64"], validate=True)
        source_hash = hashlib.sha256(raw).hexdigest()
        if len(raw) > MAX_BYTES or result.get("reportId") != payload.report_id or result.get("sha256") != source_hash:
            raise ValueError("artifact hash or scope")
        document = json.loads(raw)
    except (ValueError, KeyError, TypeError, binascii.Error, RecursionError):
        fail(502, "AWARENESS_ARTIFACT_INVALID", "SEA 報告內容或雜湊無法驗證。")
    try:
        if not isinstance(document, dict) or not isinstance(document.get("campaignName"), str):
            raise ValueError("campaign name")
        summary, events = analyze(raw, "sea-report.json", document["campaignName"][:120], document.get("targetCount"))
    except (ImportRejected, ValueError, TypeError, RecursionError):
        fail(422, "AWARENESS_REPORT_REJECTED", "此 SEA 報告不符合解析規格（SEA 2.0、最多 5000 筆事件）。")
    summary["sourceIntegration"] = {"protocol": PROTOCOL, "cellId": config.awareness_bridge_cell_id,
        "reportId": payload.report_id, "artifactHash": source_hash,
        "tenantId": ctx.tenant_id, "projectId": payload.project_id}
    summary.pop("analysisHash")
    summary["analysisHash"] = hashlib.sha256(json.dumps(summary, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return summary, events


@router.post("/internal/social-link/preview")
def preview(payload: LinkedReportInput, request: Request, ctx: Context = Depends(context)):
    if not _generation.acquire(blocking=False):
        fail(429, "REPORT_BUSY", "目前正在解析或產製報告，請稍後重試。")
    try:
        summary, _ = prepare(payload, request, ctx)
        ctx.audit("social_link.preview", payload.project_id, f"source={summary['sourceHash']}; analysis={summary['analysisHash']}")
        return summary
    finally:
        _generation.release()


@router.post("/internal/social-link/download")
def download(payload: LinkedDownloadInput, request: Request, ctx: Context = Depends(context)):
    if not _generation.acquire(blocking=False):
        fail(429, "REPORT_BUSY", "目前正在解析或產製報告，請稍後重試。")
    try:
        summary, events = prepare(payload, request, ctx)
        if summary["analysisHash"] != payload.analysis_hash:
            fail(409, "ANALYSIS_CHANGED", "來源或授權已變更，請重新預覽後下載。")
        content = bundle(summary, events)
        ctx.audit("social_link.download", payload.project_id, f"source={summary['sourceHash']}; analysis={summary['analysisHash']}")
        return Response(content, media_type="application/zip", headers={"Cache-Control": "private, no-store",
            "Content-Disposition": 'attachment; filename="kuanguard-social-draft.zip"', "X-Content-Type-Options": "nosniff"})
    finally:
        _generation.release()
