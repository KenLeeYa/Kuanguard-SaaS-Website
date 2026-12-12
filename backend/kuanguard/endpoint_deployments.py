"""Local project-bound downloads and revocable, single-device enrollment."""
import base64
from datetime import timedelta
import hashlib
import hmac
import io
import json
from pathlib import Path, PurePosixPath
import secrets
import re
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID
import zipfile

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from . import models as m, endpoint_health as endpoint
from .config import settings
from .db import add, all_rows, aware, change, get_connection, one, set_tenant
from .hostcheck import local_path
from .endpoint_release import bounded, verify_release
from .project_routes import Input
from .rate_limits import rate_limit
from .security import Context, context, digest, fail, idempotent, owned

router = APIRouter(tags=["local-endpoint-deployments"])
MODULES = {"system", "software", "security", "firewall", "antivirus", "defender", "accounts",
           "processes", "services", "startup", "tasks", "network", "hosts"}


class DeploymentInput(Input):
    batch_id: str = Field(min_length=1, max_length=36)
    asset_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    device_class: Literal["PC", "SERVER"]
    ttl_hours: int = Field(default=24, ge=1, le=72)


class EnrollmentInput(Input):
    enrollment_token: str = Field(min_length=1, max_length=200)
    client_nonce: str = Field(pattern=r"^[0-9a-f]{64}$")


def package_config():
    try:
        config = json.loads(local_path(Path(settings().endpoint_package_config_path)).read_text(encoding="utf-8"))
        origin = urlsplit(config["origin"])
        private = config["origin"] == settings().endpoint_test_origin and bool(settings().endpoint_test_origin)
        if (config["version"] not in {"0.5.0", "0.6.0", "0.7.0", "0.8.0"} or origin.scheme != "https" or (origin.hostname not in {"localhost", "127.0.0.1"} and not private)
                or origin.username or origin.password or origin.query or origin.fragment or origin.path not in {"", "/"}
                or "system" not in config["allowed_modules"] or not set(config["allowed_modules"]).issubset(MODULES)):
            raise ValueError()
        raw = bounded(config["path"], 256 * 1024 * 1024)
        if len(raw) > 256 * 1024 * 1024 or digest(raw) != config["sha256"]:
            raise ValueError()
        if private or config["version"] in {"0.6.0", "0.7.0", "0.8.0"} or config.get("release_manifest"):
            body, signature = verify_release(config, raw, settings().endpoint_release_public_key_path)
            config.update(release_sha256=digest(body), signature_sha256=digest(signature))
        if config["version"] in {"0.7.0", "0.8.0"}:
            from .endpoint_deployment_signing import signing_key
            _, config["deployment_key_id"] = signing_key()
        return config
    except (OSError, ValueError, KeyError, TypeError):
        fail(503, "ENDPOINT_PACKAGE_UNAVAILABLE", "尚未綁定通過驗證的本機工具包。")


def deployment_view(row, project_id):
    return {**{key: row[key] for key in ("id", "batch_id", "asset_id", "scope_version", "device_class", "created_at", "expires_at", "revoked", "activated_at")},
            "project_id": project_id, "package_version": row["package"]["version"], "package_sha256": row["package"]["sha256"],
            "activation_issued": bool(row["enrollment_hash"]), "local_only": True}


def active(row):
    if not row or row["revoked"] or aware(row["expires_at"]) <= m.now():
        fail(401, "ENDPOINT_DEPLOYMENT_INVALID", "工具任務已撤銷、到期或不存在。")
    return row


def grant_deployment(conn, tenant, grant_id):
    link = one(conn, m.endpoint_deployment_grants, tenant, m.endpoint_deployment_grants.c.grant_id == grant_id)
    return active(one(conn, m.endpoint_deployments, tenant, m.endpoint_deployments.c.id == link["deployment_id"])) if link else None


def managed(ctx, deployment_id, live=True):
    endpoint.local_only()
    row = owned(ctx, m.endpoint_deployments, deployment_id)
    batch = endpoint.permitted(ctx, row["batch_id"], upload=live)
    ctx.require("engineer")
    if row["actor_id"] != ctx.user_id:
        fail(404, "RESOURCE_NOT_FOUND", "找不到工具任務。")
    if live:
        active(row)
        if batch["scope_version"] != row["scope_version"] or not endpoint.asset_scope(ctx.conn, ctx.tenant_id, batch, row["asset_id"]):
            fail(409, "ENDPOINT_DEPLOYMENT_SCOPE_CHANGED", "任務範圍已變更，請重新申請。")
    return row, batch


@router.post("/internal/endpoint-health/deployments")
def create_deployment(payload: DeploymentInput, request: Request, ctx: Context = Depends(context)):
    batch = endpoint.permitted(ctx, payload.batch_id, upload=True)
    rate_limit(request, "endpoint-deployment", 20)
    if not endpoint.asset_scope(ctx.conn, ctx.tenant_id, batch, payload.asset_id):
        fail(422, "ENDPOINT_ASSET_OUT_OF_SCOPE", "請選擇此批次核定的資產 ID。")
    package = package_config()
    def action():
        row = add(ctx.conn, m.endpoint_deployments, ctx.tenant_id, batch_id=batch["id"], asset_id=payload.asset_id,
                  scope_version=batch["scope_version"], device_class=payload.device_class, actor_id=ctx.user_id,
                  package=package, expires_at=m.now() + timedelta(hours=payload.ttl_hours))
        ctx.audit("endpoint_health.deployment_requested", row["id"], "Authorized project, asset and class bound")
        return deployment_view(row, batch["project_id"])
    return idempotent(ctx, request, "endpoint_health.deployment", payload.model_dump(), action)


@router.get("/internal/endpoint-health/deployments")
def list_deployments(batch_id: str, ctx: Context = Depends(context)):
    batch = endpoint.permitted(ctx, batch_id)
    rows = all_rows(ctx.conn, m.endpoint_deployments, ctx.tenant_id, m.endpoint_deployments.c.batch_id == batch_id)
    rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
    return {"items": [deployment_view(row, batch["project_id"]) for row in rows[:100]], "total": len(rows)}


@router.get("/internal/endpoint-health/deployment-options")
def deployment_options(batch_id: str, ctx: Context = Depends(context)):
    batch = endpoint.permitted(ctx, batch_id)
    assets = all_rows(ctx.conn, m.scope_assets, ctx.tenant_id, m.scope_assets.c.batch_id == batch_id,
                      m.scope_assets.c.version == batch["scope_version"])
    eligible = sorted({row["asset"] for row in assets if re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", row["asset"])})
    return {"assets": eligible, "scope_version": batch["scope_version"], "requires_tool_asset_id": len(eligible) < len(assets)}


@router.post("/internal/endpoint-health/deployments/{deployment_id}/activation")
def issue_activation(deployment_id: str, payload: Input, request: Request, ctx: Context = Depends(context)):
    row, _ = managed(ctx, deployment_id)
    rate_limit(request, "endpoint-activation", 12)
    if row["nonce_hash"]:
        fail(409, "ENDPOINT_ALREADY_BOUND", "任務已綁定裝置；更換裝置請撤銷後重新申請。")
    token = f"kg_ed1.{ctx.tenant_id}.{row['id']}.{secrets.token_urlsafe(48)}"
    change(ctx.conn, m.endpoint_deployments, ctx.tenant_id, row["id"], enrollment_hash=digest(token))
    ctx.audit("endpoint_health.activation_issued", row["id"], "Previous unbound activation invalidated; secret returned once")
    return {"enrollment_token": token, "expires_at": row["expires_at"]}


@router.post("/internal/endpoint-health/deployments/{deployment_id}/revoke")
def revoke_deployment(deployment_id: str, payload: Input, ctx: Context = Depends(context)):
    row, _ = managed(ctx, deployment_id, live=False)
    change(ctx.conn, m.endpoint_deployments, ctx.tenant_id, row["id"], revoked=True)
    ctx.audit("endpoint_health.deployment_revoked", row["id"])
    return {"id": row["id"], "revoked": True}


@router.get("/internal/endpoint-health/deployments/{deployment_id}/download")
def download(deployment_id: str, ctx: Context = Depends(context)):
    row, batch = managed(ctx, deployment_id)
    package = row["package"]
    try:
        raw = bounded(package["path"], 256 * 1024 * 1024)
        if len(raw) > 256 * 1024 * 1024 or digest(raw) != package["sha256"]:
            raise ValueError()
        result = io.BytesIO()
        signed = None
        if package.get("release_sha256") or package["version"] in {"0.6.0", "0.7.0", "0.8.0"} or urlsplit(package["origin"]).hostname not in {"localhost", "127.0.0.1"}:
            signed = verify_release(package, raw, settings().endpoint_release_public_key_path)
        with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
            if signed:
                target.writestr("release.json", signed[0])
                target.writestr("release.sig", signed[1])
            if len(source.infolist()) > 5000 or sum(i.file_size for i in source.infolist()) > 512 * 1024 * 1024:
                raise ValueError()
            seen = set()
            for member in source.infolist():
                path = PurePosixPath(member.filename)
                if (path.is_absolute() or ".." in path.parts or "\\" in member.filename or ":" in member.filename
                        or member.filename.casefold() in seen or (member.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError()
                seen.add(member.filename.casefold())
                target.writestr("tool/" + member.filename, source.read(member))
            config = {"schema": "endpoint-deployment/v1", "url": package["origin"], "deploymentId": row["id"],
                      "projectId": batch["project_id"], "batchId": batch["id"], "scopeVersion": row["scope_version"],
                      "assetId": row["asset_id"], "deviceClass": row["device_class"], "allowedModules": package["allowed_modules"],
                      "expiresAt": aware(row["expires_at"]).isoformat(), "rootCertificate": "root-ca.pem" if package.get("root_certificate") else None}
            config_bytes = json.dumps(config, ensure_ascii=False, indent=2).encode("utf-8")
            target.writestr("deployment.json", config_bytes)
            args = f'--config "%~dp0deployment.json" --state "%LOCALAPPDATA%\\EndpointHealth\\deployments\\{row["id"]}" --queue "%~dp0outbox"'
            trust = ""
            if package["version"] in {"0.7.0", "0.8.0"}:
                from .endpoint_deployment_signing import sign_deployment
                body, signature = sign_deployment(config_bytes, package, source)
                target.writestr("deployment.json.manifest.json", body)
                target.writestr("deployment.json.sig", signature)
                args += ' --public-key "%ENDPOINT_DEPLOYMENT_PUBLIC_KEY%" --key-id "%ENDPOINT_DEPLOYMENT_KEY_ID%"'
                trust = 'if not defined ENDPOINT_DEPLOYMENT_PUBLIC_KEY exit /b 2\r\nif not defined ENDPOINT_DEPLOYMENT_KEY_ID exit /b 2\r\n'
            activation = 'set "ACTIVATION="\r\nif exist "%~dp0activation.txt" set ACTIVATION=--activation "%~dp0activation.txt"\r\n'
            for name, command, extra in [("Start.cmd", "deployment-run", ' --output "%~dp0evidence"'),
                                         ("Sync.cmd", "deployment-sync", ""),
                                         ("Offline.cmd", "deployment-run", ' --output "%~dp0evidence" --offline true')]:
                target.writestr(name, '@echo off\r\nsetlocal\r\n' + trust + activation +
                               f'"%~dp0tool\\EndpointHealth.exe" {command} {args}{extra} %ACTIVATION% --wait-seconds 30\r\n' +
                               'set "RESULT=%ERRORLEVEL%"\r\necho Exit code: %RESULT%\r\npause\r\nexit /b %RESULT%\r\n')
            if package.get("root_certificate"):
                target.writestr("root-ca.pem", package["root_certificate"])
            if package["version"] in {"0.7.0", "0.8.0"}:
                target.writestr("DEPLOYMENT-TRUST.txt", "設定另有獨立簽章。請由可信管理管道取得部署公鑰與 key ID，設為 ENDPOINT_DEPLOYMENT_PUBLIC_KEY（外部 PEM 路徑）及 ENDPOINT_DEPLOYMENT_KEY_ID；不可使用下載包自行提供的信任值。\n先驗證軟體 release 與 tool/，再用已驗證工具的 deployment-verify --config deployment.json --public-key 外部公鑰 --key-id 外部指紋 --tool-directory tool 驗證設定。Start/Offline/Sync 也會強制驗章。\n")
            target.writestr("README.txt", "隔離測試任務，尚未正式開放客戶使用。先以獨立可信驗章工具與外部公鑰驗證 release.json/release.sig 及 tool/；測試簽章不等同 Authenticode。\n解壓縮至可寫入的資料夾，將獨立取得的啟用碼存為 activation.txt。\nStart.cmd 收集後自動上傳；Offline.cmd 離線收集；連線後執行 Sync.cmd 補傳。請保留 outbox/evidence。\n啟用碼首用後由工具以目前Windows使用者DPAPI保護，activation.txt仍為敏感檔，請依組織政策保管。\n任務、資產與分類已綁定，請勿修改 deployment.json。權限不足或模組失敗會呈現未知，不等同健診通過。\n")
        ctx.audit("endpoint_health.package_downloaded", row["id"], package["sha256"])
        return Response(result.getvalue(), media_type="application/zip", headers={"Cache-Control": "no-store",
                        "Content-Disposition": f'attachment; filename="EndpointHealth-{row["device_class"]}-{row["id"]}.zip"'})
    except (OSError, ValueError, zipfile.BadZipFile, KeyError):
        fail(503, "ENDPOINT_PACKAGE_UNAVAILABLE", "工具包完整性驗證失敗；請聯繫管理者。")


@router.post("/agent/endpoint-health/enroll")
def enroll(payload: EnrollmentInput, request: Request, conn=Depends(get_connection, scope="function")):
    endpoint.local_only()
    if request.url.scheme != "https":
        fail(400, "ENDPOINT_HTTPS_REQUIRED", "工具啟用僅接受 HTTPS。")
    rate_limit(request, "endpoint-enroll", 30)
    try:
        prefix, tenant, deployment_id, secret = payload.enrollment_token.split(".")
        if prefix != "kg_ed1" or len(secret) != 64 or str(UUID(tenant)) != tenant or str(UUID(deployment_id)) != deployment_id:
            raise ValueError()
    except ValueError:
        fail(401, "ENDPOINT_DEPLOYMENT_INVALID", "啟用碼無效。")
    set_tenant(conn, tenant, mutation=True)
    row = active(one(conn, m.endpoint_deployments, tenant, m.endpoint_deployments.c.id == deployment_id))
    if not row["enrollment_hash"] or not hmac.compare_digest(row["enrollment_hash"], digest(payload.enrollment_token)):
        fail(401, "ENDPOINT_DEPLOYMENT_INVALID", "啟用碼無效。")
    from .endpoint_transfer import authorized_actor
    ctx = authorized_actor(conn, tenant, row, request.state.trace_id)
    nonce_hash = digest(payload.client_nonce)
    if row["nonce_hash"] and not hmac.compare_digest(row["nonce_hash"], nonce_hash):
        fail(409, "ENDPOINT_ALREADY_BOUND", "任務已綁定另一個裝置狀態。")
    if not row["nonce_hash"]:
        change(conn, m.endpoint_deployments, tenant, row["id"], nonce_hash=nonce_hash, activated_at=m.now())
        ctx.audit("endpoint_health.device_bound", row["id"], "Client secret binding; not hardware attestation")
    links = all_rows(conn, m.endpoint_deployment_grants, tenant, m.endpoint_deployment_grants.c.deployment_id == row["id"])
    links.sort(key=lambda link: (link["created_at"], link["id"]), reverse=True)
    grant = one(conn, m.endpoint_upload_grants, tenant, m.endpoint_upload_grants.c.id == links[0]["grant_id"]) if links else None
    if grant and grant["revoked"]:
        fail(401, "ENDPOINT_GRANT_INVALID", "任務上傳授權已撤銷。")
    grant_id = grant["id"] if grant and aware(grant["expires_at"]) > m.now() else m.uid()
    secret = base64.urlsafe_b64encode(hmac.digest(bytes.fromhex(payload.client_nonce),
                                     (payload.enrollment_token + "." + grant_id).encode(), hashlib.sha384)).decode()
    token = f"kg_eh1.{tenant}.{grant_id}.{secret}"
    if not grant or grant_id != grant["id"]:
        grant = add(conn, m.endpoint_upload_grants, tenant, id=grant_id, batch_id=row["batch_id"], asset_id=row["asset_id"],
                    scope_version=row["scope_version"], actor_id=row["actor_id"], token_hash=digest(token),
                    expires_at=min(m.now() + timedelta(hours=1), aware(row["expires_at"])))
        add(conn, m.endpoint_deployment_grants, tenant, deployment_id=row["id"], grant_id=grant_id)
        ctx.audit("endpoint_health.deployment_grant_issued", row["id"], "One-hour capability; only hashes retained")
    batch = ctx.batch(row["batch_id"])
    return {"token": token, "token_expires_at": aware(grant["expires_at"]), "grant_id": grant_id, "deployment_id": row["id"],
            "project_id": batch["project_id"], "batch_id": row["batch_id"], "scope_version": row["scope_version"],
            "asset_id": row["asset_id"], "device_class": row["device_class"], "allowed_modules": row["package"]["allowed_modules"],
            "expires_at": aware(row["expires_at"]), "pending_review": True, "local_only": True}
