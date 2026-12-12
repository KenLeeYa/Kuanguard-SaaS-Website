"""Local report qualification surface; no publication, recipient import or provider side effects."""
import base64
import binascii
from datetime import date
from pathlib import PurePosixPath
from threading import BoundedSemaphore
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from .config import settings
from .parsers import ImportRejected
from .project_routes import Input, internal
from .rate_limits import rate_limit
from .security import Context, context, fail
from .social_reports import analyze, bundle

router = APIRouter()
_generation = BoundedSemaphore(1)


class SocialReportInput(Input):
    project_id: str = Field(min_length=1, max_length=36)
    filename: str = Field(min_length=1, max_length=120)
    content_base64: str = Field(min_length=1, max_length=5_592_408)
    campaign_name: str = Field(min_length=1, max_length=120)
    target_count: int | None = Field(default=None, ge=1, le=1_000_000, strict=True)


class SocialDownloadInput(SocialReportInput):
    analysis_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


def local_scope(payload, request, ctx, service):
    config = settings()
    if config.app_env not in {"development", "test"} or config.deployment_surface != "local":
        fail(404, "LOCAL_REPORTS_ONLY", "本機分析入口未於此部署啟用。")
    internal(ctx, "engineer", "reviewer", "pm")
    if ctx.delegated_projects is not None:
        fail(403, "LOCAL_REPORT_SCOPE", "本機分析需由目前企業的授權內部成員執行。")
    project = ctx.project(payload.project_id)
    from .partner import service_feature
    service_feature(ctx.conn, ctx.tenant_id, service)
    if PurePosixPath(payload.filename).name != payload.filename or any(c in payload.filename for c in "\\/:"):
        fail(422, "INVALID_FILENAME", "只接受檔名，不接受本機路徑。")
    rate_limit(request, "local-report-analysis", 12)
    return project


def prepare(payload, request, ctx):
    local_scope(payload, request, ctx, "SE")
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
        return analyze(content, payload.filename, payload.campaign_name, payload.target_count)
    except (ImportRejected, binascii.Error, ValueError, TypeError, RecursionError) as exc:
        message = str(exc) if isinstance(exc, ImportRejected) else "來源格式無效，請檢查檔案內容。"
        fail(422, "SOCIAL_REPORT_REJECTED", message)


@router.post("/internal/social-reports/preview")
def preview(payload: SocialReportInput, request: Request, ctx: Context = Depends(context)):
    if not _generation.acquire(blocking=False):
        fail(429, "REPORT_BUSY", "目前正在解析或產製報告，請稍後重試。")
    try:
        summary, _ = prepare(payload, request, ctx)
        ctx.audit("social_report.preview", payload.project_id, f"source={summary['sourceHash']}; analysis={summary['analysisHash']}")
        return summary
    finally:
        _generation.release()


class AssessmentInput(Input):
    project_id: str = Field(min_length=1, max_length=36)
    filename: str = Field(min_length=1, max_length=120)
    content_base64: str = Field(min_length=1, max_length=89_478_488)
    service_code: Literal["VA", "WVA"]
    planned_assets: list[str] = Field(default_factory=list, max_length=5000)
    report_title: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")
    report_date: date | None = None
    template_version_id: str | None = Field(default=None, min_length=1, max_length=36)


class AssessmentDownloadInput(AssessmentInput):
    analysis_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


def prepare_assessment(payload, request, ctx):
    from . import assessment_drafts
    project = local_scope(payload, request, ctx, payload.service_code)
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
        options = {"report_title": payload.report_title.strip(), "report_date": payload.report_date.isoformat() if payload.report_date else ""}
        from .report_templates import resolve
        template = resolve(ctx, payload.project_id, payload.service_code, payload.template_version_id)
        if template:
            options["template"] = template["binding"]
        return assessment_drafts.analyze(content, payload.filename, payload.service_code, project["name"], payload.planned_assets, options)
    except (ImportRejected, binascii.Error, ValueError, TypeError) as exc:
        message = str(exc) if isinstance(exc, ImportRejected) else "來源格式無效，請檢查檔案內容。"
        fail(422, "ASSESSMENT_DRAFT_REJECTED", message)


@router.post("/internal/assessment-drafts/preview")
def preview_assessment(payload: AssessmentInput, request: Request, ctx: Context = Depends(context)):
    if not _generation.acquire(blocking=False):
        fail(429, "REPORT_BUSY", "目前正在解析或產製報告，請稍後重試。")
    try:
        snapshot = prepare_assessment(payload, request, ctx)
        ctx.audit("assessment_draft.preview", payload.project_id, f"source={snapshot['source_hash']}; analysis={snapshot['snapshot_hash']}")
        return {"analysisHash": snapshot["snapshot_hash"], "sourceHash": snapshot["source_hash"], "statistics": snapshot["statistics"],
                "warnings": snapshot["warnings"], "metadata": snapshot["metadata"], "publicationStatus": "draft"}
    finally:
        _generation.release()


@router.post("/internal/assessment-drafts/download")
def download_assessment(payload: AssessmentDownloadInput, request: Request, ctx: Context = Depends(context)):
    from .assessment_drafts import bundle as assessment_bundle
    if not _generation.acquire(blocking=False):
        fail(429, "REPORT_BUSY", "目前正在解析或產製報告，請稍後重試。")
    try:
        snapshot = prepare_assessment(payload, request, ctx)
        if snapshot["snapshot_hash"] != payload.analysis_hash:
            fail(409, "ANALYSIS_CHANGED", "來源、參數或專案名稱已變更，請重新預覽。")
        from .report_templates import resolve
        binding = snapshot["metadata"]["report_options"].get("template")
        template = resolve(ctx, payload.project_id, payload.service_code, binding["id"]) if binding else None
        content = assessment_bundle(snapshot, template)
        ctx.audit("assessment_draft.download", payload.project_id,
                  f"source={snapshot['source_hash']}; analysis={snapshot['snapshot_hash']}; bytes={len(content)}")
        return Response(content, media_type="application/zip", headers={"Cache-Control": "private, no-store",
                        "Content-Disposition": 'attachment; filename="kuanguard-assessment-draft.zip"', "X-Content-Type-Options": "nosniff"})
    finally:
        _generation.release()


@router.post("/internal/social-reports/download")
def download(payload: SocialDownloadInput, request: Request, ctx: Context = Depends(context)):
    if not _generation.acquire(blocking=False):
        fail(429, "REPORT_BUSY", "目前正在解析或產製報告，請稍後重試。")
    try:
        summary, events = prepare(payload, request, ctx)
        if summary["analysisHash"] != payload.analysis_hash:
            fail(409, "ANALYSIS_CHANGED", "來源或參數已變更，請重新預覽後下載。")
        content = bundle(summary, events)
        ctx.audit("social_report.draft_download", payload.project_id,
                  f"source={summary['sourceHash']}; analysis={summary['analysisHash']}; bytes={len(content)}")
        return Response(content, media_type="application/zip", headers={"Cache-Control": "private, no-store",
                        "Content-Disposition": 'attachment; filename="kuanguard-social-draft.zip"', "X-Content-Type-Options": "nosniff"})
    finally:
        _generation.release()
