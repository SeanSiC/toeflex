"""Deterministic S3-02 candidate generation and human-review seams.

Only candidate proposals are generated here.  Accepted Exam Occurrences and
Raw Duplicate Groups are materialized by an explicit review decision through
the relational repository; no folder name, file version, or digest can perform
that transition implicitly.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from hashlib import sha256
from pathlib import PurePosixPath

from .domain import (
    CandidateSubjectType,
    CorpusSnapshot,
    ExamOccurrence,
    ExamOccurrenceCandidate,
    InventoryAsset,
    InventoryStatus,
    OccurrenceCandidateSet,
    OccurrenceCandidateStatus,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    RawDuplicateCandidate,
    RawDuplicateCandidateKind,
    RawDuplicateGroup,
    ReviewDecisionValue,
    SourceAssetEvidence,
)

OCCURRENCE_DERIVATION_VERSION = "slice3.occurrence-candidates.v2"


class OccurrenceReviewConflict(ValueError):
    """A candidate review is missing required evidence or conflicts with facts."""


def _stable_id(prefix: str, *parts: str) -> str:
    encoded = "\0".join(parts).encode("utf-8")
    return f"{prefix}-{sha256(encoded).hexdigest()[:40]}"


def _eligible_assets(snapshot: CorpusSnapshot) -> dict[str, InventoryAsset]:
    return {
        asset.relative_path: asset
        for asset in snapshot.assets
        if asset.status is InventoryStatus.ELIGIBLE
    }


def _asset_evidence(
    snapshot: CorpusSnapshot,
    relative_path: str,
    *,
    evidence_kind: OccurrenceEvidenceKind,
    note: str,
) -> SourceAssetEvidence:
    asset = _eligible_assets(snapshot).get(relative_path)
    if asset is None:
        raise OccurrenceReviewConflict(
            f"source path is not an eligible asset in the frozen snapshot: {relative_path}"
        )
    return SourceAssetEvidence(
        snapshot_id=snapshot.snapshot_id,
        relative_path=relative_path,
        source_package_id=asset.source_package_id,
        sha256=asset.sha256,
        evidence_kind=evidence_kind,
        note=note,
    )


def _candidate_partition_depth(
    package_path: str,
    package_assets: list[InventoryAsset],
) -> int:
    """Find the first stable directory level that separates sitting proposals.

    Inventory Source Packages intentionally retain only the first root-level
    directory.  A package can therefore contain many dated or Pack-N
    subdirectories.  The earliest level that yields multiple relative
    directory groups is used as a proposal boundary; this keeps media
    subdirectories together with their parent sitting and does not assert that
    any one directory is an accepted Exam Occurrence.
    """

    package_depth = 0 if package_path == "." else len(PurePosixPath(package_path).parts)
    maximum_depth = max(len(PurePosixPath(asset.relative_path).parts) for asset in package_assets)
    for depth in range(package_depth + 1, maximum_depth):
        keys = {
            _candidate_partition_key(
                asset.relative_path,
                package_path=package_path,
                depth=depth,
            )
            for asset in package_assets
        }
        if len(keys) > 1:
            return depth
    return package_depth


def _candidate_partition_key(
    relative_path: str,
    *,
    package_path: str,
    depth: int,
) -> str:
    parts = PurePosixPath(relative_path).parts
    if len(parts) <= depth:
        return package_path
    return "/".join(parts[:depth])


def generate_occurrence_candidates(snapshot: CorpusSnapshot) -> OccurrenceCandidateSet:
    """Generate deterministic sitting and exact-byte duplicate proposals.

    Sitting proposals use relative directory partitions inside each Source
    Package when those partitions exist.  Every resulting proposal remains
    ``review_required``; directory names and file versions are never accepted
    as business evidence by this seam.
    """

    eligible = _eligible_assets(snapshot)
    by_package: dict[str, list[InventoryAsset]] = defaultdict(list)
    by_digest: dict[str, list[InventoryAsset]] = defaultdict(list)
    for asset in eligible.values():
        by_package[asset.source_package_id].append(asset)
        by_digest[asset.sha256].append(asset)

    sitting_candidates: list[ExamOccurrenceCandidate] = []
    package_paths = {
        package.source_package_id: package.relative_path for package in snapshot.packages
    }
    for package_id, package_assets in sorted(by_package.items()):
        package_path = package_paths[package_id]
        partition_depth = _candidate_partition_depth(package_path, package_assets)
        by_partition: dict[str, list[InventoryAsset]] = defaultdict(list)
        for asset in package_assets:
            partition = _candidate_partition_key(
                asset.relative_path,
                package_path=package_path,
                depth=partition_depth,
            )
            by_partition[partition].append(asset)
        for partition, partition_assets in sorted(by_partition.items()):
            evidence = tuple(
                SourceAssetEvidence(
                    snapshot_id=snapshot.snapshot_id,
                    relative_path=asset.relative_path,
                    source_package_id=asset.source_package_id,
                    sha256=asset.sha256,
                    evidence_kind=OccurrenceEvidenceKind.PATH_DERIVED,
                    note=(
                        f"deterministic relative-directory partition {partition}; "
                        "human review required"
                    ),
                )
                for asset in sorted(partition_assets, key=lambda value: value.relative_path)
            )
            candidate_id = _stable_id(
                "exam-candidate",
                snapshot.snapshot_id,
                OCCURRENCE_DERIVATION_VERSION,
                package_id,
                partition,
                *(asset.relative_path for asset in evidence),
            )
            sitting_candidates.append(
                ExamOccurrenceCandidate(
                    candidate_id=candidate_id,
                    snapshot_id=snapshot.snapshot_id,
                    source_package_id=package_id,
                    asset_evidence=evidence,
                    derivation_version=OCCURRENCE_DERIVATION_VERSION,
                    status=OccurrenceCandidateStatus.REVIEW_REQUIRED,
                )
            )

    duplicate_candidates: list[RawDuplicateCandidate] = []
    for digest, digest_assets in sorted(by_digest.items()):
        if len(digest_assets) < 2:
            continue
        evidence = tuple(
            SourceAssetEvidence(
                snapshot_id=snapshot.snapshot_id,
                relative_path=asset.relative_path,
                source_package_id=asset.source_package_id,
                sha256=asset.sha256,
                evidence_kind=OccurrenceEvidenceKind.EXACT_BYTES,
                note="deterministic exact SHA-256 equality proposal; human review required",
            )
            for asset in sorted(digest_assets, key=lambda value: value.relative_path)
        )
        duplicate_candidates.append(
            RawDuplicateCandidate(
                candidate_id=_stable_id(
                    "raw-duplicate-candidate",
                    snapshot.snapshot_id,
                    OCCURRENCE_DERIVATION_VERSION,
                    RawDuplicateCandidateKind.EXACT_BYTES.value,
                    digest,
                    *(asset.relative_path for asset in evidence),
                ),
                snapshot_id=snapshot.snapshot_id,
                candidate_kind=RawDuplicateCandidateKind.EXACT_BYTES,
                member_evidence=evidence,
                derivation_version=OCCURRENCE_DERIVATION_VERSION,
                status=OccurrenceCandidateStatus.REVIEW_REQUIRED,
            )
        )

    sitting_candidates.sort(key=lambda candidate: candidate.candidate_id)
    duplicate_candidates.sort(key=lambda candidate: candidate.candidate_id)
    return OccurrenceCandidateSet(
        snapshot_id=snapshot.snapshot_id,
        exam_occurrence_candidates=tuple(sitting_candidates),
        raw_duplicate_candidates=tuple(duplicate_candidates),
        derivation_version=OCCURRENCE_DERIVATION_VERSION,
    )


def propose_alternate_format_candidate(
    snapshot: CorpusSnapshot,
    member_paths: Iterable[str],
    *,
    evidence_note: str,
) -> RawDuplicateCandidate:
    """Create a review-required alternate-format proposal from supplied evidence."""

    paths = tuple(sorted(set(member_paths)))
    if len(paths) < 2:
        raise OccurrenceReviewConflict("alternate-format proposals require at least two assets")
    evidence = tuple(
        _asset_evidence(
            snapshot,
            path,
            evidence_kind=OccurrenceEvidenceKind.ALTERNATE_FORMAT,
            note=evidence_note,
        )
        for path in paths
    )
    return RawDuplicateCandidate(
        candidate_id=_stable_id(
            "raw-duplicate-candidate",
            snapshot.snapshot_id,
            OCCURRENCE_DERIVATION_VERSION,
            RawDuplicateCandidateKind.ALTERNATE_FORMAT.value,
            evidence_note,
            *paths,
        ),
        snapshot_id=snapshot.snapshot_id,
        candidate_kind=RawDuplicateCandidateKind.ALTERNATE_FORMAT,
        member_evidence=evidence,
        derivation_version=OCCURRENCE_DERIVATION_VERSION,
        status=OccurrenceCandidateStatus.REVIEW_REQUIRED,
    )


def _validate_evidence_matches(
    snapshot_id: str,
    candidate_evidence: tuple[SourceAssetEvidence, ...],
    decision: OccurrenceReviewDecision,
    *,
    require_all: bool,
) -> None:
    candidate_by_path = {evidence.relative_path: evidence for evidence in candidate_evidence}
    if decision.snapshot_id != snapshot_id:
        raise OccurrenceReviewConflict("review decision snapshot does not match candidate")
    if not decision.evidence:
        raise OccurrenceReviewConflict("review decisions require explicit evidence")
    decision_paths = {evidence.relative_path for evidence in decision.evidence}
    if require_all and decision_paths != set(candidate_by_path):
        raise OccurrenceReviewConflict("review evidence must cover every candidate asset")
    if not decision_paths.issubset(candidate_by_path):
        raise OccurrenceReviewConflict("review evidence references an unknown candidate asset")
    for evidence in decision.evidence:
        candidate = candidate_by_path[evidence.relative_path]
        if (
            evidence.sha256 != candidate.sha256
            or evidence.source_package_id != candidate.source_package_id
        ):
            raise OccurrenceReviewConflict("review evidence does not match frozen asset identity")


def validate_exam_occurrence_decision(
    candidate: ExamOccurrenceCandidate,
    decision: OccurrenceReviewDecision,
) -> None:
    """Validate a decision, requiring non-path evidence for acceptance."""

    if decision.subject_type is not CandidateSubjectType.EXAM_OCCURRENCE:
        raise OccurrenceReviewConflict("decision subject type is not an Exam Occurrence candidate")
    if decision.candidate_id != candidate.candidate_id:
        raise OccurrenceReviewConflict("decision candidate identity does not match")
    _validate_evidence_matches(
        candidate.snapshot_id,
        candidate.asset_evidence,
        decision,
        require_all=decision.decision is ReviewDecisionValue.ACCEPT,
    )
    if decision.decision is ReviewDecisionValue.ACCEPT and not any(
        evidence.evidence_kind
        in {
            OccurrenceEvidenceKind.INDEPENDENT_SITTING,
            OccurrenceEvidenceKind.REVIEWER_ATTESTATION,
        }
        for evidence in decision.evidence
    ):
        raise OccurrenceReviewConflict(
            "accepting an Exam Occurrence requires independent-sitting or "
            "reviewer-attestation evidence"
        )


def validate_raw_duplicate_decision(
    candidate: RawDuplicateCandidate,
    decision: OccurrenceReviewDecision,
) -> None:
    """Validate exact-byte or reviewer-supplied alternate-format decisions."""

    if decision.subject_type is not CandidateSubjectType.RAW_DUPLICATE:
        raise OccurrenceReviewConflict("decision subject type is not a Raw Duplicate candidate")
    if decision.candidate_id != candidate.candidate_id:
        raise OccurrenceReviewConflict("decision candidate identity does not match")
    _validate_evidence_matches(
        candidate.snapshot_id,
        candidate.member_evidence,
        decision,
        require_all=decision.decision is ReviewDecisionValue.ACCEPT,
    )
    if decision.decision is not ReviewDecisionValue.ACCEPT:
        return
    required_kind = (
        OccurrenceEvidenceKind.EXACT_BYTES
        if candidate.candidate_kind is RawDuplicateCandidateKind.EXACT_BYTES
        else OccurrenceEvidenceKind.ALTERNATE_FORMAT
    )
    if not any(evidence.evidence_kind is required_kind for evidence in decision.evidence):
        raise OccurrenceReviewConflict(
            f"accepting a {candidate.candidate_kind.value} duplicate requires "
            f"{required_kind.value} evidence"
        )


def build_exam_occurrence(
    candidate: ExamOccurrenceCandidate,
    decision: OccurrenceReviewDecision,
) -> ExamOccurrence:
    """Materialize an accepted occurrence only after decision validation."""

    validate_exam_occurrence_decision(candidate, decision)
    if decision.decision is not ReviewDecisionValue.ACCEPT:
        raise OccurrenceReviewConflict("only accepted decisions create Exam Occurrences")
    return ExamOccurrence(
        occurrence_id=_stable_id("exam-occurrence", candidate.snapshot_id, candidate.candidate_id),
        snapshot_id=candidate.snapshot_id,
        candidate_id=candidate.candidate_id,
        source_package_id=candidate.source_package_id,
        asset_evidence=candidate.asset_evidence,
        decision_id=decision.decision_id,
        reviewer_user_id=decision.reviewer_user_id,
        accepted_at=decision.occurred_at,
    )


def build_raw_duplicate_group(
    candidate: RawDuplicateCandidate,
    decision: OccurrenceReviewDecision,
) -> RawDuplicateGroup:
    """Materialize an accepted group while retaining every member asset."""

    validate_raw_duplicate_decision(candidate, decision)
    if decision.decision is not ReviewDecisionValue.ACCEPT:
        raise OccurrenceReviewConflict("only accepted decisions create Raw Duplicate Groups")
    return RawDuplicateGroup(
        group_id=_stable_id("raw-duplicate-group", candidate.snapshot_id, candidate.candidate_id),
        snapshot_id=candidate.snapshot_id,
        candidate_id=candidate.candidate_id,
        member_evidence=candidate.member_evidence,
        primary_asset_path=candidate.resolved_primary_asset_path,
        decision_id=decision.decision_id,
        reviewer_user_id=decision.reviewer_user_id,
        accepted_at=decision.occurred_at,
    )


def count_independent_occurrence_contributions(
    occurrences: Iterable[ExamOccurrence],
) -> int:
    """Count accepted sittings, never their member assets or duplicate copies."""

    values = tuple(occurrences)
    if len({occurrence.occurrence_id for occurrence in values}) != len(values):
        raise OccurrenceReviewConflict("occurrence contribution identities must be unique")
    return sum(occurrence.contribution_count for occurrence in values)


count_occurrence_contributions = count_independent_occurrence_contributions


def review_metrics(
    candidate_set: OccurrenceCandidateSet,
    decisions: Iterable[OccurrenceReviewDecision] = (),
) -> dict[str, int]:
    """Return explicit unresolved/ambiguous/rejected/accepted review counts."""

    decisions_by_subject = {decision.candidate_id: decision for decision in decisions}
    candidates = tuple(candidate_set.exam_occurrence_candidates) + tuple(
        candidate_set.raw_duplicate_candidates
    )
    accepted = sum(
        decisions_by_subject.get(candidate.candidate_id, None) is not None
        and decisions_by_subject[candidate.candidate_id].decision is ReviewDecisionValue.ACCEPT
        for candidate in candidates
    )
    rejected = sum(
        decisions_by_subject.get(candidate.candidate_id, None) is not None
        and decisions_by_subject[candidate.candidate_id].decision is ReviewDecisionValue.REJECT
        for candidate in candidates
    )
    ambiguous = sum(
        decisions_by_subject.get(candidate.candidate_id, None) is not None
        and decisions_by_subject[candidate.candidate_id].decision is ReviewDecisionValue.AMBIGUOUS
        for candidate in candidates
    )
    return {
        "candidate_count": len(candidates),
        "accepted_count": accepted,
        "rejected_count": rejected,
        "ambiguous_count": ambiguous,
        "unresolved_count": len(candidates) - accepted - rejected - ambiguous,
    }


__all__ = [
    "OCCURRENCE_DERIVATION_VERSION",
    "OccurrenceReviewConflict",
    "build_exam_occurrence",
    "build_raw_duplicate_group",
    "count_independent_occurrence_contributions",
    "count_occurrence_contributions",
    "generate_occurrence_candidates",
    "propose_alternate_format_candidate",
    "review_metrics",
    "validate_exam_occurrence_decision",
    "validate_raw_duplicate_decision",
]
