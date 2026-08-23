"""Safe, stable diagnostics shared by the Phase F foundation adapters.

Diagnostics are deliberately smaller than application payloads.  They are
intended for operator-facing logs and run manifests, so arbitrary nested data
and source/learner payload fields are rejected at construction time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Final, cast


class DiagnosticSeverity(StrEnum):
    """Severity values with a stable wire representation."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class DiagnosticCode(StrEnum):
    """Allow-listed foundation diagnostic vocabulary.

    Codes are namespaced and version-independent.  A code's meaning must not
    be inferred from a free-form message because messages may change wording.
    """

    VALIDATION_ERROR = "foundation.validation.error"
    PREFLIGHT_MISSING_INPUT = "foundation.preflight.missing_input"
    PREFLIGHT_MISSING_HASH = "foundation.preflight.missing_hash"
    PREFLIGHT_HASH_MISMATCH = "foundation.preflight.hash_mismatch"
    PREFLIGHT_UNEXPECTED_FILE = "foundation.preflight.unexpected_file"
    PREFLIGHT_DOTFILE = "foundation.preflight.dotfile"
    PREFLIGHT_WRITE_REQUIRED = "foundation.preflight.write_required"
    PREFLIGHT_TRACKED_OUTPUT = "foundation.preflight.tracked_output"
    PREFLIGHT_UNSAFE_OUTPUT = "foundation.preflight.unsafe_output"
    PREFLIGHT_POLICY_REJECTED = "foundation.preflight.policy_rejected"
    OBJECT_INVALID_KEY = "foundation.object.invalid_key"
    OBJECT_NOT_FOUND = "foundation.object.not_found"
    OBJECT_CONFLICT = "foundation.object.conflict"
    OBJECT_DIGEST_MISMATCH = "foundation.object.digest_mismatch"
    VECTOR_DIMENSION_MISMATCH = "foundation.vector.dimension_mismatch"
    VECTOR_SCOPE_REQUIRED = "foundation.vector.scope_required"
    VECTOR_CONFLICT = "foundation.vector.conflict"
    JOB_CONFLICT = "foundation.job.conflict"
    JOB_NOT_FOUND = "foundation.job.not_found"
    JOB_INVALID_STATE = "foundation.job.invalid_state"
    OUTBOX_CONFLICT = "foundation.outbox.conflict"
    OUTBOX_NOT_FOUND = "foundation.outbox.not_found"
    RUN_BUNDLE_INVALID = "foundation.run_bundle.invalid"
    RUN_BUNDLE_UNEXPECTED_FILE = "foundation.run_bundle.unexpected_file"
    RUN_BUNDLE_CONFLICT = "foundation.run_bundle.conflict"
    RUN_BUNDLE_PUBLICATION_FAILED = "foundation.run_bundle.publication_failed"


class QualityFindingCode(StrEnum):
    """Allow-listed source-quality findings used by later structuring slices."""

    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    CONFLICTING = "conflicting"
    DUPLICATED = "duplicated"
    DEGRADED = "degraded"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class TraceContext:
    """Stable trace identity carried across foundation ports."""

    trace_id: str

    def __post_init__(self) -> None:
        if not self.trace_id or not isinstance(self.trace_id, str):
            raise ValueError("trace_id must be non-empty text")


@dataclass(frozen=True, slots=True)
class IdempotencyContext:
    """Stable retry identity carried across jobs, outbox, and publication."""

    idempotency_key: str

    def __post_init__(self) -> None:
        if not self.idempotency_key or not isinstance(self.idempotency_key, str):
            raise ValueError("idempotency_key must be non-empty text")


# These keys are intentionally narrow.  In particular, ``payload`` and
# content-shaped names are not diagnostics; event payloads belong behind a
# separate authorized application port.
_ALLOWED_DETAIL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "actual",
        "actual_hash",
        "actual_size",
        "actual_state",
        "artifact_path",
        "artifact_name",
        "asset_id",
        "attempt",
        "bytes",
        "count",
        "content_version",
        "expected",
        "expected_hash",
        "expected_size",
        "expected_state",
        "field",
        "failure_class",
        "hash",
        "idempotency_key",
        "job_id",
        "kind",
        "lease_id",
        "model_version",
        "node_id",
        "operation",
        "output_path",
        "path",
        "prompt_version",
        "reason",
        "resource",
        "schema_version",
        "scope",
        "size",
        "source_hash",
        "source_id",
        "status",
        "run_id",
        "state",
        "task_type",
        "topic",
        "trace_id",
        "event_id",
    }
)
_FORBIDDEN_DETAIL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "content",
        "raw",
        "raw_content",
        "source",
        "source_content",
        "learner",
        "learner_response",
        "response",
        "transcript",
        "media",
        "payload",
        "secret",
        "credential",
        "token",
        "password",
    }
)

type DiagnosticScalar = str | int | float | bool | None
type DiagnosticValue = DiagnosticScalar | tuple[DiagnosticScalar, ...]


def _safe_detail_value(value: object, *, key: str) -> DiagnosticValue:
    if value is None or isinstance(value, (str, int, float, bool)):
        return cast(DiagnosticValue, value)
    if isinstance(value, (tuple, list)) and all(
        item is None or isinstance(item, (str, int, float, bool)) for item in value
    ):
        return tuple(cast(DiagnosticScalar, item) for item in value)
    raise TypeError(f"diagnostic detail {key!r} must be a scalar or scalar sequence")


def _validate_details(details: Mapping[str, object]) -> dict[str, DiagnosticValue]:
    normalized: dict[str, DiagnosticValue] = {}
    for key, value in details.items():
        if not isinstance(key, str):
            raise TypeError("diagnostic detail keys must be strings")
        lowered = key.lower()
        if lowered in _FORBIDDEN_DETAIL_KEYS or any(
            token in lowered
            for token in ("content", "response", "transcript", "credential", "secret")
        ):
            raise ValueError(f"diagnostic detail key {key!r} is private or unsafe")
        if key not in _ALLOWED_DETAIL_KEYS:
            raise ValueError(f"diagnostic detail key {key!r} is not allow-listed")
        normalized[key] = _safe_detail_value(value, key=key)
    return normalized


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A JSON-safe, allow-listed diagnostic value."""

    code: DiagnosticCode
    message: str
    severity: DiagnosticSeverity = DiagnosticSeverity.ERROR
    trace_id: str | None = None
    details: Mapping[str, DiagnosticValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.message, str) or not self.message.strip():
            raise ValueError("diagnostic message must be non-empty text")
        normalized = _validate_details(self.details)
        object.__setattr__(self, "details", MappingProxyType(dict(sorted(normalized.items()))))

    @classmethod
    def create(
        cls,
        code: DiagnosticCode,
        message: str,
        *,
        severity: DiagnosticSeverity = DiagnosticSeverity.ERROR,
        trace_id: str | None = None,
        details: Mapping[str, object] | None = None,
    ) -> Diagnostic:
        return cls(code, message, severity, trace_id, _validate_details(details or {}))

    def to_dict(self) -> dict[str, object]:
        """Return a deterministic JSON-compatible representation."""

        output: dict[str, object] = {
            "code": self.code.value,
            "message": self.message,
            "severity": self.severity.value,
        }
        if self.trace_id is not None:
            output["trace_id"] = self.trace_id
        if self.details:
            output["details"] = dict(self.details)
        return output

    as_dict = to_dict


@dataclass(frozen=True, slots=True)
class QualityFinding:
    """A reviewable source-quality issue without carrying source payload."""

    code: QualityFindingCode
    message: str
    severity: DiagnosticSeverity = DiagnosticSeverity.WARNING
    trace_id: str | None = None
    details: Mapping[str, DiagnosticValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.message, str) or not self.message.strip():
            raise ValueError("quality finding message must be non-empty text")
        normalized = _validate_details(self.details)
        object.__setattr__(self, "details", MappingProxyType(dict(sorted(normalized.items()))))

    def to_dict(self) -> dict[str, object]:
        output: dict[str, object] = {
            "code": self.code.value,
            "message": self.message,
            "severity": self.severity.value,
        }
        if self.trace_id is not None:
            output["trace_id"] = self.trace_id
        if self.details:
            output["details"] = dict(self.details)
        return output

    as_dict = to_dict


# ErrorCode is a descriptive alias used by application ports that call their
# diagnostic vocabulary "error classifications".
ErrorCode = DiagnosticCode
ErrorClassification = DiagnosticCode


class FoundationError(Exception):
    """Base class for stable, structured foundation errors."""

    default_code: DiagnosticCode = DiagnosticCode.VALIDATION_ERROR

    def __init__(
        self,
        message: str,
        *,
        code: DiagnosticCode | None = None,
        severity: DiagnosticSeverity = DiagnosticSeverity.ERROR,
        trace_id: str | None = None,
        details: Mapping[str, object] | None = None,
    ) -> None:
        self.diagnostic = Diagnostic.create(
            code or self.default_code,
            message,
            severity=severity,
            trace_id=trace_id,
            details=details,
        )
        super().__init__(message)

    @property
    def code(self) -> DiagnosticCode:
        return self.diagnostic.code

    @property
    def details(self) -> Mapping[str, DiagnosticValue]:
        return self.diagnostic.details

    def to_dict(self) -> dict[str, object]:
        return self.diagnostic.to_dict()


class FoundationValidationError(FoundationError):
    """Input or contract validation failed."""


class FoundationPreflightError(FoundationError):
    """A read-only input or safe-output preflight was rejected."""

    default_code = DiagnosticCode.PREFLIGHT_POLICY_REJECTED


class FoundationObjectStoreError(FoundationError):
    """An object-port operation failed."""

    default_code = DiagnosticCode.OBJECT_CONFLICT


class FoundationVectorError(FoundationError):
    """A rebuildable vector projection operation failed."""

    default_code = DiagnosticCode.VECTOR_CONFLICT


class FoundationJobError(FoundationError):
    """An idempotent job-port operation failed."""

    default_code = DiagnosticCode.JOB_CONFLICT


class FoundationOutboxError(FoundationError):
    """A relational projection-outbox operation failed."""

    default_code = DiagnosticCode.OUTBOX_CONFLICT


class FoundationRunBundleError(FoundationError):
    """A run-bundle validation or publication operation failed."""

    default_code = DiagnosticCode.RUN_BUNDLE_INVALID


# Short names are convenient at application seams while the Foundation*
# names remain unambiguous for callers importing multiple adapters.
PreflightError = FoundationPreflightError
ObjectStoreError = FoundationObjectStoreError
VectorProjectionError = FoundationVectorError
JobAdapterError = FoundationJobError
OutboxError = FoundationOutboxError
RunBundleError = FoundationRunBundleError


__all__ = [
    "Diagnostic",
    "DiagnosticCode",
    "DiagnosticSeverity",
    "QualityFindingCode",
    "QualityFinding",
    "TraceContext",
    "IdempotencyContext",
    "DiagnosticValue",
    "ErrorCode",
    "ErrorClassification",
    "FoundationError",
    "FoundationValidationError",
    "FoundationPreflightError",
    "FoundationObjectStoreError",
    "FoundationVectorError",
    "FoundationJobError",
    "FoundationOutboxError",
    "FoundationRunBundleError",
    "PreflightError",
    "ObjectStoreError",
    "VectorProjectionError",
    "JobAdapterError",
    "OutboxError",
    "RunBundleError",
]
