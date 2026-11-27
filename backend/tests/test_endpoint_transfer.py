"""Machine upload is scoped by an issued capability, never a claimed tenant."""
from fastapi.testclient import TestClient
import base64
import json
import pytest
from datetime import timedelta

from kuanguard import models as m, worker
from kuanguard.db import add
from kuanguard.seed import fixed
from test_endpoint_health import endpoint as endpoint, rewrite


@pytest.fixture
def transfer(endpoint):
    from kuanguard.api import app
    grant = endpoint["client"].post("/internal/endpoint-health/grants", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001"}).json()
    with TestClient(app, base_url="https://testserver") as client:
        client.headers.update({"Authorization": "Bearer " + grant["token"], "Idempotency-Key": "transfer-test"})
        yield client, grant


def send(endpoint, client):
    return client.post("/agent/endpoint-health/imports", json={k: v for k, v in endpoint["payload"].items() if k != "batch_id"})


def test_engineer_issues_grant_machine_uploads_and_reads_background_result(endpoint):
    from kuanguard.api import app
    issued = endpoint["client"].post("/internal/endpoint-health/grants", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001", "ttl_seconds": 3600})
    assert issued.status_code == 200, issued.text
    grant = issued.json()
    with TestClient(app, base_url="https://testserver") as agent:
        agent.headers.update({"Authorization": "Bearer " + grant["token"], "Idempotency-Key": "upload-one"})
        payload = {k: v for k, v in endpoint["payload"].items() if k != "batch_id"}
        uploaded = agent.post("/agent/endpoint-health/imports", json=payload)
        assert uploaded.status_code == 200, uploaded.text
        receipt = uploaded.json()
        assert receipt["status"] == "queued"
        source_manifest = json.loads(base64.b64decode(payload["document_base64"]))["source"]["manifestSha256"]
        assert receipt["source_manifest_sha256"] == source_manifest
        assert receipt["source_hash"] != source_manifest
        assert worker.process_once()["status"] == "processed"
        result = agent.get("/agent/endpoint-health/imports/" + receipt["id"])
        assert result.status_code == 200, result.text
        assert result.json()["analysis"]["verdicts"]["fail"] == 1
        assert result.json()["published"] is False
        assert result.json()["source_manifest_sha256"] == source_manifest
        assert agent.post("/agent/endpoint-health/imports", json=payload).json()["id"] == receipt["id"]


@pytest.mark.parametrize("profile", ["customer-a", "customer-b", "reviewer-a", "pm-a", "owner-a"])
def test_only_assigned_engineer_can_issue(platform, endpoint, profile):
    result = platform["login"](profile).post("/internal/endpoint-health/grants", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001"})
    assert result.status_code == 403


@pytest.mark.parametrize("reason", ["revoke", "expire", "project_grant", "scope", "membership"])
def test_revocation_denies_upload_read_and_queued_analysis(platform, endpoint, transfer, reason):
    client, grant = transfer
    item = send(endpoint, client).json()
    if reason == "revoke":
        assert endpoint["client"].post(f"/internal/endpoint-health/grants/{grant['id']}/revoke", json={}).status_code == 200
    else:
        with platform["engine"].begin() as conn:
            if reason == "expire":
                conn.execute(m.endpoint_upload_grants.update().values(expires_at=m.now()-timedelta(seconds=1)))
            elif reason == "project_grant":
                conn.execute(m.grants.delete())
            elif reason == "scope":
                conn.execute(m.batches.update().values(scope_version=2))
            else:
                conn.execute(m.memberships.update().values(active=False))
    assert send(endpoint, client).status_code in {401, 403, 404}
    assert client.get(f"/agent/endpoint-health/imports/{item['id']}").status_code in {401, 403, 404}
    assert worker.process_once()["status"] == "failed"


def test_grant_cannot_claim_another_asset_or_scope(endpoint, transfer):
    client, grant = transfer
    bad = {**endpoint["payload"], "tenant_id": "other"}
    assert client.post("/agent/endpoint-health/imports", json=bad).status_code == 422
    rewrite(endpoint, lambda d: d.update(assetId="UNAUTHORIZED"))
    assert send(endpoint, client).status_code == 422
    client.headers["Authorization"] = "Bearer " + grant["token"][:-1] + "!"
    assert send(endpoint, client).status_code == 401


def test_other_grant_cannot_read_until_same_bytes_are_uploaded(endpoint, transfer):
    from kuanguard.api import app
    client, _ = transfer
    item = send(endpoint, client).json()
    second = endpoint["client"].post("/internal/endpoint-health/grants", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001"}).json()
    with TestClient(app, base_url="https://testserver") as other:
        other.headers.update({"Authorization": "Bearer " + second["token"], "Idempotency-Key": "second"})
        assert other.get(f"/agent/endpoint-health/imports/{item['id']}").status_code == 404
        assert send(endpoint, other).json()["id"] == item["id"]
        assert other.get(f"/agent/endpoint-health/imports/{item['id']}").status_code == 200


def test_https_required_even_with_forwarded_proto(endpoint, transfer):
    from kuanguard.api import app
    _, grant = transfer
    with TestClient(app) as client:
        client.headers.update({"Authorization": "Bearer " + grant["token"], "X-Forwarded-Proto": "https"})
        assert send(endpoint, client).json()["detail"]["code"] == "ENDPOINT_HTTPS_REQUIRED"


def test_secret_not_in_grant_listing_and_revoke_is_idempotent(endpoint, transfer):
    _, grant = transfer
    listed = endpoint["client"].get("/internal/endpoint-health/grants", params={"batch_id": grant["batch_id"]})
    assert grant["token"] not in listed.text and "token_hash" not in listed.text
    for _ in range(2):
        assert endpoint["client"].post(f"/internal/endpoint-health/grants/{grant['id']}/revoke", json={}).json()["revoked"] is True


@pytest.mark.parametrize("tool_version", ["0.4.0", "0.5.0"])
def test_supported_tool_exchange_keeps_v1_contract(endpoint, transfer, tool_version):
    client, _ = transfer
    def version(d):
        d["toolVersion"] = d["source"]["toolVersion"] = tool_version
    rewrite(endpoint, version)
    assert send(endpoint, client).status_code == 200


def test_grant_rejects_other_registered_asset(platform, endpoint, transfer):
    with platform["engine"].begin() as conn:
        add(conn, m.scope_assets, fixed("tenant-a"), batch_id=endpoint["payload"]["batch_id"], asset="OTHER-ASSET", version=1)
    rewrite(endpoint, lambda d: d.update(assetId="OTHER-ASSET"))
    denied = send(endpoint, transfer[0])
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "ENDPOINT_GRANT_ASSET_DENIED"


def test_revocation_during_analysis_prevents_completion(endpoint, transfer, monkeypatch):
    from kuanguard import endpoint_health
    client, grant = transfer
    item = send(endpoint, client).json()
    analyze = endpoint_health.analyze
    def revoke_during(prepared):
        response = endpoint["client"].post(f"/internal/endpoint-health/grants/{grant['id']}/revoke", json={})
        assert response.status_code == 200
        return analyze(prepared)
    monkeypatch.setattr(endpoint_health, "analyze", revoke_during)
    assert worker.process_once()["status"] == "failed"
    result = endpoint["client"].get(f"/internal/endpoint-health/imports/{item['id']}").json()
    assert result["status"] == "failed" and result["analysis"] is None


def test_mismatched_source_version_rejected(endpoint, transfer):
    rewrite(endpoint, lambda d: d.update(toolVersion="0.4.0"))
    assert send(endpoint, transfer[0]).status_code == 422


def test_grant_preflight_exposes_scope_without_secret(endpoint, transfer):
    client, grant = transfer
    response = client.get("/agent/endpoint-health/grant")
    assert response.status_code == 200
    assert response.json()["batch_id"] == endpoint["payload"]["batch_id"]
    assert response.json()["asset_id"] == "QA-ENDPOINTHEALTH-001"
    assert response.json()["scope_version"] == 1
    assert "token" not in response.text


def test_historical_completed_receipt_preserves_explicit_source_binding(platform, endpoint, transfer):
    client, _ = transfer
    item = send(endpoint, client).json()
    assert worker.process_once()["status"] == "processed"
    with platform["engine"].begin() as conn:
        parsed = conn.execute(m.imports.select().where(m.imports.c.id == item["id"])).mappings().one()["parsed"]
        parsed.pop("source_manifest_sha256", None)
        conn.execute(m.imports.update().where(m.imports.c.id == item["id"]).values(parsed=parsed))
    result = client.get(f"/agent/endpoint-health/imports/{item['id']}").json()
    assert result["source_manifest_sha256"] == result["analysis"]["source"]["manifestSha256"]
