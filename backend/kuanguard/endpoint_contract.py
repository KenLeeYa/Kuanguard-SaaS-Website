"""Inert, bounded EndpointHealth v1 exchange validation (not source authentication)."""
import json
import math
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_BYTES = 16 * 1024 * 1024
Text = Annotated[str, Field(max_length=16384)]
Name = Annotated[str, Field(min_length=1, max_length=256)]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Status = Literal["ok", "missing", "access_denied", "error", "unsupported", "truncated", "timeout", "cancelled"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def timestamp(value):
    if datetime.fromisoformat(value).tzinfo is None:
        raise ValueError("Timezone required")
    return value


class Source(Contract):
    runId: Name
    schema_version: Literal["endpoint-health/v2"] = Field(alias="schema")
    toolVersion: Literal["0.3.0", "0.4.0", "0.5.0", "0.6.0", "0.7.0", "0.8.0"]
    mode: Name
    ruleVersion: Name
    startedAt: Name
    finishedAt: Name
    sourceRunId: Name | None
    sourceManifestSha256: Hash | None
    manifestSha256: Hash
    _time = field_validator("startedAt", "finishedAt")(timestamp)

    @model_validator(mode="after")
    def ordered(self):
        if datetime.fromisoformat(self.finishedAt) < datetime.fromisoformat(self.startedAt):
            raise ValueError("Reversed time range")
        return self


class Failure(Contract):
    stage: Name
    kind: Name
    hResult: int
    win32Code: int | None
    message: Text


class Fact(Contract):
    id: Name
    module: Name
    source: Text
    observedAt: Name
    status: Status
    value: Any
    error: Failure | None
    note: Text | None
    _time = field_validator("observedAt")(timestamp)


class Finding(Contract):
    id: Name
    title: Text
    severity: Literal["critical", "high", "medium", "low", "info", "informational", "unknown"]
    verdict: Literal["pass", "fail", "unknown", "not_applicable"]
    detail: Text
    recommendation: Text
    evidenceIds: list[Name] = Field(max_length=10000)


class Module(Contract):
    name: Name
    status: Status


class Coverage(Contract):
    total: int = Field(ge=0, le=10000)
    complete: int = Field(ge=0, le=10000)
    incomplete: int = Field(ge=0, le=10000)
    cancelled: bool
    modules: list[Module] = Field(max_length=100)


class Document(Contract):
    schema_version: Literal["endpoint-platform/v1"] = Field(alias="schema")
    tool: Literal["EndpointHealth"]
    toolVersion: Literal["0.3.0", "0.4.0", "0.5.0", "0.6.0", "0.7.0", "0.8.0"]
    assetId: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    source: Source
    integrity: Literal["verified_manifest_only"]
    reviewStatus: Literal["pending_review"]
    identityScopeId: Name | None
    coverage: Coverage
    facts: list[Fact] = Field(max_length=10000)
    findings: list[Finding] = Field(max_length=10000)
    limitations: list[Text] = Field(max_length=100)

    @model_validator(mode="after")
    def consistent(self):
        ids = {fact.id for fact in self.facts}
        modules = {module.name for module in self.coverage.modules}
        complete = sum(f.status == "ok" for f in self.facts)
        if (self.toolVersion != self.source.toolVersion
                or len(ids) != len(self.facts) or len({f.id for f in self.findings}) != len(self.findings)
                or len(modules) != len(self.coverage.modules)
                or any(f.module not in modules for f in self.facts)
                or any(set(f.evidenceIds) - ids for f in self.findings)
                or (self.coverage.total, self.coverage.complete, self.coverage.incomplete)
                != (len(self.facts), complete, len(self.facts) - complete)):
            raise ValueError("Inconsistent coverage or evidence references")
        if any(f.status == "ok" and isinstance(f.value, dict) and f.value.get("truncated") is True for f in self.facts):
            raise ValueError("Truncated fact cannot be complete")
        return self


class Manifest(Contract):
    schema_version: Literal["endpoint-exchange/v1"] = Field(alias="schema")
    file: Literal["endpoint-platform.json"]
    sha256: Hash
    sourceManifestSha256: Hash


def parse_json(raw, limit=MAX_BYTES):
    if not raw or len(raw) > limit:
        raise ValueError("Size limit")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON field")
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("Non-finite number")

    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Non-finite number")
        return number

    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid, parse_float=finite)
    pending = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, (dict, list)):
            if depth > 32:
                raise ValueError("Depth limit")
            pending.extend((child, depth + 1) for child in (item.values() if isinstance(item, dict) else item))
    return value


def validate(document_bytes, manifest_bytes):
    from .security import digest
    document = Document.model_validate(parse_json(document_bytes))
    manifest = Manifest.model_validate(parse_json(manifest_bytes, 4096))
    if manifest.sha256 != digest(document_bytes) or manifest.sourceManifestSha256 != document.source.manifestSha256:
        raise ValueError("Manifest mismatch")
    return document.model_dump(by_alias=True)
