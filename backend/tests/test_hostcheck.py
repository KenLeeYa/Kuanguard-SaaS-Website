"""Cross-workspace contract tests use real HostCheck encryption and Analyzer, synthetic facts only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from kuanguard import models as m, worker
from kuanguard.config import settings
from kuanguard.db import all_rows
from kuanguard.seed import fixed

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(os.environ.get("HOSTCHECK_WORKSPACE", "C:/Users/KY/Documents/ChatGPT/Scan Tools Renew"))


@pytest.fixture(scope="session")
def encrypted_fixture(tmp_path_factory):
    if not SOURCE.joinpath("src/analysis.js").is_file() or not shutil.which("node"):
        pytest.skip("Cross-workspace integration requires HOSTCHECK_WORKSPACE and Node; run explicitly on the local integration host")
    folder = tmp_path_factory.mktemp("hostcheck-encrypted")
    env = {**os.environ, "HOSTCHECK_KEY_PASSPHRASE": "synthetic-test-passphrase-only-2026"}
    subprocess.run([shutil.which("node"), str(ROOT / "scripts/hostcheck_fixtures.mjs"), str(SOURCE), str(folder)],
                   env=env, check=True, capture_output=True, timeout=60)
    return folder


@pytest.fixture
def hostcheck(platform, encrypted_fixture, monkeypatch):
    fixture = json.loads((encrypted_fixture / "fixtures.json").read_text())
    sources = {p.relative_to(SOURCE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in [SOURCE / "package.json", *sorted((SOURCE / "src").glob("*.js"))]}
    config = {"format": "kuanguard.hostcheck-runtime/1", "workspace": str(SOURCE), "node_path": shutil.which("node"),
              "sources": sources, "bindings": [{"tenant_id": fixed("tenant-a"), "batch_id": fixed("batch-a-SHC"),
                  "engagement_id": "KUANGUARD-SYNTHETIC-LOCAL", "key_id": fixture["keyId"],
                  "private_key_path": str(encrypted_fixture / "keys/hostcheck-private.pem"), "passphrase_env": "HOSTCHECK_TEST_PASSPHRASE"}]}
    config_path = platform["tmp"] / "hostcheck.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("HOSTCHECK_CONFIG_PATH", str(config_path))
    monkeypatch.setenv("HOSTCHECK_TEST_PASSPHRASE", "synthetic-test-passphrase-only-2026")
    settings.cache_clear()
    runs = [{"evidence_base64": base64.b64encode((Path(p) / "evidence.hcs.json").read_bytes()).decode(),
             "receipt_base64": base64.b64encode((Path(p) / "receipt.json").read_bytes()).decode()} for p in fixture["runs"]]
    return {"client": platform["login"]("engineer-a"), "payload": {"batch_id": fixed("batch-a-SHC"), "runs": runs},
            "config": config, "config_path": config_path}


def upload(hostcheck, key="synthetic-upload"):
    return hostcheck["client"].post("/internal/hostcheck/imports", json=hostcheck["payload"], headers={"Idempotency-Key": key})


def test_encrypted_import_background_analysis_and_idempotency(platform, hostcheck):
    response = upload(hostcheck)
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["status"] == "queued" and item["analysis"] is None
    assert upload(hostcheck).json()["id"] == item["id"]
    assert upload(hostcheck, "different-key").json()["id"] == item["id"]
    assert worker.process_once()["status"] == "processed"
    result = hostcheck["client"].get(f"/internal/hostcheck/imports/{item['id']}").json()
    assert result["status"] == "completed", result
    assert result["review_status"] == "pending_review"
    assert len(result["analysis"]["assets"]) == 2
    assert len(result["analysis"]["findings"]) == 3
    assert all(run["integrity"]["innerManifest"] == "verified" for run in result["runs"])
    assert result["analysis"]["summary"]["coverage"] == {"passed": 2, "findings": 3, "notEvaluated": 1, "total": 6, "evaluatedPercent": 83.3}
    assert result["analysis"]["summary"]["partialRuns"] == 1
    assert "UNVERIFIED_INPUT" not in {r["code"] for r in result["analysis"]["dataQuality"]}
    assert worker.process_once() is None
    with platform["engine"].connect() as conn:
        assert len(all_rows(conn, m.jobs, None, m.jobs.c.kind == "hostcheck")) == 1
        assert not all_rows(conn, m.snapshots, fixed("tenant-a"))
        assert not all_rows(conn, m.findings, fixed("tenant-a"))


@pytest.mark.parametrize("profile", ["customer-a", "customer-b", "reviewer-a", "pm-a", "owner-a"])
def test_only_assigned_engineer_can_upload(platform, hostcheck, profile):
    hostcheck["client"] = platform["login"](profile)
    assert upload(hostcheck).status_code == 403


def test_tenant_scope_csrf_and_idempotency_conflicts(platform, hostcheck):
    import copy
    client = hostcheck["client"]
    assert client.post("/internal/hostcheck/imports", json=hostcheck["payload"], headers={"x-csrf-token": "wrong"}).status_code == 403
    original = copy.deepcopy(hostcheck["payload"])
    hostcheck["payload"]["batch_id"] = fixed("batch-b-SHC")
    assert upload(hostcheck).status_code == 404
    hostcheck["payload"] = original
    item = upload(hostcheck).json()
    hostcheck["payload"]["runs"] = original["runs"][:1]
    assert upload(hostcheck).status_code == 409
    stranger = platform["login"]("customer-b")
    assert stranger.get(f"/internal/hostcheck/imports/{item['id']}").status_code == 404
    assert platform["login"]("customer-a").get(f"/internal/hostcheck/imports/{item['id']}").status_code == 403


@pytest.mark.parametrize("variant", ["plaintext", "bad_base64", "receipt_hash", "wrong_key", "duplicate_run", "oversized", "path"])
def test_rejects_invalid_outer_envelope(platform, hostcheck, variant):
    run = hostcheck["payload"]["runs"][0]
    receipt = json.loads(base64.b64decode(run["receipt_base64"]))
    if variant == "plaintext":
        run["evidence_base64"] = base64.b64encode(b'{"format":"hostcheck-payload/v1"}').decode()
    elif variant == "bad_base64":
        run["evidence_base64"] = "invalid!"
    elif variant == "receipt_hash":
        receipt["artifacts"][0]["sha256"] = "0" * 64
    elif variant == "wrong_key":
        receipt["keyId"] = "sha256:" + "0" * 64
    elif variant == "duplicate_run":
        hostcheck["payload"]["runs"] = [run, run]
    elif variant == "oversized":
        run["evidence_base64"] = base64.b64encode(b"x" * (4 * 1024 * 1024)).decode()
    elif variant == "path":
        receipt["artifacts"][0]["name"] = "../evidence.hcs.json"
    run["receipt_base64"] = base64.b64encode(json.dumps(receipt).encode()).decode()
    response = upload(hostcheck)
    assert response.status_code == (413 if variant == "oversized" else 422), response.text
    with platform["engine"].connect() as conn:
        assert not all_rows(conn, m.jobs, None, m.jobs.c.kind == "hostcheck")


@pytest.mark.parametrize("variant", ["ciphertext", "storage", "engagement", "asset", "source_pin", "grant", "membership", "user", "scope_version", "tenant"])
def test_worker_rejects_tamper_drift_or_revocation(platform, hostcheck, variant):
    from kuanguard.db import change, one
    if variant == "ciphertext":
        run = hostcheck["payload"]["runs"][0]
        container = json.loads(base64.b64decode(run["evidence_base64"]))
        container["authenticationTag"] = base64.b64encode(bytes(16)).decode()
        evidence = json.dumps(container).encode()
        receipt = json.loads(base64.b64decode(run["receipt_base64"]))
        receipt["artifacts"][0].update(bytes=len(evidence), sha256=hashlib.sha256(evidence).hexdigest())
        run.update(evidence_base64=base64.b64encode(evidence).decode(), receipt_base64=base64.b64encode(json.dumps(receipt).encode()).decode())
    if variant == "engagement":
        hostcheck["config"]["bindings"][0]["engagement_id"] = "WRONG-ENGAGEMENT"
        hostcheck["config_path"].write_text(json.dumps(hostcheck["config"]))
    response = upload(hostcheck)
    assert response.status_code == 200, response.text
    item = response.json()
    tenant = fixed("tenant-a")
    with platform["engine"].begin() as conn:
        if variant == "storage":
            row = one(conn, m.imports, tenant, m.imports.c.id == item["id"])
            (settings().local_data_dir / row["object_key"] / "0/evidence.hcs.json").write_bytes(b"damaged")
        elif variant == "source_pin":
            hostcheck["config"]["sources"]["src/analysis.js"] = "0" * 64
            hostcheck["config_path"].write_text(json.dumps(hostcheck["config"]))
        elif variant == "grant":
            conn.execute(m.grants.delete().where(m.grants.c.user_id == fixed("engineer-a")))
        elif variant == "membership":
            conn.execute(m.memberships.update().where(m.memberships.c.user_id == fixed("engineer-a")).values(active=False))
        elif variant == "user":
            change(conn, m.users, None, fixed("engineer-a"), active=False)
        elif variant == "scope_version":
            change(conn, m.batches, tenant, fixed("batch-a-SHC"), scope_version=2)
        elif variant == "tenant":
            change(conn, m.tenants, None, tenant, status="inactive")
        elif variant == "asset":
            conn.execute(m.scope_assets.delete().where(m.scope_assets.c.batch_id == fixed("batch-a-SHC")))
    worker.process_once()
    with platform["engine"].connect() as conn:
        row = one(conn, m.imports, tenant, m.imports.c.id == item["id"])
        assert row["status"] in {"hostcheck_failed", "hostcheck_cancelled"}, row["status"]
        assert "analysis" not in row["parsed"]


def test_expired_worker_recovers_and_stale_claim_cannot_publish(platform, hostcheck):
    from datetime import timedelta
    from kuanguard.db import change, one
    item = upload(hostcheck).json()
    claimed = worker.claim_job()
    with platform["engine"].begin() as conn:
        change(conn, m.jobs, None, claimed["id"], lease_until=m.now() - timedelta(seconds=1))
    assert worker.process_once()["status"] == "processed"
    with platform["engine"].begin() as conn:
        assert not worker._finish_claim(conn, claimed, "failed")
        assert one(conn, m.jobs, None, m.jobs.c.id == claimed["id"])["attempts"] == 2
    assert hostcheck["client"].get(f"/internal/hostcheck/imports/{item['id']}").json()["status"] == "completed"


def test_local_gate_and_no_generic_commit(platform, hostcheck, monkeypatch):
    item = upload(hostcheck).json()
    worker.process_once()
    response = hostcheck["client"].post(f"/internal/imports/{item['id']}/commit", json={}, headers={"Idempotency-Key": "no-fake-review"})
    assert response.status_code in {409, 422}, response.text
    monkeypatch.setattr(settings(), "deployment_surface", "internal")
    assert upload(hostcheck, "closed-local").status_code == 404
    assert hostcheck["client"].get(f"/internal/hostcheck/imports/{item['id']}").status_code == 404


def test_failed_analysis_can_retry_saved_evidence_after_key_recovery(platform, hostcheck, monkeypatch):
    item = upload(hostcheck).json()
    monkeypatch.setenv("HOSTCHECK_TEST_PASSPHRASE", "wrong-key-passphrase-2026")
    assert worker.process_once()["status"] == "failed"
    monkeypatch.setenv("HOSTCHECK_TEST_PASSPHRASE", "synthetic-test-passphrase-only-2026")
    endpoint = f"/internal/hostcheck/imports/{item['id']}/retry"
    assert platform["login"]("reviewer-a").post(endpoint, json={}, headers={"Idempotency-Key": "deny-retry"}).status_code == 403
    retry = hostcheck["client"].post(endpoint, json={}, headers={"Idempotency-Key": "recover-key"})
    assert retry.status_code == 200, retry.text
    assert worker.process_once()["status"] == "processed"
    assert hostcheck["client"].get(f"/internal/hostcheck/imports/{item['id']}").json()["attempts"] == 2


def test_running_hostcheck_blocks_offboarding_and_queued_is_cancelled(platform, hostcheck):
    from kuanguard.lifecycle import offboard_manifest
    from kuanguard.db import change, one
    from test_lifecycle import post, prepare_offboard
    item = upload(hostcheck).json()
    claimed = worker.claim_job()
    with platform["engine"].connect() as conn:
        assert claimed["id"] in offboard_manifest(conn, fixed("tenant-a"))["blocking_running_jobs"]
    with platform["engine"].begin() as conn:
        change(conn, m.jobs, None, claimed["id"], status="queued", claim_token=None, lease_until=None)
    customer, owner = platform["login"]("customer-a"), platform["login"]("owner-a")
    _, plan = prepare_offboard(customer, owner)
    result = post(owner, "/internal/lifecycle/offboard", {"plan_id": plan["id"], "expected_digest": plan["digest"],
                                                       "confirmation": "REVOKE_CUSTOMER_ACCESS_KEEP_DATA"})
    assert result.status_code == 200, result.text
    with platform["engine"].connect() as conn:
        assert one(conn, m.jobs, None, m.jobs.c.id == claimed["id"])["status"] == "cancelled"
        row = one(conn, m.imports, fixed("tenant-a"), m.imports.c.id == item["id"])
        assert (settings().local_data_dir / row["object_key"] / "0/evidence.hcs.json").exists()
