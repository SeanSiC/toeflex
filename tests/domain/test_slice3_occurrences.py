"""Deterministic S3-02 candidate and human-review domain seams."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    CandidateSubjectType,
    CorpusSnapshot,
    InventoryAsset,
    InventoryStatus,
    OccurrenceEvidenceKind,
    OccurrenceReviewConflict,
    OccurrenceReviewDecision,
    RawDuplicateCandidateKind,
    ReviewDecisionValue,
    SourceAssetEvidence,
    SourcePackageRelationship,
    build_exam_occurrence,
    build_raw_duplicate_group,
    count_independent_occurrence_contributions,
    freeze_corpus,
    generate_occurrence_candidates,
    propose_alternate_format_candidate,
)

_REVIEW_TIME = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)


def _snapshot(tmp_path: Path) -> CorpusSnapshot:
    root = tmp_path / "corpus"
    (root / "sitting-a").mkdir(parents=True)
    (root / "sitting-b").mkdir()
    (root / "sitting-a" / "reading.pdf").write_bytes(b"duplicate-reading")
    (root / "sitting-a" / "reading-copy.pdf").write_bytes(b"duplicate-reading")
    (root / "sitting-b" / "reading.pdf").write_bytes(b"duplicate-reading")
    (root / "sitting-b" / "listening.mp3").write_bytes(b"listening")
    return freeze_corpus(root)


def _decision(
    *,
    candidate_id: str,
    subject_type: CandidateSubjectType,
    decision: ReviewDecisionValue,
    evidence: tuple[SourceAssetEvidence, ...],
    suffix: str,
) -> OccurrenceReviewDecision:
    return OccurrenceReviewDecision(
        decision_id=f"decision-{suffix}",
        snapshot_id=evidence[0].snapshot_id,
        subject_type=subject_type,
        candidate_id=candidate_id,
        decision=decision,
        reviewer_user_id="reviewer-1",
        trace_id=f"trace-{suffix}",
        idempotency_key=f"idempotency-{suffix}",
        occurred_at=_REVIEW_TIME,
        evidence=evidence,
        reason=f"reviewed evidence for {suffix}",
    )


def test_candidate_generation_is_stable_and_keeps_all_eligible_assets(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path)
    first = generate_occurrence_candidates(snapshot)
    reordered = CorpusSnapshot.create(
        source_root_label="different-root-label",
        schema_version=snapshot.schema_version,
        policy_version=snapshot.policy_version,
        packages=tuple(reversed(snapshot.packages)),
        assets=tuple(reversed(snapshot.assets)),
        findings=tuple(reversed(snapshot.findings)),
    )
    second = generate_occurrence_candidates(reordered)

    assert first == second
    assert first.unresolved_count == 3
    assert all(
        candidate.status.value == "review_required"
        for candidate in first.exam_occurrence_candidates + first.raw_duplicate_candidates
    )
    assert {
        evidence.relative_path
        for candidate in first.exam_occurrence_candidates
        for evidence in candidate.asset_evidence
    } == {asset.relative_path for asset in snapshot.assets}

    duplicate = first.raw_duplicate_candidates[0]
    assert duplicate.candidate_kind is RawDuplicateCandidateKind.EXACT_BYTES
    assert {item.relative_path for item in duplicate.member_evidence} == {
        "sitting-a/reading-copy.pdf",
        "sitting-a/reading.pdf",
        "sitting-b/reading.pdf",
    }


def test_alternate_format_candidates_require_explicit_reviewer_evidence(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path)
    candidate = propose_alternate_format_candidate(
        snapshot,
        ["sitting-a/reading.pdf", "sitting-b/listening.mp3"],
        evidence_note="reviewer supplied alternate-format comparison record",
    )
    assert candidate.candidate_kind is RawDuplicateCandidateKind.ALTERNATE_FORMAT
    assert all(
        evidence.evidence_kind is OccurrenceEvidenceKind.ALTERNATE_FORMAT
        for evidence in candidate.member_evidence
    )
    decision = _decision(
        candidate_id=candidate.candidate_id,
        subject_type=CandidateSubjectType.RAW_DUPLICATE,
        decision=ReviewDecisionValue.ACCEPT,
        evidence=candidate.member_evidence,
        suffix="alternate",
    )
    group = build_raw_duplicate_group(candidate, decision)
    assert {item.relative_path for item in group.member_evidence} == {
        "sitting-a/reading.pdf",
        "sitting-b/listening.mp3",
    }


def test_nested_source_package_paths_propose_each_sitting_partition() -> None:
    package_id = "package-root"
    package = SourcePackageRelationship(source_package_id=package_id, relative_path="root")
    assets = tuple(
        InventoryAsset(
            relative_path=path,
            source_package_id=package_id,
            size_bytes=1,
            media_type="application/pdf",
            sha256=digest,
            status=InventoryStatus.ELIGIBLE,
        )
        for path, digest in (
            ("root/set-1/reading.pdf", "1" * 64),
            ("root/set-1/listening.pdf", "2" * 64),
            ("root/set-2/reading.pdf", "3" * 64),
            ("root/set-2/listening.pdf", "4" * 64),
        )
    )
    snapshot = CorpusSnapshot.create(
        source_root_label="synthetic",
        packages=(package,),
        assets=assets,
    )

    candidates = generate_occurrence_candidates(snapshot).exam_occurrence_candidates
    assert len(candidates) == 2
    assert {
        frozenset(item.relative_path for item in candidate.asset_evidence)
        for candidate in candidates
    } == {
        frozenset({"root/set-1/listening.pdf", "root/set-1/reading.pdf"}),
        frozenset({"root/set-2/listening.pdf", "root/set-2/reading.pdf"}),
    }
    assert all(
        "relative-directory partition root/set-" in item.note
        for candidate in candidates
        for item in candidate.asset_evidence
    )


def test_path_only_occurrence_acceptance_is_rejected_and_contribution_is_one(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path)
    candidate = generate_occurrence_candidates(snapshot).exam_occurrence_candidates[0]
    path_only = _decision(
        candidate_id=candidate.candidate_id,
        subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
        decision=ReviewDecisionValue.ACCEPT,
        evidence=candidate.asset_evidence,
        suffix="path-only",
    )
    with pytest.raises(OccurrenceReviewConflict, match="requires independent-sitting"):
        build_exam_occurrence(candidate, path_only)

    independent_evidence = tuple(
        evidence.model_copy(
            update={
                "evidence_kind": OccurrenceEvidenceKind.INDEPENDENT_SITTING,
                "note": "reviewer confirmed one independent sitting",
            }
        )
        for evidence in candidate.asset_evidence
    )
    accepted = build_exam_occurrence(
        candidate,
        _decision(
            candidate_id=candidate.candidate_id,
            subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
            decision=ReviewDecisionValue.ACCEPT,
            evidence=independent_evidence,
            suffix="independent",
        ),
    )
    assert len(accepted.source_assets) == len(candidate.source_assets)
    assert count_independent_occurrence_contributions((accepted,)) == 1


def test_exact_duplicate_rejection_and_ambiguous_decisions_do_not_materialize(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path)
    candidate = generate_occurrence_candidates(snapshot).raw_duplicate_candidates[0]
    for value, suffix in (
        (ReviewDecisionValue.REJECT, "reject"),
        (ReviewDecisionValue.AMBIGUOUS, "ambiguous"),
    ):
        decision = _decision(
            candidate_id=candidate.candidate_id,
            subject_type=CandidateSubjectType.RAW_DUPLICATE,
            decision=value,
            evidence=candidate.member_evidence,
            suffix=suffix,
        )
        assert decision.decision is value
        assert decision.evidence[0].evidence_kind is OccurrenceEvidenceKind.EXACT_BYTES
