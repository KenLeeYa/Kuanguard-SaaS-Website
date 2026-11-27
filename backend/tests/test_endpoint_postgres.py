"""Real PostgreSQL migration and runtime isolation; explicit isolated URLs only."""
import os
from pathlib import Path
import subprocess
import sys
import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from kuanguard import models as m, worker
from kuanguard.db import add, one, set_tenant
from kuanguard.seed import fixed
from test_endpoint_deployments import package as package, add_os
from test_endpoint_deployment_signing import deployment_package as deployment_package


ROOT = Path(__file__).resolve().parents[2]


def test_signed_two_tenant_download_upload_worker(exchanges, deployment_package):
    import io
    import zipfile
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from kuanguard.api import app
    _, clients, _, _, payload = exchanges
    keys, folder, _ = deployment_package
    version = json.loads((folder / 'package.json').read_text())['version']
    receipts, deployments = {}, {}
    with TestClient(app, base_url="https://testserver") as machine:
        for suffix, kind, product in (("a", "PC", "WinNT"), ("b", "SERVER", "ServerNT")):
            item = {"payload": {**payload, "batch_id": fixed(f"batch-{suffix}-SHC")}}
            add_os(item, product)
            doc = json.loads(base64.b64decode(item["payload"]["document_base64"]))
            doc["toolVersion"] = doc["source"]["toolVersion"] = version
            raw = json.dumps(doc).encode()
            manifest = {"schema": "endpoint-exchange/v1", "file": "endpoint-platform.json", "sha256": hashlib.sha256(raw).hexdigest(), "sourceManifestSha256": doc["source"]["manifestSha256"]}
            r = clients[suffix].post("/internal/endpoint-health/deployments", json={"batch_id": fixed(f"batch-{suffix}-SHC"), "asset_id": "QA-ENDPOINTHEALTH-001", "device_class": kind}, headers={"Idempotency-Key": str(uuid4())})
            assert r.status_code == 200, r.text
            deployments[suffix] = r.json()["id"]
            route = "/internal/endpoint-health/deployments/" + deployments[suffix]
            downloaded = clients[suffix].get(route + "/download")
            assert downloaded.status_code == 200
            with zipfile.ZipFile(io.BytesIO(downloaded.content)) as z:
                body = z.read("deployment.json.manifest.json")
                keys["deployment"].public_key().verify(z.read("deployment.json.sig"), body, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
                assert json.loads(body)["configSha256"] == hashlib.sha256(z.read("deployment.json")).hexdigest()
                assert json.loads(body)["toolVersion"] == version
            token = clients[suffix].post(route + "/activation", json={}).json()["enrollment_token"]
            enrolled = machine.post("/agent/endpoint-health/enroll", json={"enrollment_token": token, "client_nonce": "cd" * 32})
            assert enrolled.status_code == 200
            imported = machine.post("/agent/endpoint-health/imports", json={"document_base64": base64.b64encode(raw).decode(), "manifest_base64": base64.b64encode(json.dumps(manifest).encode()).decode()}, headers={"Authorization": "Bearer " + enrolled.json()["token"], "Idempotency-Key": str(uuid4())})
            assert imported.status_code == 200, imported.text
            receipts[suffix] = imported.json()["id"]
        for _ in range(2):
            assert worker.process_once()["status"] == "processed"
    for suffix, other, kind in (("a", "b", "PC"), ("b", "a", "SERVER")):
        result = clients[suffix].get("/internal/endpoint-health/imports/" + receipts[suffix]).json()
        assert result["status"] == "completed" and result["device_class"] == kind and result["published"] is False
        assert clients[suffix].get("/internal/endpoint-health/imports/" + receipts[other]).status_code == 404
        assert clients[suffix].get("/internal/endpoint-health/deployments/" + deployments[other] + "/download").status_code == 404


def test_deployment_enrollment_and_grant_mapping_are_tenant_isolated(exchanges, package):
    from kuanguard.api import app
    runtime, clients, _, _, payload = exchanges
    deployments, enrolled, receipts = {}, {}, {}
    with TestClient(app, base_url="https://testserver") as machine:
        for suffix, device_class, product_type in (("a", "PC", "WinNT"), ("b", "SERVER", "ServerNT")):
            endpoint = {"client": clients[suffix], "payload": {**payload, "batch_id": fixed(f"batch-{suffix}-SHC")}}
            add_os(endpoint, product_type)
            clients[suffix].headers["Idempotency-Key"] = str(uuid4())
            response = clients[suffix].post("/internal/endpoint-health/deployments", json={
                "batch_id": endpoint["payload"]["batch_id"], "asset_id": "QA-ENDPOINTHEALTH-001", "device_class": device_class},
                headers={"Idempotency-Key": str(uuid4())})
            assert response.status_code == 200, response.text
            deployments[suffix] = response.json()["id"]
            token = clients[suffix].post(f"/internal/endpoint-health/deployments/{deployments[suffix]}/activation", json={}).json()["enrollment_token"]
            enrollment = {"enrollment_token": token, "client_nonce": "ab" * 32}
            def enroll_once(_):
                with TestClient(app, base_url="https://testserver") as concurrent_client:
                    return concurrent_client.post("/agent/endpoint-health/enroll", json=enrollment)
            with ThreadPoolExecutor(max_workers=4) as pool:
                replies = list(pool.map(enroll_once, range(4)))
            assert all(reply.status_code == 200 for reply in replies)
            enrolled[suffix] = replies[0].json()
            assert replies[0].json()["token"] == replies[1].json()["token"]
            assert len({reply.json()["grant_id"] for reply in replies}) == 1
            response = machine.post("/agent/endpoint-health/imports", json={k: v for k, v in endpoint["payload"].items() if k != "batch_id"},
                headers={"Authorization": "Bearer " + enrolled[suffix]["token"], "Idempotency-Key": str(uuid4())})
            assert response.status_code == 200, response.text
            receipts[suffix] = response.json()["id"]
        for _ in range(2):
            assert worker.process_once()["status"] == "processed"
        for suffix, other, device_class in (("a", "b", "PC"), ("b", "a", "SERVER")):
            assert clients[suffix].get(f"/internal/endpoint-health/imports/{receipts[suffix]}").json()["device_class"] == device_class
            assert clients[suffix].get(f"/internal/endpoint-health/deployments/{deployments[other]}/download").status_code == 404
            with runtime.begin() as conn:
                set_tenant(conn, fixed(f"tenant-{suffix}"))
                assert conn.execute(select(m.endpoint_deployments).where(m.endpoint_deployments.c.id == deployments[other])).first() is None
                assert conn.execute(select(m.endpoint_deployment_grants).where(m.endpoint_deployment_grants.c.grant_id == enrolled[other]["grant_id"])).first() is None
                with pytest.raises(DBAPIError) as denied:
                    with conn.begin_nested():
                        add(conn, m.endpoint_deployment_grants, fixed(f"tenant-{suffix}"), deployment_id=deployments[suffix], grant_id=enrolled[other]["grant_id"])
                assert denied.value.orig.sqlstate == "23503"


def test_forged_global_queue_tenant_cannot_analyze_foreign_evidence(exchanges):
    runtime, clients, _, agents, payload = exchanges
    response = agents["a"].post("/agent/endpoint-health/imports", json=payload)
    assert response.status_code == 200
    receipt = response.json()["id"]
    with runtime.begin() as conn:
        conn.execute(m.jobs.update().where(m.jobs.c.resource_id == receipt).values(tenant_id=fixed("tenant-b")))
    assert worker.process_once()["status"] == "failed"
    assert clients["b"].get(f"/internal/endpoint-health/imports/{receipt}").status_code == 404
    result = clients["a"].get(f"/internal/endpoint-health/imports/{receipt}").json()
    assert result["analysis"] is None and result["status"] == "failed"


@pytest.fixture(scope="module")
def endpoint_pg():
    runtime_url = os.environ.get("ENDPOINT_PG_RUNTIME_URL")
    owner_url = os.environ.get("ENDPOINT_PG_OWNER_URL")
    if not runtime_url or not owner_url:
        pytest.skip("Explicit isolated EndpointHealth PostgreSQL URLs required")
    for value in (runtime_url, owner_url):
        url = make_url(value)
        assert url.get_backend_name() == "postgresql"
        assert url.host in {"127.0.0.1", "localhost"}
        assert url.database.startswith("endpointhealth_")
    owner_target, runtime_target = make_url(owner_url), make_url(runtime_url)
    assert (owner_target.host, owner_target.port, owner_target.database) == (runtime_target.host, runtime_target.port, runtime_target.database)
    result = subprocess.run([sys.executable, str(ROOT / "scripts/migrate.py")], cwd=ROOT,
                            env={**os.environ, "MIGRATION_DATABASE_URL": owner_url,
                                 "DATABASE_URL": runtime_url, "POSTGRES_APP_PASSWORD": make_url(runtime_url).password},
                            capture_output=True, text=True)
    assert result.returncode == 0, "Migration failed; inspect isolated migration log"
    subprocess.run([sys.executable, str(ROOT / "scripts/seed_local.py")], cwd=ROOT,
                   env={**os.environ, "APP_ENV": "test", "DATABASE_URL": runtime_url}, check=True)
    runtime = create_engine(runtime_url, pool_size=1, max_overflow=4)
    owner = create_engine(owner_url)
    try:
        yield runtime, owner
    finally:
        runtime.dispose()
        owner.dispose()


def test_endpoint_migration_installs_forced_rls_for_non_owner_runtime(endpoint_pg):
    runtime, owner = endpoint_pg
    with owner.connect() as conn:
        assert conn.execute(text("SELECT version FROM schema_revisions WHERE version='0013_endpoint_upload'")).scalar() == "0013_endpoint_upload"
        for name in ("endpoint_upload_grants", "endpoint_upload_receipts", "endpoint_deployments", "endpoint_deployment_grants"):
            row = conn.execute(text("""SELECT relrowsecurity, relforcerowsecurity,
                pg_get_userbyid(relowner) AS owner FROM pg_class
                WHERE oid=to_regclass(:name)"""), {"name": name}).mappings().one()
            assert row["relrowsecurity"] and row["relforcerowsecurity"]
            assert row["owner"] != "kuanguard"
    with runtime.connect() as conn:
        role = conn.execute(text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")).mappings().one()
        assert role["current_user"] == "kuanguard"
        assert not role["rolsuper"] and not role["rolbypassrls"]
        for name in ("endpoint_upload_grants", "endpoint_upload_receipts", "endpoint_deployments", "endpoint_deployment_grants"):
            assert conn.exec_driver_sql(f'SELECT * FROM "{name}"').all() == []


@pytest.fixture
def exchanges(endpoint_pg, monkeypatch, tmp_path):
    from kuanguard.config import settings
    from kuanguard.db import engine
    from kuanguard.rate_limits import _rates
    runtime, _ = endpoint_pg
    monkeypatch.setenv("DATABASE_URL", runtime.url.render_as_string(hide_password=False))
    for key, value in {"APP_ENV": "test", "AUTH_PROVIDER": "development", "DEPLOYMENT_SURFACE": "local",
                       "RATE_LIMIT_BACKEND": "memory", "ALLOWED_ORIGINS": "http://127.0.0.1:3180",
                       "LOCAL_DATA_DIR": str(tmp_path)}.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    engine.cache_clear()
    _rates.clear()
    with runtime.begin() as conn:
        for suffix in ("a", "b"):
            tenant, batch = fixed(f"tenant-{suffix}"), fixed(f"batch-{suffix}-SHC")
            set_tenant(conn, tenant)
            if not one(conn, m.scope_assets, tenant, m.scope_assets.c.batch_id == batch, m.scope_assets.c.asset == "QA-ENDPOINTHEALTH-001"):
                add(conn, m.scope_assets, tenant, batch_id=batch, asset="QA-ENDPOINTHEALTH-001", version=1)
        if not one(conn, m.memberships, None, m.memberships.c.user_id == fixed("customer-b"), m.memberships.c.role == "engineer"):
            add(conn, m.memberships, tenant_id=fixed("tenant-b"), user_id=fixed("customer-b"), role="engineer")
        conn.execute(m.batches.update().where(m.batches.c.id == fixed("batch-b-SHC")).values(engineer_id=fixed("customer-b")))
    from kuanguard.api import app
    clients, grants, agents = {}, {}, {}
    try:
        for suffix, profile in (("a", "engineer-a"), ("b", "customer-b")):
            client = TestClient(app)
            client.headers["Origin"] = "http://127.0.0.1:3180"
            login = client.post("/auth/dev/login", json={"profile_key": profile})
            assert login.status_code == 200
            client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
            issued = client.post("/internal/endpoint-health/grants", json={"batch_id": fixed(f"batch-{suffix}-SHC"), "asset_id": "QA-ENDPOINTHEALTH-001"})
            assert issued.status_code == 200, issued.text
            clients[suffix], grants[suffix] = client, issued.json()
            agents[suffix] = TestClient(app, base_url="https://testserver", headers={
                "Authorization": "Bearer " + grants[suffix]["token"], "Idempotency-Key": str(uuid4())})
        document = json.loads((ROOT / "samples/endpoint-health/endpoint-platform.json").read_bytes())
        document["source"]["manifestSha256"] = hashlib.sha256(uuid4().bytes).hexdigest()
        raw = json.dumps(document).encode()
        manifest = {"schema": "endpoint-exchange/v1", "file": "endpoint-platform.json", "sha256": hashlib.sha256(raw).hexdigest(),
                    "sourceManifestSha256": document["source"]["manifestSha256"]}
        payload = {"document_base64": base64.b64encode(raw).decode(), "manifest_base64": base64.b64encode(json.dumps(manifest).encode()).decode()}
        yield runtime, clients, grants, agents, payload
    finally:
        for client in [*clients.values(), *agents.values()]:
            client.close()
        engine().dispose()
        engine.cache_clear()
        settings.cache_clear()


def test_two_tenant_upload_worker_and_api_result_isolation(exchanges):
    runtime, clients, grants, agents, payload = exchanges
    receipts = {}
    for suffix in ("a", "b"):
        result = agents[suffix].post("/agent/endpoint-health/imports", json=payload)
        assert result.status_code == 200, result.text
        receipts[suffix] = result.json()["id"]
    assert receipts["a"] != receipts["b"]
    for _ in range(2):
        assert worker.process_once()["status"] == "processed"
    for suffix, other in (("a", "b"), ("b", "a")):
        result = agents[suffix].get("/agent/endpoint-health/imports/" + receipts[suffix]).json()
        assert result["status"] == "completed" and result["published"] is False
        assert result["analysis"]["verdicts"] == {"pass": 0, "fail": 1, "unknown": 0, "not_applicable": 1}
        assert agents[suffix].get("/agent/endpoint-health/imports/" + receipts[other]).status_code == 404
        assert clients[suffix].get("/internal/endpoint-health/imports/" + receipts[other]).status_code == 404
        assert clients[suffix].post("/internal/endpoint-health/grants/" + grants[other]["id"] + "/revoke", json={}).status_code == 404
        assert agents[suffix].post("/agent/endpoint-health/imports", json=payload).json()["id"] == receipts[suffix]
        with runtime.begin() as conn:
            set_tenant(conn, fixed(f"tenant-{suffix}"))
            assert conn.execute(select(m.imports).where(m.imports.c.id == receipts[other])).first() is None
            assert conn.execute(select(m.endpoint_upload_grants).where(m.endpoint_upload_grants.c.id == grants[other]["id"])).first() is None
            assert conn.execute(select(m.endpoint_upload_receipts).where(m.endpoint_upload_receipts.c.import_id == receipts[other])).first() is None
            assert conn.execute(m.endpoint_upload_grants.update().where(m.endpoint_upload_grants.c.id == grants[other]["id"]).values(revoked=True)).rowcount == 0


def test_rls_with_check_foreign_keys_and_pool_context(exchanges):
    runtime, _, grants, agents, payload = exchanges
    receipt_b = agents["b"].post("/agent/endpoint-health/imports", json=payload).json()["id"]
    assert worker.process_once()["status"] == "processed"
    with runtime.connect() as conn:
        for finish in ("commit", "rollback"):
            with conn.begin():
                set_tenant(conn, fixed("tenant-a"))
                assert conn.execute(select(m.endpoint_upload_grants).where(m.endpoint_upload_grants.c.id == grants["a"]["id"])).first()
                if finish == "rollback":
                    conn.rollback()
            with conn.begin():
                assert conn.execute(select(m.endpoint_upload_grants)).all() == []
                assert conn.execute(select(m.endpoint_upload_receipts)).all() == []
        with pytest.raises(DBAPIError) as denied:
            with conn.begin():
                set_tenant(conn, fixed("tenant-a"))
                add(conn, m.endpoint_upload_receipts, fixed("tenant-b"), grant_id=grants["b"]["id"], import_id=receipt_b)
        assert denied.value.orig.sqlstate == "42501"
        with pytest.raises(DBAPIError) as foreign_key:
            with conn.begin():
                set_tenant(conn, fixed("tenant-a"))
                add(conn, m.endpoint_upload_receipts, fixed("tenant-a"), grant_id=grants["a"]["id"], import_id=receipt_b)
        assert foreign_key.value.orig.sqlstate == "23503"
        with pytest.raises(DBAPIError) as immutable:
            with conn.begin():
                set_tenant(conn, fixed("tenant-b"))
                conn.execute(m.endpoint_upload_receipts.delete().where(m.endpoint_upload_receipts.c.import_id == receipt_b))
        assert immutable.value.orig.sqlstate == "42501"


def test_tampered_tenant_locator_never_authenticates(exchanges):
    _, _, grants, agents, _ = exchanges
    forged = grants["a"]["token"].replace(fixed("tenant-a"), fixed("tenant-b"))
    assert agents["a"].get("/agent/endpoint-health/grant", headers={"Authorization": "Bearer " + forged}).status_code == 401
    assert agents["b"].get("/agent/endpoint-health/grant").status_code == 200


def test_parallel_uploads_keep_one_receipt_and_one_analysis(exchanges):
    runtime, _, grants, _, payload = exchanges
    from kuanguard.api import app
    def upload(index):
        with TestClient(app, base_url="https://testserver") as client:
            response = client.post("/agent/endpoint-health/imports", json=payload, headers={
                "Authorization": "Bearer " + grants["a"]["token"], "Idempotency-Key": f"parallel-{index}"})
            assert response.status_code == 200, response.text
            return response.json()["id"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(upload, range(4)))
    assert len(set(ids)) == 1
    with runtime.begin() as conn:
        set_tenant(conn, fixed("tenant-a"))
        assert len(conn.execute(select(m.endpoint_upload_receipts).where(m.endpoint_upload_receipts.c.import_id == ids[0])).all()) == 1
        assert len(conn.execute(select(m.jobs).where(m.jobs.c.resource_id == ids[0])).all()) == 1
    assert worker.process_once()["status"] == "processed"
    assert worker.process_once() is None


def test_revoked_grant_blocks_pending_worker_and_retains_evidence(exchanges):
    runtime, clients, grants, agents, payload = exchanges
    receipt = agents["a"].post("/agent/endpoint-health/imports", json=payload).json()["id"]
    assert clients["a"].post("/internal/endpoint-health/grants/" + grants["a"]["id"] + "/revoke", json={}).status_code == 200
    assert agents["a"].get("/agent/endpoint-health/imports/" + receipt).status_code == 401
    assert worker.process_once()["status"] == "failed"
    result = clients["a"].get("/internal/endpoint-health/imports/" + receipt).json()
    assert result["status"] == "failed" and result["analysis"] is None
    with runtime.begin() as conn:
        set_tenant(conn, fixed("tenant-a"))
        assert conn.execute(select(m.imports).where(m.imports.c.id == receipt)).first()
