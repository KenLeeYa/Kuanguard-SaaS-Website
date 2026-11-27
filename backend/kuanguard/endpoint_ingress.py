"""Private test listener: exact agent routes and direct peer allowlist only."""
import re
from urllib.parse import urlsplit

from starlette.responses import JSONResponse, Response

from .api import app as platform_app
from .config import settings


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        return await platform_app(scope, receive, send)
    if scope["type"] != "http":
        return await send({"type": "websocket.close", "code": 1008})
    config = settings()
    path, method = scope["path"], scope["method"]
    permitted = ((method == "POST" and path in {"/agent/endpoint-health/enroll", "/agent/endpoint-health/imports"})
                 or (method == "GET" and (path == "/agent/endpoint-health/grant"
                     or re.fullmatch(r"/agent/endpoint-health/imports/[0-9a-f-]{36}", path))))
    hosts = [v.decode("latin-1") for k, v in scope["headers"] if k.lower() == b"host"]
    peers = {value.strip() for value in config.endpoint_test_clients.split(",")}
    status = (404 if not config.endpoint_test_origin or not permitted or scope.get("query_string")
              or scope.get("raw_path", path.encode()) != path.encode() else
              400 if scope["scheme"] != "https" else
              421 if hosts != [urlsplit(config.endpoint_test_origin).netloc] else
              403 if not scope.get("client") or scope["client"][0] not in peers else None)
    if status:
        return await JSONResponse({"detail": {"code": "ENDPOINT_TEST_INGRESS_DENIED"}}, status_code=status,
                                  headers={"Cache-Control": "no-store"})(scope, receive, send)
    return await platform_app(scope, receive, send)


async def crl(scope, receive, send):
    """Expose only the public revocation list, never a directory or private key."""
    if scope["type"] == "lifespan":
        return await platform_app(scope, receive, send)
    if scope["type"] != "http":
        return await send({"type": "websocket.close", "code": 1008})
    config = settings()
    if (scope["method"] != "GET" or scope["path"] != "/ca.crl"
            or scope.get("query_string") or scope.get("raw_path") != b"/ca.crl"
            or not config.endpoint_test_origin or not scope.get("client")
            or scope["client"][0] not in {v.strip() for v in config.endpoint_test_clients.split(",")}):
        return await Response(status_code=404)(scope, receive, send)
    from .endpoint_release import bounded
    try:
        raw = bounded(config.endpoint_test_crl_path, 65536)
    except (OSError, ValueError):
        return await Response(status_code=503)(scope, receive, send)
    return await Response(raw, media_type="application/pkix-crl", headers={"Cache-Control": "no-store"})(scope, receive, send)
