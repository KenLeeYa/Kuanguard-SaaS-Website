"""Private client ingress never exposes browser or administration routes."""
from fastapi.testclient import TestClient
import pytest


def test_private_ingress_only_exposes_agent_routes(platform, monkeypatch):
    from kuanguard.config import settings
    monkeypatch.setenv("ENDPOINT_TEST_ORIGIN", "https://10.77.0.1:8199")
    monkeypatch.setenv("ENDPOINT_TEST_CLIENTS", "10.77.0.2")
    settings.cache_clear()
    from kuanguard.endpoint_ingress import app
    with TestClient(app, base_url="https://10.77.0.1:8199", client=("10.77.0.2", 50000)) as client:
        assert client.get("/agent/endpoint-health/grant").status_code == 401
        for path in ("/auth/dev/profiles", "/auth/dev/login", "/internal/projects", "/health", "/docs", "/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get("/agent/endpoint-health/grant", headers={"Host": "foreign.test"}).status_code == 421
        assert client.get("/agent/endpoint-health/grant?token=never-in-url").status_code == 404
    with TestClient(app, base_url="https://10.77.0.1:8199", client=("10.77.0.3", 50000)) as client:
        assert client.get("/agent/endpoint-health/grant").status_code == 403
    with TestClient(app, base_url="http://10.77.0.1:8199", client=("10.77.0.2", 50000)) as client:
        assert client.get("/agent/endpoint-health/grant", headers={"X-Forwarded-Proto": "https"}).status_code == 400


@pytest.mark.parametrize("changes", [
    {"endpoint_test_origin": "https://0.0.0.0:8199"},
    {"endpoint_test_origin": "https://1.1.1.1:8199"},
    {"endpoint_test_origin": "https://customer.example:8199"},
    {"endpoint_test_origin": "http://10.77.0.1:8199"},
    {"endpoint_test_origin": "https://10.77.0.1:8199/"},
    {"endpoint_test_clients": "0.0.0.0/0"},
    {"endpoint_test_clients": ""},
    {"app_env": "development"},
    {"deployment_surface": "public"},
])
def test_private_listener_rejects_unsafe_configuration(changes):
    from kuanguard.config import Settings
    values = {"app_env": "test", "deployment_surface": "local", "endpoint_test_origin": "https://10.77.0.1:8199",
              "endpoint_test_clients": "10.77.0.2", **changes}
    with pytest.raises(ValueError):
        Settings(**values, _env_file=None)


def test_public_crl_is_only_exact_allowlisted_file(platform, monkeypatch, tmp_path):
    from kuanguard.config import settings
    from kuanguard.endpoint_ingress import crl
    public = tmp_path / "ca.crl"
    public.write_bytes(b"synthetic public CRL fixture")
    monkeypatch.setenv("ENDPOINT_TEST_ORIGIN", "https://10.77.0.1:8199")
    monkeypatch.setenv("ENDPOINT_TEST_CLIENTS", "10.77.0.2")
    monkeypatch.setenv("ENDPOINT_TEST_CRL_PATH", str(public))
    settings.cache_clear()
    with TestClient(crl, client=("10.77.0.2", 50000)) as client:
        assert client.get("/ca.crl").content == public.read_bytes()
        for path in ("/", "/server-key.pem", "/ca.crl?x=1", "/root.cer"):
            assert client.get(path).status_code == 404
    with TestClient(crl, client=("10.77.0.3", 50000)) as client:
        assert client.get("/ca.crl").status_code == 404
