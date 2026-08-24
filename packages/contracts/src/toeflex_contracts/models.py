"""Strict, immutable models for the Phase F contract seam.

These models are intentionally narrower than any processing implementation.
In particular, diagnostics carry codes and bounded metadata, while source
content and model-specific payloads remain outside the shared contract.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from math import isfinite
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


class LeaseContext(ContractModel):
    """Lease metadata needed to bound a worker attempt without exposing a token."""

    lease_id: Identifier
    issued_at: datetime
    deadline: datetime
    heartbeat_interval_seconds: Annotated[int, Field(ge=1, le=86_400)] | None = None

    _issued_at_utc = field_validator("issued_at")(_ensure_utc)
    _deadline_utc = field_validator("deadline")(_ensure_utc)

    @model_validator(mode="after")
    def validate_deadline(self) -> LeaseContext:
        if self.deadline <= self.issued_at:
            raise ValueError("lease deadline must be after lease issued_at")
        return self


class AttemptContext(ContractModel):
    """Stable attempt identity and ordinal carried by a leased job."""

    attempt_id: Identifier
    number: Annotated[int, Field(ge=1)] = 1


class TaskAccessDescriptor(ContractModel):
    """Short-lived, exact-scope access for one job's inputs or outputs.

    A descriptor identifies resources but never carries credentials, arbitrary
    commands, or a broad object-store prefix.  The job validator binds these
    identities to its institution, package, and input assets.
    """

    access_id: Identifier
    access_type: Literal["input", "output"]
    operation: Literal["read", "write"]
    institution_scope_id: Identifier
    source_package_id: Identifier
    issued_at: datetime
    expires_at: datetime
    scope: Literal["task"] = "task"
    asset_ids: tuple[Identifier, ...] = ()
    artifact_ids: tuple[Identifier, ...] = ()

    _issued_at_utc = field_validator("issued_at")(_ensure_utc)
    _expires_at_utc = field_validator("expires_at")(_ensure_utc)

    @model_validator(mode="after")
    def validate_scope(self) -> TaskAccessDescriptor:
        if len(set(self.asset_ids)) != len(self.asset_ids):
            raise ValueError("task access asset identities must be unique")
        if len(set(self.artifact_ids)) != len(self.artifact_ids):
            raise ValueError("task access artifact identities must be unique")
        if self.access_type == "input":
            if self.operation != "read":
                raise ValueError("input access descriptors must be read-only")
            if not self.asset_ids or self.artifact_ids:
                raise ValueError("input access must identify only exact source assets")
        if self.access_type == "output":
            if self.operation != "write":
                raise ValueError("output access descriptors must be write-only")
            if not self.artifact_ids or self.asset_ids:
                raise ValueError("output access must identify only exact output artifacts")
        if self.expires_at <= self.issued_at:
            raise ValueError("task access expires_at must be after issued_at")
        return self


class ProcessingNodeCapability(ContractModel):
    """Vendor-neutral Processing Node capability advertisement.

    ``profile_id`` is opaque to the domain contract.  An Apple Silicon and an
    NVIDIA adapter can therefore advertise different profile identities while
    matching the same task and artifact schema versions.
    """

    contract_type: Literal["processing_node_capability"]
    schema_version: Literal["1.0.0"]
    node_id: Identifier
    profile_id: Identifier
    profile_version: VersionText
    supported_task_types: tuple[Identifier, ...]
    capabilities: tuple[Identifier, ...]
    input_schema_versions: tuple[VersionText, ...]
    artifact_schema_versions: tuple[VersionText, ...]
    quality_profiles: tuple[Literal["discovery", "publication"], ...]

    @model_validator(mode="after")
    def validate_capability_profile(self) -> ProcessingNodeCapability:
        collections = {
            "task type": self.supported_task_types,
            "capability": self.capabilities,
            "input schema version": self.input_schema_versions,
            "artifact schema version": self.artifact_schema_versions,
            "quality profile": self.quality_profiles,
        }
        for name, values in collections.items():
            if not values:
                raise ValueError(f"capability profiles require at least one {name}")
            if len(set(values)) != len(values):
                raise ValueError(f"capability profile {name}s must be unique")
        return self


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
    page_width: Annotated[float, Field(gt=0)] | None = None
    page_height: Annotated[float, Field(gt=0)] | None = None
    coordinate_unit: Literal["points", "pixels"] | None = None
    coordinate_origin: Literal["top_left"] | None = None
    label: Identifier | None = None

    @model_validator(mode="after")
    def validate_range(self) -> EvidenceLocator:
        coordinates = (
            self.x,
            self.y,
            self.width,
            self.height,
            self.page_width,
            self.page_height,
        )
        if any(value is not None and not isfinite(value) for value in coordinates):
            raise ValueError("evidence coordinates must be finite")
        if any(value is not None for value in coordinates) and any(
            value is None for value in coordinates
        ):
            raise ValueError("coordinate evidence requires region and page dimensions")
        coordinate_metadata = (self.coordinate_unit, self.coordinate_origin)
        if any(value is not None for value in coordinates) and any(
            value is None for value in coordinate_metadata
        ):
            raise ValueError("coordinate evidence requires an explicit unit and origin")
        if not any(value is not None for value in coordinates) and any(
            value is not None for value in coordinate_metadata
        ):
            raise ValueError("coordinate metadata requires a bounded region")
        if self.kind != "page_region" and any(value is not None for value in coordinates):
            raise ValueError("only page_region evidence may contain coordinates")
        if self.kind in {"page", "page_region"} and self.page is None:
            raise ValueError("page evidence requires page")
        if self.kind == "page_region" and any(
            value is None for value in (*coordinates, *coordinate_metadata)
        ):
            raise ValueError("page_region evidence requires a bounded coordinate space")
        if self.kind == "page_region":
            assert self.x is not None and self.width is not None and self.page_width is not None
            assert self.y is not None and self.height is not None and self.page_height is not None
            if self.x + self.width > self.page_width or self.y + self.height > self.page_height:
                raise ValueError("page_region evidence must fit within the page bounds")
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
        if self.kind == "document_range" and not (
            (self.start_offset is not None and self.end_offset is not None)
            or (self.page is not None and self.label is not None)
        ):
            raise ValueError("document_range evidence requires a bounded range or page label")
        if self.kind == "other" and not any(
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
            raise ValueError("other evidence requires a non-empty locator")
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
    quality_profile_version: Literal["1.0.0"]
    required_capabilities: tuple[Identifier, ...]
    input_schema_version: Literal["1.0.0"]
    artifact_schema_version: Literal["1.0.0"]
    input_assets: tuple[SourceAssetRef, ...]
    requested_at: datetime
    lease_deadline: datetime
    retention: RetentionPolicy
    source_manifest_sha256: Sha256 | None = None
    lease: LeaseContext
    attempt: AttemptContext
    input_access: TaskAccessDescriptor
    output_access: TaskAccessDescriptor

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
        if len(set(self.required_capabilities)) != len(self.required_capabilities):
            raise ValueError("required capabilities must be unique")
        if self.attempt.attempt_id != self.attempt_id:
            raise ValueError("attempt context must match attempt_id")
        if self.lease.deadline != self.lease_deadline:
            raise ValueError("lease context deadline must match lease_deadline")
        if self.lease.issued_at < self.requested_at:
            raise ValueError("lease context issued_at cannot precede requested_at")
        self._validate_access_descriptor(
            self.input_access,
            expected_type="input",
            expected_operation="read",
        )
        self._validate_access_descriptor(
            self.output_access,
            expected_type="output",
            expected_operation="write",
        )
        return self

    def _validate_access_descriptor(
        self,
        descriptor: TaskAccessDescriptor,
        *,
        expected_type: Literal["input", "output"],
        expected_operation: Literal["read", "write"],
    ) -> None:
        """Validate one descriptor against this job's exact task scope."""

        if descriptor.access_type != expected_type or descriptor.operation != expected_operation:
            raise ValueError(f"{expected_type} access descriptor has an invalid operation")
        if descriptor.institution_scope_id != self.institution_scope_id:
            raise ValueError("access descriptor institution scope does not match job")
        if descriptor.source_package_id != self.source_package_id:
            raise ValueError("access descriptor source package does not match job")
        if descriptor.issued_at < self.requested_at:
            raise ValueError("access descriptor issued_at cannot precede requested_at")
        if descriptor.expires_at > self.lease_deadline:
            raise ValueError("access descriptor expires after the job lease")
        if expected_type == "input":
            expected_assets = {asset.asset_id for asset in self.input_assets}
            if set(descriptor.asset_ids) != expected_assets:
                raise ValueError("input access assets must exactly match the job assets")


class CleanupOutcome(ContractModel):
    """Observable retention result submitted before a Processing Node completes work."""

    status: Literal["completed", "failed", "not_required"]
    completed_at: datetime | None = None
    failure: ErrorOutcome | None = None

    _completed_at_utc = field_validator("completed_at")(_ensure_utc)

    @model_validator(mode="after")
    def validate_outcome(self) -> CleanupOutcome:
        if self.status == "completed" and self.completed_at is None:
            raise ValueError("completed cleanup requires completed_at")
        if self.status == "failed" and self.failure is None:
            raise ValueError("failed cleanup requires a structured failure")
        if self.status != "failed" and self.failure is not None:
            raise ValueError("successful cleanup cannot contain a failure")
        if self.status == "not_required" and self.completed_at is not None:
            raise ValueError("not-required cleanup cannot contain completed_at")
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
    institution_scope_id: Identifier
    source_package_id: Identifier
    source_assets: tuple[SourceAssetRef, ...]
    input_schema_version: Literal["1.0.0"]
    artifact_schema_version: Literal["1.0.0"]
    quality_profile: Literal["discovery", "publication"]
    quality_profile_version: Literal["1.0.0"]
    source_manifest_sha256: Sha256 | None = None
    artifacts: tuple[ArtifactEntry, ...] = ()
    source_evidence: tuple[SourceEvidence, ...] = ()
    quality_findings: tuple[QualityFinding, ...] = ()
    progress: Progress
    model_versions: tuple[VersionRef, ...] = ()
    runtime_versions: tuple[VersionRef, ...] = ()
    cleanup: CleanupOutcome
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
        if len({asset.asset_id for asset in self.source_assets}) != len(self.source_assets):
            raise ValueError("source asset identities must be unique")
        source_assets_by_id = {asset.asset_id: asset for asset in self.source_assets}
        for evidence in self.source_evidence:
            source_asset = source_assets_by_id.get(evidence.asset_id)
            if source_asset is None:
                raise ValueError("source evidence asset must resolve in source_assets")
            if source_asset.sha256 != evidence.source_sha256:
                raise ValueError("source evidence hash must match source asset hash")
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
            if not self.source_evidence:
                raise ValueError("complete manifests require exact source evidence")
            if any(not artifact.evidence_ids for artifact in self.artifacts):
                raise ValueError("complete artifacts require exact source evidence references")
            if self.completed_at is None:
                raise ValueError("complete manifests require completed_at")
            if self.failure is not None:
                raise ValueError("complete manifests cannot contain failure")
            if self.progress.processed_units != self.progress.total_units:
                raise ValueError("complete manifests require fully processed progress")
            if self.cleanup.status not in {"completed", "not_required"}:
                raise ValueError("complete manifests require successful cleanup evidence")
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
    "AttemptContext",
    "ArtifactEntry",
    "ArtifactManifest",
    "CONTRACT_VERSION",
    "SCHEMA_VERSION",
    "CleanupOutcome",
    "ContractModel",
    "DigestRef",
    "ErrorOutcome",
    "EvidenceLocator",
    "IdempotencyContext",
    "LeaseContext",
    "ProcessingNodeCapability",
    "Progress",
    "QualityFinding",
    "RetentionPolicy",
    "RunManifest",
    "SourceAssetRef",
    "SourceEvidence",
    "StructuringJob",
    "TaskAccessDescriptor",
    "TraceContext",
    "VersionRef",
]
