"""Local EndpointHealth exchange ingestion and durable, unpublished analysis."""
import base64
import json
from collections import Counter

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import or_

from . import models as m
from .config import settings
from .db import add, all_rows, change, one
from .endpoint_contract import MAX_BYTES, validate
from .hostcheck import local_path
from .partner import service_feature
from .project_routes import Input, internal
from .rate_limits import rate_limit
from .security import Context, context, digest, fail, idempotent, owned

router = APIRouter(prefix="/internal/endpoint-health", tags=["local-endpoint-health"])
VERSION = "kuanguard.endpoint-health/1"
LOCKED = {"approved", "delivered", "cancelled"}


class EndpointHealthRejected(RuntimeError):
    """Safe worker error; never expose raw evidence."""


class ImportInput(Input):
    batch_id: str = Field(min_length=1, max_length=36)
    document_base64: str = Field(min_length=1, max_length=22369624)
    manifest_base64: str = Field(min_length=1, max_length=5464)


def local_only():
    if settings().app_env not in {"development", "test"} or settings().deployment_surface != "local":
        fail(404, "RESOURCE_NOT_FOUND", "本機 EndpointHealth 流程未開啟。")


def permitted(ctx, batch_id, upload=False):
    local_only()
    internal(ctx, *(("engineer",) if upload else ("engineer", "reviewer", "pm")))
    if ctx.delegated_projects is not None:
        fail(403, "DELEGATION_DENIED", "本機分析不提供代理工作階段。")
    batch = ctx.batch(batch_id)
    if batch["service_code"] != "SHC":
        fail(422, "ENDPOINT_SHC_REQUIRED", "請選擇 SHC 系統健診批次。")
    if upload and (batch["engineer_id"] != ctx.user_id or batch["status"] in LOCKED):
        fail(403, "ENDPOINT_BATCH_DENIED", "只有批次指派工程師可於未鎖定批次匯入。")
    return batch


def asset_scope(conn, tenant, batch, asset_id):
    # This is the platform-registered task asset identifier, never an IP alias or a claimed tenant.
    return one(conn, m.scope_assets, tenant, m.scope_assets.c.batch_id == batch["id"],
               m.scope_assets.c.version == batch["scope_version"], m.scope_assets.c.asset == asset_id)


def view(ctx, row):
    job = one(ctx.conn, m.jobs, None, m.jobs.c.tenant_id == ctx.tenant_id,
              m.jobs.c.kind == "endpoint_health", m.jobs.c.resource_id == row["id"])
    return {"id": row["id"], "batch_id": row["batch_id"], "created_at": row["created_at"],
            "status": job["status"] if job else "failed", "error_code": job["error_code"] if job else "JOB_MISSING",
            "attempts": job["attempts"] if job else 0, "asset_id": row["parsed"]["asset_id"],
            "deployment_id": row["parsed"].get("deployment_id"), "device_class": row["parsed"].get("device_class", "UNCLASSIFIED"),
            "project_id": row["parsed"].get("project_id"),
            "source_hash": row["source_hash"], "document_hash": row["parsed"]["document_hash"],
            "source_manifest_sha256": row["parsed"].get("source_manifest_sha256") or
                (row["parsed"].get("analysis") or {}).get("source", {}).get("manifestSha256"),
            "parser_version": row["parser_version"], "analysis": row["parsed"].get("analysis"),
            "review_status": "pending_review", "published": False, "local_only": True}


@router.post("/imports")
def import_exchange(payload: ImportInput, request: Request, ctx: Context = Depends(context)):
    batch = permitted(ctx, payload.batch_id, upload=True)
    rate_limit(request, "endpoint-import", 30)
    try:
        raw = base64.b64decode(payload.document_base64, validate=True)
        manifest = base64.b64decode(payload.manifest_base64, validate=True)
        if len(raw) > MAX_BYTES or len(manifest) > 4096:
            fail(413, "ENDPOINT_TOO_LARGE", "交換 JSON 上限 16 MiB，清單上限 4 KiB。")
        document = validate(raw, manifest)
    except (ValueError, TypeError, RecursionError):
        fail(422, "ENDPOINT_EXCHANGE_REJECTED", "交換檔格式、欄位、覆蓋數量或雜湊不符，請重新匯出完整原檔。")
    if not asset_scope(ctx.conn, ctx.tenant_id, batch, document["assetId"]):
        fail(422, "ENDPOINT_ASSET_OUT_OF_SCOPE", "資產 ID 不在此批次目前授權範圍，請由專案管理者確認。")
    grant = getattr(request.state, "endpoint_grant", None)
    from .endpoint_deployments import grant_deployment
    deployment = grant_deployment(ctx.conn, ctx.tenant_id, grant["id"]) if grant else None
    if deployment:
        os_fact = next((fact for fact in document["facts"] if fact["id"] == "system.os"), None)
        system_ok = any(item["name"] == "system" and item["status"] == "ok" for item in document["coverage"]["modules"])
        product_type = os_fact["value"].get("productType") if system_ok and os_fact and os_fact["status"] == "ok" and not os_fact["error"] and isinstance(os_fact["value"], dict) else None
        observed = {"WinNT": "PC", "ServerNT": "SERVER", "LanmanNT": "SERVER"}.get(product_type) if isinstance(product_type, str) else None
        if observed != deployment["device_class"]:
            fail(422, "ENDPOINT_DEVICE_CLASS_MISMATCH", "系統類別與任務不符或無法辨識；請保留證據並確認任務。")
    if grant and document["assetId"] != grant["asset_id"]:
        fail(403, "ENDPOINT_GRANT_ASSET_DENIED", "交換檔資產不符合上傳授權。")
    source_hash = digest(json.dumps([VERSION, document["assetId"], document["source"]["manifestSha256"]]))
    document_hash, manifest_hash = digest(raw), digest(manifest)

    def action():
        previous = one(ctx.conn, m.imports, ctx.tenant_id, m.imports.c.batch_id == batch["id"], m.imports.c.source_hash == source_hash)
        if previous:
            if previous["parsed"]["document_hash"] != document_hash or previous["parsed"]["manifest_hash"] != manifest_hash:
                fail(409, "ENDPOINT_CONTENT_CONFLICT", "同一來源執行已有不同內容；請保留原紀錄並重新產生來源包。")
            if deployment and previous["parsed"].get("deployment_id") != deployment["id"]:
                fail(409, "ENDPOINT_DEPLOYMENT_CONFLICT", "來源已屬於另一任務；不得重新指定分類。")
            return view(ctx, previous)
        import_id = m.uid()
        key = f"{ctx.tenant_id}/endpoint-health/{import_id}"
        folder = local_path(settings().local_data_dir / key)
        folder.mkdir(parents=True, exist_ok=False)
        for name, content in [("endpoint-platform.json", raw), ("exchange-manifest.json", manifest)]:
            with (folder / name).open("xb") as stream:
                stream.write(content)
        row = add(ctx.conn, m.imports, ctx.tenant_id, id=import_id, batch_id=batch["id"], filename="EndpointHealth exchange",
                  source_hash=source_hash, object_key=key, size=len(raw) + len(manifest), parser_version=VERSION,
                  status="endpoint_health_queued", actor_id=ctx.user_id,
                  parsed={"asset_id": document["assetId"], "scope_version": batch["scope_version"],
                          **({"upload_grant_id": grant["id"]} if grant else {}),
                          **({"deployment_id": deployment["id"], "device_class": deployment["device_class"],
                              "project_id": batch["project_id"]} if deployment else {}),
                          "source_manifest_sha256": document["source"]["manifestSha256"],
                          "document_hash": document_hash, "manifest_hash": manifest_hash})
        add(ctx.conn, m.jobs, tenant_id=ctx.tenant_id, kind="endpoint_health", resource_id=import_id)
        ctx.audit("endpoint_health.queued", import_id, "Local exchange queued; no human approval or publication")
        return view(ctx, row)
    operation = "endpoint_health.import" + (f":{grant['id']}" if grant else "")
    return idempotent(ctx, request, operation,
                      {"batch_id": batch["id"], "document_hash": document_hash, "manifest_hash": manifest_hash}, action)


@router.get("/imports")
def list_imports(batch_id: str, ctx: Context = Depends(context), device_class: str | None = None):
    permitted(ctx, batch_id)
    rows = all_rows(ctx.conn, m.imports, ctx.tenant_id, m.imports.c.batch_id == batch_id, m.imports.c.parser_version == VERSION)
    if device_class is not None:
        if device_class not in {"PC", "SERVER", "UNCLASSIFIED"}:
            fail(422, "ENDPOINT_DEVICE_CLASS_INVALID", "設備分類無效。")
        rows = [row for row in rows if row["parsed"].get("device_class", "UNCLASSIFIED") == device_class]
    rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
    return {"items": [{k: v for k, v in view(ctx, row).items() if k != "analysis"} for row in rows[:50]], "total": len(rows)}


@router.get("/imports/{import_id}")
def get_import(import_id: str, ctx: Context = Depends(context)):
    local_only()
    row = owned(ctx, m.imports, import_id)
    permitted(ctx, row["batch_id"])
    if row["parser_version"] != VERSION:
        fail(404, "RESOURCE_NOT_FOUND", "找不到 EndpointHealth 紀錄。")
    return view(ctx, row)


@router.post("/imports/{import_id}/retry")
def retry_import(import_id: str, request: Request, payload: Input, ctx: Context = Depends(context)):
    local_only()
    row = owned(ctx, m.imports, import_id)
    permitted(ctx, row["batch_id"], upload=True)
    rate_limit(request, "endpoint-retry", 12)

    def action():
        job = one(ctx.conn, m.jobs, None, m.jobs.c.tenant_id == ctx.tenant_id,
                  m.jobs.c.kind == "endpoint_health", m.jobs.c.resource_id == import_id)
        if not job or job["status"] != "failed" or job["attempts"] >= 3:
            fail(409, "ENDPOINT_RETRY_DENIED", "只有失敗且未達三次嘗試的工作可重試。")
        try:
            prepare_analysis(ctx.conn, job)
        except (EndpointHealthRejected, OSError, ValueError):
            fail(409, "ENDPOINT_RETRY_INVALID", "原始證據或授權已改變，請核對來源。")
        change(ctx.conn, m.jobs, ctx.tenant_id, job["id"], status="queued", error_code=None,
               available_at=m.now(), claim_token=None, lease_until=None)
        change(ctx.conn, m.imports, ctx.tenant_id, import_id, status="endpoint_health_queued")
        ctx.audit("endpoint_health.retry", import_id, "Explicit retry of preserved exchange")
        return view(ctx, row)
    return idempotent(ctx, request, "endpoint_health.retry", {"import_id": import_id}, action)


def prepare_analysis(conn, job):
    local_only()
    tenant = job["tenant_id"]
    row = one(conn, m.imports, tenant, m.imports.c.id == job["resource_id"], m.imports.c.parser_version == VERSION)
    if not row:
        raise EndpointHealthRejected()
    if row["parsed"].get("upload_grant_id"):
        from .endpoint_transfer import live_grant
        grant = live_grant(conn, tenant, row["parsed"]["upload_grant_id"], accepted_job=True)
        if (grant["actor_id"], grant["batch_id"], grant["asset_id"]) != (row["actor_id"], row["batch_id"], row["parsed"]["asset_id"]):
            raise EndpointHealthRejected()
    batch = one(conn, m.batches, tenant, m.batches.c.id == row["batch_id"])
    grant = one(conn, m.grants, tenant, m.grants.c.user_id == row["actor_id"], m.grants.c.scope == "project",
                m.grants.c.resource_id == batch["project_id"],
                or_(m.grants.c.expires_at.is_(None), m.grants.c.expires_at > m.now())) if batch else None
    member = one(conn, m.memberships, None, m.memberships.c.tenant_id == tenant,
                 m.memberships.c.user_id == row["actor_id"], m.memberships.c.role == "engineer", m.memberships.c.active.is_(True))
    if (not batch or not grant or not member or batch["engineer_id"] != row["actor_id"]
            or batch["service_code"] != "SHC" or batch["status"] in LOCKED
            or batch["scope_version"] != row["parsed"]["scope_version"]
            or not asset_scope(conn, tenant, batch, row["parsed"]["asset_id"])
            or not one(conn, m.users, None, m.users.c.id == row["actor_id"], m.users.c.active.is_(True))
            or not one(conn, m.tenants, None, m.tenants.c.id == tenant, m.tenants.c.status == "active")):
        raise EndpointHealthRejected()
    service_feature(conn, tenant, "SHC")
    key = f"{tenant}/endpoint-health/{row['id']}"
    if row["object_key"] != key:
        raise EndpointHealthRejected()
    contents = []
    for name, field, limit in [("endpoint-platform.json", "document_hash", MAX_BYTES), ("exchange-manifest.json", "manifest_hash", 4096)]:
        path = local_path(settings().local_data_dir / key / name)
        if path.stat().st_size > limit:
            raise EndpointHealthRejected()
        content = path.read_bytes()
        if digest(content) != row["parsed"][field]:
            raise EndpointHealthRejected()
        contents.append(content)
    document = validate(*contents)
    if document["assetId"] != row["parsed"]["asset_id"]:
        raise EndpointHealthRejected()
    return row, document


def analyze(prepared):
    _, document = prepared
    facts = {fact["id"]: fact for fact in document["facts"]}
    modules = {module["name"]: module["status"] for module in document["coverage"]["modules"]}
    findings = []
    for source in document["findings"]:
        verdict = source["verdict"]
        complete = bool(source["evidenceIds"]) and all(facts[key]["status"] == "ok" and facts[key]["error"] is None
                    and modules[facts[key]["module"]] == "ok" for key in source["evidenceIds"])
        if verdict in {"pass", "fail"} and (not complete or document["coverage"]["cancelled"]):
            verdict = "unknown"
        findings.append({**source, "sourceVerdict": source["verdict"], "verdict": verdict})
    counts = Counter(finding["verdict"] for finding in findings)
    analysis = {"schema": VERSION, "assetId": document["assetId"], "source": document["source"],
                "integrity": document["integrity"], "identityScopeId": document["identityScopeId"],
                "coverage": document["coverage"], "findings": findings, "facts": document["facts"],
                "verdicts": {key: counts[key] for key in ("pass", "fail", "unknown", "not_applicable")},
                "limitations": document["limitations"], "reviewStatus": "pending_review"}
    return {"analysis": analysis}
