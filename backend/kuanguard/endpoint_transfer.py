"""Local HTTPS capability boundary for unattended EndpointHealth exchange transport."""
from datetime import timedelta
import hmac
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from . import models as m, endpoint_health as endpoint
from .db import add, all_rows, aware, change, get_connection, one, set_tenant
from .project_routes import Input
from .rate_limits import rate_limit
from .security import Context, context, digest, fail, owned

router = APIRouter(tags=["local-endpoint-transfer"])


class GrantInput(Input):
    batch_id: str = Field(min_length=1, max_length=36)
    asset_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    ttl_seconds: int = Field(default=3600, ge=60, le=3600)


class ExchangeInput(Input):
    document_base64: str = Field(min_length=1, max_length=22369624)
    manifest_base64: str = Field(min_length=1, max_length=5464)


def grant_view(row):
    return {**{key: row[key] for key in ("id", "batch_id", "asset_id", "scope_version", "revoked")},
            "created_at": aware(row["created_at"]), "expires_at": aware(row["expires_at"])}


@router.post("/internal/endpoint-health/grants")
def issue_grant(payload: GrantInput, request: Request, ctx: Context = Depends(context)):
    batch = endpoint.permitted(ctx, payload.batch_id, upload=True)
    rate_limit(request, "endpoint-grant", 12)
    if not endpoint.asset_scope(ctx.conn, ctx.tenant_id, batch, payload.asset_id):
        fail(422, "ENDPOINT_ASSET_OUT_OF_SCOPE", "資產 ID 不在目前批次範圍。")
    grant_id = m.uid()
    token = f"kg_eh1.{ctx.tenant_id}.{grant_id}.{secrets.token_urlsafe(48)}"
    row = add(ctx.conn, m.endpoint_upload_grants, ctx.tenant_id, id=grant_id, batch_id=batch["id"],
              asset_id=payload.asset_id, scope_version=batch["scope_version"], actor_id=ctx.user_id,
              token_hash=digest(token), expires_at=m.now() + timedelta(seconds=payload.ttl_seconds))
    ctx.audit("endpoint_health.grant_issued", grant_id, "Scoped local upload capability; secret returned once")
    return {**grant_view(row), "token": token, "token_type": "Bearer"}


@router.get("/internal/endpoint-health/grants")
def list_grants(batch_id: str, ctx: Context = Depends(context)):
    endpoint.permitted(ctx, batch_id)
    ctx.require("engineer")
    return {"items": [grant_view(row) for row in all_rows(ctx.conn, m.endpoint_upload_grants, ctx.tenant_id,
            m.endpoint_upload_grants.c.batch_id == batch_id, m.endpoint_upload_grants.c.actor_id == ctx.user_id)]}


@router.post("/internal/endpoint-health/grants/{grant_id}/revoke")
def revoke_grant(grant_id: str, payload: Input, ctx: Context = Depends(context)):
    endpoint.local_only()
    row = owned(ctx, m.endpoint_upload_grants, grant_id)
    endpoint.permitted(ctx, row["batch_id"])
    ctx.require("engineer")
    if row["actor_id"] != ctx.user_id:
        fail(404, "RESOURCE_NOT_FOUND", "找不到授權。")
    change(ctx.conn, m.endpoint_upload_grants, ctx.tenant_id, grant_id, revoked=True)
    ctx.audit("endpoint_health.grant_revoked", grant_id)
    return {"id": grant_id, "revoked": True}


def live_grant(conn, tenant, grant_id, accepted_job=False):
    row = one(conn, m.endpoint_upload_grants, tenant, m.endpoint_upload_grants.c.id == grant_id)
    if not row or row["revoked"]:
        fail(401, "ENDPOINT_GRANT_INVALID", "上傳授權無效、已撤銷或已到期。")
    from .endpoint_deployments import grant_deployment
    deployment = grant_deployment(conn, tenant, grant_id)
    if aware(row["expires_at"]) <= m.now() and not (accepted_job and deployment):
        fail(401, "ENDPOINT_GRANT_INVALID", "上傳授權無效、已撤銷或已到期。")
    return row


def agent_context(request: Request, conn=Depends(get_connection, scope="function")):
    endpoint.local_only()
    if request.url.scheme != "https":
        fail(400, "ENDPOINT_HTTPS_REQUIRED", "工具傳輸僅接受 HTTPS。")
    rate_limit(request, "endpoint-agent", 120)
    authorization = request.headers.get("authorization", "")
    try:
        scheme, token = authorization.split(" ")
        prefix, tenant_id, grant_id, secret = token.split(".")
        if (scheme != "Bearer" or prefix != "kg_eh1" or len(secret) != 64
                or str(UUID(tenant_id)) != tenant_id or str(UUID(grant_id)) != grant_id):
            raise ValueError()
    except ValueError:
        fail(401, "ENDPOINT_GRANT_INVALID", "需要有效的上傳授權。")
    # The untrusted token locator selects only one row; its secret authenticates the scope.
    set_tenant(conn, tenant_id, mutation=True)
    grant = live_grant(conn, tenant_id, grant_id)
    if not hmac.compare_digest(grant["token_hash"], digest(token)):
        fail(401, "ENDPOINT_GRANT_INVALID", "需要有效的上傳授權。")
    ctx = authorized_actor(conn, tenant_id, grant, request.state.trace_id)
    request.state.endpoint_grant = grant
    return ctx


def authorized_actor(conn, tenant_id, grant, trace_id):
    user = one(conn, m.users, None, m.users.c.id == grant["actor_id"], m.users.c.active.is_(True))
    tenant = one(conn, m.tenants, None, m.tenants.c.id == tenant_id, m.tenants.c.status == "active")
    member = one(conn, m.memberships, None, m.memberships.c.tenant_id == tenant_id,
                 m.memberships.c.user_id == grant["actor_id"], m.memberships.c.role == "engineer", m.memberships.c.active.is_(True))
    if not user or not tenant or not member:
        fail(401, "ENDPOINT_GRANT_INVALID", "上傳授權已失效。")
    ctx = Context(conn, tenant_id, user["id"], user, tenant, {"engineer"}, "", trace_id, mutation=True)
    batch = endpoint.permitted(ctx, grant["batch_id"], upload=True)
    if grant["scope_version"] != batch["scope_version"] or not endpoint.asset_scope(conn, tenant_id, batch, grant["asset_id"]):
        fail(403, "ENDPOINT_GRANT_SCOPE_CHANGED", "任務範圍已變更，請重新核發授權。")
    return ctx


@router.get("/agent/endpoint-health/grant")
def grant_scope(request: Request, ctx: Context = Depends(agent_context)):
    return grant_view(request.state.endpoint_grant)


@router.post("/agent/endpoint-health/imports")
def upload(payload: ExchangeInput, request: Request, ctx: Context = Depends(agent_context)):
    grant = request.state.endpoint_grant
    result = endpoint.import_exchange(endpoint.ImportInput(batch_id=grant["batch_id"], **payload.model_dump()), request, ctx)
    if not one(ctx.conn, m.endpoint_upload_receipts, ctx.tenant_id,
               m.endpoint_upload_receipts.c.grant_id == grant["id"], m.endpoint_upload_receipts.c.import_id == result["id"]):
        add(ctx.conn, m.endpoint_upload_receipts, ctx.tenant_id, grant_id=grant["id"], import_id=result["id"])
    return endpoint.get_import(result["id"], ctx)


@router.get("/agent/endpoint-health/imports/{import_id}")
def read_result(import_id: str, request: Request, ctx: Context = Depends(agent_context)):
    grant = request.state.endpoint_grant
    if not one(ctx.conn, m.endpoint_upload_receipts, ctx.tenant_id,
               m.endpoint_upload_receipts.c.grant_id == grant["id"], m.endpoint_upload_receipts.c.import_id == import_id):
        fail(404, "RESOURCE_NOT_FOUND", "找不到此授權的收據。")
    return endpoint.get_import(import_id, ctx)
