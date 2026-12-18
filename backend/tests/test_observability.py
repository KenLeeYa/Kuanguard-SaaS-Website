import io
import json
import logging

import pytest

from kuanguard import observability as obs


def capture(event="test_event", msg="hello", **kwargs):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(obs.JsonFormatter())
    logger = logging.getLogger("kuanguard.test")
    logger.handlers = [handler]
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    extra = {
        "event": event,
        "duration_ms": kwargs.get("duration_ms"),
        "error_code": kwargs.get("error_code"),
        "actor_hash": obs.hash_identifier(kwargs.get("actor")),
        "tenant_hash": obs.hash_identifier(kwargs.get("tenant")),
        "meta": kwargs.get("meta"),
    }
    logger.log(kwargs.get("level", logging.INFO), msg, extra=extra,
               exc_info=kwargs.get("exc_info"))
    return json.loads(stream.getvalue())


def test_schema_required_fields():
    row = capture(duration_ms=12.34, meta={"channel": "web"})
    for field in ("ts", "level", "service", "env", "event", "msg"):
        assert row[field]
    assert row["service"] == "kuanguard-api"
    assert row["level"] == "info"
    assert row["duration_ms"] == 12.34
    assert row["ts"].endswith("Z")


def test_level_mapping_warn_and_fatal():
    assert capture(level=logging.WARNING)["level"] == "warn"
    assert capture(level=logging.CRITICAL)["level"] == "fatal"


def test_redaction_nested_keys_and_lists():
    row = capture(meta={
        "password": "p@ss", "nested": {"api_key": "sk-1234567890", "ok": 1},
        "items": [{"authorization": "Bearer abc.def"}, {"name": "fine"}],
        "note": "token is Bearer abc.def.ghi and key sk-abcdefghij",
    })
    text = json.dumps(row)
    assert "p@ss" not in text and "sk-" not in text and "abc.def" not in text
    assert row["meta"]["nested"]["ok"] == 1
    assert row["meta"]["items"][1]["name"] == "fine"


def test_sanitize_url_keeps_path_and_param_names_only():
    out = obs.sanitize_url("https://kuanguard.com/cb?token=secret123&next=/home")
    assert out == {"path": "/cb", "query_params": ["next", "token"]}
    assert "secret123" not in json.dumps(out)


def test_request_id_context_propagation():
    token = obs.set_request_id("req-abc-123")
    try:
        assert capture()["request_id"] == "req-abc-123"
    finally:
        obs.reset_request_id(token)
    assert "request_id" not in capture()


def test_valid_request_id_rejects_unsafe():
    assert obs.valid_request_id("abc-123_X.y") == "abc-123_X.y"
    assert obs.valid_request_id("bad id with spaces") is None
    assert obs.valid_request_id("x" * 129) is None
    assert obs.valid_request_id(None) is None


def test_hmac_stable_and_keyed(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_HASH_KEY", "test-key")
    first = obs.hash_identifier("user-1")
    assert first == obs.hash_identifier("user-1")
    assert first.startswith("hmac:") and "user-1" not in first
    assert first != obs.hash_identifier("user-2")
    monkeypatch.setenv("OBSERVABILITY_HASH_KEY", "other-key")
    assert obs.hash_identifier("user-1") != first


def test_hmac_fallback_without_key(monkeypatch):
    monkeypatch.delenv("OBSERVABILITY_HASH_KEY", raising=False)
    assert obs.hash_identifier("user-1") is None
    assert obs.hash_identifier(None) is None


def test_error_object_redacted():
    try:
        raise ValueError("connect failed postgres://user:pw@host/db")
    except ValueError:
        import sys
        row = capture(level=logging.ERROR, error_code="INTERNAL_ERROR",
                      exc_info=sys.exc_info())
    assert row["error"]["name"] == "ValueError"
    assert "pw@host" not in row["error"]["message"]
    assert row["error_code"] == "INTERNAL_ERROR"
