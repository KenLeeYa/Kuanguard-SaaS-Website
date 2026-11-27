"""A private test destination only distributes independently verified releases."""
import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from kuanguard.config import settings
from kuanguard.security import digest
from test_endpoint_deployments import package as package, create
from test_endpoint_health import endpoint as endpoint


@pytest.fixture
def signed_package(package, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    public = key.public_key()
    pem = package.parent / "trusted.pem"
    pem.write_bytes(public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    now = datetime.now(timezone.utc)
    with zipfile.ZipFile(package) as archive:
        files = [{"path": i.filename, "size": i.file_size, "sha256": digest(archive.read(i))} for i in archive.infolist()]
    manifest = {"schema": "endpoint-release/v1", "tool": "EndpointHealth", "version": "0.6.0",
        "keyId": digest(public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)),
        "issuedAt": (now-timedelta(minutes=1)).isoformat(), "expiresAt": (now+timedelta(days=1)).isoformat(),
        "archiveSha256": digest(package.read_bytes()), "files": files}
    def sign():
        raw = json.dumps(manifest).encode()
        (package.parent / "release.json").write_bytes(raw)
        (package.parent / "release.sig").write_bytes(key.sign(raw, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256()))
    sign()
    config = json.loads((package.parent / "package.json").read_text())
    config.update(version="0.6.0", origin="https://10.77.0.1:8199", release_manifest=str(package.parent / "release.json"),
                  release_signature=str(package.parent / "release.sig"))
    (package.parent / "package.json").write_text(json.dumps(config))
    monkeypatch.setenv("ENDPOINT_TEST_ORIGIN", config["origin"])
    monkeypatch.setenv("ENDPOINT_TEST_CLIENTS", "10.77.0.2")
    monkeypatch.setenv("ENDPOINT_RELEASE_PUBLIC_KEY_PATH", str(pem))
    settings.cache_clear()
    return manifest, sign, config, pem


def request(endpoint):
    return endpoint["client"].post("/internal/endpoint-health/deployments", json={
        "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001", "device_class": "PC"},
        headers={"Idempotency-Key": "signed-release"})


def test_signed_remote_package_download_keeps_verifiable_tool_manifest(endpoint, signed_package):
    row = create(endpoint)
    response = endpoint["client"].get(f"/internal/endpoint-health/deployments/{row['id']}/download")
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("release.json") == open(signed_package[2]["release_manifest"], "rb").read()
        assert archive.read("release.sig")
        assert "activation.txt" not in archive.namelist()


@pytest.mark.parametrize("failure", ["tamper", "unknown_key", "expired", "future", "version", "file_hash", "unlisted", "missing_signature"])
def test_untrusted_release_cannot_be_requested(endpoint, signed_package, failure):
    manifest, sign, config, pem = signed_package
    if failure == "unknown_key":
        pem.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=3072).public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    elif failure == "missing_signature":
        from pathlib import Path
        Path(config["release_signature"]).unlink()
    elif failure == "tamper":
        with open(config["release_manifest"], "ab") as target:
            target.write(b" ")
    else:
        if failure == "expired":
            manifest["expiresAt"] = "2020-01-01T00:00:00Z"
        if failure == "future":
            manifest["issuedAt"] = "2099-01-01T00:00:00Z"
        if failure == "version":
            manifest["version"] = "0.5.0"
        if failure == "file_hash":
            manifest["files"][0]["sha256"] = "0" * 64
        if failure == "unlisted":
            manifest["files"] = []
        sign()
    assert request(endpoint).status_code == 503


def test_release_is_rechecked_at_download(endpoint, signed_package):
    row = create(endpoint)
    signed_package[3].write_text("revoked trust key")
    assert endpoint["client"].get(f"/internal/endpoint-health/deployments/{row['id']}/download").status_code == 503


def test_private_ingress_signed_v060_upload_to_worker_and_result(endpoint, signed_package):
    from fastapi.testclient import TestClient
    from kuanguard.endpoint_ingress import app
    from kuanguard import worker
    from test_endpoint_deployments import add_os
    from test_endpoint_health import rewrite
    row = create(endpoint)
    add_os(endpoint, "WinNT")
    def version(document):
        document["toolVersion"] = document["source"]["toolVersion"] = "0.6.0"
    rewrite(endpoint, version)
    token = endpoint["client"].post(f"/internal/endpoint-health/deployments/{row['id']}/activation", json={}).json()["enrollment_token"]
    with TestClient(app, base_url="https://10.77.0.1:8199", client=("10.77.0.2", 50000)) as client:
        response = client.post("/agent/endpoint-health/enroll", json={"enrollment_token": token, "client_nonce": "ab" * 32})
        assert response.status_code == 200
        client.headers.update({"Authorization": "Bearer " + response.json()["token"], "Idempotency-Key": "v060"})
        uploaded = client.post("/agent/endpoint-health/imports", json={k: v for k, v in endpoint["payload"].items() if k != "batch_id"})
        assert uploaded.status_code == 200, uploaded.text
        assert worker.process_once()["status"] == "processed"
        result = client.get("/agent/endpoint-health/imports/" + uploaded.json()["id"]).json()
        assert result["status"] == "completed" and result["device_class"] == "PC"
        assert result["published"] is False
