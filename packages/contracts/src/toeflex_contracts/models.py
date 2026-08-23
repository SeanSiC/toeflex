"""Strict, immutable models for the Phase F contract seam.

These models are intentionally narrower than any processing implementation.
In particular, diagnostics carry codes and bounded metadata, while source
content and model-specific payloads remain outside the shared contract.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

CONTRACT_VERSION: Literal["1.0.0"] = "1.0.0"
SCHEMA_VERSION = CONTRACT_VERSION

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    ),
]
VersionText = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._+:/-]{0,127}$",
    ),
]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
SafeMessage = Annotated[str, StringConstraints(min_length=1, max_length=512)]

type DiagnosticScalar = str | int | float | bool | None
type DiagnosticValue = DiagnosticScalar | dict[str, Any] | list[Any]

_BLOCKED_DIAGNOSTIC_TOKENS = frozenset(
    {
        "answer",
        "body",
        "content",
        "learner",
        "media",
        "payload",
        "private",
        "prompt",
        "raw",
        "response",
        "source",
        "text",
        "transcript",
    }
)


def _ensure_utc(value: datetime | None) -> datetime | None:
    """Require an offset-aware timestamp so replay does not depend on locale."""

    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must include an explicit UTC offset")
    return value


def _walk_diagnostics(value: object, *, path: str = "details") -> None:
    """Reject raw/private-shaped diagnostic fields while allowing safe metadata."""

    if isinstance(value, Mapping):
        for key, nested in value.items():
            if not isinstance(key, str) or not key:
                raise ValueError(f"{path} keys must be non-empty strings")
            tokens = {token for token in key.lower().replace("-", "_").split("_") if token}
            if tokens.intersection(_BLOCKED_DIAGNOSTIC_TOKENS):
                raise ValueError(f"{path}.{key} is not safe for diagnostics")
            _walk_diagnostics(nested, path=f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, nested in enumerate(value):
            _walk_diagnostics(nested, path=f"{path}[{index}]")
        return
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str) and len(value) > 512:
            raise ValueError(f"{path} string values must be at most 512 characters")
        return
    raise ValueError(f"{path} contains an unsupported diagnostic value")


class ContractModel(BaseModel):
    """Base class shared by every versioned contract model."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class TraceContext(ContractModel):
    """Stable correlation context carried across cloud and worker boundaries."""

    trace_id: Identifier
    span_id: Identifier
    parent_span_id: Identifier | None = None


class IdempotencyContext(ContractModel):
    """Stable retry identity; the scope prevents accidental cross-operation reuse."""

    key: Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^[^\s]+$")]
    scope: Identifier


class DigestRef(ContractModel):
    """A digest binds a stable subject to immutable bytes without exposing them."""

    subject_id: Identifier
    sha256: Sha256


class VersionRef(ContractModel):
    """Opaque version metadata; no model or framework type is encoded here."""

    name: Identifier
    version: VersionText


class RetentionPolicy(ContractModel):
    """Task-scoped cleanup instructions for temporary worker data."""

    cleanup_required: bool
    temporary_data_ttl_seconds: Annotated[int, Field(ge=1, le=31_536_000)]


class SourceAssetRef(ContractModel):
    """Minimal source identity passed to a job; source bytes never cross this seam."""

    asset_id: Identifier
    sha256: Sha256


class EvidenceLocator(ContractModel):
    """Exact, non-content source position for a page, range, or media interval."""

    kind: Literal["page", "page_region", "time_range", "byte_range", "document_range", "other"]
    page: Annotated[int, Field(ge=1)] | None = None
    start_ms: Annotated[int, Field(ge=0)] | None = None
    end_ms: Annotated[int, Field(ge=0)] | None = None
    start_offset: Annotated[int, Field(ge=0)] | None = None
    end_offset: Annotated[int, Field(ge=0)] | None = None
    x: Annotated[float, Field(ge=0)] | None = None
    y: Annotated[float, Field(ge=0)] | None = None
    width: Annotated[float, Field(gt=0)] | None = None
    height: Annotated[float, Field(gt=0)] | None = None
    label: Identifier | None = None

    @model_validator(mode="after")
    def validate_range(self) -> EvidenceLocator:
        if self.kind in {"page", "page_region"} and self.page is None:
            raise ValueError("page evidence requires page")
        if self.kind == "page_region" and any(
            value is None for value in (self.x, self.y, self.width, self.height)
        ):
            raise ValueError("page_region evidence requires x, y, width, and height")
        if self.kind == "time_range":
            if self.start_ms is None or self.end_ms is None or self.end_ms <= self.start_ms:
                raise ValueError("time_range evidence requires end_ms greater than start_ms")
        if self.kind == "byte_range":
            if (
                self.start_offset is None
                or self.end_offset is None
                or self.end_offset <= self.start_offset
            ):
                raise ValueError(
                    "byte_range evidence requires end_offset greater than start_offset"
                )
        if self.kind in {"document_range", "other"} and not any(
            value is not None
            for value in (
                self.page,
                self.start_ms,
                self.end_ms,
                self.start_offset,
                self.end_offset,
                self.label,
            )
        ):
            raise ValueError(f"{self.kind} evidence requires a non-empty locator")
        return self


class SourceEvidence(ContractModel):
    """Exact source location supporting a derived artifact or quality finding."""

    evidence_id: Identifier
    asset_id: Identifier
    source_sha256: Sha256
    locator: EvidenceLocator


class ErrorOutcome(ContractModel):
    """Safe, classified failure outcome suitable for logs and result manifests."""

    contract_type: Literal["error_outcome"]
    schema_version: Literal["1.0.0"]
    error_id: Identifier
    trace: TraceContext
    classification: Literal[
        "validation",
        "version_mismatch",
        "authorization",
        "not_found",
        "conflict",
        "review_required",
        "unsupported",
        "resource_exhaustion",
        "timeout",
        "dependency",
        "internal",
    ]
    code: Identifier
    message: SafeMessage
    retryable: bool
    details: dict[str, DiagnosticValue] = Field(default_factory=dict)
    occurred_at: datetime

    _occurred_at_utc = field_validator("occurred_at")(_ensure_utc)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        if "\n" in value or "\r" in value:
            raise ValueError("diagnostic messages must be single-line")
        return value

    @field_validator("details")
    @classmethod
    def validate_details(cls, value: dict[str, DiagnosticValue]) -> dict[str, DiagnosticValue]:
        _walk_diagnostics(value)
        return value


class QualityFinding(ContractModel):
    """Explicit uncertainty or source-quality issue; never a guessed canonical value."""

    contract_type: Literal["quality_finding"]
    schema_version: Literal["1.0.0"]
    finding_id: Identifier
    trace: TraceContext
    category: Literal[
        "missing",
        "ambiguous",
        "conflicting",
        "duplicate",
        "degraded",
        "unsupported",
        "other",
    ]
    severity: Literal["info", "warning", "blocking"]
    state: Literal["open", "resolved", "accepted"]
    summary: SafeMessage
    confidence: Annotated[float, Field(ge=0, le=1)] | None = None
    evidence_ids: tuple[Identifier, ...] = ()
    asset_ids: tuple[Identifier, ...] = ()
    details: dict[str, DiagnosticValue] = Field(default_factory=dict)
    created_at: datetime
    resolved_at: datetime | None = None
    resolution_note: SafeMessage | None = None

    _created_at_utc = field_validator("created_at")(_ensure_utc)
    _resolved_at_utc = field_validator("resolved_at")(_ensure_utc)

    @field_validator("summary", "resolution_note")
    @classmethod
    def validate_summary(cls, value: str | None) -> str | None:
        if value is not None and ("\n" in value or "\r" in value):
            raise ValueError("quality finding text must be single-line")
        return value

    @field_validator("details")
    @classmethod
    def validate_details(cls, value: dict[str, DiagnosticValue]) -> dict[str, DiagnosticValue]:
        _walk_diagnostics(value)
        return value

    @model_validator(mode="after")
    def validate_resolution(self) -> QualityFinding:
        if self.state == "open" and (
            self.resolved_at is not None or self.resolution_note is not None
        ):
            raise ValueError("open findings cannot contain resolution metadata")
        if self.state in {"resolved", "accepted"} and (
            self.resolved_at is None or self.resolution_note is None
        ):
            raise ValueError("resolved findings require resolved_at and resolution_note")
        return self


class ArtifactEntry(ContractModel):
    """One immutable output artifact addressed by identity and cryptographic hash."""

    artifact_id: Identifier
    artifact_type: Identifier
    sha256: Sha256
    size_bytes: Annotated[int, Field(ge=0)]
    evidence_ids: tuple[Identifier, ...] = ()


class Progress(ContractModel):
    """Deterministic unit counts used to reject incomplete manifests marked complete."""

    processed_units: Annotated[int, Field(ge=0)]
    total_units: Annotated[int, Field(ge=1)]

    @model_validator(mode="after")
    def validate_bounds(self) -> Progress:
        if self.processed_units > self.total_units:
            raise ValueError("processed_units cannot exceed total_units")
        return self


class StructuringJob(ContractModel):
    """Leased task contract shared by cloud orchestration and Processing Nodes."""

    contract_type: Literal["structuring_job"]
    schema_version: Literal["1.0.0"]
    job_id: Identifier
    attempt_id: Identifier
    trace: TraceContext
    idempotency: IdempotencyContext
    institution_scope_id: Identifier
    source_package_id: Identifier
    task_type: Literal["structuring"]
    quality_profile: Literal["discovery", "publication"]
    required_capabilities: tuple[Identifier, ...]
    artifact_schema_version: Literal["1.0.0"]
    input_assets: tuple[SourceAssetRef, ...]
    requested_at: datetime
    lease_deadline: datetime
    retention: RetentionPolicy
    source_manifest_sha256: Sha256 | None = None

    _requested_at_utc = field_validator("requested_at")(_ensure_utc)
    _lease_deadline_utc = field_validator("lease_deadline")(_ensure_utc)

    @field_validator("required_capabilities", "input_assets")
    @classmethod
    def validate_non_empty(cls, value: tuple[object, ...]) -> tuple[object, ...]:
        if not value:
            raise ValueError("job collections must not be empty")
        return value

    @model_validator(mode="after")
    def validate_lease(self) -> StructuringJob:
        if self.lease_deadline <= self.requested_at:
            raise ValueError("lease_deadline must be after requested_at")
        if self.idempotency.scope != "structuring_job":
            raise ValueError("structuring job idempotency scope must be structuring_job")
        if len({asset.asset_id for asset in self.input_assets}) != len(self.input_assets):
            raise ValueError("input asset identities must be unique")
        return self


class ArtifactManifest(ContractModel):
    """Atomic result manifest; a partial result cannot be labelled complete."""

    contract_type: Literal["artifact_manifest"]
    schema_version: Literal["1.0.0"]
    result_id: Identifier
    job_id: Identifier
    attempt_id: Identifier
    trace: TraceContext
    idempotency: IdempotencyContext
    status: Literal["complete", "failed"]
    artifacts: tuple[ArtifactEntry, ...] = ()
    source_evidence: tuple[SourceEvidence, ...] = ()
    quality_findings: tuple[QualityFinding, ...] = ()
    progress: Progress
    model_versions: tuple[VersionRef, ...] = ()
    runtime_versions: tuple[VersionRef, ...] = ()
    started_at: datetime
    completed_at: datetime | None = None
    failure: ErrorOutcome | None = None
    manifest_sha256: Sha256 | None = None

    _started_at_utc = field_validator("started_at")(_ensure_utc)
    _completed_at_utc = field_validator("completed_at")(_ensure_utc)

    @model_validator(mode="after")
    def validate_atomicity(self) -> ArtifactManifest:
        if len({artifact.artifact_id for artifact in self.artifacts}) != len(self.artifacts):
            raise ValueError("artifact identities must be unique")
        if len({evidence.evidence_id for evidence in self.source_evidence}) != len(
            self.source_evidence
        ):
            raise ValueError("source evidence identities must be unique")
        evidence_ids = {evidence.evidence_id for evidence in self.source_evidence}
        unknown_artifact_evidence = {
            evidence_id
            for artifact in self.artifacts
            for evidence_id in artifact.evidence_ids
            if evidence_id not in evidence_ids
        }
        unknown_finding_evidence = {
            evidence_id
            for finding in self.quality_findings
            for evidence_id in finding.evidence_ids
            if evidence_id not in evidence_ids
        }
        if unknown_artifact_evidence or unknown_finding_evidence:
            raise ValueError(
                "artifact and finding evidence references must resolve in source_evidence"
            )
        if len({finding.finding_id for finding in self.quality_findings}) != len(
            self.quality_findings
        ):
            raise ValueError("quality finding identities must be unique")
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at must not precede started_at")
        if self.status == "complete":
            if not self.artifacts:
                raise ValueError("complete manifests require at least one artifact")
            if self.completed_at is None:
                raise ValueError("complete manifests require completed_at")
            if self.failure is not None:
                raise ValueError("complete manifests cannot contain failure")
            if self.progress.processed_units != self.progress.total_units:
                raise ValueError("complete manifests require fully processed progress")
        elif self.failure is None:
            raise ValueError("failed manifests require a structured failure outcome")
        if self.idempotency.scope != "structuring_job":
            raise ValueError("artifact manifest idempotency scope must be structuring_job")
        return self


class RunManifest(ContractModel):
    """Self-describing run bundle manifest with replay and hash bindings."""

    contract_type: Literal["run_manifest"]
    schema_version: Literal["1.0.0"]
    run_id: Identifier
    run_kind: Literal["contract_test", "uat", "structuring", "migration"]
    trace: TraceContext
    idempotency: IdempotencyContext
    status: Literal["complete", "failed"]
    source_digests: tuple[DigestRef, ...]
    content_versions: tuple[VersionRef, ...] = ()
    model_versions: tuple[VersionRef, ...] = ()
    prompt_versions: tuple[VersionRef, ...] = ()
    artifact_hashes: tuple[DigestRef, ...] = ()
    started_at: datetime
    completed_at: datetime | None = None
    error: ErrorOutcome | None = None

    _started_at_utc = field_validator("started_at")(_ensure_utc)
    _completed_at_utc = field_validator("completed_at")(_ensure_utc)

    @model_validator(mode="after")
    def validate_atomicity(self) -> RunManifest:
        if not self.source_digests:
            raise ValueError("run manifests require at least one source digest")
        if len({digest.subject_id for digest in self.source_digests}) != len(self.source_digests):
            raise ValueError("source digest subjects must be unique")
        if len({digest.subject_id for digest in self.artifact_hashes}) != len(self.artifact_hashes):
            raise ValueError("artifact hash subjects must be unique")
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at must not precede started_at")
        if self.status == "complete":
            if not self.artifact_hashes:
                raise ValueError("complete run manifests require artifact hashes")
            if self.completed_at is None:
                raise ValueError("complete run manifests require completed_at")
            if self.error is not None:
                raise ValueError("complete run manifests cannot contain error")
        elif self.error is None:
            raise ValueError("failed run manifests require a structured error")
        return self


__all__ = [
    "CONTRACT_VERSION",
    "SCHEMA_VERSION",
    "ArtifactEntry",
    "ArtifactManifest",
    "ContractModel",
    "DigestRef",
    "ErrorOutcome",
    "EvidenceLocator",
    "IdempotencyContext",
    "Progress",
    "QualityFinding",
    "RetentionPolicy",
    "RunManifest",
    "SourceAssetRef",
    "SourceEvidence",
    "StructuringJob",
    "TraceContext",
    "VersionRef",
]
