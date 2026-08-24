"""Persistent Slice 2 job and Processing Node lifecycle records."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from toeflex_contracts import (
    ArtifactManifest,
    ErrorOutcome,
    ProcessingNodeCapability,
    Progress,
    RetentionPolicy,
    SourceAssetRef,
    StructuringJob,
    TraceContext,
)

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    ),
]
IdempotencyKey = Annotated[str, StringConstraints(min_length=1, max_length=160)]

JobState = Literal[
    "queued",
    "leased",
    "running",
    "retry_wait",
    "succeeded",
    "failed",
    "cancelled",
]
AttemptState = Literal["leased", "running", "succeeded", "failed", "expired", "cancelled"]
NodeState = Literal["active", "revoked"]
EventType = Literal[
    "job_queued",
    "job_leased",
    "job_started",
    "job_progressed",
    "job_succeeded",
    "job_failed",
    "job_expired",
    "job_retried",
    "job_cancelled",
]


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must include an explicit UTC offset")
    return value


class OrchestrationModel(BaseModel):
    """Strict immutable base for persisted orchestration records."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class StructuringJobRequest(OrchestrationModel):
    """Trusted cloud-side intent used to create a leased contract later."""

    job_id: Identifier
    institution_scope_id: Identifier
    source_package_id: Identifier
    requested_by_user_id: Identifier
    trace: TraceContext
    idempotency_key: IdempotencyKey
    quality_profile: Literal["discovery", "publication"]
    quality_profile_version: Literal["1.0.0"] = "1.0.0"
    required_capabilities: tuple[Identifier, ...]
    input_schema_version: Literal["1.0.0"] = "1.0.0"
    artifact_schema_version: Literal["1.0.0"] = "1.0.0"
    input_assets: tuple[SourceAssetRef, ...]
    output_artifact_ids: tuple[Identifier, ...]
    requested_at: datetime
    retention: RetentionPolicy
    source_manifest_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

    _requested_at_utc = field_validator("requested_at")(_utc)

    @field_validator(
        "required_capabilities",
        "input_assets",
        "output_artifact_ids",
    )
    @classmethod
    def validate_non_empty_unique(cls, value: tuple[object, ...]) -> tuple[object, ...]:
        if not value:
            raise ValueError("job request collections must not be empty")
        identities = [item.asset_id if isinstance(item, SourceAssetRef) else item for item in value]
        if len(set(identities)) != len(identities):
            raise ValueError("job request collections must contain unique identities")
        return value


class ProcessingNodeRegistration(OrchestrationModel):
    """Authenticated node registration without persisted credential material."""

    node_id: Identifier
    capability: ProcessingNodeCapability
    state: NodeState
    registered_at: datetime
    last_seen_at: datetime

    _registered_at_utc = field_validator("registered_at")(_utc)
    _last_seen_at_utc = field_validator("last_seen_at")(_utc)


class StructuringAttempt(OrchestrationModel):
    """One immutable lease identity plus its mutable persisted lifecycle snapshot."""

    attempt_id: Identifier
    attempt_number: Annotated[int, Field(ge=1)]
    node_id: Identifier
    state: AttemptState
    leased_job: StructuringJob
    progress: Progress | None = None
    failure: ErrorOutcome | None = None
    leased_at: datetime
    last_heartbeat_at: datetime | None = None
    completed_at: datetime | None = None

    _leased_at_utc = field_validator("leased_at")(_utc)
    _last_heartbeat_at_utc = field_validator("last_heartbeat_at")(_utc)
    _completed_at_utc = field_validator("completed_at")(_utc)


class StructuringJobRecord(OrchestrationModel):
    """Authoritative job snapshot reconstructed from relational rows."""

    request: StructuringJobRequest
    state: JobState
    attempts: tuple[StructuringAttempt, ...] = ()
    result: ArtifactManifest | None = None
    failure: ErrorOutcome | None = None
    created_at: datetime
    updated_at: datetime

    _created_at_utc = field_validator("created_at")(_utc)
    _updated_at_utc = field_validator("updated_at")(_utc)

    @property
    def active_attempt(self) -> StructuringAttempt | None:
        if not self.attempts:
            return None
        attempt = self.attempts[-1]
        if attempt.state in {"leased", "running"}:
            return attempt
        return None


class StructuringJobEvent(OrchestrationModel):
    """Append-only lifecycle evidence with no raw source or model output."""

    event_id: Identifier
    event_type: EventType
    job_id: Identifier
    institution_scope_id: Identifier
    state: JobState
    trace_id: Identifier
    occurred_at: datetime
    attempt_id: Identifier | None = None
    node_id: Identifier | None = None
    processed_units: Annotated[int, Field(ge=0)] | None = None
    total_units: Annotated[int, Field(ge=1)] | None = None
    failure_code: Identifier | None = None

    _occurred_at_utc = field_validator("occurred_at")(_utc)


class OrchestrationError(RuntimeError):
    """Base public error that never exposes private resource contents."""


class NodeAuthenticationError(OrchestrationError):
    """A node credential was absent or invalid."""


class OrchestrationConflict(OrchestrationError):
    """An idempotency identity or lifecycle compare-and-swap conflicted."""


class OrchestrationNotFound(OrchestrationError):
    """A missing or cross-Institution private resource has the same outcome."""


class InvalidJobTransition(OrchestrationError):
    """A requested lifecycle transition is not valid from the stored state."""


__all__ = [
    "AttemptState",
    "EventType",
    "InvalidJobTransition",
    "JobState",
    "NodeAuthenticationError",
    "NodeState",
    "OrchestrationConflict",
    "OrchestrationError",
    "OrchestrationNotFound",
    "ProcessingNodeRegistration",
    "StructuringAttempt",
    "StructuringJobEvent",
    "StructuringJobRecord",
    "StructuringJobRequest",
]
