"""Tenant-owned issuer libraries and project overrides for local assessment drafts."""
import base64
import binascii
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import or_, select

from . import models as m
from .config import settings
from .db import add, one
from .parsers import ImportRejected
from .project_routes import Input
from .rate_limits import rate_limit
from .security import Context, context, digest, fail, idempotent
from .template_layout import BLOCK_PREFIX, REQUIRED, ROWS, SCALARS, inspect_template, mapping_version

router = APIRouter()
KEY = r"^[a-z0-9][a-z0-9_-]{0,59}$"


def scope(ctx, project_id, service, write=False):
    config = settings()
    if config.app_env not in {"test", "development"} or config.deployment_surface != "local":
        fail(404, "LOCAL_REPORTS_ONLY", "本機範本入口未於此部署啟用。")
    ctx.require(*(("pm",) if write else ("pm", "engineer", "reviewer")))
    if ctx.delegated_projects is not None:
        fail(403, "TEMPLATE_SCOPE", "範本需由目前企業的授權內部成員管理。")
    ctx.project(project_id)
    from .partner import service_feature
    service_feature(ctx.conn, ctx.tenant_id, service)


def latest(ctx, key):
    t = m.report_template_policies
    row = ctx.conn.execute(select(t).where(t.c.tenant_id == ctx.tenant_id, t.c.scope_key == key)
                           .order_by(t.c.revision.desc()).limit(1)).mappings().first()
    return dict(row) if row else None


def policy_key(project_id, issuer, service):
    return f"project:{project_id}:{service}" if project_id else f"issuer:{issuer}:{service}"


def metadata(row):
    return {k: v for k, v in row.items() if k not in {"content_base64", "tenant_id", "created_by"}}


def version(ctx, version_id, project_id, service):
    t = m.report_template_versions
    row = one(ctx.conn, t, ctx.tenant_id, t.c.id == version_id)
    if not row or row["service_code"] != service or row["project_id"] not in {None, project_id}:
        fail(404, "TEMPLATE_NOT_FOUND", "找不到此專案可用的範本版本。")
    return row


def resolve(ctx, project_id, service, version_id=None):
    scope(ctx, project_id, service)
    selected_by = "explicit"
    if not version_id:
        project = latest(ctx, policy_key(project_id, "", service))
        if not project:
            return None
        version_id = project["template_version_id"]
        selected_by = "project"
        if not version_id:
            issuer = latest(ctx, policy_key(None, project["issuer_key"], service))
            version_id = issuer["template_version_id"] if issuer else None
            selected_by = "issuer"
        if not version_id:
            fail(409, "TEMPLATE_DEFAULT_MISSING", "專案已指定出具公司，但公司尚未設定預設範本。")
    row = version(ctx, version_id, project_id, service)
    content = base64.b64decode(row["content_base64"], validate=True)
    if digest(content) != row["sha256"]:
        fail(409, "TEMPLATE_INTEGRITY", "範本原件校驗失敗。")
    return {"content": content, "binding": {"id": row["id"], "version": row["version"], "name": row["name"],
            "issuer_key": row["issuer_key"], "publisher": row["publisher"], "sha256": row["sha256"],
            "mapping_version": mapping_version(content), "scope": "project" if row["project_id"] else "issuer",
            "project_id": row["project_id"]}, "selected_by": selected_by}


class Upload(Input):
    project_id: str = Field(min_length=1, max_length=36)
    service_code: Literal["VA", "WVA"]
    scope_kind: Literal["issuer", "project"]
    issuer_key: str = Field(pattern=KEY)
    template_key: str = Field(pattern=KEY)
    publisher: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$")
    name: str = Field(min_length=1, max_length=120)
    filename: str = Field(min_length=1, max_length=120, pattern=r"^[^\\/:]+\.docx$")
    content_base64: str = Field(min_length=1, max_length=5_592_408)


@router.post("/internal/report-templates/versions")
def upload(payload: Upload, request: Request, ctx: Context = Depends(context)):
    scope(ctx, payload.project_id, payload.service_code, write=True)
    rate_limit(request, "report-template-upload", 12)
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
        fields = inspect_template(content)
    except (ImportRejected, binascii.Error, ValueError) as exc:
        fail(422, "TEMPLATE_REJECTED", str(exc) if isinstance(exc, ImportRejected) else "範本編碼無效。")

    def run():
        project_id = payload.project_id if payload.scope_kind == "project" else None
        family = digest(f"{payload.issuer_key}:{payload.template_key}:{payload.service_code}:{project_id or 'issuer'}")
        t = m.report_template_versions
        prior = ctx.conn.execute(select(t.c.version).where(t.c.tenant_id == ctx.tenant_id, t.c.family_key == family)
                                 .order_by(t.c.version.desc()).limit(1)).scalar() or 0
        row = add(ctx.conn, t, ctx.tenant_id, family_key=family, version=prior + 1,
                  issuer_key=payload.issuer_key, publisher=payload.publisher, name=payload.name,
                  service_code=payload.service_code, project_id=project_id, filename=payload.filename,
                  content_base64=payload.content_base64, sha256=digest(content), fields=fields, created_by=ctx.user_id)
        ctx.audit("report_template.upload", row["id"], f"version={row['version']}; sha256={row['sha256']}")
        return metadata(row)
    return idempotent(ctx, request, "report_template.upload", {**payload.model_dump(exclude={"content_base64"}), "sha256": digest(content)}, run)


@router.get("/internal/report-templates")
def listing(project_id: str, service_code: Literal["VA", "WVA"], ctx: Context = Depends(context)):
    scope(ctx, project_id, service_code)
    t = m.report_template_versions
    # Do not retrieve large private template blobs for the list response.
    columns = [c for c in t.c if c.name != "content_base64"]
    rows = list(ctx.conn.execute(select(*columns).where(t.c.tenant_id == ctx.tenant_id, t.c.service_code == service_code,
                    or_(t.c.project_id.is_(None), t.c.project_id == project_id)).order_by(t.c.created_at.desc())).mappings())
    issuers = sorted({r["issuer_key"] for r in rows})
    return {"items": [metadata(r) for r in rows], "project_policy": latest(ctx, policy_key(project_id, "", service_code)),
            "issuer_policies": {key: latest(ctx, policy_key(None, key, service_code)) for key in issuers},
            "field_contract": {"required": sorted(REQUIRED), "scalar": sorted(SCALARS),
                               "rows": {k: sorted(v) for k, v in ROWS.items()},
                               "blocks": [BLOCK_PREFIX + k for k in ROWS]}}


class Policy(Input):
    project_id: str = Field(min_length=1, max_length=36)
    service_code: Literal["VA", "WVA"]
    scope_kind: Literal["issuer", "project"]
    issuer_key: str = Field(pattern=KEY)
    template_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    expected_revision: int = Field(ge=0)


@router.post("/internal/report-templates/policies")
def select_policy(payload: Policy, request: Request, ctx: Context = Depends(context)):
    scope(ctx, payload.project_id, payload.service_code, write=True)
    if payload.template_version_id:
        chosen = version(ctx, payload.template_version_id, payload.project_id, payload.service_code)
        if chosen["issuer_key"] != payload.issuer_key or (payload.scope_kind == "issuer" and chosen["project_id"]):
            fail(422, "TEMPLATE_SCOPE", "範本不屬於所選公司或公司共用範圍。")
    elif payload.scope_kind == "issuer":
        fail(422, "TEMPLATE_REQUIRED", "公司預設需指定範本版本。")
    elif not latest(ctx, policy_key(None, payload.issuer_key, payload.service_code)):
        fail(422, "TEMPLATE_DEFAULT_MISSING", "請先設定出具公司的預設範本。")

    def run():
        project_id = payload.project_id if payload.scope_kind == "project" else None
        key = policy_key(project_id, payload.issuer_key, payload.service_code)
        prior = latest(ctx, key)
        revision = prior["revision"] if prior else 0
        if revision != payload.expected_revision:
            fail(409, "TEMPLATE_POLICY_CHANGED", "選用設定已由其他人更新，請重新載入。")
        row = add(ctx.conn, m.report_template_policies, ctx.tenant_id, scope_key=key, revision=revision + 1,
                  project_id=project_id, issuer_key=payload.issuer_key, service_code=payload.service_code,
                  template_version_id=payload.template_version_id, created_by=ctx.user_id)
        ctx.audit("report_template.policy", row["id"], f"scope={key}; revision={revision + 1}")
        return row
    return idempotent(ctx, request, "report_template.policy", payload.model_dump(), run)
