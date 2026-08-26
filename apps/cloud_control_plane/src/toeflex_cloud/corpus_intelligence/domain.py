"""Immutable contracts for Slice 3 corpus inventory and snapshots.

The inventory is deliberately a fact-only boundary.  It records what was
observed under one source root, while leaving examination occurrences,
duplicate groups, and question clustering to later Slice 3 work.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator
from toeflex_contracts import ContractModel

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
RelativePath = Annotated[
    str,
    StringConstraints(min_length=1, max_length=4096, pattern=r"(?s).*\S.*"),
]
MediaType = Annotated[
    str,
    StringConstraints(min_length=1, max_length=160, pattern=r"^[^\s]+$"),
]
ReviewText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=4096, pattern=r"(?s).*\S.*"),
]

INVENTORY_SCHEMA_VERSION = "slice3.corpus-inventory.v1"
INVENTORY_POLICY_VERSION = "slice3.corpus-inventory-policy.v1"


class InventoryStatus(StrEnum):
    """The disposition of one source path in a frozen inventory."""

    ELIGIBLE = "eligible"
    REJECTED = "rejected"
    UNSUPPORTED = "unsupported"


class FindingSeverity(StrEnum):
    """Severity used for inventory findings, not publication findings."""

    INFO = "info"
    WARNING = "warning"
    BLOCKING = "blocking"


class InventoryFindingCode(StrEnum):
    """Stable, machine-readable inventory finding categories."""

    APPLEDOUBLE = "appledouble"
    MACOS_METADATA = "macos_metadata"
    UNPACKED_ARCHIVE_DEBRIS = "unpacked_archive_debris"
    TEMPORARY_DEBRIS = "temporary_debris"
    SYMLINK = "symlink"
    SPECIAL_FILE = "special_file"
    UNSUPPORTED_ARCHIVE = "unsupported_archive"
    UNSUPPORTED_CODEC = "unsupported_codec"
    UNSUPPORTED_FORMAT = "unsupported_format"


class SourcePackageRelationship(ContractModel):
    """Deterministic relationship between a source path and Source Package.

    ``relative_path`` is always relative to the inventory root.  It is a
    provenance fact, while ``source_package_id`` is the stable identifier
    used by relational records.  Neither value contains an absolute host
    path.
    """

    source_package_id: Identifier
    relative_path: RelativePath

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        if value.startswith("/") or value.startswith("\\") or ".." in value.split("/"):
            raise ValueError("source package paths must be relative and cannot escape the root")
        return value

    @property
    def package_path(self) -> str:
        """Compatibility alias used by artifact consumers."""

        return self.relative_path


class InventoryAsset(ContractModel):
    """One immutable source-path fact in a Corpus Snapshot."""

    relative_path: RelativePath
    source_package_id: Identifier
    size_bytes: int = Field(ge=0, strict=True)
    media_type: MediaType
    sha256: Sha256
    status: InventoryStatus
    finding_codes: tuple[InventoryFindingCode, ...] = ()

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        if value.startswith("/") or value.startswith("\\") or ".." in value.split("/"):
            raise ValueError("inventory paths must be relative and cannot escape the root")
        return value

    @model_validator(mode="after")
    def validate_findings(self) -> InventoryAsset:
        if len(set(self.finding_codes)) != len(self.finding_codes):
            raise ValueError("inventory finding codes must be unique")
        if self.status is InventoryStatus.ELIGIBLE and self.finding_codes:
            raise ValueError("eligible assets cannot carry rejection or unsupported findings")
        if self.status is not InventoryStatus.ELIGIBLE and not self.finding_codes:
            raise ValueError("rejected and unsupported assets require explicit findings")
        return self

    @property
    def path(self) -> str:
        """Short alias for readers that call source paths ``path``."""

        return self.relative_path

    @property
    def digest(self) -> str:
        """Short alias for the immutable content digest."""

        return self.sha256


class InventoryFinding(ContractModel):
    """Explicit disposition evidence for one source path."""

    finding_id: Identifier
    relative_path: RelativePath
    code: InventoryFindingCode
    severity: FindingSeverity
    message: Annotated[str, StringConstraints(min_length=1, max_length=512)]

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        if value.startswith("/") or value.startswith("\\") or ".." in value.split("/"):
            raise ValueError("finding paths must be relative and cannot escape the root")
        return value


class CorpusSnapshot(ContractModel):
    """A frozen, reproducible inventory of one source corpus."""

    snapshot_id: Sha256
    schema_version: VersionText
    policy_version: VersionText
    source_root_label: Annotated[str, StringConstraints(min_length=1, max_length=512)]
    packages: tuple[SourcePackageRelationship, ...]
    assets: tuple[InventoryAsset, ...]
    findings: tuple[InventoryFinding, ...] = ()

    @field_validator("source_root_label")
    @classmethod
    def validate_root_label(cls, value: str) -> str:
        if value.startswith("/") or value.startswith("\\") or ".." in value.split("/"):
            raise ValueError("source root labels cannot contain absolute host paths")
        return value

    @model_validator(mode="after")
    def validate_snapshot(self) -> CorpusSnapshot:
        if not self.assets:
            raise ValueError("a Corpus Snapshot requires at least one source path")
        package_ids = {package.source_package_id for package in self.packages}
        if len(package_ids) != len(self.packages):
            raise ValueError("source package identities must be unique")
        asset_paths = {asset.relative_path for asset in self.assets}
        if len(asset_paths) != len(self.assets):
            raise ValueError("inventory source paths must be unique")
        if any(asset.source_package_id not in package_ids for asset in self.assets):
            raise ValueError("every inventory asset must reference a known Source Package")
        finding_ids = {finding.finding_id for finding in self.findings}
        if len(finding_ids) != len(self.findings):
            raise ValueError("inventory finding identities must be unique")
        if any(finding.relative_path not in asset_paths for finding in self.findings):
            raise ValueError("inventory findings must reference an inventoried source path")
        expected = self.compute_snapshot_id(
            schema_version=self.schema_version,
            policy_version=self.policy_version,
            packages=self.packages,
            assets=self.assets,
            findings=self.findings,
        )
        if self.snapshot_id != expected:
            raise ValueError("Corpus Snapshot identity does not match its canonical inventory")
        return self

    @classmethod
    def create(
        cls,
        *,
        source_root_label: str,
        packages: tuple[SourcePackageRelationship, ...],
        assets: tuple[InventoryAsset, ...],
        findings: tuple[InventoryFinding, ...] = (),
        schema_version: str = INVENTORY_SCHEMA_VERSION,
        policy_version: str = INVENTORY_POLICY_VERSION,
    ) -> CorpusSnapshot:
        snapshot_id = cls.compute_snapshot_id(
            schema_version=schema_version,
            policy_version=policy_version,
            packages=packages,
            assets=assets,
            findings=findings,
        )
        return cls(
            snapshot_id=snapshot_id,
            schema_version=schema_version,
            policy_version=policy_version,
            source_root_label=source_root_label,
            packages=packages,
            assets=assets,
            findings=findings,
        )

    @staticmethod
    def _identity_payload(
        *,
        schema_version: str,
        policy_version: str,
        packages: tuple[SourcePackageRelationship, ...],
        assets: tuple[InventoryAsset, ...],
        findings: tuple[InventoryFinding, ...],
    ) -> dict[str, object]:
        """Return the host-path-independent bytes that define identity."""

        return {
            "assets": [
                asset.model_dump(mode="json")
                for asset in sorted(assets, key=lambda value: value.relative_path)
            ],
            "findings": [
                finding.model_dump(mode="json")
                for finding in sorted(
                    findings,
                    key=lambda value: (value.relative_path, value.code.value, value.finding_id),
                )
            ],
            "packages": [
                package.model_dump(mode="json")
                for package in sorted(packages, key=lambda value: value.relative_path)
            ],
            "policy_version": policy_version,
            "schema_version": schema_version,
        }

    @classmethod
    def compute_snapshot_id(
        cls,
        *,
        schema_version: str,
        policy_version: str,
        packages: tuple[SourcePackageRelationship, ...],
        assets: tuple[InventoryAsset, ...],
        findings: tuple[InventoryFinding, ...],
    ) -> str:
        payload = cls._identity_payload(
            schema_version=schema_version,
            policy_version=policy_version,
            packages=packages,
            assets=assets,
            findings=findings,
        )
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(encoded).hexdigest()

    def canonical_payload(self) -> dict[str, object]:
        """Return the complete canonical inventory without host-specific paths."""

        return self._identity_payload(
            schema_version=self.schema_version,
            policy_version=self.policy_version,
            packages=self.packages,
            assets=self.assets,
            findings=self.findings,
        )

    def canonical_bytes(self) -> bytes:
        """Return the exact byte sequence used to derive ``snapshot_id``."""

        return json.dumps(
            self.canonical_payload(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    def artifact_payload(self) -> dict[str, object]:
        """Return a self-describing payload suitable for an ignored run artifact."""

        payload = self.canonical_payload()
        payload["snapshot_id"] = self.snapshot_id
        payload["source_root_label"] = self.source_root_label
        return payload

    def count_by_status(self) -> dict[str, int]:
        counts = Counter(asset.status.value for asset in self.assets)
        return {status.value: counts.get(status.value, 0) for status in InventoryStatus}

    def count_by_media_type(self) -> dict[str, int]:
        counts = Counter(asset.media_type for asset in self.assets)
        return dict(sorted(counts.items()))

    @property
    def corpus_snapshot_id(self) -> str:
        """Domain-language alias for the immutable snapshot identity."""

        return self.snapshot_id

    @property
    def inventory(self) -> tuple[InventoryAsset, ...]:
        """Domain-language alias for the complete source inventory."""

        return self.assets


class SnapshotVerificationResult(ContractModel):
    """Successful verification evidence for a frozen snapshot."""

    snapshot_id: Sha256
    checked_files: int = Field(ge=0, strict=True)
    unexpected_files: int = Field(default=0, ge=0, strict=True)
    changed_files: int = Field(default=0, ge=0, strict=True)
    missing_files: int = Field(default=0, ge=0, strict=True)
    status: Literal["verified"] = "verified"


class OccurrenceEvidenceKind(StrEnum):
    """Evidence classes used by candidate generation and human review."""

    PATH_DERIVED = "path_derived"
    EXACT_BYTES = "exact_bytes"
    INDEPENDENT_SITTING = "independent_sitting"
    ALTERNATE_FORMAT = "alternate_format"
    REVIEWER_ATTESTATION = "reviewer_attestation"


class OccurrenceCandidateStatus(StrEnum):
    """Candidates remain unresolved until a human decision is recorded."""

    REVIEW_REQUIRED = "review_required"


class ReviewDecisionValue(StrEnum):
    """Explicit human review outcomes."""

    ACCEPT = "accept"
    REJECT = "reject"
    AMBIGUOUS = "ambiguous"


class CandidateSubjectType(StrEnum):
    """Reviewable candidate subject kinds."""

    EXAM_OCCURRENCE = "exam_occurrence_candidate"
    RAW_DUPLICATE = "raw_duplicate_candidate"


class RawDuplicateCandidateKind(StrEnum):
    """How a raw-duplicate candidate was proposed."""

    EXACT_BYTES = "exact_bytes"
    ALTERNATE_FORMAT = "alternate_format"


class SourceAssetEvidence(ContractModel):
    """Exact frozen-snapshot evidence for one source asset path."""

    snapshot_id: Sha256
    relative_path: RelativePath
    source_package_id: Identifier
    sha256: Sha256
    evidence_kind: OccurrenceEvidenceKind
    note: ReviewText


class ExamOccurrenceCandidate(ContractModel):
    """A deterministic proposal for one independent examination sitting."""

    candidate_id: Identifier
    snapshot_id: Sha256
    source_package_id: Identifier
    asset_evidence: tuple[SourceAssetEvidence, ...]
    derivation_version: VersionText
    status: OccurrenceCandidateStatus = OccurrenceCandidateStatus.REVIEW_REQUIRED

    @model_validator(mode="after")
    def validate_candidate(self) -> ExamOccurrenceCandidate:
        if not self.asset_evidence:
            raise ValueError("exam occurrence candidates require source asset evidence")
        paths = {evidence.relative_path for evidence in self.asset_evidence}
        if len(paths) != len(self.asset_evidence):
            raise ValueError("exam occurrence candidate asset paths must be unique")
        if any(evidence.snapshot_id != self.snapshot_id for evidence in self.asset_evidence):
            raise ValueError("exam occurrence candidate evidence must bind one snapshot")
        if any(
            evidence.source_package_id != self.source_package_id for evidence in self.asset_evidence
        ):
            raise ValueError("exam occurrence candidate evidence must bind one Source Package")
        return self

    @property
    def source_assets(self) -> tuple[SourceAssetEvidence, ...]:
        """Domain-language alias for candidate source assets."""

        return self.asset_evidence


class RawDuplicateCandidate(ContractModel):
    """A proposal for raw duplicate membership, never an accepted group."""

    candidate_id: Identifier
    snapshot_id: Sha256
    candidate_kind: RawDuplicateCandidateKind
    member_evidence: tuple[SourceAssetEvidence, ...]
    derivation_version: VersionText
    status: OccurrenceCandidateStatus = OccurrenceCandidateStatus.REVIEW_REQUIRED
    primary_asset_path: RelativePath | None = None

    @model_validator(mode="after")
    def validate_candidate(self) -> RawDuplicateCandidate:
        if len(self.member_evidence) < 2:
            raise ValueError("raw duplicate candidates require at least two assets")
        paths = {evidence.relative_path for evidence in self.member_evidence}
        if len(paths) != len(self.member_evidence):
            raise ValueError("raw duplicate candidate asset paths must be unique")
        if any(evidence.snapshot_id != self.snapshot_id for evidence in self.member_evidence):
            raise ValueError("raw duplicate candidate evidence must bind one snapshot")
        if self.primary_asset_path is not None and self.primary_asset_path not in paths:
            raise ValueError("raw duplicate candidate primary asset must be a member")
        if self.candidate_kind is RawDuplicateCandidateKind.EXACT_BYTES:
            if len({evidence.sha256 for evidence in self.member_evidence}) != 1:
                raise ValueError("exact-byte duplicate candidates require one SHA-256")
            if any(
                evidence.evidence_kind is not OccurrenceEvidenceKind.EXACT_BYTES
                for evidence in self.member_evidence
            ):
                raise ValueError("exact-byte candidates require exact-byte evidence")
        elif not any(
            evidence.evidence_kind is OccurrenceEvidenceKind.ALTERNATE_FORMAT
            for evidence in self.member_evidence
        ):
            raise ValueError("alternate-format candidates require alternate-format evidence")
        return self

    @property
    def resolved_primary_asset_path(self) -> str:
        """Use deterministic lexical order until a reviewer selects a primary."""

        if self.primary_asset_path is not None:
            return self.primary_asset_path
        return min(evidence.relative_path for evidence in self.member_evidence)

    @property
    def source_assets(self) -> tuple[SourceAssetEvidence, ...]:
        """Domain-language alias for duplicate candidate members."""

        return self.member_evidence


class OccurrenceReviewDecision(ContractModel):
    """Append-only human decision with explicit replay context."""

    decision_id: Identifier
    snapshot_id: Sha256
    subject_type: CandidateSubjectType
    candidate_id: Identifier
    decision: ReviewDecisionValue
    reviewer_user_id: Identifier
    trace_id: Identifier
    idempotency_key: Identifier
    occurred_at: datetime
    evidence: tuple[SourceAssetEvidence, ...]
    reason: ReviewText

    @field_validator("occurred_at")
    @classmethod
    def validate_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("review decisions require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_decision(self) -> OccurrenceReviewDecision:
        if not self.evidence:
            raise ValueError("review decisions require explicit review evidence")
        if any(evidence.snapshot_id != self.snapshot_id for evidence in self.evidence):
            raise ValueError("review evidence must bind the decision snapshot")
        return self


class ExamOccurrence(ContractModel):
    """Accepted independent sitting created only by an accept decision."""

    occurrence_id: Identifier
    snapshot_id: Sha256
    candidate_id: Identifier
    source_package_id: Identifier
    asset_evidence: tuple[SourceAssetEvidence, ...]
    decision_id: Identifier
    reviewer_user_id: Identifier
    accepted_at: datetime
    contribution_count: int = Field(default=1, strict=True, ge=1, le=1)

    @field_validator("accepted_at")
    @classmethod
    def validate_accepted_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("accepted occurrences require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_occurrence(self) -> ExamOccurrence:
        if not self.asset_evidence:
            raise ValueError("accepted occurrences require source asset evidence")
        if any(evidence.snapshot_id != self.snapshot_id for evidence in self.asset_evidence):
            raise ValueError("accepted occurrence evidence must bind one snapshot")
        if any(
            evidence.source_package_id != self.source_package_id for evidence in self.asset_evidence
        ):
            raise ValueError("accepted occurrence evidence must bind one Source Package")
        return self

    @property
    def source_assets(self) -> tuple[SourceAssetEvidence, ...]:
        return self.asset_evidence


class RawDuplicateGroup(ContractModel):
    """Accepted raw-duplicate membership retaining every member asset."""

    group_id: Identifier
    snapshot_id: Sha256
    candidate_id: Identifier
    member_evidence: tuple[SourceAssetEvidence, ...]
    primary_asset_path: RelativePath
    decision_id: Identifier
    reviewer_user_id: Identifier
    accepted_at: datetime

    @field_validator("accepted_at")
    @classmethod
    def validate_accepted_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("raw duplicate groups require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_group(self) -> RawDuplicateGroup:
        if len(self.member_evidence) < 2:
            raise ValueError("raw duplicate groups require at least two members")
        paths = {evidence.relative_path for evidence in self.member_evidence}
        if self.primary_asset_path not in paths:
            raise ValueError("raw duplicate primary asset must be a member")
        if len(paths) != len(self.member_evidence):
            raise ValueError("raw duplicate members must be unique")
        if any(evidence.snapshot_id != self.snapshot_id for evidence in self.member_evidence):
            raise ValueError("raw duplicate evidence must bind one snapshot")
        return self

    @property
    def source_assets(self) -> tuple[SourceAssetEvidence, ...]:
        return self.member_evidence


class OccurrenceCandidateSet(ContractModel):
    """Deterministic review queue generated from one accepted snapshot."""

    snapshot_id: Sha256
    exam_occurrence_candidates: tuple[ExamOccurrenceCandidate, ...]
    raw_duplicate_candidates: tuple[RawDuplicateCandidate, ...]
    derivation_version: VersionText

    @model_validator(mode="after")
    def validate_set(self) -> OccurrenceCandidateSet:
        candidate_ids = [
            candidate.candidate_id for candidate in self.exam_occurrence_candidates
        ] + [candidate.candidate_id for candidate in self.raw_duplicate_candidates]
        if len(set(candidate_ids)) != len(candidate_ids):
            raise ValueError("candidate identities must be unique within a snapshot")
        if any(
            candidate.snapshot_id != self.snapshot_id
            for candidate in self.exam_occurrence_candidates
        ):
            raise ValueError("exam candidates must bind the candidate-set snapshot")
        if any(
            candidate.snapshot_id != self.snapshot_id for candidate in self.raw_duplicate_candidates
        ):
            raise ValueError("raw duplicate candidates must bind the candidate-set snapshot")
        if any(
            candidate.derivation_version != self.derivation_version
            for candidate in self.exam_occurrence_candidates
        ) or any(
            candidate.derivation_version != self.derivation_version
            for candidate in self.raw_duplicate_candidates
        ):
            raise ValueError("candidate derivation versions must match the candidate set")
        return self

    @property
    def unresolved_count(self) -> int:
        return len(self.exam_occurrence_candidates) + len(self.raw_duplicate_candidates)


DISCOVERY_DERIVATION_VERSION = "slice3.broad-discovery.v1"


class DiscoveryRunStatus(StrEnum):
    """Durable outcome of one unpublished broad-discovery run."""

    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class DiscoveryAssetStatus(StrEnum):
    """How much coarse discovery was safely completed for one asset."""

    COMPLETED = "completed"
    DEGRADED = "degraded"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


class DiscoverySection(StrEnum):
    """The four coarse TOEFL sections proposed by discovery evidence."""

    READING = "reading"
    LISTENING = "listening"
    SPEAKING = "speaking"
    WRITING = "writing"


class DiscoverySectionReviewOutcome(StrEnum):
    """The explicit outcome recorded when a reviewer resolves a section."""

    READING = DiscoverySection.READING.value
    LISTENING = DiscoverySection.LISTENING.value
    SPEAKING = DiscoverySection.SPEAKING.value
    WRITING = DiscoverySection.WRITING.value
    AMBIGUOUS = "ambiguous"


class DiscoveryAssignmentStatus(StrEnum):
    """Whether a section is a proposal, unresolved, or conflicting."""

    PROPOSED = "proposed"
    UNASSIGNED = "unassigned"
    CONFLICTING = "conflicting"


class DiscoveryConfidence(StrEnum):
    """Conservative confidence label for a proposed coarse section."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class DiscoveryEvidenceKind(StrEnum):
    """Evidence retained for every coarse discovery assertion or finding."""

    PATH_METADATA = "path_metadata"
    DOCX_TEXT = "docx_text"
    TEXT_TOKEN = "text_token"
    MEDIA_METADATA = "media_metadata"
    SOURCE_METADATA = "source_metadata"
    BOUNDARY_TEXT = "boundary_text"


class DiscoveryBoundaryKind(StrEnum):
    """Coarse, reviewable boundaries rather than Question Occurrences."""

    ITEM = "item"
    STIMULUS = "stimulus"


class DiscoveryFindingCode(StrEnum):
    """Stable finding categories emitted by the broad-discovery pass."""

    UNASSIGNED_SECTION = "unassigned_section"
    CONFLICTING_SECTION = "conflicting_section"
    COARSE_TEXT_UNAVAILABLE = "coarse_text_unavailable"
    EXTRACTION_FAILED = "extraction_failed"
    SOURCE_DIGEST_MISMATCH = "source_digest_mismatch"
    SOURCE_SIZE_MISMATCH = "source_size_mismatch"
    SOURCE_MISSING = "source_missing"
    NO_BOUNDARY_EVIDENCE = "no_boundary_evidence"
    EXTRACTION_LIMIT = "extraction_limit"
    ZIP_STRUCTURE_INVALID = "zip_structure_invalid"


class DiscoveryMetadataFact(ContractModel):
    """A bounded source or media metadata fact, kept separate from text."""

    key: Identifier
    value: ReviewText


class DiscoveryEvidence(ContractModel):
    """One exact, source-bound piece of coarse discovery evidence."""

    evidence_id: Identifier
    snapshot_id: Sha256
    relative_path: RelativePath
    source_package_id: Identifier
    source_sha256: Sha256
    kind: DiscoveryEvidenceKind
    section: DiscoverySection | None = None
    value: ReviewText

    @model_validator(mode="after")
    def validate_evidence(self) -> DiscoveryEvidence:
        _validate_discovery_relative_path(self.relative_path)
        return self


def _validate_discovery_relative_path(value: str) -> str:
    normalized = value.replace("\\", "/")
    if value.startswith(("/", "\\")) or ".." in normalized.split("/"):
        raise ValueError("discovery paths must be source-relative")
    return value


class DiscoverySectionReviewDecision(ContractModel):
    """Append-only human resolution of one coarse discovery section.

    The decision intentionally lives beside, rather than inside, ``DiscoveryRun``.
    A run is a frozen machine-output record; this record is the auditable overlay
    consumed by downstream replay.  ``ambiguous`` is explicit so an absent
    section cannot be mistaken for a reviewer decision.
    """

    decision_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    relative_path: RelativePath
    assigned_section: DiscoverySection | None = None
    ambiguous: bool = False
    reviewer_user_id: Identifier
    trace_id: Identifier
    idempotency_key: Identifier
    occurred_at: datetime
    evidence: tuple[DiscoveryEvidence, ...]
    reason: ReviewText

    @model_validator(mode="before")
    @classmethod
    def normalize_decision_alias(cls, value: object) -> object:
        """Accept the compact importer spelling ``decision=section|ambiguous``."""

        if not isinstance(value, dict) or "decision" not in value:
            # ``model_validate_json`` applies a before-validator to the parsed
            # Python mapping.  Keep its strict tuple/datetime inputs intact by
            # normalizing those values only when this compatibility path is
            # actually used.
            if isinstance(value, dict):
                normalized = dict(value)
                if isinstance(normalized.get("occurred_at"), str):
                    normalized["occurred_at"] = datetime.fromisoformat(
                        normalized["occurred_at"].replace("Z", "+00:00")
                    )
                if isinstance(normalized.get("evidence"), list):
                    normalized["evidence"] = tuple(normalized["evidence"])
                if isinstance(normalized.get("assigned_section"), str):
                    normalized["assigned_section"] = DiscoverySection(
                        normalized["assigned_section"]
                    )
                return normalized
            return value
        normalized = dict(value)
        outcome = normalized.pop("decision")
        if "assigned_section" not in normalized and "ambiguous" not in normalized:
            if outcome == DiscoverySectionReviewOutcome.AMBIGUOUS.value:
                normalized["assigned_section"] = None
                normalized["ambiguous"] = True
            else:
                normalized["assigned_section"] = (
                    DiscoverySection(outcome) if isinstance(outcome, str) else outcome
                )
                normalized["ambiguous"] = False
        if isinstance(normalized.get("occurred_at"), str):
            normalized["occurred_at"] = datetime.fromisoformat(
                normalized["occurred_at"].replace("Z", "+00:00")
            )
        if isinstance(normalized.get("evidence"), list):
            normalized["evidence"] = tuple(normalized["evidence"])
        if isinstance(normalized.get("assigned_section"), str):
            normalized["assigned_section"] = DiscoverySection(normalized["assigned_section"])
        return normalized

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        return _validate_discovery_relative_path(value)

    @field_validator("occurred_at")
    @classmethod
    def validate_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("section review decisions require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_decision(self) -> DiscoverySectionReviewDecision:
        if self.ambiguous is not (self.assigned_section is None):
            raise ValueError("section review decisions require one section or explicit ambiguity")
        if not self.evidence:
            raise ValueError("section review decisions require explicit review evidence")
        if any(
            evidence.snapshot_id != self.snapshot_id or evidence.relative_path != self.relative_path
            for evidence in self.evidence
        ):
            raise ValueError("section review evidence must bind the exact source asset")
        return self

    @property
    def decision(self) -> DiscoverySectionReviewOutcome:
        """Compact wire-format outcome used by review-draft importers."""

        if self.ambiguous:
            return DiscoverySectionReviewOutcome.AMBIGUOUS
        # The invariant above guarantees the section is present.
        assert self.assigned_section is not None
        return DiscoverySectionReviewOutcome(self.assigned_section.value)

    @property
    def is_ambiguous(self) -> bool:
        return self.ambiguous


class CorpusReviewImport(ContractModel):
    """Immutable identity of one imported review draft, without raw draft data."""

    import_id: Identifier
    snapshot_id: Sha256
    idempotency_key: Identifier
    payload_digest: Sha256
    reviewer_user_id: Identifier
    occurred_at: datetime
    decision_ids: tuple[Identifier, ...]

    @field_validator("occurred_at")
    @classmethod
    def validate_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("review imports require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_import(self) -> CorpusReviewImport:
        if not self.decision_ids:
            raise ValueError("review imports require at least one decision")
        if len(set(self.decision_ids)) != len(self.decision_ids):
            raise ValueError("review import decision identities must be unique and ordered")
        return self

    @property
    def ordered_decision_ids(self) -> tuple[str, ...]:
        """Explicitly named alias for downstream replay code."""

        return self.decision_ids


class DiscoveryBoundary(ContractModel):
    """One candidate item/stimulus span with exact source text evidence."""

    boundary_id: Identifier
    kind: DiscoveryBoundaryKind
    ordinal: int = Field(ge=1, strict=True)
    start_offset: int = Field(ge=0, strict=True)
    end_offset: int = Field(gt=0, strict=True)
    label: ReviewText
    evidence: DiscoveryEvidence

    @model_validator(mode="after")
    def validate_span(self) -> DiscoveryBoundary:
        if self.end_offset <= self.start_offset:
            raise ValueError("discovery boundary end must be after its start")
        if self.evidence.kind is not DiscoveryEvidenceKind.BOUNDARY_TEXT:
            raise ValueError("discovery boundaries require boundary text evidence")
        return self


class DiscoveryAssetResult(ContractModel):
    """Unpublished coarse discovery output for one eligible snapshot asset."""

    run_id: Identifier
    snapshot_id: Sha256
    relative_path: RelativePath
    source_package_id: Identifier
    source_sha256: Sha256
    media_type: MediaType
    status: DiscoveryAssetStatus
    assigned_section: DiscoverySection | None = None
    assignment_status: DiscoveryAssignmentStatus
    assignment_confidence: DiscoveryConfidence | None = None
    evidence: tuple[DiscoveryEvidence, ...]
    coarse_text_excerpt: str | None = None
    coarse_text_sha256: Sha256 | None = None
    coarse_text_char_count: int = Field(default=0, ge=0, strict=True)
    media_metadata: tuple[DiscoveryMetadataFact, ...] = ()
    boundaries: tuple[DiscoveryBoundary, ...] = ()

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        return _validate_discovery_relative_path(value)

    @field_validator("coarse_text_excerpt")
    @classmethod
    def validate_excerpt(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 4096:
            raise ValueError("coarse text excerpts are bounded to 4096 characters")
        return value

    @model_validator(mode="after")
    def validate_result(self) -> DiscoveryAssetResult:
        if not self.evidence:
            raise ValueError("discovery results require source-bound evidence")
        evidence_ids = {item.evidence_id for item in self.evidence}
        if len(evidence_ids) != len(self.evidence):
            raise ValueError("discovery evidence identities must be unique")
        if any(
            item.snapshot_id != self.snapshot_id
            or item.relative_path != self.relative_path
            or item.source_package_id != self.source_package_id
            or item.source_sha256 != self.source_sha256
            for item in self.evidence
        ):
            raise ValueError("discovery evidence must bind the result source asset")
        if self.assigned_section is None:
            if self.assignment_status is DiscoveryAssignmentStatus.PROPOSED:
                raise ValueError("proposed discovery assignments require a section")
            if self.assignment_confidence is not None:
                raise ValueError("unassigned discovery results cannot carry confidence")
        elif self.assignment_status is not DiscoveryAssignmentStatus.PROPOSED:
            raise ValueError("only proposed discovery results may carry a section")
        elif self.assignment_confidence is None:
            raise ValueError("proposed discovery assignments require confidence")
        if self.coarse_text_excerpt is None and self.coarse_text_sha256 is not None:
            raise ValueError("a coarse text digest requires a coarse text excerpt")
        if self.coarse_text_excerpt is not None and self.coarse_text_sha256 is None:
            raise ValueError("coarse text excerpts require a coarse text digest")
        if self.coarse_text_excerpt is None and self.coarse_text_char_count != 0:
            raise ValueError("missing coarse text must have zero character count")
        if self.coarse_text_excerpt is not None and self.coarse_text_char_count < len(
            self.coarse_text_excerpt
        ):
            raise ValueError("coarse text character count cannot be shorter than its excerpt")
        boundary_ids = {item.boundary_id for item in self.boundaries}
        if len(boundary_ids) != len(self.boundaries):
            raise ValueError("discovery boundary identities must be unique")
        if any(
            item.evidence.snapshot_id != self.snapshot_id
            or item.evidence.relative_path != self.relative_path
            or item.evidence.source_package_id != self.source_package_id
            or item.evidence.source_sha256 != self.source_sha256
            for item in self.boundaries
        ):
            raise ValueError("discovery boundaries must bind the result source asset")
        return self


class DiscoveryFinding(ContractModel):
    """A reviewer-visible limitation or blocking finding for one asset."""

    finding_id: Identifier
    run_id: Identifier
    snapshot_id: Sha256
    relative_path: RelativePath
    code: DiscoveryFindingCode
    severity: FindingSeverity
    message: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    evidence: tuple[DiscoveryEvidence, ...] = ()

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        return _validate_discovery_relative_path(value)

    @model_validator(mode="after")
    def validate_finding(self) -> DiscoveryFinding:
        evidence_ids = {item.evidence_id for item in self.evidence}
        if len(evidence_ids) != len(self.evidence):
            raise ValueError("discovery finding evidence identities must be unique")
        if any(
            item.snapshot_id != self.snapshot_id or item.relative_path != self.relative_path
            for item in self.evidence
        ):
            raise ValueError("discovery finding evidence must bind the finding asset")
        return self


class DiscoveryRun(ContractModel):
    """Deterministic, unpublished broad-discovery output for one snapshot."""

    run_id: Identifier
    snapshot_id: Sha256
    discovery_version: VersionText
    status: DiscoveryRunStatus
    complete: bool
    eligible_asset_count: int = Field(ge=0, strict=True)
    processed_asset_count: int = Field(ge=0, strict=True)
    results: tuple[DiscoveryAssetResult, ...]
    findings: tuple[DiscoveryFinding, ...] = ()

    @model_validator(mode="after")
    def validate_run(self) -> DiscoveryRun:
        paths = {result.relative_path for result in self.results}
        if len(paths) != len(self.results):
            raise ValueError("discovery results must contain one row per source path")
        if self.processed_asset_count != len(self.results):
            raise ValueError("processed discovery count must match result rows")
        if self.processed_asset_count > self.eligible_asset_count:
            raise ValueError("processed discovery count cannot exceed eligible assets")
        if any(
            result.run_id != self.run_id or result.snapshot_id != self.snapshot_id
            for result in self.results
        ):
            raise ValueError("discovery results must bind their run and snapshot")
        if any(
            finding.run_id != self.run_id or finding.snapshot_id != self.snapshot_id
            for finding in self.findings
        ):
            raise ValueError("discovery findings must bind their run and snapshot")
        if any(finding.relative_path not in paths for finding in self.findings):
            raise ValueError("discovery findings must reference a result asset")
        finding_ids = {finding.finding_id for finding in self.findings}
        if len(finding_ids) != len(self.findings):
            raise ValueError("discovery finding identities must be unique")
        failed = any(result.status is DiscoveryAssetStatus.FAILED for result in self.results)
        should_complete = (
            self.status is DiscoveryRunStatus.COMPLETE
            and self.processed_asset_count == self.eligible_asset_count
            and not failed
        )
        if self.complete != should_complete:
            raise ValueError("discovery completion must match processed and failed results")
        if self.status is DiscoveryRunStatus.FAILED and not failed and self.complete:
            raise ValueError("a failed discovery run cannot be complete")
        return self

    @classmethod
    def create(
        cls,
        *,
        snapshot_id: str,
        eligible_asset_count: int,
        results: tuple[DiscoveryAssetResult, ...],
        findings: tuple[DiscoveryFinding, ...] = (),
        discovery_version: str = DISCOVERY_DERIVATION_VERSION,
    ) -> DiscoveryRun:
        run_id = (
            "discovery-run-"
            + sha256(f"{snapshot_id}\0{discovery_version}".encode()).hexdigest()[:40]
        )
        bound_results = tuple(result.model_copy(update={"run_id": run_id}) for result in results)
        bound_findings = tuple(
            finding.model_copy(update={"run_id": run_id}) for finding in findings
        )
        failed = any(result.status is DiscoveryAssetStatus.FAILED for result in bound_results)
        status = (
            DiscoveryRunStatus.PARTIAL
            if failed or len(bound_results) != eligible_asset_count
            else DiscoveryRunStatus.COMPLETE
        )
        return cls(
            run_id=run_id,
            snapshot_id=snapshot_id,
            discovery_version=discovery_version,
            status=status,
            complete=not failed and len(bound_results) == eligible_asset_count,
            eligible_asset_count=eligible_asset_count,
            processed_asset_count=len(bound_results),
            results=bound_results,
            findings=bound_findings,
        )

    @property
    def counts_by_status(self) -> dict[str, int]:
        counts = Counter(result.status.value for result in self.results)
        return {status.value: counts.get(status.value, 0) for status in DiscoveryAssetStatus}

    @property
    def counts_by_section(self) -> dict[str, int]:
        counts = Counter(
            result.assigned_section.value if result.assigned_section is not None else "unassigned"
            for result in self.results
        )
        return {
            **{section.value: counts.get(section.value, 0) for section in DiscoverySection},
            "unassigned": counts.get("unassigned", 0),
        }

    @property
    def blocking_finding_count(self) -> int:
        return sum(finding.severity is FindingSeverity.BLOCKING for finding in self.findings)

    @property
    def unassigned_count(self) -> int:
        return self.counts_by_section["unassigned"]

    @property
    def asset_paths(self) -> tuple[str, ...]:
        return tuple(result.relative_path for result in self.results)


QUESTION_OCCURRENCE_DERIVATION_VERSION = "slice3.question-occurrences.v1"


class QuestionOccurrenceStatus(StrEnum):
    """A source-bound occurrence remains review-required, never canonical content."""

    REVIEW_REQUIRED = "review_required"


class FeatureAvailability(StrEnum):
    """Explicit availability state for one similarity feature component."""

    AVAILABLE = "available"
    DEGRADED = "degraded"
    MISSING = "missing"


class QuestionFeatureKind(StrEnum):
    """Only original-content evidence may contribute to similarity features."""

    ORIGINAL_CONTENT = "original_content"
    STIMULUS = "stimulus"
    RESPONSE = "response"
    ANSWER = "answer"


class QuestionOccurrenceFindingCode(StrEnum):
    """Blocking or uncertainty findings for Question Occurrence derivation."""

    NO_ACCEPTED_EXAM_OCCURRENCES = "no_accepted_exam_occurrences"
    UNREVIEWED_EXAM_OCCURRENCE_CANDIDATE = "unreviewed_exam_occurrence_candidate"
    AMBIGUOUS_EXAM_OCCURRENCE_CANDIDATE = "ambiguous_exam_occurrence_candidate"
    UNREVIEWED_RAW_DUPLICATE_CANDIDATE = "unreviewed_raw_duplicate_candidate"
    AMBIGUOUS_RAW_DUPLICATE_CANDIDATE = "ambiguous_raw_duplicate_candidate"
    RAW_DUPLICATE_PRIMARY_UNAVAILABLE = "raw_duplicate_primary_unavailable"
    DISCOVERY_RUN_MISMATCH = "discovery_run_mismatch"
    DISCOVERY_ASSET_MISSING = "discovery_asset_missing"
    DISCOVERY_FAILED = "discovery_failed"
    UNASSIGNED_SECTION = "unassigned_section"
    CONFLICTING_SECTION = "conflicting_section"
    NO_ITEM_BOUNDARY = "no_item_boundary"
    SOURCE_DIGEST_MISMATCH = "source_digest_mismatch"
    SOURCE_PACKAGE_MISMATCH = "source_package_mismatch"
    BOUNDARY_INVALID = "boundary_invalid"


class QuestionSourceLocation(ContractModel):
    """Exact source location retained for one observed question boundary."""

    location_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    boundary_id: Identifier
    relative_path: RelativePath
    source_package_id: Identifier
    source_sha256: Sha256
    section: DiscoverySection
    ordinal: int = Field(ge=1, strict=True)
    start_offset: int = Field(ge=0, strict=True)
    end_offset: int = Field(gt=0, strict=True)
    label: ReviewText
    discovery_evidence: tuple[DiscoveryEvidence, ...]

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        if value.startswith(("/", "\\")) or ".." in normalized.split("/"):
            raise ValueError("Question Occurrence source locations must be relative")
        return value

    @model_validator(mode="after")
    def validate_location(self) -> QuestionSourceLocation:
        if self.end_offset <= self.start_offset:
            raise ValueError("Question Occurrence source range must be non-empty")
        if not self.discovery_evidence:
            raise ValueError("Question Occurrence locations require discovery evidence")
        if any(
            evidence.kind is not DiscoveryEvidenceKind.BOUNDARY_TEXT
            for evidence in self.discovery_evidence
        ):
            raise ValueError("Question Occurrence locations require boundary-text evidence")
        if any(
            evidence.snapshot_id != self.snapshot_id
            or evidence.relative_path != self.relative_path
            or evidence.source_package_id != self.source_package_id
            or evidence.source_sha256 != self.source_sha256
            for evidence in self.discovery_evidence
        ):
            raise ValueError("Question Occurrence location evidence must bind its source asset")
        return self


class QuestionFeatureComponent(ContractModel):
    """One versioned similarity component with explicit missing evidence."""

    component_id: Identifier
    kind: QuestionFeatureKind
    availability: FeatureAvailability
    value_sha256: Sha256 | None = None
    text_excerpt: str | None = None
    evidence: tuple[DiscoveryEvidence, ...] = ()
    note: ReviewText

    @field_validator("text_excerpt")
    @classmethod
    def validate_excerpt(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 4096:
            raise ValueError("Question feature excerpts are bounded to 4096 characters")
        return value

    @model_validator(mode="after")
    def validate_component(self) -> QuestionFeatureComponent:
        if self.availability is FeatureAvailability.AVAILABLE:
            if self.value_sha256 is None or not self.text_excerpt:
                raise ValueError("available Question features require exact source text")
        elif self.value_sha256 is not None or self.text_excerpt is not None:
            raise ValueError("missing or degraded Question features cannot claim exact text")
        evidence_ids = {evidence.evidence_id for evidence in self.evidence}
        if len(evidence_ids) != len(self.evidence):
            raise ValueError("Question feature evidence identities must be unique")
        return self


class QuestionOccurrence(ContractModel):
    """One observed original question occurrence, never a synthetic representative."""

    occurrence_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    exam_occurrence_id: Identifier
    source_package_id: Identifier
    source_sha256: Sha256
    section: DiscoverySection
    source_location: QuestionSourceLocation
    features: tuple[QuestionFeatureComponent, ...]
    derivation_version: VersionText
    # Nullable for pre-review derivations; when present it is the immutable
    # section-review audit row used to reconstruct the applied assignment.
    section_review_decision_id: Identifier | None = None
    # Accepted Exam Occurrence decisions are kept as an explicit audit link
    # when a downstream derivation has that context available.
    occurrence_review_decision_id: Identifier | None = None
    status: QuestionOccurrenceStatus = QuestionOccurrenceStatus.REVIEW_REQUIRED

    @model_validator(mode="after")
    def validate_occurrence(self) -> QuestionOccurrence:
        location = self.source_location
        if (
            location.snapshot_id != self.snapshot_id
            or location.discovery_run_id != self.discovery_run_id
            or location.source_package_id != self.source_package_id
            or location.source_sha256 != self.source_sha256
            or location.section is not self.section
        ):
            raise ValueError("Question Occurrence source location does not match its identity")
        expected_kinds = set(QuestionFeatureKind)
        actual_kinds = {feature.kind for feature in self.features}
        if actual_kinds != expected_kinds or len(actual_kinds) != len(self.features):
            raise ValueError("Question Occurrences require one explicit component per feature kind")
        if len({feature.component_id for feature in self.features}) != len(self.features):
            raise ValueError("Question feature component identities must be unique")
        if any(
            evidence.snapshot_id != self.snapshot_id
            or evidence.relative_path != location.relative_path
            or evidence.source_package_id != self.source_package_id
            or evidence.source_sha256 != self.source_sha256
            for feature in self.features
            for evidence in feature.evidence
        ):
            raise ValueError("Question feature evidence must bind its source occurrence")
        return self

    @property
    def source_path(self) -> str:
        return self.source_location.relative_path


class QuestionOccurrenceFinding(ContractModel):
    """A visible blocker explaining why an original occurrence was not materialized."""

    finding_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    code: QuestionOccurrenceFindingCode
    severity: FindingSeverity
    message: ReviewText
    exam_occurrence_id: Identifier | None = None
    exam_occurrence_candidate_id: Identifier | None = None
    raw_duplicate_candidate_id: Identifier | None = None
    relative_path: RelativePath | None = None
    source_evidence: tuple[SourceAssetEvidence, ...] = ()
    discovery_evidence: tuple[DiscoveryEvidence, ...] = ()

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str | None) -> str | None:
        if value is not None:
            normalized = value.replace("\\", "/")
            if value.startswith(("/", "\\")) or ".." in normalized.split("/"):
                raise ValueError("Question Occurrence finding paths must be relative")
        return value

    @model_validator(mode="after")
    def validate_finding(self) -> QuestionOccurrenceFinding:
        if (
            not self.exam_occurrence_id
            and not self.exam_occurrence_candidate_id
            and not self.raw_duplicate_candidate_id
            and not self.relative_path
            and self.code is not QuestionOccurrenceFindingCode.NO_ACCEPTED_EXAM_OCCURRENCES
        ):
            raise ValueError("Question Occurrence findings require a reviewable subject")
        if any(evidence.snapshot_id != self.snapshot_id for evidence in self.source_evidence):
            raise ValueError("Question Occurrence source evidence must bind its snapshot")
        if any(
            evidence.snapshot_id != self.snapshot_id
            or (self.relative_path is not None and evidence.relative_path != self.relative_path)
            for evidence in self.discovery_evidence
        ):
            raise ValueError("Question Occurrence discovery evidence must bind its finding")
        return self


class QuestionOccurrenceDerivation(ContractModel):
    """Deterministic Question Occurrences and blocked candidates from one discovery run."""

    derivation_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    derivation_version: VersionText
    complete: bool
    accepted_exam_occurrence_count: int = Field(ge=0, strict=True)
    blocked_candidate_count: int = Field(ge=0, strict=True)
    occurrences: tuple[QuestionOccurrence, ...]
    findings: tuple[QuestionOccurrenceFinding, ...] = ()

    @model_validator(mode="after")
    def validate_derivation(self) -> QuestionOccurrenceDerivation:
        if any(
            occurrence.snapshot_id != self.snapshot_id
            or occurrence.discovery_run_id != self.discovery_run_id
            or occurrence.derivation_version != self.derivation_version
            for occurrence in self.occurrences
        ):
            raise ValueError("Question Occurrences must bind one discovery derivation")
        if any(
            finding.snapshot_id != self.snapshot_id
            or finding.discovery_run_id != self.discovery_run_id
            for finding in self.findings
        ):
            raise ValueError("Question Occurrence findings must bind one discovery derivation")
        occurrence_ids = {occurrence.occurrence_id for occurrence in self.occurrences}
        if len(occurrence_ids) != len(self.occurrences):
            raise ValueError("Question Occurrence identities must be unique")
        finding_ids = {finding.finding_id for finding in self.findings}
        if len(finding_ids) != len(self.findings):
            raise ValueError("Question Occurrence finding identities must be unique")
        if self.complete and self.findings:
            raise ValueError("a complete Question Occurrence derivation cannot have blockers")
        return self

    @classmethod
    def create(
        cls,
        *,
        snapshot_id: str,
        discovery_run_id: str,
        derivation_version: str = QUESTION_OCCURRENCE_DERIVATION_VERSION,
        accepted_exam_occurrence_count: int,
        blocked_candidate_count: int,
        occurrences: tuple[QuestionOccurrence, ...],
        findings: tuple[QuestionOccurrenceFinding, ...] = (),
    ) -> QuestionOccurrenceDerivation:
        # Derivation identity includes immutable review links and blocker
        # identities, not just the source run.  This allows a post-review
        # replay to coexist with its pre-review derivation in the same store.
        review_identity = {
            "occurrences": [
                {
                    "occurrence_id": occurrence.occurrence_id,
                    "exam_occurrence_id": occurrence.exam_occurrence_id,
                    "occurrence_review_decision_id": occurrence.occurrence_review_decision_id,
                    "section_review_decision_id": occurrence.section_review_decision_id,
                    "section": occurrence.section.value,
                }
                for occurrence in sorted(occurrences, key=lambda value: value.occurrence_id)
            ],
            "findings": [
                {
                    "finding_id": finding.finding_id,
                    "code": finding.code.value,
                    "exam_occurrence_id": finding.exam_occurrence_id,
                    "exam_occurrence_candidate_id": finding.exam_occurrence_candidate_id,
                    "raw_duplicate_candidate_id": finding.raw_duplicate_candidate_id,
                    "relative_path": finding.relative_path,
                }
                for finding in sorted(findings, key=lambda value: value.finding_id)
            ],
            "accepted_exam_occurrence_count": accepted_exam_occurrence_count,
            "blocked_candidate_count": blocked_candidate_count,
        }
        derivation_id = (
            "question-derivation-"
            + sha256(
                (
                    f"{snapshot_id}\0{discovery_run_id}\0{derivation_version}\0"
                    + json.dumps(
                        review_identity,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                ).encode()
            ).hexdigest()[:40]
        )
        bound_occurrences = tuple(occurrences)
        bound_findings = tuple(findings)
        return cls(
            derivation_id=derivation_id,
            snapshot_id=snapshot_id,
            discovery_run_id=discovery_run_id,
            derivation_version=derivation_version,
            complete=not bound_findings,
            accepted_exam_occurrence_count=accepted_exam_occurrence_count,
            blocked_candidate_count=blocked_candidate_count,
            occurrences=bound_occurrences,
            findings=bound_findings,
        )

    @property
    def question_occurrence_count(self) -> int:
        return len(self.occurrences)

    @property
    def blocked_count(self) -> int:
        return len(self.findings)

    @property
    def feature_component_count(self) -> int:
        return sum(len(occurrence.features) for occurrence in self.occurrences)


QuestionOccurrenceSet = QuestionOccurrenceDerivation


VECTOR_PROJECTION_VERSION = "slice3.vector-projection.v1"
VECTOR_PROJECTION_DIMENSION = 16
QUESTION_CLUSTERING_VERSION = "slice3.question-clustering.v1"
QUESTION_CLUSTER_SIMILARITY_THRESHOLD = 0.8
BLUEPRINT_SCHEMA_VERSION = "slice3.corpus-blueprint.v1"
BLUEPRINT_POLICY_VERSION = "slice3.coverage-policy.v1"
BLUEPRINT_REQUIRED_COVERAGE = 0.8


class ContentScopeKind(StrEnum):
    """Explicit effective content scopes carried by every vector record."""

    PUBLIC = "public"
    INSTITUTION_PRIVATE = "institution_private"


class ProjectionScope(ContractModel):
    """A public scope or one exact Institution-private scope."""

    kind: ContentScopeKind
    institution_id: Identifier | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> ProjectionScope:
        if self.kind is ContentScopeKind.PUBLIC and self.institution_id is not None:
            raise ValueError("public scope cannot have an institution owner")
        if self.kind is ContentScopeKind.INSTITUTION_PRIVATE and self.institution_id is None:
            raise ValueError("institution-private scope requires an institution owner")
        return self

    @property
    def key(self) -> str:
        return (
            "public"
            if self.kind is ContentScopeKind.PUBLIC
            else f"institution:{self.institution_id}"
        )

    @property
    def is_private(self) -> bool:
        return self.kind is ContentScopeKind.INSTITUTION_PRIVATE


class ProjectionAccessMode(StrEnum):
    """Explicit caller modes for institution-facing and platform-internal reads."""

    INSTITUTION = "institution"
    PLATFORM_INTERNAL = "platform_internal"


class VectorProjectionAccessContext(ContractModel):
    """Auditable access context required before any projection read."""

    mode: ProjectionAccessMode
    actor_user_id: Identifier
    institution_id: Identifier | None = None
    trace_id: Identifier
    purpose: ReviewText

    @model_validator(mode="after")
    def validate_context(self) -> VectorProjectionAccessContext:
        if self.mode is ProjectionAccessMode.INSTITUTION and self.institution_id is None:
            raise ValueError("institution vector access requires an institution id")
        return self


class VectorProjectionFeatureDigest(ContractModel):
    """Availability and exact digest metadata copied from one Question Occurrence feature."""

    kind: QuestionFeatureKind
    availability: FeatureAvailability
    value_sha256: Sha256 | None = None
    included: bool

    @model_validator(mode="after")
    def validate_feature_digest(self) -> VectorProjectionFeatureDigest:
        if self.availability is FeatureAvailability.AVAILABLE:
            if self.value_sha256 is None or not self.included:
                raise ValueError("available vector features require an included exact digest")
        elif self.included or self.value_sha256 is not None:
            raise ValueError("missing vector features cannot be included or claim a digest")
        return self


class VectorProjectionInput(ContractModel):
    """One authoritative Question Occurrence plus an explicit effective scope."""

    occurrence: QuestionOccurrence
    scope: ProjectionScope


class VectorProjectionRecord(ContractModel):
    """Disposable vector row retaining canonical and source-bound identity facts."""

    projection_record_id: Identifier
    occurrence_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    derivation_version: VersionText
    canonical_version: VersionText
    section: DiscoverySection
    scope: ProjectionScope
    institution_id: Identifier | None = None
    source_package_id: Identifier
    source_relative_path: RelativePath
    source_sha256: Sha256
    feature_digests: tuple[VectorProjectionFeatureDigest, ...]
    values: tuple[float, ...]

    @field_validator("values")
    @classmethod
    def validate_values(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        import math

        if len(value) != VECTOR_PROJECTION_DIMENSION:
            raise ValueError("vector projection values have an unexpected dimension")
        if any(not math.isfinite(item) for item in value):
            raise ValueError("vector projection values must be finite")
        return value

    @model_validator(mode="after")
    def validate_record(self) -> VectorProjectionRecord:
        if self.canonical_version != self.derivation_version:
            raise ValueError("vector canonical version must bind the occurrence derivation")
        if self.institution_id != self.scope.institution_id:
            raise ValueError("vector record institution owner does not match its scope")
        expected_kinds = set(QuestionFeatureKind)
        actual_kinds = {feature.kind for feature in self.feature_digests}
        if actual_kinds != expected_kinds or len(actual_kinds) != len(self.feature_digests):
            raise ValueError("vector records require one digest state per source feature kind")
        return self

    @property
    def effective_content_scope(self) -> str:
        return self.scope.key


class VectorProjectionMatch(ContractModel):
    """One deterministic similarity result over a visible projection scope."""

    record: VectorProjectionRecord
    score: float


class VectorProjectionAuditEvent(ContractModel):
    """Non-content access trace for a projection read or rebuild."""

    event_id: Identifier
    action: Identifier
    mode: ProjectionAccessMode
    actor_user_id: Identifier
    institution_id: Identifier | None = None
    trace_id: Identifier
    purpose: ReviewText
    visible_scopes: tuple[str, ...]


class VectorProjectionStatus(StrEnum):
    """Observable lifecycle of the disposable projection generation."""

    READY = "ready"
    EMPTY = "empty"
    DROPPED = "dropped"


class VectorProjectionRebuildResult(ContractModel):
    """Evidence returned after an atomic projection generation swap."""

    generation_id: Identifier
    status: VectorProjectionStatus
    source_digest: Sha256
    source_digest_before: Sha256 | None = None
    canonical_occurrence_count: int = Field(ge=0, strict=True)
    projection_record_count: int = Field(ge=0, strict=True)
    missing_feature_count: int = Field(ge=0, strict=True)


class QuestionClusterCandidateStatus(StrEnum):
    """A same-original proposal remains unresolved until human review."""

    REVIEW_REQUIRED = "review_required"


class QuestionClusterFeatureReason(ContractModel):
    """One feature-by-feature reason retained beside a candidate comparison."""

    kind: QuestionFeatureKind
    left_availability: FeatureAvailability
    right_availability: FeatureAvailability
    left_value_sha256: Sha256 | None = None
    right_value_sha256: Sha256 | None = None
    supports_membership: bool
    reason: ReviewText


class QuestionClusterOccurrenceEvidence(ContractModel):
    """Source-bound evidence for one side of a candidate comparison."""

    occurrence_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    derivation_version: VersionText
    canonical_version: VersionText
    section: DiscoverySection
    source_package_id: Identifier
    source_relative_path: RelativePath
    source_sha256: Sha256
    source_location: QuestionSourceLocation
    projection_record_id: Identifier
    scope: ProjectionScope
    feature_digests: tuple[VectorProjectionFeatureDigest, ...]

    @model_validator(mode="after")
    def validate_evidence(self) -> QuestionClusterOccurrenceEvidence:
        location = self.source_location
        if (
            location.snapshot_id != self.snapshot_id
            or location.discovery_run_id != self.discovery_run_id
            or location.relative_path != self.source_relative_path
            or location.source_package_id != self.source_package_id
            or location.source_sha256 != self.source_sha256
            or location.section is not self.section
        ):
            raise ValueError("cluster evidence must bind its source location")
        expected_kinds = set(QuestionFeatureKind)
        actual_kinds = {feature.kind for feature in self.feature_digests}
        if actual_kinds != expected_kinds or len(actual_kinds) != len(self.feature_digests):
            raise ValueError("cluster evidence requires one digest per source feature kind")
        return self


class QuestionClusterPairEvidence(ContractModel):
    """One qualifying edge retained inside a multi-occurrence proposal."""

    left_occurrence_id: Identifier
    right_occurrence_id: Identifier
    similarity_score: float = Field(ge=-1.0, le=1.0)
    confidence: DiscoveryConfidence
    feature_reasons: tuple[QuestionClusterFeatureReason, ...]
    missing_feature_kinds: tuple[QuestionFeatureKind, ...] = ()

    @model_validator(mode="after")
    def validate_pair(self) -> QuestionClusterPairEvidence:
        import math

        if self.left_occurrence_id >= self.right_occurrence_id:
            raise ValueError("cluster pair evidence must use canonical distinct identities")
        if not math.isfinite(self.similarity_score):
            raise ValueError("cluster pair similarity scores must be finite")
        expected_kinds = tuple(QuestionFeatureKind)
        if tuple(reason.kind for reason in self.feature_reasons) != expected_kinds:
            raise ValueError("cluster pair evidence requires every ordered feature reason")
        expected_missing_order = tuple(
            kind for kind in QuestionFeatureKind if kind in self.missing_feature_kinds
        )
        if expected_missing_order != tuple(self.missing_feature_kinds):
            raise ValueError("cluster pair missing features must be canonically ordered")
        return self


class QuestionClusterCandidate(ContractModel):
    """A deterministic connected-component proposal requiring human review."""

    candidate_id: Identifier
    snapshot_id: Sha256
    clustering_version: VersionText
    projection_source_digest: Sha256
    discovery_run_id: Identifier
    derivation_version: VersionText
    canonical_version: VersionText
    section: DiscoverySection
    scope: ProjectionScope
    left: QuestionClusterOccurrenceEvidence
    right: QuestionClusterOccurrenceEvidence
    additional_members: tuple[QuestionClusterOccurrenceEvidence, ...] = ()
    similarity_score: float = Field(ge=-1.0, le=1.0)
    confidence: DiscoveryConfidence
    feature_reasons: tuple[QuestionClusterFeatureReason, ...]
    missing_feature_kinds: tuple[QuestionFeatureKind, ...] = ()
    pair_evidence: tuple[QuestionClusterPairEvidence, ...]
    status: QuestionClusterCandidateStatus = QuestionClusterCandidateStatus.REVIEW_REQUIRED
    similarity_threshold: float = Field(
        default=QUESTION_CLUSTER_SIMILARITY_THRESHOLD,
        ge=0.0,
        le=1.0,
    )

    @field_validator("similarity_score")
    @classmethod
    def validate_score(cls, value: float) -> float:
        import math

        if not math.isfinite(value):
            raise ValueError("cluster similarity scores must be finite")
        return value

    @model_validator(mode="after")
    def validate_candidate(self) -> QuestionClusterCandidate:
        import math

        if not math.isfinite(self.similarity_threshold):
            raise ValueError("cluster similarity thresholds must be finite")
        evidence = self.source_evidence
        occurrence_ids = self.occurrence_ids
        if len(occurrence_ids) < 2 or len(set(occurrence_ids)) != len(occurrence_ids):
            raise ValueError("cluster candidates require unique original occurrences")
        if occurrence_ids != tuple(sorted(occurrence_ids)):
            raise ValueError("cluster candidate members must be canonically ordered")
        if any(
            item.snapshot_id != self.snapshot_id
            or item.section is not self.section
            or item.scope.key != self.scope.key
            or item.discovery_run_id != self.discovery_run_id
            or item.derivation_version != self.derivation_version
            or item.canonical_version != self.canonical_version
            for item in evidence
        ):
            raise ValueError("cluster candidate members must share immutable clustering facts")
        expected_kinds = tuple(QuestionFeatureKind)
        actual_kinds = tuple(reason.kind for reason in self.feature_reasons)
        if actual_kinds != expected_kinds:
            raise ValueError("cluster candidates require ordered reasons for every feature kind")
        expected_missing_order = tuple(
            kind for kind in QuestionFeatureKind if kind in self.missing_feature_kinds
        )
        if expected_missing_order != tuple(self.missing_feature_kinds):
            raise ValueError("cluster missing feature kinds must be canonically ordered")
        if not self.pair_evidence:
            raise ValueError("cluster candidates require qualifying pair evidence")
        pair_keys = tuple(
            (pair.left_occurrence_id, pair.right_occurrence_id) for pair in self.pair_evidence
        )
        if pair_keys != tuple(sorted(set(pair_keys))):
            raise ValueError("cluster pair evidence must be unique and canonically ordered")
        if any(not set(pair) <= set(occurrence_ids) for pair in pair_keys):
            raise ValueError("cluster pair evidence must reference candidate members")
        representative = self.pair_evidence[0]
        if (
            (self.left.occurrence_id, self.right.occurrence_id)
            != (representative.left_occurrence_id, representative.right_occurrence_id)
            or self.similarity_score != representative.similarity_score
            or self.confidence is not representative.confidence
            or self.feature_reasons != representative.feature_reasons
            or self.missing_feature_kinds != representative.missing_feature_kinds
        ):
            raise ValueError("cluster candidate summary must bind its first pair evidence")
        connected = {occurrence_ids[0]}
        while True:
            expanded = connected | {
                right if left in connected else left
                for left, right in pair_keys
                if left in connected or right in connected
            }
            if expanded == connected:
                break
            connected = expanded
        if connected != set(occurrence_ids):
            raise ValueError("cluster pair evidence must connect every proposed member")
        return self

    @property
    def occurrence_ids(self) -> tuple[str, ...]:
        return tuple(item.occurrence_id for item in self.source_evidence)

    @property
    def source_evidence(self) -> tuple[QuestionClusterOccurrenceEvidence, ...]:
        return tuple(
            sorted(
                (self.left, self.right, *self.additional_members),
                key=lambda item: item.occurrence_id,
            )
        )

    @property
    def similarity_reasons(self) -> tuple[QuestionClusterFeatureReason, ...]:
        return self.feature_reasons


class QuestionClusterCandidateSet(ContractModel):
    """All disjoint same-scope component proposals from one deterministic run."""

    candidate_set_id: Identifier
    snapshot_id: Sha256
    clustering_version: VersionText
    projection_source_digest: Sha256
    visible_scopes: tuple[str, ...]
    visible_occurrence_ids: tuple[Identifier, ...]
    candidates: tuple[QuestionClusterCandidate, ...]
    upstream_blocker_count: int = Field(default=0, ge=0, strict=True)
    similarity_threshold: float = Field(
        default=QUESTION_CLUSTER_SIMILARITY_THRESHOLD,
        ge=0.0,
        le=1.0,
    )

    @model_validator(mode="after")
    def validate_set(self) -> QuestionClusterCandidateSet:
        import math

        if not math.isfinite(self.similarity_threshold):
            raise ValueError("cluster similarity thresholds must be finite")
        if len(set(self.visible_scopes)) != len(self.visible_scopes):
            raise ValueError("cluster visible scopes must be unique")
        if tuple(sorted(self.visible_scopes)) != self.visible_scopes:
            raise ValueError("cluster visible scopes must be canonically ordered")
        if len(set(self.visible_occurrence_ids)) != len(self.visible_occurrence_ids):
            raise ValueError("cluster visible occurrence identities must be unique")
        candidate_ids = {candidate.candidate_id for candidate in self.candidates}
        if len(candidate_ids) != len(self.candidates):
            raise ValueError("cluster candidate identities must be unique")
        visible_ids = set(self.visible_occurrence_ids)
        proposed_ids: set[str] = set()
        for candidate in self.candidates:
            if (
                candidate.snapshot_id != self.snapshot_id
                or candidate.clustering_version != self.clustering_version
                or candidate.projection_source_digest != self.projection_source_digest
                or candidate.similarity_threshold != self.similarity_threshold
                or candidate.scope.key not in self.visible_scopes
                or not set(candidate.occurrence_ids) <= visible_ids
            ):
                raise ValueError("cluster candidate does not bind its candidate set")
            overlap = proposed_ids.intersection(candidate.occurrence_ids)
            if overlap:
                raise ValueError("cluster candidates in one set must not overlap")
            proposed_ids.update(candidate.occurrence_ids)
        return self

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)


class QuestionClusterReviewDecision(ContractModel):
    """Append-only human decision over one immutable cluster candidate."""

    decision_id: Identifier
    snapshot_id: Sha256
    clustering_version: VersionText
    candidate_id: Identifier
    section: DiscoverySection
    scope: ProjectionScope
    decision: ReviewDecisionValue
    reviewer_user_id: Identifier
    trace_id: Identifier
    idempotency_key: Identifier
    occurred_at: datetime
    evidence: tuple[QuestionClusterOccurrenceEvidence, ...]
    reason: ReviewText

    @field_validator("occurred_at")
    @classmethod
    def validate_occurred_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("cluster review decisions require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_decision(self) -> QuestionClusterReviewDecision:
        if len(self.evidence) < 2:
            raise ValueError("cluster review decisions require every proposed member")
        if len({item.occurrence_id for item in self.evidence}) != len(self.evidence):
            raise ValueError("cluster review evidence occurrence identities must be unique")
        if any(
            item.snapshot_id != self.snapshot_id
            or item.section is not self.section
            or item.scope.key != self.scope.key
            for item in self.evidence
        ):
            raise ValueError("cluster review evidence must bind its decision")
        return self


class QuestionCluster(ContractModel):
    """An accepted pair cluster with no synthetic representative occurrence."""

    cluster_id: Identifier
    snapshot_id: Sha256
    clustering_version: VersionText
    canonical_version: VersionText
    discovery_run_id: Identifier
    derivation_version: VersionText
    section: DiscoverySection
    scope: ProjectionScope
    origin_candidate_id: Identifier
    accepted_decision_id: Identifier
    reviewer_user_id: Identifier
    accepted_at: datetime
    member_occurrence_ids: tuple[Identifier, ...]
    member_evidence: tuple[QuestionClusterOccurrenceEvidence, ...]

    @field_validator("accepted_at")
    @classmethod
    def validate_accepted_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("accepted clusters require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_cluster(self) -> QuestionCluster:
        if len(self.member_occurrence_ids) < 2:
            raise ValueError("accepted clusters require at least two original occurrences")
        if len(set(self.member_occurrence_ids)) != len(self.member_occurrence_ids):
            raise ValueError("accepted cluster members must be unique")
        if {item.occurrence_id for item in self.member_evidence} != set(self.member_occurrence_ids):
            raise ValueError("accepted cluster members require exact source evidence")
        if any(
            item.snapshot_id != self.snapshot_id
            or item.discovery_run_id != self.discovery_run_id
            or item.derivation_version != self.derivation_version
            or item.section is not self.section
            or item.scope.key != self.scope.key
            or item.canonical_version != self.canonical_version
            for item in self.member_evidence
        ):
            raise ValueError("accepted cluster members must share scope and section")
        return self


class QuestionClusterMembership(ContractModel):
    """One primary, source-bound membership in an accepted Question Cluster."""

    membership_id: Identifier
    cluster_id: Identifier
    occurrence_id: Identifier
    snapshot_id: Sha256
    clustering_version: VersionText
    canonical_version: VersionText
    discovery_run_id: Identifier
    derivation_version: VersionText
    section: DiscoverySection
    scope: ProjectionScope
    source_package_id: Identifier
    source_relative_path: RelativePath
    source_sha256: Sha256
    source_location: QuestionSourceLocation
    decision_id: Identifier
    reviewer_user_id: Identifier
    accepted_at: datetime
    primary: Literal[True] = True

    @field_validator("accepted_at")
    @classmethod
    def validate_accepted_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("cluster memberships require an explicit UTC timestamp")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_membership(self) -> QuestionClusterMembership:
        location = self.source_location
        if (
            location.snapshot_id != self.snapshot_id
            or location.discovery_run_id != self.discovery_run_id
            or location.relative_path != self.source_relative_path
            or location.source_package_id != self.source_package_id
            or location.source_sha256 != self.source_sha256
            or location.section is not self.section
            or self.canonical_version != self.derivation_version
        ):
            raise ValueError("cluster membership must preserve exact source location")
        return self


class CorpusReviewBatchResult(ContractModel):
    """Facts returned after one mixed review-decision transaction."""

    snapshot_id: Sha256
    recorded_count: int = Field(ge=0, strict=True)
    replayed_count: int = Field(ge=0, strict=True)
    decision_ids: tuple[Identifier, ...]
    occurrence_decisions: tuple[OccurrenceReviewDecision, ...] = ()
    section_decisions: tuple[DiscoverySectionReviewDecision, ...] = ()
    cluster_decisions: tuple[QuestionClusterReviewDecision, ...] = ()
    accepted_occurrences: tuple[ExamOccurrence, ...] = ()
    accepted_duplicate_groups: tuple[RawDuplicateGroup, ...] = ()
    accepted_clusters: tuple[QuestionCluster, ...] = ()
    accepted_memberships: tuple[QuestionClusterMembership, ...] = ()
    review_import: CorpusReviewImport | None = None

    @model_validator(mode="after")
    def validate_result(self) -> CorpusReviewBatchResult:
        all_decisions: tuple[
            OccurrenceReviewDecision
            | DiscoverySectionReviewDecision
            | QuestionClusterReviewDecision,
            ...,
        ] = (
            *self.occurrence_decisions,
            *self.section_decisions,
            *self.cluster_decisions,
        )
        expected_ids = tuple(decision.decision_id for decision in all_decisions)
        if self.review_import is None and self.decision_ids != expected_ids:
            raise ValueError("review batch decision identities must preserve input order")
        if self.review_import is not None and set(self.decision_ids) != set(expected_ids):
            raise ValueError("review batch decision identities must cover every decision")
        if len(set(self.decision_ids)) != len(self.decision_ids):
            raise ValueError("review batch decision identities must be unique")
        if self.recorded_count + self.replayed_count != len(self.decision_ids):
            raise ValueError("review batch counts must cover every decision")
        if self.review_import is not None:
            if self.review_import.snapshot_id != self.snapshot_id:
                raise ValueError("review import must bind the batch snapshot")
            if self.review_import.decision_ids != self.decision_ids:
                raise ValueError("review import must preserve the batch decision order")
        if any(item.snapshot_id != self.snapshot_id for item in self.accepted_occurrences):
            raise ValueError("accepted occurrence facts must bind the batch snapshot")
        if any(item.snapshot_id != self.snapshot_id for item in self.accepted_duplicate_groups):
            raise ValueError("accepted duplicate facts must bind the batch snapshot")
        if any(item.snapshot_id != self.snapshot_id for item in self.accepted_clusters):
            raise ValueError("accepted cluster facts must bind the batch snapshot")
        return self

    @property
    def occurrences(self) -> tuple[ExamOccurrence, ...]:
        return self.accepted_occurrences

    @property
    def raw_duplicate_groups(self) -> tuple[RawDuplicateGroup, ...]:
        return self.accepted_duplicate_groups

    @property
    def clusters(self) -> tuple[QuestionCluster, ...]:
        return self.accepted_clusters

    @property
    def memberships(self) -> tuple[QuestionClusterMembership, ...]:
        return self.accepted_memberships


class BlueprintBlockerCode(StrEnum):
    """Stable reasons that keep a derived Blueprint review-blocked."""

    UNASSIGNED_OCCURRENCES = "unassigned_occurrences"
    UPSTREAM_BLOCKERS = "upstream_blockers"
    DERIVATION_INCOMPLETE = "derivation_incomplete"
    MISSING_PRIMARY_MEMBERSHIP = "missing_primary_membership"
    MISSING_DECISION_EVIDENCE = "missing_decision_evidence"
    COVERAGE_BELOW_TARGET = "coverage_below_target"


class BlueprintSectionInput(ContractModel):
    """Explicit section denominator facts supplied to Blueprint derivation.

    ``valid_occurrence_count`` is checked against the visible Question
    Occurrences.  Unresolved findings with a reliable section are supplied
    separately and stay in that section's denominator.  Findings without a
    reliable section belong to the global Blueprint input instead.
    """

    section: DiscoverySection
    unresolved_occurrence_count: int = Field(default=0, ge=0, strict=True)
    valid_occurrence_count: int | None = Field(default=None, ge=0, strict=True)


class BlueprintRankedCluster(ContractModel):
    """One deterministic reviewed cluster ranking and selection decision."""

    blueprint_id: Identifier
    snapshot_id: Sha256
    clustering_version: VersionText
    policy_version: VersionText
    discovery_run_id: Identifier
    derivation_version: VersionText
    canonical_version: VersionText
    section: DiscoverySection
    scope: ProjectionScope
    cluster_id: Identifier
    rank: int = Field(ge=1, strict=True)
    frequency: int = Field(gt=0, strict=True)
    selected: bool
    member_occurrence_ids: tuple[Identifier, ...]
    member_source_paths: tuple[RelativePath, ...]
    member_source_sha256s: tuple[Sha256, ...]
    accepted_decision_id: Identifier
    accepted_decision_evidence_digest: Sha256

    @model_validator(mode="after")
    def validate_ranked_cluster(self) -> BlueprintRankedCluster:
        if len(self.member_occurrence_ids) != self.frequency:
            raise ValueError("Blueprint cluster frequency must equal original occurrence count")
        if len(self.member_source_paths) != self.frequency:
            raise ValueError("Blueprint cluster source paths must retain every occurrence")
        if len(self.member_source_sha256s) != self.frequency:
            raise ValueError("Blueprint cluster source digests must retain every occurrence")
        if len(set(self.member_occurrence_ids)) != self.frequency:
            raise ValueError("Blueprint cluster occurrences must be unique")
        return self


class BlueprintSectionCoverage(ContractModel):
    """Planned and publication-ready coverage for one TOEFL section."""

    section: DiscoverySection
    valid_occurrence_count: int = Field(ge=0, strict=True)
    unresolved_occurrence_count: int = Field(ge=0, strict=True)
    denominator: int = Field(ge=0, strict=True)
    planned_occurrence_count: int = Field(ge=0, strict=True)
    planned_coverage: float = Field(ge=0.0, le=1.0)
    publication_ready_occurrence_count: int = Field(ge=0, strict=True)
    publication_ready_coverage: float = Field(ge=0.0, le=1.0)
    required_coverage: float = Field(ge=0.0, le=1.0)
    selected_cluster_ids: tuple[Identifier, ...]
    blocker_codes: tuple[BlueprintBlockerCode, ...] = ()
    coverage_met: bool

    @model_validator(mode="after")
    def validate_section_coverage(self) -> BlueprintSectionCoverage:
        if self.denominator != self.valid_occurrence_count + self.unresolved_occurrence_count:
            raise ValueError("section denominator must include valid and unresolved occurrences")
        if self.planned_occurrence_count > self.denominator:
            raise ValueError("planned occurrences cannot exceed the section denominator")
        if self.publication_ready_occurrence_count > self.planned_occurrence_count:
            raise ValueError("publication-ready occurrences cannot exceed planned occurrences")
        if self.denominator == 0:
            if self.planned_coverage != 0.0 or self.publication_ready_coverage != 0.0:
                raise ValueError("empty sections have zero coverage")
            if self.coverage_met:
                raise ValueError("an empty section cannot satisfy coverage")
        else:
            expected_planned = self.planned_occurrence_count / self.denominator
            expected_publication = self.publication_ready_occurrence_count / self.denominator
            if self.planned_coverage != expected_planned:
                raise ValueError("planned coverage must be derived from exact counts")
            if self.publication_ready_coverage != expected_publication:
                raise ValueError("publication-ready coverage must be derived from exact counts")
            if self.coverage_met != (self.planned_coverage >= self.required_coverage):
                raise ValueError("section coverage status must match its required threshold")
        return self


class CoverageReport(ContractModel):
    """Immutable, reproducible per-section coverage evidence."""

    report_id: Identifier
    blueprint_id: Identifier
    snapshot_id: Sha256
    discovery_run_id: Identifier
    derivation_version: VersionText
    canonical_version: VersionText
    clustering_version: VersionText
    policy_version: VersionText
    scope: ProjectionScope
    source_digest: Sha256
    sections: tuple[BlueprintSectionCoverage, ...]
    unassigned_occurrence_count: int = Field(ge=0, strict=True)
    upstream_blocker_count: int = Field(ge=0, strict=True)
    blocker_codes: tuple[BlueprintBlockerCode, ...] = ()
    complete: bool
    planned: bool = True
    publication_ready: bool = False

    @model_validator(mode="after")
    def validate_report(self) -> CoverageReport:
        expected_sections = tuple(DiscoverySection)
        actual_sections = tuple(section.section for section in self.sections)
        if actual_sections != expected_sections:
            raise ValueError("coverage reports require exactly four canonically ordered sections")
        if self.publication_ready:
            raise ValueError("Slice 3 coverage reports cannot claim publication readiness")
        return self


class CorpusDerivedBlueprint(ContractModel):
    """Versioned, review-only scope derived from accepted cluster memberships."""

    blueprint_id: Identifier
    schema_version: VersionText
    snapshot_id: Sha256
    discovery_run_id: Identifier
    derivation_id: Identifier
    candidate_set_id: Identifier
    derivation_version: VersionText
    canonical_version: VersionText
    clustering_version: VersionText
    policy_version: VersionText
    scope: ProjectionScope
    source_digest: Sha256
    accepted_decision_ids: tuple[Identifier, ...]
    ranked_clusters: tuple[BlueprintRankedCluster, ...]
    coverage_report: CoverageReport
    blocker_codes: tuple[BlueprintBlockerCode, ...] = ()
    complete: bool
    review_required: bool = True
    published: bool = False

    @model_validator(mode="after")
    def validate_blueprint(self) -> CorpusDerivedBlueprint:
        report = self.coverage_report
        if self.schema_version != BLUEPRINT_SCHEMA_VERSION:
            raise ValueError("Blueprint schema version is unsupported")
        if report.blueprint_id != self.blueprint_id:
            raise ValueError("Blueprint coverage report must bind its Blueprint")
        if (
            report.snapshot_id != self.snapshot_id
            or report.clustering_version != self.clustering_version
            or report.policy_version != self.policy_version
            or report.scope.key != self.scope.key
            or report.source_digest != self.source_digest
        ):
            raise ValueError("Blueprint coverage report has mismatched immutable bindings")
        if report.complete != self.complete:
            raise ValueError("Blueprint completion must match its coverage report")
        if self.published:
            raise ValueError("Slice 3 Blueprints are review artifacts and cannot be published")
        if not self.review_required:
            raise ValueError("Blueprints always require review")
        selected_ranked = tuple(
            cluster.cluster_id for cluster in self.ranked_clusters if cluster.selected
        )
        selected_report = tuple(
            cluster_id for section in report.sections for cluster_id in section.selected_cluster_ids
        )
        if selected_ranked != selected_report:
            raise ValueError("Blueprint selected clusters must match its coverage report")
        return self


# Short aliases keep the domain seam discoverable without creating alternate records.
Blueprint = CorpusDerivedBlueprint
CoverageSectionInput = BlueprintSectionInput
RankedBlueprintCluster = BlueprintRankedCluster


__all__ = [
    "CorpusSnapshot",
    "CandidateSubjectType",
    "ExamOccurrence",
    "ExamOccurrenceCandidate",
    "FindingSeverity",
    "INVENTORY_POLICY_VERSION",
    "INVENTORY_SCHEMA_VERSION",
    "InventoryAsset",
    "InventoryFinding",
    "InventoryFindingCode",
    "InventoryStatus",
    "OccurrenceCandidateSet",
    "OccurrenceCandidateStatus",
    "OccurrenceEvidenceKind",
    "OccurrenceReviewDecision",
    "RawDuplicateCandidate",
    "RawDuplicateCandidateKind",
    "RawDuplicateGroup",
    "ReviewDecisionValue",
    "Sha256",
    "SourceAssetEvidence",
    "SnapshotVerificationResult",
    "SourcePackageRelationship",
    "DISCOVERY_DERIVATION_VERSION",
    "DiscoveryAssetResult",
    "DiscoveryAssetStatus",
    "DiscoveryAssignmentStatus",
    "DiscoveryBoundary",
    "DiscoveryBoundaryKind",
    "DiscoveryConfidence",
    "DiscoveryEvidence",
    "DiscoveryEvidenceKind",
    "DiscoveryFinding",
    "DiscoveryFindingCode",
    "DiscoveryMetadataFact",
    "DiscoveryRun",
    "DiscoveryRunStatus",
    "DiscoverySection",
    "DiscoverySectionReviewOutcome",
    "DiscoverySectionReviewDecision",
    "CorpusReviewImport",
    "CorpusReviewBatchResult",
    "QUESTION_OCCURRENCE_DERIVATION_VERSION",
    "FeatureAvailability",
    "QuestionFeatureKind",
    "QuestionOccurrence",
    "QuestionOccurrenceDerivation",
    "QuestionOccurrenceFinding",
    "QuestionOccurrenceFindingCode",
    "QuestionOccurrenceSet",
    "QuestionOccurrenceStatus",
    "QuestionFeatureComponent",
    "QuestionSourceLocation",
    "VECTOR_PROJECTION_DIMENSION",
    "VECTOR_PROJECTION_VERSION",
    "QUESTION_CLUSTERING_VERSION",
    "QUESTION_CLUSTER_SIMILARITY_THRESHOLD",
    "BLUEPRINT_SCHEMA_VERSION",
    "BLUEPRINT_POLICY_VERSION",
    "BLUEPRINT_REQUIRED_COVERAGE",
    "ContentScopeKind",
    "ProjectionScope",
    "ProjectionAccessMode",
    "VectorProjectionAccessContext",
    "VectorProjectionFeatureDigest",
    "VectorProjectionInput",
    "VectorProjectionMatch",
    "VectorProjectionRecord",
    "VectorProjectionAuditEvent",
    "VectorProjectionStatus",
    "VectorProjectionRebuildResult",
    "QuestionClusterCandidateStatus",
    "QuestionClusterFeatureReason",
    "QuestionClusterOccurrenceEvidence",
    "QuestionClusterPairEvidence",
    "QuestionClusterCandidate",
    "QuestionClusterCandidateSet",
    "QuestionClusterReviewDecision",
    "QuestionCluster",
    "QuestionClusterMembership",
    "BlueprintBlockerCode",
    "BlueprintSectionInput",
    "CoverageSectionInput",
    "BlueprintRankedCluster",
    "RankedBlueprintCluster",
    "BlueprintSectionCoverage",
    "CoverageReport",
    "CorpusDerivedBlueprint",
    "Blueprint",
]
