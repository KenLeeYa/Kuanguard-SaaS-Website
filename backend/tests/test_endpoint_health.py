"""Public import-to-worker contract using the other workspace's actual synthetic CLI export."""
import base64
import json
import hashlib
from pathlib import Path

import pytest

from kuanguard import models as m, worker
from kuanguard.db import add, all_rows
from kuanguard.seed import fixed

SAMPLE = Path(__file__).resolve().parents[2] / "samples/endpoint-health"
URL = "/internal/endpoint-health/imports"


@pytest.fixture
def endpoint(platform):
    with platform["engine"].begin() as conn:
        add(conn, m.scope_assets, fixed("tenant-a"), batch_id=fixed("batch-a-SHC"),
            asset="QA-ENDPOINTHEALTH-001", version=1)
    return {"client": platform["login"]("engineer-a"), "payload": {
        "batch_id": fixed("batch-a-SHC"),
        "document_base64": base64.b64encode((SAMPLE / "endpoint-platform.json").read_bytes()).decode(),
        "manifest_base64": base64.b64encode((SAMPLE / "exchange-manifest.json").read_bytes()).decode()}}


def upload(endpoint, key="endpoint-qa"):
    return endpoint["client"].post(URL, json=endpoint["payload"], headers={"Idempotency-Key": key})


def test_actual_export_import_worker_readback_and_dedup(platform, endpoint):
    response = upload(endpoint)
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["status"] == "queued" and item["analysis"] is None
    assert upload(endpoint).json()["id"] == item["id"]
    assert upload(endpoint, "repeat").json()["id"] == item["id"]
    assert worker.process_once()["status"] == "processed"
    result = endpoint["client"].get(f"{URL}/{item['id']}").json()
    assert result["status"] == "completed"
    assert result["review_status"] == "pending_review" and result["published"] is False
    assert result["analysis"]["verdicts"] == {"pass": 0, "fail": 1, "unknown": 0, "not_applicable": 1}
    assert result["analysis"]["coverage"]["complete"] == 2
    assert result["analysis"]["identityScopeId"] is None
    assert result["analysis"]["findings"][0]["id"] == "CVE-2025-0411"
    with platform["engine"].connect() as conn:
        assert len(all_rows(conn, m.jobs, None, m.jobs.c.kind == "endpoint_health")) == 1
        assert not all_rows(conn, m.findings, fixed("tenant-a"))
        assert not all_rows(conn, m.snapshots, fixed("tenant-a"))
    assert worker.process_once() is None


def rewrite(endpoint, mutate):
    document = json.loads(base64.b64decode(endpoint["payload"]["document_base64"]))
    mutate(document)
    raw = json.dumps(document, ensure_ascii=False).encode()
    manifest = {"schema": "endpoint-exchange/v1", "file": "endpoint-platform.json",
                "sha256": hashlib.sha256(raw).hexdigest(), "sourceManifestSha256": document["source"]["manifestSha256"]}
    endpoint["payload"]["document_base64"] = base64.b64encode(raw).decode()
    endpoint["payload"]["manifest_base64"] = base64.b64encode(json.dumps(manifest).encode()).decode()


@pytest.mark.parametrize("profile", ["customer-a", "customer-b", "reviewer-a", "pm-a", "owner-a"])
def test_upload_requires_assigned_engineer(platform, endpoint, profile):
    endpoint["client"] = platform["login"](profile)
    assert upload(endpoint).status_code == 403


@pytest.mark.parametrize("mutation", [
    lambda d: d.update(schema="endpoint-platform/v2"),
    lambda d: d.update(tenantId="other-tenant"),
    lambda d: d.update(reviewStatus="approved"),
    lambda d: d.update(integrity="signed"),
    lambda d: d["coverage"].update(complete=0),
    lambda d: d["coverage"].update(total=True),
    lambda d: d["facts"].append(d["facts"][0]),
    lambda d: d["facts"][0].update(status="passed"),
    lambda d: d["facts"][0]["value"].update(truncated=True),
    lambda d: d["findings"][0].update(evidenceIds=["missing"]),
    lambda d: d["source"].update(startedAt="2026-10-17"),
    lambda d: d["facts"][0].update(value=json.loads("[" * 32 + "0" + "]" * 32)),
])
def test_invalid_exchange_is_rejected_before_queue(platform, endpoint, mutation):
    rewrite(endpoint, mutation)
    assert upload(endpoint).status_code == 422
    with platform["engine"].connect() as conn:
        assert not all_rows(conn, m.jobs, None, m.jobs.c.kind == "endpoint_health")


def test_asset_must_match_current_scope_and_source_conflict(endpoint):
    original = endpoint["payload"].copy()
    rewrite(endpoint, lambda d: d.update(assetId="UNAUTHORIZED-ASSET"))
    assert upload(endpoint).json()["detail"]["code"] == "ENDPOINT_ASSET_OUT_OF_SCOPE"
    endpoint["payload"] = original
    item = upload(endpoint).json()
    rewrite(endpoint, lambda d: d["findings"][0].update(detail="changed evidence"))
    assert upload(endpoint, "different-content").status_code == 409
    assert endpoint["client"].get(f"{URL}/{item['id']}").json()["status"] == "queued"


def test_corrupted_manifest_and_duplicate_json_keys(endpoint):
    original = endpoint["payload"].copy()
    endpoint["payload"]["document_base64"] = base64.b64encode(b'{}').decode()
    assert upload(endpoint).status_code == 422
    endpoint["payload"] = original
    raw = base64.b64decode(original["document_base64"])
    endpoint["payload"]["document_base64"] = base64.b64encode(raw.replace(b'"tool":"EndpointHealth"', b'"tool":"EndpointHealth","tool":"EndpointHealth"')).decode()
    assert upload(endpoint).status_code == 422


def test_unknown_and_incomplete_never_become_pass(endpoint):
    def change(d):
        d["facts"][0]["status"] = "access_denied"
        d["coverage"].update(complete=1, incomplete=1)
        d["findings"][0]["verdict"] = "pass"
    rewrite(endpoint, change)
    item = upload(endpoint).json()
    assert worker.process_once()["status"] == "processed"
    result = endpoint["client"].get(f"{URL}/{item['id']}").json()["analysis"]
    assert result["verdicts"] == {"pass": 0, "fail": 0, "unknown": 1, "not_applicable": 1}
    assert result["findings"][0]["sourceVerdict"] == "pass"
    assert result["facts"][0]["status"] == "access_denied"


def test_cross_tenant_and_reviewer_read_grants(platform, endpoint):
    item = upload(endpoint).json()
    assert platform["login"]("reviewer-a").get(f"{URL}/{item['id']}").status_code == 200
    assert platform["login"]("customer-b").get(f"{URL}/{item['id']}").status_code == 404
    assert platform["login"]("customer-a").get(f"{URL}/{item['id']}").status_code == 403


@pytest.mark.parametrize("when", ["before", "during"])
def test_revocation_prevents_worker_completion(platform, endpoint, monkeypatch, when):
    from kuanguard import endpoint_health
    item = upload(endpoint).json()
    def revoke():
        with platform["engine"].begin() as conn:
            conn.execute(m.grants.delete().where(m.grants.c.user_id == fixed("engineer-a")))
    if when == "before":
        revoke()
    else:
        original = endpoint_health.analyze
        def analyze(prepared):
            result = original(prepared)
            revoke()
            return result
        monkeypatch.setattr(endpoint_health, "analyze", analyze)
    assert worker.process_once()["status"] == "failed"
    result = platform["login"]("reviewer-a").get(f"{URL}/{item['id']}").json()
    assert result["analysis"] is None and result["published"] is False


def test_failure_explicit_retry_and_expired_lease(platform, endpoint, monkeypatch):
    from datetime import timedelta
    from kuanguard import endpoint_health
    item = upload(endpoint).json()
    original = endpoint_health.analyze
    def fail(_):
        raise RuntimeError("SENSITIVE MUST NOT APPEAR")
    monkeypatch.setattr(endpoint_health, "analyze", fail)
    assert worker.process_once()["status"] == "failed"
    result = endpoint["client"].get(f"{URL}/{item['id']}")
    assert "SENSITIVE" not in result.text
    assert endpoint["client"].post(f"{URL}/{item['id']}/retry", json={}, headers={"Idempotency-Key": "retry"}).status_code == 200
    claimed = worker.claim_job()
    with platform["engine"].begin() as conn:
        conn.execute(m.jobs.update().where(m.jobs.c.id == claimed["id"]).values(lease_until=m.now() - timedelta(seconds=1)))
    monkeypatch.setattr(endpoint_health, "analyze", original)
    assert worker.process_once()["status"] == "processed"
    result = endpoint["client"].get(f"{URL}/{item['id']}").json()
    assert result["attempts"] == 3 and result["status"] == "completed"


def test_tampered_stored_exchange_rejected(platform, endpoint):
    from kuanguard.config import settings
    item = upload(endpoint).json()
    path = settings().local_data_dir / fixed("tenant-a") / "endpoint-health" / item["id"] / "endpoint-platform.json"
    path.write_text("{}")
    assert worker.process_once()["status"] == "failed"
    assert endpoint["client"].post(f"{URL}/{item['id']}/retry", json={}, headers={"Idempotency-Key": "retry"}).status_code == 409


def test_streaming_request_limit_without_length(endpoint):
    body = (b" " * 1_000_000 for _ in range(24))
    response = endpoint["client"].post(URL, content=body, headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_local_surface_gate(endpoint, monkeypatch):
    from kuanguard.config import settings
    monkeypatch.setenv("DEPLOYMENT_SURFACE", "internal")
    settings.cache_clear()
    assert endpoint["client"].get(URL, params={"batch_id": fixed("batch-a-SHC")}).status_code == 404


@pytest.mark.parametrize("state", ["approved", "delivered", "cancelled"])
def test_locked_batch_rejects_upload(platform, endpoint, state):
    with platform["engine"].begin() as conn:
        conn.execute(m.batches.update().where(m.batches.c.id == fixed("batch-a-SHC")).values(status=state))
    assert upload(endpoint).status_code == 403


def test_exact_document_size_boundary(endpoint):
    limit = 16 * 1024 * 1024
    rewrite(endpoint, lambda d: d["facts"][0]["value"].update(padding=""))
    size = len(base64.b64decode(endpoint["payload"]["document_base64"]))
    rewrite(endpoint, lambda d: d["facts"][0]["value"].update(padding="x" * (limit - size)))
    assert len(base64.b64decode(endpoint["payload"]["document_base64"])) == limit
    assert upload(endpoint).status_code == 200
    rewrite(endpoint, lambda d: d["facts"][0]["value"].update(padding=d["facts"][0]["value"]["padding"] + "x"))
    assert upload(endpoint, "too-large").status_code == 413


def test_module_failure_lowers_pass_and_keeps_source(endpoint):
    def change(d):
        d["coverage"]["modules"][0]["status"] = "error"
        d["findings"][0]["verdict"] = "pass"
    rewrite(endpoint, change)
    item = upload(endpoint).json()
    assert worker.process_once()["status"] == "processed"
    analysis = endpoint["client"].get(f"{URL}/{item['id']}").json()["analysis"]
    assert analysis["verdicts"]["unknown"] == 1 and analysis["verdicts"]["pass"] == 0


def test_running_analysis_blocks_offboarding_and_queue_is_cancelled(platform, endpoint):
    from test_lifecycle import post, prepare_offboard
    from kuanguard.db import one
    item = upload(endpoint).json()
    claimed = worker.claim_job()
    customer, owner = platform["login"]("customer-a"), platform["login"]("owner-a")
    request, plan = prepare_offboard(customer, owner)
    payload = {"plan_id": plan["id"], "expected_digest": plan["digest"], "confirmation": "REVOKE_CUSTOMER_ACCESS_KEEP_DATA"}
    assert post(owner, "/internal/lifecycle/offboard", payload).status_code == 409
    with platform["engine"].begin() as conn:
        conn.execute(m.jobs.update().where(m.jobs.c.id == claimed["id"]).values(status="queued", lease_until=None, claim_token=None))
    plan = post(owner, "/internal/lifecycle/plan", {"request_id": request["id"]}).json()
    payload.update(plan_id=plan["id"], expected_digest=plan["digest"])
    assert post(owner, "/internal/lifecycle/offboard", payload).status_code == 200
    with platform["engine"].connect() as conn:
        assert one(conn, m.jobs, None, m.jobs.c.id == claimed["id"])["status"] == "cancelled"
        assert one(conn, m.imports, fixed("tenant-a"), m.imports.c.id == item["id"])
