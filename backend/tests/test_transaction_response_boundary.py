"""A received success must already be visible to another database connection."""
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kuanguard import models as m


class ObserveResponseStart:
    def __init__(self, app, observe):
        self.app = app
        self.observe = observe

    async def __call__(self, scope, receive, send):
        async def observed_send(message):
            if message["type"] == "http.response.start":
                self.observe(message)
            await send(message)
        await self.app(scope, receive, observed_send)


@pytest.mark.parametrize("operation", ["login", "project"])
def test_transaction_is_committed_before_success_headers(platform, operation):
    from kuanguard.api import app
    from kuanguard.db import get_connection
    from kuanguard.security import digest
    owner = platform["login"]("owner-a")
    name = f"response-boundary-{uuid4()}"
    observed = []

    def delayed_connection():
        with platform["engine"].connect() as conn:
            with conn.begin():
                yield conn
                # Make request-scope cleanup reliably slower than response delivery.
                time.sleep(0.1)

    def observe(message):
        if message["status"] >= 300:
            return
        with platform["engine"].connect() as conn:
            if operation == "login":
                from http.cookies import SimpleCookie
                cookie = SimpleCookie()
                for key, value in message["headers"]:
                    if key.lower() == b"set-cookie":
                        cookie.load(value.decode())
                token = cookie["kg_session"].value
                committed = conn.execute(select(m.sessions.c.id).where(m.sessions.c.token_hash == digest(token))).first()
            else:
                committed = conn.execute(select(m.projects.c.id).where(m.projects.c.name == name)).first()
            observed.append(bool(committed))

    app.dependency_overrides[get_connection] = delayed_connection
    try:
        with TestClient(ObserveResponseStart(app, observe)) as client:
            client.headers["origin"] = "http://127.0.0.1:3180"
            if operation == "login":
                response = client.post("/auth/dev/login", json={"profile_key": "customer-a"})
            else:
                client.cookies.update(owner.cookies)
                client.headers["x-csrf-token"] = owner.headers["x-csrf-token"]
                response = client.post("/internal/projects", headers={"idempotency-key": str(uuid4())},
                                       json={"name": name, "company_name": "isolated fixture", "year": 2026})
        assert response.status_code in {200, 201}, response.text
        assert observed == [True], "Success headers were emitted before the database transaction committed"
    finally:
        app.dependency_overrides.pop(get_connection, None)


def test_transaction_cleanup_failure_cannot_return_success(platform):
    from kuanguard.api import app
    from kuanguard.db import get_connection
    before = None
    with platform["engine"].connect() as conn:
        before = len(conn.execute(select(m.sessions.c.id)).all())

    def failed_connection():
        with platform["engine"].connect() as conn:
            with conn.begin():
                yield conn
                time.sleep(0.1)
                raise RuntimeError("synthetic failure before transaction commit")

    statuses = []
    app.dependency_overrides[get_connection] = failed_connection
    try:
        with TestClient(ObserveResponseStart(app, lambda message: statuses.append(message["status"])),
                        raise_server_exceptions=False) as client:
            response = client.post("/auth/dev/login", json={"profile_key": "customer-a"},
                                   headers={"origin": "http://127.0.0.1:3180"})
        assert response.status_code == 500
        assert statuses == [500]
        with platform["engine"].connect() as conn:
            assert len(conn.execute(select(m.sessions.c.id)).all()) == before
    finally:
        app.dependency_overrides.pop(get_connection, None)
