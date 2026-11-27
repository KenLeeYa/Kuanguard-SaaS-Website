"""Local encrypted HostCheck ingestion. Formal SHC findings and publication stay separate."""
import base64
import binascii
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import or_

from . import models as m
from .config import settings
from .db import add, all_rows, change, one
from .partner import service_feature
from .project_routes import Input, internal
from .rate_limits import rate_limit
from .security import Context, context, digest, fail, idempotent, owned

router = APIRouter(prefix="/internal/hostcheck", tags=["local-hostcheck"])
VERSION = "kuanguard.hostcheck/1"
MAX_BYTES = 4 * 1024 * 1024
LOCKED = {"approved", "delivered", "cancelled"}


class HostCheckRejected(RuntimeError):
    """Safe error code; never contains evidence or secrets."""


class HostCheckSourceChanged(HostCheckRejected):
    pass


class HostCheckAuthorizationRevoked(HostCheckRejected):
    pass


def local_only():
    if settings().app_env not in {"development", "test"} or settings().deployment_surface != "local":
        fail(404, "RESOURCE_NOT_FOUND", "本機 HostCheck 流程未開啟。")


def local_path(value):
    path = Path(value).absolute()
    if str(path).startswith(("\\\\", "//")):
        raise HostCheckRejected()
    for parent in [path, *path.parents]:
        if parent.is_symlink() or parent.is_junction():
            raise HostCheckRejected()
    return path


def runtime(tenant_id, batch_id):
    local_only()
    try:
        raw = local_path(settings().hostcheck_config_path).read_bytes()
        config = json.loads(raw)
        if config["format"] != "kuanguard.hostcheck-runtime/1":
            raise HostCheckRejected()
        root = local_path(config["workspace"])
        required = {"src/artifacts.js", "src/analysis-input.js", "src/analysis.js", "src/privacy.js", "src/software-inventory.js", "package.json"}
        if not required.issubset(config["sources"]):
            raise HostCheckRejected()
        for name, expected in config["sources"].items():
            path = local_path(root / name)
            if not path.is_relative_to(root) or digest(path.read_bytes()) != expected:
                raise HostCheckSourceChanged()
        binding = next(b for b in config["bindings"] if b["tenant_id"] == tenant_id and b["batch_id"] == batch_id)
        local_path(binding["private_key_path"])
        local_path(config["node_path"])
        return config, binding, digest(raw)
    except HostCheckRejected:
        raise
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        raise HostCheckRejected() from None


class EncryptedRun(Input):
    evidence_base64: str = Field(min_length=1, max_length=5_592_408)
    receipt_base64: str = Field(min_length=1, max_length=22_000)


class ImportInput(Input):
    batch_id: str = Field(min_length=1, max_length=36)
    runs: list[EncryptedRun] = Field(min_length=1, max_length=8)


def decode_runs(runs, key_id):
    decoded, seen, size = [], set(), 0
    try:
        for run in runs:
            evidence = base64.b64decode(run.evidence_base64, validate=True)
            receipt_bytes = base64.b64decode(run.receipt_base64, validate=True)
            size += len(evidence) + len(receipt_bytes)
            if size > MAX_BYTES:
                fail(413, "HOSTCHECK_TOO_LARGE", "每次加密證據合計上限為 4 MiB。")
            receipt, container = json.loads(receipt_bytes), json.loads(evidence)
            run_id = receipt["runId"]
            if (receipt["format"] != "hostcheck-receipt/v1" or receipt["schemaVersion"] != 1
                    or not re.fullmatch(r"[a-z0-9][a-z0-9-]{8,80}", run_id) or run_id in seen
                    or container["format"] != "hostcheck-encrypted/v1"
                    or container["algorithm"] != "RSA-OAEP-SHA256+A256GCM"
                    or receipt["encryption"] != container["algorithm"]
                    or receipt["keyId"] != key_id or container["keyId"] != key_id
                    or receipt["artifacts"] != [{"name": "evidence.hcs.json", "bytes": len(evidence), "sha256": digest(evidence)}]):
                raise HostCheckRejected()
            seen.add(run_id)
            decoded.append((run_id, evidence, receipt_bytes))
    except (ValueError, KeyError, TypeError, binascii.Error, RecursionError, HostCheckRejected):
        fail(422, "HOSTCHECK_EVIDENCE_REJECTED", "證據、收據或收件金鑰不符；請選擇同一次執行的原始加密檔與收據。")
    return sorted(decoded), size


def permitted(ctx, batch_id, *, upload=False):
    local_only()
    internal(ctx, *(('engineer',) if upload else ('engineer', 'reviewer', 'pm')))
    if ctx.delegated_projects is not None:
        fail(403, "DELEGATION_DENIED", "本機證據分析不提供代理工作階段。")
    batch = ctx.batch(batch_id)
    if batch["service_code"] != "SHC":
        fail(422, "HOSTCHECK_SHC_REQUIRED", "請選擇系統健診 SHC 批次。")
    if upload and (batch["engineer_id"] != ctx.user_id or batch["status"] in LOCKED):
        fail(403, "HOSTCHECK_BATCH_DENIED", "只有本批次指派工程師可於未鎖定批次匯入。")
    return batch


def view(ctx, row):
    job = one(ctx.conn, m.jobs, None, m.jobs.c.tenant_id == ctx.tenant_id,
              m.jobs.c.kind == "hostcheck", m.jobs.c.resource_id == row["id"])
    parsed = row["parsed"]
    return {"id": row["id"], "batch_id": row["batch_id"], "created_at": row["created_at"],
            "status": job["status"] if job else "failed", "error_code": job["error_code"] if job else "JOB_MISSING",
            "attempts": job["attempts"] if job else 0,
            "review_status": "pending_review", "source_hash": row["source_hash"],
            "runtime_hash": parsed["runtime_hash"], "analysis": parsed.get("analysis"), "runs": parsed.get("runs", []),
            "local_only": True, "published": False}


@router.post("/imports")
def import_evidence(payload: ImportInput, request: Request, ctx: Context = Depends(context)):
    batch = permitted(ctx, payload.batch_id, upload=True)
    rate_limit(request, "hostcheck-import", 30)
    try:
        _, binding, runtime_hash = runtime(ctx.tenant_id, batch["id"])
    except HostCheckRejected:
        fail(503, "HOSTCHECK_RUNTIME_UNAVAILABLE", "本機 Analyzer 未設定或來源版本已改變，請核對連動設定。")
    decoded, size = decode_runs(payload.runs, binding["key_id"])
    source_hash = digest(json.dumps([(run_id, digest(e), digest(r)) for run_id, e, r in decoded]))

    def action():
        previous = one(ctx.conn, m.imports, ctx.tenant_id, m.imports.c.batch_id == batch["id"], m.imports.c.source_hash == source_hash)
        if previous:
            return view(ctx, previous)
        import_id = m.uid()
        key = f"{ctx.tenant_id}/hostcheck/{import_id}"
        directory = local_path(settings().local_data_dir / key)
        directory.mkdir(parents=True, exist_ok=False)
        hashes = []
        for index, (run_id, evidence, receipt) in enumerate(decoded):
            target = directory / str(index)
            target.mkdir()
            for name, content in [("evidence.hcs.json", evidence), ("receipt.json", receipt)]:
                with (target / name).open("xb") as stream:
                    stream.write(content)
            hashes.append({"run_id": run_id, "evidence": digest(evidence), "receipt": digest(receipt)})
        row = add(ctx.conn, m.imports, ctx.tenant_id, id=import_id, batch_id=batch["id"],
                  filename="HostCheck encrypted evidence", source_hash=source_hash, object_key=key, size=size,
                  parser_version=VERSION, status="hostcheck_queued", actor_id=ctx.user_id,
                  parsed={"runtime_hash": runtime_hash, "scope_version": batch["scope_version"], "files": hashes})
        add(ctx.conn, m.jobs, tenant_id=ctx.tenant_id, kind="hostcheck", resource_id=import_id)
        ctx.audit("hostcheck.queued", import_id, "Encrypted evidence queued for local automatic analysis")
        return view(ctx, row)
    return idempotent(ctx, request, "hostcheck.import", {"batch_id": batch["id"], "source_hash": source_hash}, action)


@router.get("/imports")
def list_imports(batch_id: str, ctx: Context = Depends(context)):
    permitted(ctx, batch_id)
    rows = all_rows(ctx.conn, m.imports, ctx.tenant_id, m.imports.c.batch_id == batch_id, m.imports.c.parser_version == VERSION)
    # Bounded list excludes result bodies. Detail authorization is rechecked independently.
    rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
    return {"items": [{k: v for k, v in view(ctx, row).items() if k not in {"analysis", "runs"}} for row in rows[:50]], "total": len(rows)}


@router.get("/imports/{import_id}")
def get_import(import_id: str, ctx: Context = Depends(context)):
    local_only()
    row = owned(ctx, m.imports, import_id)
    permitted(ctx, row["batch_id"])
    if row["parser_version"] != VERSION:
        fail(404, "RESOURCE_NOT_FOUND", "找不到 HostCheck 分析紀錄。")
    return view(ctx, row)


@router.post("/imports/{import_id}/retry")
def retry_import(import_id: str, request: Request, payload: Input, ctx: Context = Depends(context)):
    local_only()
    row = owned(ctx, m.imports, import_id)
    permitted(ctx, row["batch_id"], upload=True)
    rate_limit(request, "hostcheck-retry", 12)

    def action():
        job = one(ctx.conn, m.jobs, None, m.jobs.c.tenant_id == ctx.tenant_id,
                  m.jobs.c.kind == "hostcheck", m.jobs.c.resource_id == import_id)
        if not job or job["status"] != "failed" or job["attempts"] >= 3:
            fail(409, "HOSTCHECK_RETRY_DENIED", "只有失敗且未達三次嘗試的工作可重試；請核對或重新產生來源證據。")
        try:
            prepare_analysis(ctx.conn, job)
        except HostCheckRejected:
            fail(409, "HOSTCHECK_RETRY_INVALID", "證據、來源綁定或原始工程師授權已改變，無法重試。")
        changed = ctx.conn.execute(m.jobs.update().where(m.jobs.c.id == job["id"], m.jobs.c.tenant_id == ctx.tenant_id,
                    m.jobs.c.status == "failed", m.jobs.c.attempts == job["attempts"])
                    .values(status="queued", error_code=None, available_at=m.now(), claim_token=None, lease_until=None)).rowcount
        if changed != 1:
            fail(409, "HOSTCHECK_RETRY_CHANGED", "工作狀態已改變，請重新讀取。")
        change(ctx.conn, m.imports, ctx.tenant_id, import_id, status="hostcheck_queued")
        ctx.audit("hostcheck.retry", import_id, "Explicit local retry of preserved encrypted evidence")
        return view(ctx, row)
    return idempotent(ctx, request, "hostcheck.retry", {"import_id": import_id}, action)


def prepare_analysis(conn, job):
    tenant = job["tenant_id"]
    row = one(conn, m.imports, tenant, m.imports.c.id == job["resource_id"], m.imports.c.parser_version == VERSION)
    if not row:
        raise HostCheckRejected()
    batch = one(conn, m.batches, tenant, m.batches.c.id == row["batch_id"])
    grant = one(conn, m.grants, tenant, m.grants.c.user_id == row["actor_id"],
                m.grants.c.resource_id == batch["project_id"], m.grants.c.scope == "project",
                or_(m.grants.c.expires_at.is_(None), m.grants.c.expires_at > m.now())) if batch else None
    member = one(conn, m.memberships, None, m.memberships.c.tenant_id == tenant,
                 m.memberships.c.user_id == row["actor_id"], m.memberships.c.role == "engineer", m.memberships.c.active.is_(True))
    if (not batch or not grant or not member or batch["engineer_id"] != row["actor_id"]
            or not one(conn, m.users, None, m.users.c.id == row["actor_id"], m.users.c.active.is_(True))
            or batch["status"] in LOCKED or batch["service_code"] != "SHC"
            or batch["scope_version"] != row["parsed"]["scope_version"]
            or not one(conn, m.tenants, None, m.tenants.c.id == tenant, m.tenants.c.status == "active")):
        raise HostCheckAuthorizationRevoked()
    service_feature(conn, tenant, "SHC")
    config, binding, runtime_hash = runtime(tenant, batch["id"])
    if runtime_hash != row["parsed"]["runtime_hash"]:
        raise HostCheckSourceChanged()
    expected_key = f"{tenant}/hostcheck/{row['id']}"
    if row["object_key"] != expected_key:
        raise HostCheckRejected()
    directory = local_path(settings().local_data_dir / expected_key)
    directories = []
    for index, hashes in enumerate(row["parsed"]["files"]):
        target = local_path(directory / str(index))
        for name, field in [("evidence.hcs.json", "evidence"), ("receipt.json", "receipt")]:
            path = local_path(target / name)
            if path.stat().st_size > MAX_BYTES or digest(path.read_bytes()) != hashes[field]:
                raise HostCheckRejected()
        directories.append(str(target))
    assets = [r["asset"] for r in all_rows(conn, m.scope_assets, tenant, m.scope_assets.c.batch_id == batch["id"],
                                         m.scope_assets.c.version == batch["scope_version"])]
    return row, config, binding, directories, assets


def analyze(prepared):
    row, config, binding, directories, assets = prepared
    passphrase = os.environ.get(binding["passphrase_env"], "")
    if len(passphrase) < 16:
        raise HostCheckRejected()
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    env["HOSTCHECK_KEY_PASSPHRASE"] = passphrase
    request = {"workspace": config["workspace"], "directories": directories, "assets": assets,
               "privateKeyPath": binding["private_key_path"], "keyId": binding["key_id"], "engagementId": binding["engagement_id"]}
    script = Path(__file__).resolve().parents[2] / "scripts/hostcheck_bridge.mjs"
    try:
        # Temporary stdout contains derived analysis only; raw decrypted reports stay in Node memory.
        with tempfile.TemporaryFile() as output:
            result = subprocess.run([config["node_path"], "--max-old-space-size=256", str(script)],
                                    input=json.dumps(request).encode(), stdout=output, stderr=subprocess.DEVNULL,
                                    env=env, cwd=script.parent, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode or output.tell() > 8 * 1024 * 1024:
                raise HostCheckRejected()
            output.seek(0)
            value = json.load(output)
        if value["format"] != "kuanguard.hostcheck-analysis/1" or value["analysis"]["format"] != "hostcheck-case-analysis/v1":
            raise HostCheckRejected()
        return value
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        raise HostCheckRejected() from None
