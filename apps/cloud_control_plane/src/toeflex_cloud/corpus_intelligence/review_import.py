"""Audited import boundary for local human-review drafts.

The browser produces a draft, never an approval or publication event.  This
module validates that draft against one configured, hash-verified Slice 3 UAT
bundle, records the complete decision batch atomically, and only then invokes
the Gate S3 runner supplied by the local operator boundary.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Literal, Protocol, Self, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .clustering import build_question_cluster_review_decision
from .domain import (
    CandidateSubjectType,
    CorpusDerivedBlueprint,
    CorpusReviewImport,
    CorpusSnapshot,
    DiscoveryRun,
    DiscoverySection,
    DiscoverySectionReviewDecision,
    ExamOccurrenceCandidate,
    OccurrenceCandidateSet,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    QuestionClusterCandidate,
    QuestionClusterCandidateSet,
    QuestionClusterReviewDecision,
    QuestionOccurrenceDerivation,
    QuestionSourceLocation,
    RawDuplicateCandidate,
    ReviewDecisionValue,
)
from .repository import (
    CorpusRepositoryConflict,
    SQLAlchemyCorpusDiscoveryRepository,
    SQLAlchemyCorpusOccurrenceRepository,
    SQLAlchemyCorpusQuestionClusterRepository,
    SQLAlchemyCorpusQuestionOccurrenceRepository,
    SQLAlchemyCorpusReviewRepository,
    SQLAlchemyCorpusSnapshotRepository,
)

_DRAFT_SCHEMA = "toeflex.local-review-draft.v1"
_RESULT_SCHEMA = "toeflex.review-import-result.v1"
_REVIEW_BUNDLE_SCHEMA = "toeflex.corpus-review-bundle.v1"
_SUBJECT_TYPES = Literal[
    "exam_review",
    "duplicate_review",
    "assignment_review",
    "cluster_review",
]
_DECISION_VALUES = Literal[
    "accept",
    "reject",
    "ambiguous",
    "reading",
    "listening",
    "speaking",
    "writing",
]
_EvidenceIdentity = tuple[str, str, str, str, str]


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _stable_id(prefix: str, *parts: str) -> str:
    digest = sha256("\0".join(parts).encode("utf-8")).hexdigest()[:40]
    return f"{prefix}-{digest}"


class ReviewDraftEvidence(BaseModel):
    """Source identity shown to and returned by the local reviewer UI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    relative_path: str = Field(min_length=1, max_length=4096)
    source_package_id: str = Field(min_length=1, max_length=128)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    location: str = Field(min_length=1, max_length=4096)
    evidence_kind: str = Field(min_length=1, max_length=128)

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        if value.startswith(("/", "\\")) or ".." in normalized.split("/"):
            raise ValueError("review evidence paths must be source-relative")
        return value

    @property
    def identity(self) -> _EvidenceIdentity:
        return (
            self.relative_path,
            self.source_package_id,
            self.sha256,
            self.location,
            self.evidence_kind,
        )


class ReviewDraftDecision(BaseModel):
    """One complete human decision exported from the local review UI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str = Field(min_length=1, max_length=4096)
    subject_type: _SUBJECT_TYPES
    decision: _DECISION_VALUES
    reviewer_user_id: str = Field(min_length=1, max_length=128)
    occurred_at: datetime
    reason: str = Field(min_length=1, max_length=4096)
    evidence: tuple[ReviewDraftEvidence, ...] = Field(min_length=1)

    @field_validator("occurred_at")
    @classmethod
    def validate_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("review draft decisions require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_decision_kind(self) -> Self:
        section_values = {"reading", "listening", "speaking", "writing"}
        if self.subject_type == "assignment_review":
            if self.decision not in section_values | {"ambiguous"}:
                raise ValueError("assignment reviews require a section or ambiguous")
        elif self.decision not in {"accept", "reject", "ambiguous"}:
            raise ValueError("candidate reviews require accept, reject, or ambiguous")
        if len({item.identity for item in self.evidence}) != len(self.evidence):
            raise ValueError("review evidence identities must be unique")
        return self


class LocalReviewDraft(BaseModel):
    """Exact draft-only wire contract accepted by the audited importer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    artifact_schema_version: Literal["toeflex.local-review-draft.v1"]
    draft_only: Literal[True]
    human_review_required: Literal[True]
    message: str = Field(min_length=1, max_length=4096)
    published: Literal[False]
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    clustering_version: str = Field(min_length=1, max_length=128)
    source_bundle_schema_version: Literal["toeflex.corpus-review-bundle.v1"]
    decisions: tuple[ReviewDraftDecision, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_subjects(self) -> Self:
        subjects = tuple((item.subject_type, item.candidate_id) for item in self.decisions)
        if len(set(subjects)) != len(subjects):
            raise ValueError("a review draft may decide each subject only once")
        return self


class ReviewImportContext(BaseModel):
    """Trusted request metadata supplied by the configured local API."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reviewer_user_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    )
    trace_id: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    )
    idempotency_key: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    )


class GateS3RunResult(BaseModel):
    """Observable, non-publishing result from one Gate S3 subprocess."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["passed", "review_required", "failed"]
    output_root: str = Field(min_length=1)
    review_bundle_root: str = Field(min_length=1)
    exit_code: int | None = Field(default=None, ge=0)


class ReviewImportResult(BaseModel):
    """Stable result envelope consumed by the local review Web."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    artifact_schema_version: Literal["toeflex.review-import-result.v1"] = (
        "toeflex.review-import-result.v1"
    )
    import_id: str
    snapshot_id: str
    status: Literal["gate_passed", "review_required", "gate_failed"]
    imported_decision_count: int = Field(ge=0)
    replayed_decision_count: int = Field(ge=0)
    gate: GateS3RunResult


class GateS3Runner(Protocol):
    """Injected local operator seam; the import domain never shells out itself."""

    def run(self, *, import_id: str, database_url: str) -> GateS3RunResult: ...


class ReviewImportError(ValueError):
    """Base class carrying a privacy-safe API error code."""

    code = "review_import_invalid"


class ReviewArtifactError(ReviewImportError):
    code = "review_artifact_invalid"


class ReviewAuthorizationError(ReviewImportError):
    code = "reviewer_identity_mismatch"


class ReviewImportConflict(ReviewImportError):
    code = "review_import_conflict"


@dataclass(frozen=True, slots=True)
class _ReviewBundle:
    snapshot: CorpusSnapshot
    occurrence_candidates: OccurrenceCandidateSet
    discovery_run: DiscoveryRun
    occurrence_derivation: QuestionOccurrenceDerivation
    cluster_candidates: QuestionClusterCandidateSet


_STAGE_FILES: dict[str, frozenset[str]] = {
    "inventory": frozenset({"artifact_manifest.json", "run_manifest.json", "snapshot.json"}),
    "occurrences": frozenset(
        {
            "artifact_manifest.json",
            "candidate_manifest.json",
            "review_template.json",
            "run_manifest.json",
        }
    ),
    "discovery": frozenset(
        {
            "artifact_manifest.json",
            "discovery_manifest.json",
            "review_template.json",
            "run_manifest.json",
        }
    ),
    "question-occurrences": frozenset(
        {
            "artifact_manifest.json",
            "occurrence_manifest.json",
            "review_template.json",
            "run_manifest.json",
        }
    ),
    "clustering": frozenset(
        {
            "artifact_manifest.json",
            "candidate_manifest.json",
            "cluster_manifest.json",
            "review_template.json",
            "run_manifest.json",
        }
    ),
    "vector": frozenset(
        {
            "artifact_manifest.json",
            "projection_manifest.json",
            "records.json",
            "run_manifest.json",
        }
    ),
    "blueprint": frozenset(
        {
            "artifact_manifest.json",
            "blueprint.json",
            "coverage_report.json",
            "ranking.json",
            "review_template.json",
            "run_manifest.json",
        }
    ),
}
_STAGE_MANIFEST_SCHEMAS = {
    "inventory": "slice3.inventory-artifacts.v1",
    "occurrences": "slice3.occurrence-artifacts.v1",
    "discovery": "slice3.discovery-artifacts.v1",
    "question-occurrences": "slice3.question-occurrence-artifacts.v1",
    "clustering": "slice3.question-cluster-artifacts.v1",
    "vector": "slice3.vector-projection-artifacts.v1",
    "blueprint": "slice3.blueprint-artifacts.v1",
}
_STAGE_RUN_SCHEMAS = {
    "inventory": "slice3.inventory-run.v1",
    "occurrences": "slice3.occurrence-run.v1",
    "discovery": "slice3.discovery-run.v1",
    "question-occurrences": "slice3.question-occurrence-run.v1",
    "vector": "slice3.vector-projection-run.v1",
    "clustering": "slice3.question-cluster-run.v1",
    "blueprint": "slice3.blueprint-run.v1",
}
_ROOT_FILES = frozenset({"artifact_manifest.json", "run_manifest.json"})
_ROOT_ARTIFACT_SCHEMA = "slice3.slice3-uat-artifacts.v1"
_ROOT_RUN_SCHEMA = "slice3.slice3-uat-run.v1"


def _json_object(payload: bytes, *, label: str) -> dict[str, object]:
    try:
        value = json.loads(payload)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ReviewArtifactError(f"invalid JSON in configured review artifact: {label}") from exc
    if not isinstance(value, dict):
        raise ReviewArtifactError(f"configured review artifact is not an object: {label}")
    return cast(dict[str, object], value)


def _read_verified_stage(root: Path, stage: str) -> dict[str, bytes]:
    directory = root / stage
    expected = _STAGE_FILES[stage]
    if not directory.is_dir():
        raise ReviewArtifactError(f"configured review bundle is missing stage: {stage}")
    entries = tuple(directory.iterdir())
    if (
        {item.name for item in entries} != expected
        or not all(item.is_file() for item in entries)
        or any(item.is_symlink() for item in entries)
    ):
        raise ReviewArtifactError(f"configured review stage is partial or contaminated: {stage}")
    try:
        stored = {name: (directory / name).read_bytes() for name in expected}
    except OSError as exc:
        raise ReviewArtifactError(f"configured review stage is unreadable: {stage}") from exc
    manifest = _json_object(stored["artifact_manifest.json"], label=f"{stage}/artifact_manifest")
    if manifest.get("artifact_schema_version") != _STAGE_MANIFEST_SCHEMAS[stage]:
        raise ReviewArtifactError(f"configured review stage schema is invalid: {stage}")
    declared = manifest.get("files")
    payload_names = expected - {"artifact_manifest.json"}
    if not isinstance(declared, Mapping) or set(declared) != payload_names:
        raise ReviewArtifactError(f"configured review stage manifest is invalid: {stage}")
    for name in payload_names:
        expected_fact = {
            "sha256": sha256(stored[name]).hexdigest(),
            "size_bytes": len(stored[name]),
        }
        if declared.get(name) != expected_fact:
            raise ReviewArtifactError(
                f"configured review artifact failed integrity: {stage}/{name}"
            )
    if "published" in manifest and manifest.get("published") is not False:
        raise ReviewArtifactError(f"configured review artifact must be unpublished: {stage}")
    return stored


def _read_verified_root(
    root: Path,
    stored: Mapping[str, Mapping[str, bytes]],
) -> tuple[dict[str, object], dict[str, object]]:
    expected_entries = set(_STAGE_FILES) | set(_ROOT_FILES)
    entries = tuple(root.iterdir())
    if (
        {item.name for item in entries} != expected_entries
        or any(item.is_symlink() for item in entries)
        or not all((root / stage).is_dir() for stage in _STAGE_FILES)
        or not all((root / name).is_file() for name in _ROOT_FILES)
    ):
        raise ReviewArtifactError("configured review bundle root is partial or contaminated")
    try:
        artifact_bytes = (root / "artifact_manifest.json").read_bytes()
        run_bytes = (root / "run_manifest.json").read_bytes()
    except OSError as exc:
        raise ReviewArtifactError("configured review bundle root is unreadable") from exc
    artifact = _json_object(artifact_bytes, label="artifact_manifest")
    run = _json_object(run_bytes, label="run_manifest")
    observed_files = {
        f"{stage}/{name}": {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
        for stage, files in stored.items()
        for name, payload in files.items()
    }
    declared_files = artifact.get("files")
    if (
        artifact.get("artifact_schema_version") != _ROOT_ARTIFACT_SCHEMA
        or artifact.get("published") is not False
        or artifact.get("complete") is not False
        or not isinstance(declared_files, Mapping)
        or dict(declared_files) != observed_files
    ):
        raise ReviewArtifactError("configured review bundle root manifest is invalid")
    if (
        run.get("artifact_schema_version") != _ROOT_RUN_SCHEMA
        or run.get("artifact_manifest_sha256") != sha256(artifact_bytes).hexdigest()
        or run.get("run_id") != artifact.get("run_id")
        or run.get("snapshot_id") != artifact.get("snapshot_id")
        or run.get("status") != "failed"
        or run.get("complete") is not False
        or run.get("review_required") is not True
        or run.get("gate_acceptance") is not False
        or run.get("error") is not None
    ):
        raise ReviewArtifactError("configured review bundle run manifest is invalid")
    return run, artifact


def _stage_run(stored: Mapping[str, Mapping[str, bytes]], stage: str) -> dict[str, object]:
    run = _json_object(stored[stage]["run_manifest.json"], label=f"{stage}/run_manifest")
    if run.get("artifact_schema_version") != _STAGE_RUN_SCHEMAS[stage]:
        raise ReviewArtifactError(f"configured review stage run schema is invalid: {stage}")
    return run


def _expected_stage_summary(run: Mapping[str, object]) -> dict[str, object]:
    return {
        "status": run.get("status"),
        "complete": run.get("complete") is True,
        "snapshot_id": run.get("snapshot_id"),
        "derivation_id": run.get("derivation_id"),
        "run_id": run.get("run_id"),
        "metrics": run.get("metrics", {}),
    }


def _validate_stage_bindings(
    stored: Mapping[str, Mapping[str, bytes]],
    root_run: Mapping[str, object],
    root_artifact: Mapping[str, object],
    *,
    snapshot: CorpusSnapshot,
    occurrence_candidates: OccurrenceCandidateSet,
    discovery_run: DiscoveryRun,
    occurrence_derivation: QuestionOccurrenceDerivation,
    cluster_candidates: QuestionClusterCandidateSet,
    blueprint: CorpusDerivedBlueprint,
) -> None:
    runs = {stage: _stage_run(stored, stage) for stage in _STAGE_FILES}
    artifacts = {
        stage: _json_object(
            files["artifact_manifest.json"],
            label=f"{stage}/artifact_manifest",
        )
        for stage, files in stored.items()
    }
    expected_artifact_metadata: dict[str, dict[str, object]] = {
        "inventory": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["inventory"],
            "complete": True,
            "snapshot_id": snapshot.snapshot_id,
        },
        "occurrences": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["occurrences"],
            "complete": True,
            "snapshot_id": snapshot.snapshot_id,
        },
        "discovery": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["discovery"],
            "complete": discovery_run.complete,
            "published": False,
            "run_id": discovery_run.run_id,
            "snapshot_id": snapshot.snapshot_id,
        },
        "question-occurrences": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["question-occurrences"],
            "complete": occurrence_derivation.complete,
            "published": False,
            "run_id": occurrence_derivation.derivation_id,
            "snapshot_id": snapshot.snapshot_id,
        },
        "vector": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["vector"],
            "published": False,
            "run_id": occurrence_derivation.derivation_id,
        },
        "clustering": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["clustering"],
            "published": False,
            "run_id": cluster_candidates.candidate_set_id,
            "snapshot_id": snapshot.snapshot_id,
        },
        "blueprint": {
            "artifact_schema_version": _STAGE_MANIFEST_SCHEMAS["blueprint"],
            "published": False,
            "run_id": blueprint.blueprint_id,
            "snapshot_id": snapshot.snapshot_id,
        },
    }
    observed_artifact_metadata = {
        stage: {key: value for key, value in artifact.items() if key != "files"}
        for stage, artifact in artifacts.items()
    }
    if observed_artifact_metadata != expected_artifact_metadata:
        raise ReviewArtifactError("configured review stage artifact binding is invalid")
    root_stages = root_run.get("stages")
    expected_summaries = {stage: _expected_stage_summary(run) for stage, run in runs.items()}
    if not isinstance(root_stages, Mapping) or dict(root_stages) != expected_summaries:
        raise ReviewArtifactError("configured review bundle stage summaries are invalid")
    if (
        root_run.get("snapshot_id") != snapshot.snapshot_id
        or root_artifact.get("snapshot_id") != snapshot.snapshot_id
        or any(run.get("snapshot_id") != snapshot.snapshot_id for run in runs.values())
    ):
        raise ReviewArtifactError("configured review bundle snapshot binding is invalid")
    if (
        runs["inventory"].get("run_id") != snapshot.snapshot_id
        or runs["inventory"].get("status") != "passed"
        or runs["inventory"].get("complete") is not True
        or runs["inventory"].get("source_verified") is not True
        or runs["occurrences"].get("run_id") != snapshot.snapshot_id
        or runs["occurrences"].get("status") != "passed"
        or runs["occurrences"].get("complete") is not True
        or runs["discovery"].get("run_id") != discovery_run.run_id
        or runs["discovery"].get("status") != discovery_run.status.value
        or runs["discovery"].get("complete") is not discovery_run.complete
        or runs["discovery"].get("published") is not False
        or runs["question-occurrences"].get("derivation_id") != occurrence_derivation.derivation_id
        or runs["question-occurrences"].get("discovery_run_id") != discovery_run.run_id
        or runs["question-occurrences"].get("status")
        != ("complete" if occurrence_derivation.complete else "blocked")
        or runs["question-occurrences"].get("complete") is not occurrence_derivation.complete
        or runs["question-occurrences"].get("published") is not False
        or runs["question-occurrences"].get("auto_accept") is not False
        or runs["vector"].get("derivation_id") != occurrence_derivation.derivation_id
        or runs["vector"].get("published") is not False
        or runs["clustering"].get("derivation_id") != occurrence_derivation.derivation_id
        or runs["clustering"].get("candidate_set_id") != cluster_candidates.candidate_set_id
        or runs["clustering"].get("clustering_version") != cluster_candidates.clustering_version
        or runs["clustering"].get("published") is not False
        or runs["clustering"].get("auto_accept") is not False
        or runs["blueprint"].get("blueprint_id") != blueprint.blueprint_id
        or runs["blueprint"].get("derivation_id") != blueprint.derivation_id
        or runs["blueprint"].get("candidate_set_id") != blueprint.candidate_set_id
        or runs["blueprint"].get("clustering_version") != blueprint.clustering_version
        or runs["blueprint"].get("status") != ("complete" if blueprint.complete else "blocked")
        or runs["blueprint"].get("complete") is not blueprint.complete
        or runs["blueprint"].get("published") is not False
        or runs["blueprint"].get("publication_ready") is not False
        or runs["blueprint"].get("auto_accept") is not False
    ):
        raise ReviewArtifactError("configured review bundle stage binding is invalid")


def load_review_bundle(root: Path) -> _ReviewBundle:
    """Load only a complete, hash-verified Slice 3 UAT review bundle."""

    resolved = root.resolve()
    if not resolved.is_dir():
        raise ReviewArtifactError("configured review bundle root is not a directory")
    stored = {stage: _read_verified_stage(resolved, stage) for stage in _STAGE_FILES}
    root_run, root_artifact = _read_verified_root(resolved, stored)
    try:
        snapshot = CorpusSnapshot.model_validate_json(stored["inventory"]["snapshot.json"])
        occurrence_payload = _json_object(
            stored["occurrences"]["candidate_manifest.json"],
            label="occurrences/candidate_manifest",
        )
        occurrence_candidates = OccurrenceCandidateSet.model_validate_json(
            _canonical_bytes(occurrence_payload["candidate_set"])
        )
        discovery_payload = _json_object(
            stored["discovery"]["discovery_manifest.json"],
            label="discovery/discovery_manifest",
        )
        discovery_run = DiscoveryRun.model_validate_json(
            _canonical_bytes(discovery_payload["discovery_run"])
        )
        derivation_payload = _json_object(
            stored["question-occurrences"]["occurrence_manifest.json"],
            label="question-occurrences/occurrence_manifest",
        )
        occurrence_derivation = QuestionOccurrenceDerivation.model_validate_json(
            _canonical_bytes(derivation_payload["derivation"])
        )
        cluster_payload = _json_object(
            stored["clustering"]["candidate_manifest.json"],
            label="clustering/candidate_manifest",
        )
        cluster_candidates = QuestionClusterCandidateSet.model_validate_json(
            _canonical_bytes(cluster_payload["candidate_set"])
        )
        blueprint_payload = _json_object(
            stored["blueprint"]["blueprint.json"],
            label="blueprint/blueprint",
        )
        blueprint = CorpusDerivedBlueprint.model_validate_json(
            _canonical_bytes(blueprint_payload["blueprint"])
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ReviewArtifactError("configured review bundle contains an invalid contract") from exc
    if (
        occurrence_candidates.snapshot_id != snapshot.snapshot_id
        or discovery_run.snapshot_id != snapshot.snapshot_id
        or occurrence_derivation.snapshot_id != snapshot.snapshot_id
        or occurrence_derivation.discovery_run_id != discovery_run.run_id
        or cluster_candidates.snapshot_id != snapshot.snapshot_id
        or cluster_payload.get("source_derivation_id") != occurrence_derivation.derivation_id
        or blueprint.snapshot_id != snapshot.snapshot_id
        or blueprint.discovery_run_id != discovery_run.run_id
        or blueprint.derivation_id != occurrence_derivation.derivation_id
        or blueprint.candidate_set_id != cluster_candidates.candidate_set_id
    ):
        raise ReviewArtifactError("configured review bundle does not bind one frozen snapshot")
    _validate_stage_bindings(
        stored,
        root_run,
        root_artifact,
        snapshot=snapshot,
        occurrence_candidates=occurrence_candidates,
        discovery_run=discovery_run,
        occurrence_derivation=occurrence_derivation,
        cluster_candidates=cluster_candidates,
        blueprint=blueprint,
    )
    return _ReviewBundle(
        snapshot=snapshot,
        occurrence_candidates=occurrence_candidates,
        discovery_run=discovery_run,
        occurrence_derivation=occurrence_derivation,
        cluster_candidates=cluster_candidates,
    )


def _draft_evidence(decision: ReviewDraftDecision) -> set[_EvidenceIdentity]:
    return {item.identity for item in decision.evidence}


def _occurrence_evidence(
    candidate: ExamOccurrenceCandidate | RawDuplicateCandidate,
) -> set[_EvidenceIdentity]:
    values = (
        candidate.asset_evidence
        if isinstance(candidate, ExamOccurrenceCandidate)
        else candidate.member_evidence
    )
    return {
        (
            item.relative_path,
            item.source_package_id,
            item.sha256,
            item.relative_path,
            item.evidence_kind.value,
        )
        for item in values
    }


def _question_location_label(location: QuestionSourceLocation) -> str:
    return (
        f"{location.relative_path} · item {location.ordinal} · "
        f"chars {location.start_offset}–{location.end_offset}"
    )


def _cluster_evidence(candidate: QuestionClusterCandidate) -> set[_EvidenceIdentity]:
    return {
        (
            item.source_relative_path,
            item.source_package_id,
            item.source_sha256,
            _question_location_label(item.source_location),
            "question_source_location",
        )
        for item in candidate.source_evidence
    }


def _require_evidence(
    decision: ReviewDraftDecision,
    expected: set[_EvidenceIdentity],
) -> None:
    if _draft_evidence(decision) != expected:
        raise ReviewImportError(
            f"review evidence does not match configured candidate: {decision.candidate_id}"
        )


class ReviewImportService:
    """Validate, atomically record, then rerun Gate S3 for one draft."""

    def __init__(
        self,
        *,
        review_bundle_root: Path,
        database_url: str,
        allowed_reviewer_user_ids: frozenset[str],
        gate_runner: GateS3Runner,
    ) -> None:
        if not allowed_reviewer_user_ids:
            raise ValueError("at least one configured reviewer is required")
        configured_root = review_bundle_root.resolve()
        load_review_bundle(configured_root)
        self._review_bundle_root = configured_root
        self._database_url = database_url
        self._allowed_reviewers = allowed_reviewer_user_ids
        self._gate_runner = gate_runner
        self._lock = Lock()

    def _map_decisions(
        self,
        draft: LocalReviewDraft,
        context: ReviewImportContext,
        bundle: _ReviewBundle,
    ) -> tuple[
        tuple[OccurrenceReviewDecision, ...],
        tuple[DiscoverySectionReviewDecision, ...],
        tuple[QuestionClusterReviewDecision, ...],
        CorpusReviewImport,
    ]:
        if context.reviewer_user_id not in self._allowed_reviewers:
            raise ReviewAuthorizationError("reviewer is not configured for this local importer")
        if any(item.reviewer_user_id != context.reviewer_user_id for item in draft.decisions):
            raise ReviewAuthorizationError(
                "draft reviewer identity does not match request identity"
            )
        if draft.snapshot_id != bundle.snapshot.snapshot_id:
            raise ReviewImportError("draft snapshot does not match the configured review bundle")
        if draft.clustering_version != bundle.cluster_candidates.clustering_version:
            raise ReviewImportError("draft clustering version does not match the review bundle")

        exams = {
            item.candidate_id: item
            for item in bundle.occurrence_candidates.exam_occurrence_candidates
        }
        duplicates = {
            item.candidate_id: item
            for item in bundle.occurrence_candidates.raw_duplicate_candidates
        }
        assignments = {item.relative_path: item for item in bundle.discovery_run.results}
        clusters = {item.candidate_id: item for item in bundle.cluster_candidates.candidates}
        occurrence_decisions: list[OccurrenceReviewDecision] = []
        section_decisions: list[DiscoverySectionReviewDecision] = []
        cluster_decisions: list[QuestionClusterReviewDecision] = []
        ordered_decision_ids: list[str] = []

        for index, item in enumerate(draft.decisions):
            item_key = _stable_id(
                "review-item",
                context.idempotency_key,
                str(index),
                item.subject_type,
                item.candidate_id,
            )
            if item.subject_type in {"exam_review", "duplicate_review"}:
                if item.subject_type == "exam_review":
                    exam_candidate = exams.get(item.candidate_id)
                    if exam_candidate is None:
                        raise ReviewImportError(
                            f"unknown occurrence candidate: {item.candidate_id}"
                        )
                    _require_evidence(item, _occurrence_evidence(exam_candidate))
                    evidence = exam_candidate.asset_evidence
                    subject_type = CandidateSubjectType.EXAM_OCCURRENCE
                else:
                    duplicate_candidate = duplicates.get(item.candidate_id)
                    if duplicate_candidate is None:
                        raise ReviewImportError(
                            f"unknown occurrence candidate: {item.candidate_id}"
                        )
                    _require_evidence(item, _occurrence_evidence(duplicate_candidate))
                    evidence = duplicate_candidate.member_evidence
                    subject_type = CandidateSubjectType.RAW_DUPLICATE
                decision_value = ReviewDecisionValue(item.decision)
                if (
                    item.subject_type == "exam_review"
                    and decision_value is ReviewDecisionValue.ACCEPT
                ):
                    evidence = (
                        evidence[0].model_copy(
                            update={
                                "evidence_kind": OccurrenceEvidenceKind.REVIEWER_ATTESTATION,
                                "note": item.reason,
                            }
                        ),
                        *evidence[1:],
                    )
                occurrence_decision = OccurrenceReviewDecision(
                    decision_id=_stable_id("occurrence-decision", item_key),
                    snapshot_id=draft.snapshot_id,
                    subject_type=subject_type,
                    candidate_id=item.candidate_id,
                    decision=decision_value,
                    reviewer_user_id=context.reviewer_user_id,
                    trace_id=context.trace_id,
                    idempotency_key=item_key,
                    occurred_at=item.occurred_at,
                    evidence=evidence,
                    reason=item.reason,
                )
                occurrence_decisions.append(occurrence_decision)
                ordered_decision_ids.append(occurrence_decision.decision_id)
            elif item.subject_type == "assignment_review":
                prefix = "assignment:"
                if not item.candidate_id.startswith(prefix):
                    raise ReviewImportError("assignment review candidate identity is invalid")
                relative_path = item.candidate_id.removeprefix(prefix)
                result = assignments.get(relative_path)
                if result is None or result.assignment_status.value == "proposed":
                    raise ReviewImportError(f"unknown assignment candidate: {item.candidate_id}")
                expected = {
                    (
                        result.relative_path,
                        result.source_package_id,
                        result.source_sha256,
                        result.relative_path,
                        result.evidence[0].kind.value,
                    )
                }
                _require_evidence(item, expected)
                ambiguous = item.decision == "ambiguous"
                section = None if ambiguous else DiscoverySection(item.decision)
                section_review_decision = DiscoverySectionReviewDecision(
                    decision_id=_stable_id("section-decision", item_key),
                    snapshot_id=draft.snapshot_id,
                    discovery_run_id=bundle.discovery_run.run_id,
                    relative_path=result.relative_path,
                    assigned_section=section,
                    ambiguous=ambiguous,
                    reviewer_user_id=context.reviewer_user_id,
                    trace_id=context.trace_id,
                    idempotency_key=item_key,
                    occurred_at=item.occurred_at,
                    evidence=result.evidence,
                    reason=item.reason,
                )
                section_decisions.append(section_review_decision)
                ordered_decision_ids.append(section_review_decision.decision_id)
            else:
                cluster_candidate = clusters.get(item.candidate_id)
                if cluster_candidate is None:
                    raise ReviewImportError(f"unknown cluster candidate: {item.candidate_id}")
                _require_evidence(item, _cluster_evidence(cluster_candidate))
                cluster_review_decision = build_question_cluster_review_decision(
                    cluster_candidate,
                    decision=ReviewDecisionValue(item.decision),
                    reviewer_user_id=context.reviewer_user_id,
                    trace_id=context.trace_id,
                    idempotency_key=item_key,
                    occurred_at=item.occurred_at,
                    reason=item.reason,
                )
                cluster_decisions.append(cluster_review_decision)
                ordered_decision_ids.append(cluster_review_decision.decision_id)
        payload_digest = sha256(_canonical_bytes(draft.model_dump(mode="json"))).hexdigest()
        import_record = CorpusReviewImport(
            import_id=_stable_id("review-import", draft.snapshot_id, context.idempotency_key),
            snapshot_id=draft.snapshot_id,
            idempotency_key=context.idempotency_key,
            payload_digest=payload_digest,
            reviewer_user_id=context.reviewer_user_id,
            occurred_at=min(item.occurred_at for item in draft.decisions),
            decision_ids=tuple(ordered_decision_ids),
        )
        return (
            tuple(occurrence_decisions),
            tuple(section_decisions),
            tuple(cluster_decisions),
            import_record,
        )

    def _persist_sources(self, bundle: _ReviewBundle) -> None:
        SQLAlchemyCorpusSnapshotRepository(self._database_url).store_snapshot(bundle.snapshot)
        SQLAlchemyCorpusOccurrenceRepository(self._database_url).store_candidate_set(
            bundle.snapshot,
            bundle.occurrence_candidates,
        )
        SQLAlchemyCorpusDiscoveryRepository(self._database_url).store_run(
            bundle.snapshot,
            bundle.discovery_run,
        )
        SQLAlchemyCorpusQuestionOccurrenceRepository(self._database_url).store_derivation(
            bundle.snapshot,
            bundle.discovery_run,
            bundle.occurrence_derivation,
        )
        SQLAlchemyCorpusQuestionClusterRepository(self._database_url).store_candidate_set(
            bundle.snapshot,
            bundle.cluster_candidates,
        )

    def import_draft(
        self,
        draft: LocalReviewDraft,
        context: ReviewImportContext,
    ) -> ReviewImportResult:
        """Import one complete draft and synchronously return its Gate result."""

        with self._lock:
            bundle = load_review_bundle(self._review_bundle_root)
            occurrences, sections, clusters, import_record = self._map_decisions(
                draft,
                context,
                bundle,
            )
            try:
                self._persist_sources(bundle)
                batch = SQLAlchemyCorpusReviewRepository(self._database_url).record_decisions(
                    occurrence_decisions=occurrences,
                    section_decisions=sections,
                    cluster_decisions=clusters,
                    import_record=import_record,
                )
            except CorpusRepositoryConflict as exc:
                raise ReviewImportConflict("review draft conflicts with immutable facts") from exc
            gate = self._gate_runner.run(
                import_id=import_record.import_id,
                database_url=self._database_url,
            )
            review_bundle_root = Path(gate.review_bundle_root)
            if gate.status == "review_required" and review_bundle_root.is_dir():
                self._review_bundle_root = review_bundle_root.resolve()
            status: Literal["gate_passed", "review_required", "gate_failed"]
            if gate.status == "passed":
                status = "gate_passed"
            elif gate.status == "review_required":
                status = "review_required"
            else:
                status = "gate_failed"
            return ReviewImportResult(
                import_id=import_record.import_id,
                snapshot_id=draft.snapshot_id,
                status=status,
                imported_decision_count=batch.recorded_count,
                replayed_decision_count=batch.replayed_count,
                gate=gate,
            )


__all__ = [
    "GateS3RunResult",
    "GateS3Runner",
    "LocalReviewDraft",
    "ReviewArtifactError",
    "ReviewAuthorizationError",
    "ReviewImportConflict",
    "ReviewImportContext",
    "ReviewImportError",
    "ReviewImportResult",
    "ReviewImportService",
    "load_review_bundle",
]
