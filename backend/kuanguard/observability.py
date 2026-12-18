"""Structured JSON logging per platform-architecture observability schema v0.1.

Stage A pilot (Kuanguard): single-line JSON to stdout, built-in redaction,
request_id context, HMAC-hashed actor/tenant identifiers. No new dependencies.
Schema: KenLeeYa/platform-architecture docs/observability-log-schema.md
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlsplit

SERVICE = "kuanguard-api"
REDACTED = "[REDACTED]"

_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kuanguard_request_id", default=None
)

_SENSITIVE_KEY = re.compile(
    r"password|passwd|pwd|token|secret|authorization|cookie|api[_-]?key|"
    r"card|cvv|cvc|otp|session|jwt|credential|private[_-]?key|"
    r"line[_-]?(user[_-]?)?id|email|phone|address|body|sql",
    re.IGNORECASE,
)
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+"),
    re.compile(r"(postgres(?:ql)?|mysql|redis|mongodb)://[^\s\"']+", re.IGNORECASE),
    re.compile(r"\b\d{13,19}\b"),  # card-like digit runs
]
_REQUEST_ID_OK = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_hash_key_warned = False


def set_request_id(value: str | None) -> contextvars.Token:
    return _request_id.set(value)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id.reset(token)


def get_request_id() -> str | None:
    return _request_id.get()


def valid_request_id(value: str | None) -> str | None:
    """Return inbound x-request-id only if it is safe to echo/log."""
    if value and _REQUEST_ID_OK.match(value.strip()):
        return value.strip()
    return None


def sanitize_url(url: str) -> dict:
    """Keep path + query parameter names only; never parameter values."""
    parts = urlsplit(url)
    return {
        "path": parts.path or "/",
        "query_params": sorted({name for name, _ in parse_qsl(parts.query)}),
    }


_SQL_SEGMENT = re.compile(r"\[SQL:.*?\]", re.DOTALL)


def _redact_string(value: str) -> str:
    value = _SQL_SEGMENT.sub("[SQL: REDACTED]", value)
    for pattern in _SECRET_PATTERNS:
        value = pattern.sub(REDACTED, value)
    return value


def redact(value):
    """Recursively redact sensitive keys and secret-shaped strings."""
    if isinstance(value, dict):
        return {
            key: (REDACTED if _SENSITIVE_KEY.search(str(key)) else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    return value


def hash_identifier(value: str | None) -> str | None:
    """HMAC-SHA256 identifier hash; key from env, never from repo.

    Safe fallback: when OBSERVABILITY_HASH_KEY is unset, return None (the
    field is omitted) and warn once, rather than logging a plain identifier
    or hashing with a guessable key.
    """
    global _hash_key_warned
    if not value:
        return None
    key = os.environ.get("OBSERVABILITY_HASH_KEY", "")
    if not key:
        if not _hash_key_warned:
            _hash_key_warned = True
            logging.getLogger("kuanguard").warning(
                "OBSERVABILITY_HASH_KEY unset; actor/tenant hashes omitted"
            )
        return None
    digest = hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()
    return f"hmac:{digest[:32]}"


def _env_name() -> str:
    raw = os.environ.get("APP_ENV", "development").lower()
    return raw if raw in {"production", "preview", "development"} else "development"


class JsonFormatter(logging.Formatter):
    """Render LogRecord as one schema-conformant JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname.lower().replace("warning", "warn")
            .replace("critical", "fatal"),
            "service": SERVICE,
            "env": _env_name(),
            "event": getattr(record, "event", "log"),
            "msg": _redact_string(record.getMessage()),
        }
        request_id = getattr(record, "request_id", None) or get_request_id()
        if request_id:
            payload["request_id"] = request_id
        for field in ("actor_hash", "tenant_hash", "duration_ms", "error_code"):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info and record.exc_info[0] is not None:
            exc_type, exc_value, _ = record.exc_info
            payload["error"] = {
                "name": exc_type.__name__,
                "message": _redact_string(str(exc_value)),
            }
        meta = getattr(record, "meta", None)
        if meta:
            payload["meta"] = redact(meta)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging() -> logging.Logger:
    """Idempotently attach the JSON stdout handler to the kuanguard logger."""
    logger = logging.getLogger("kuanguard")
    if not any(getattr(h, "_kuanguard_json", False) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        handler._kuanguard_json = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
        logger.propagate = False
    level_name = os.environ.get("LOG_LEVEL", "").upper()
    if level_name in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        logger.setLevel(getattr(logging, level_name))
    elif _env_name() == "production":
        logger.setLevel(logging.INFO)  # debug off in production by default
    else:
        logger.setLevel(logging.DEBUG)
    return logger


def log_event(
    level: int,
    event: str,
    msg: str,
    *,
    duration_ms: float | None = None,
    error_code: str | None = None,
    actor: str | None = None,
    tenant: str | None = None,
    meta: dict | None = None,
    exc_info=None,
) -> None:
    """Emit one structured event; actor/tenant are hashed, meta redacted."""
    configure_logging().log(
        level,
        msg,
        extra={
            "event": event,
            "duration_ms": round(duration_ms, 1) if duration_ms is not None else None,
            "error_code": error_code,
            "actor_hash": hash_identifier(actor),
            "tenant_hash": hash_identifier(tenant),
            "meta": meta,
        },
        exc_info=exc_info,
    )
