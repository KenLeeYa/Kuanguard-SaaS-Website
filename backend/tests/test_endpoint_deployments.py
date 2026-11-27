"""Project-issued deployment is the authority for endpoint destination and class."""
import io
import json
import zipfile
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
import pytest

from kuanguard import worker, models as m
from kuanguard.config import settings
from kuanguard.security import digest
from kuanguard.seed import fixed
from test_endpoint_health import endpoint as endpoint, rewrite


@pytest.fixture
def package(tmp_path, monkeypatch):
    archive = tmp_path / "portable.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("EndpointHealth.Cli.exe", b"synthetic inert test artifact")
    manifest = tmp_path / "package.json"
    manifest.write_text(json.dumps({"version": "0.5.0", "path": str(archive),
        "sha256": digest(archive.read_bytes()), "origin": "https://localhost:8199",
        "allowed_modules": ["system", "security"], "root_certificate": None}), encoding="utf-8")
    monkeypatch.setenv("ENDPOINT_PACKAGE_CONFIG_PATH", str(manifest))
    settings.cache_clear()
    return archive


def create(endpoint, device_class="PC"):
    response = endpoint["client"].post("/internal/endpoint-health/deployments", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001",
        "device_class": device_class, "ttl_hours": 24}, headers={"Idempotency-Key": device_class})
    assert response.status_code == 200, response.text
    return response.json()


def add_os(endpoint, product_type):
    def update(document):
        document["facts"].append({"id": "system.os", "module": "system", "source": "fictional fixture",
            "observedAt": "2026-10-17T10:00:00+00:00", "status": "ok", "value": {"productType": product_type}, "error": None, "note": "SYNTHETIC"})
        document["coverage"]["total"] += 1
        document["coverage"]["complete"] += 1
        document["coverage"]["modules"].append({"name": "system", "status": "ok"})
    rewrite(endpoint, update)


def test_project_download_enrollment_upload_worker_and_classified_result(endpoint, package):
    from kuanguard.api import app
    deployment = create(endpoint)
    add_os(endpoint, "WinNT")
    path = f"/internal/endpoint-health/deployments/{deployment['id']}"
    downloaded = endpoint["client"].get(path + "/download")
    assert downloaded.status_code == 200, downloaded.text
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as bundle:
        config = json.loads(bundle.read("deployment.json"))
        assert config["deviceClass"] == "PC"
        assert config["projectId"] == fixed("project-a")
        assert "activation.txt" not in bundle.namelist()
    issued = endpoint["client"].post(path + "/activation", json={})
    assert issued.status_code == 200, issued.text
    enrollment = {"enrollment_token": issued.json()["enrollment_token"], "client_nonce": "ab" * 32}
    with TestClient(app, base_url="https://testserver") as agent:
        reply = agent.post("/agent/endpoint-health/enroll", json=enrollment)
        assert reply.status_code == 200, reply.text
        grant = reply.json()
        assert datetime.fromisoformat(grant["expires_at"]) == datetime.fromisoformat(config["expiresAt"])
        assert datetime.fromisoformat(grant["token_expires_at"]).tzinfo is not None
        assert grant["deployment_id"] == deployment["id"] and grant["device_class"] == "PC"
        assert agent.post("/agent/endpoint-health/enroll", json=enrollment).json()["token"] == grant["token"]
        agent.headers.update({"Authorization": "Bearer " + grant["token"], "Idempotency-Key": "deployment-upload"})
        scope = agent.get("/agent/endpoint-health/grant").json()
        assert datetime.fromisoformat(scope["expires_at"]) == datetime.fromisoformat(grant["token_expires_at"])
        uploaded = agent.post("/agent/endpoint-health/imports", json={k: v for k, v in endpoint["payload"].items() if k != "batch_id"})
        assert uploaded.status_code == 200, uploaded.text
        assert worker.process_once()["status"] == "processed"
        result = agent.get("/agent/endpoint-health/imports/" + uploaded.json()["id"]).json()
        assert result["device_class"] == "PC" and result["deployment_id"] == deployment["id"]
        assert result["project_id"] == fixed("project-a") and result["analysis"]["verdicts"]["fail"] == 1
        assert result["review_status"] == "pending_review" and result["published"] is False


def test_activation_rotation_binding_revocation_and_cross_tenant_denial(platform, endpoint, package):
    from kuanguard.api import app
    row = create(endpoint, "SERVER")
    add_os(endpoint, "ServerNT")
    path = f"/internal/endpoint-health/deployments/{row['id']}"
    old = endpoint["client"].post(path + "/activation", json={}).json()["enrollment_token"]
    current = endpoint["client"].post(path + "/activation", json={}).json()["enrollment_token"]
    other = platform["login"]("customer-b")
    assert other.get(path + "/download").status_code == 404
    assert other.post(path + "/revoke", json={}).status_code == 404
    with TestClient(app, base_url="https://testserver") as agent:
        assert agent.post("/agent/endpoint-health/enroll", json={"enrollment_token": old, "client_nonce": "ab" * 32}).status_code == 401
        payload = {"enrollment_token": current, "client_nonce": "ab" * 32}
        grant = agent.post("/agent/endpoint-health/enroll", json=payload).json()
        assert agent.post("/agent/endpoint-health/enroll", json={**payload, "client_nonce": "cd" * 32}).status_code == 409
        assert endpoint["client"].post(path + "/activation", json={}).status_code == 409
        agent.headers.update({"Authorization": "Bearer " + grant["token"], "Idempotency-Key": "server-upload"})
        response = agent.post("/agent/endpoint-health/imports", json={k: v for k, v in endpoint["payload"].items() if k != "batch_id"})
        assert response.json()["device_class"] == "SERVER"
        assert endpoint["client"].post(path + "/revoke", json={}).status_code == 200
        assert agent.post("/agent/endpoint-health/enroll", json=payload).status_code == 401
        assert agent.get("/agent/endpoint-health/grant").status_code == 401
        assert worker.process_once()["status"] == "failed"
    listed = endpoint["client"].get("/internal/endpoint-health/deployments", params={"batch_id": row["batch_id"]})
    assert "enrollment_hash" not in listed.text and current not in listed.text and "nonce_hash" not in listed.text


def test_changed_package_refuses_download_and_class_is_not_client_override(endpoint, package):
    row = create(endpoint)
    package.write_bytes(b"tampered")
    assert endpoint["client"].get(f"/internal/endpoint-health/deployments/{row['id']}/download").status_code == 503
    response = endpoint["client"].post("/internal/endpoint-health/deployments", json={
        "batch_id": row["batch_id"], "asset_id": row["asset_id"], "device_class": "server", "tenant_id": "foreign"})
    assert response.status_code == 422


@pytest.mark.parametrize("product_type", [None, "ServerNT", "Unknown", "TruncatedPC", ["WinNT"], {"name": "WinNT"}])
def test_pc_deployment_refuses_unknown_or_server_evidence(endpoint, package, product_type):
    from kuanguard.api import app
    row = create(endpoint)
    if product_type:
        add_os(endpoint, "WinNT" if product_type == "TruncatedPC" else product_type)
    if product_type == "TruncatedPC":
        rewrite(endpoint, lambda document: document["facts"][-1]["value"].update(truncated=True))
    token = endpoint["client"].post(f"/internal/endpoint-health/deployments/{row['id']}/activation", json={}).json()["enrollment_token"]
    with TestClient(app, base_url="https://testserver") as agent:
        grant = agent.post("/agent/endpoint-health/enroll", json={"enrollment_token": token, "client_nonce": "ab" * 32}).json()
        agent.headers.update({"Authorization": "Bearer " + grant["token"], "Idempotency-Key": "wrong-class"})
        response = agent.post("/agent/endpoint-health/imports", json={k: v for k, v in endpoint["payload"].items() if k != "batch_id"})
        expected = "ENDPOINT_EXCHANGE_REJECTED" if product_type == "TruncatedPC" else "ENDPOINT_DEVICE_CLASS_MISMATCH"
        assert response.status_code == 422 and response.json()["detail"]["code"] == expected


def test_expired_transport_grant_renews_without_abandoning_accepted_job(platform, endpoint, package):
    from kuanguard.api import app
    row = create(endpoint)
    add_os(endpoint, "WinNT")
    token = endpoint["client"].post(f"/internal/endpoint-health/deployments/{row['id']}/activation", json={}).json()["enrollment_token"]
    with TestClient(app, base_url="https://testserver") as agent:
        enrollment = {"enrollment_token": token, "client_nonce": "ab" * 32}
        grant = agent.post("/agent/endpoint-health/enroll", json=enrollment).json()
        agent.headers.update({"Authorization": "Bearer " + grant["token"], "Idempotency-Key": "renewal-upload"})
        payload = {k: v for k, v in endpoint["payload"].items() if k != "batch_id"}
        first = agent.post("/agent/endpoint-health/imports", json=payload).json()
        with platform["engine"].begin() as conn:
            conn.execute(m.endpoint_upload_grants.update().where(m.endpoint_upload_grants.c.id == grant["grant_id"]).values(expires_at=m.now()-timedelta(seconds=1)))
        assert agent.get("/agent/endpoint-health/grant").status_code == 401
        renewed = agent.post("/agent/endpoint-health/enroll", json=enrollment).json()
        assert renewed["grant_id"] != grant["grant_id"]
        assert worker.process_once()["status"] == "processed"
        agent.headers["Authorization"] = "Bearer " + renewed["token"]
        replay = agent.post("/agent/endpoint-health/imports", json=payload)
        assert replay.status_code == 200 and replay.json()["id"] == first["id"]
        assert replay.json()["status"] == "completed"


def test_download_options_only_offer_protocol_compatible_registered_ids(endpoint):
    result = endpoint["client"].get("/internal/endpoint-health/deployment-options", params={"batch_id": endpoint["payload"]["batch_id"]})
    assert result.status_code == 200
    assert result.json()["assets"] == ["QA-ENDPOINTHEALTH-001"]
    assert result.json()["requires_tool_asset_id"] is True


@pytest.mark.parametrize("profile", ["pm-a", "reviewer-a", "customer-a"])
def test_unassigned_roles_cannot_issue_download_requests(platform, endpoint, package, profile):
    response = platform["login"](profile).post("/internal/endpoint-health/deployments", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001", "device_class": "PC"},
        headers={"Idempotency-Key": "unauthorized-deployment"})
    assert response.status_code == 403
