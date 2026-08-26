"""Review-safe Question Occurrence and feature seams."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    CandidateSubjectType,
    CorpusSnapshot,
    DiscoveryEvidence,
    DiscoveryEvidenceKind,
    DiscoveryRun,
    DiscoverySection,
    DiscoverySectionReviewDecision,
    ExamOccurrence,
    FeatureAvailability,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    QuestionFeatureKind,
    QuestionOccurrenceFindingCode,
    QuestionOccurrenceStatus,
    ReviewDecisionValue,
    SourceAssetEvidence,
    build_raw_duplicate_group,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
)


def _accepted(snapshot: CorpusSnapshot, *, digest: str | None = None) -> ExamOccurrence:
    asset = next(asset for asset in snapshot.assets if asset.status.value == "eligible")
    evidence = SourceAssetEvidence(
        snapshot_id=snapshot.snapshot_id,
        relative_path=asset.relative_path,
        source_package_id=asset.source_package_id,
        sha256=digest or asset.sha256,
        evidence_kind=OccurrenceEvidenceKind.INDEPENDENT_SITTING,
        note="audited independent sitting evidence",
    )
    return ExamOccurrence(
        occurrence_id="exam-occurrence-reviewed",
        snapshot_id=snapshot.snapshot_id,
        candidate_id="exam-candidate-reviewed",
        source_package_id=asset.source_package_id,
        asset_evidence=(evidence,),
        decision_id="decision-reviewed",
        reviewer_user_id="reviewer-1",
        accepted_at=datetime(2026, 8, 24, tzinfo=UTC),
    )


def _reading_fixture(tmp_path: Path) -> tuple[CorpusSnapshot, DiscoveryRun]:
    root = tmp_path / "corpus"
    path = root / "Reading" / "set.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "Reading\nPassage: a shared stimulus\nQuestion 1\nQuestion 2\n",
        encoding="utf-8",
    )
    snapshot = freeze_corpus(root)
    return snapshot, discover_snapshot(snapshot, root=root)


def test_repeated_boundaries_remain_distinct_and_features_keep_missing_evidence(
    tmp_path: Path,
) -> None:
    snapshot, discovery = _reading_fixture(tmp_path)
    result = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(_accepted(snapshot),),
    )

    assert result.complete is True
    assert len(result.occurrences) == 2
    assert len({item.occurrence_id for item in result.occurrences}) == 2
    assert all(item.section is DiscoverySection.READING for item in result.occurrences)
    assert all(
        item.status is QuestionOccurrenceStatus.REVIEW_REQUIRED for item in result.occurrences
    )
    assert all(
        item.source_location.relative_path == "Reading/set.txt" for item in result.occurrences
    )
    for occurrence in result.occurrences:
        features = {feature.kind: feature for feature in occurrence.features}
        assert (
            features[QuestionFeatureKind.ORIGINAL_CONTENT].availability
            is FeatureAvailability.AVAILABLE
        )
        assert features[QuestionFeatureKind.RESPONSE].availability is FeatureAvailability.MISSING
        assert features[QuestionFeatureKind.ANSWER].availability is FeatureAvailability.MISSING
        assert "item_form" not in features
        assert "learning_objective" not in features
    assert result.occurrences[1].features[1].kind is QuestionFeatureKind.STIMULUS


def test_unreviewed_exam_candidates_never_materialize_question_occurrences(tmp_path: Path) -> None:
    snapshot, discovery = _reading_fixture(tmp_path)
    candidate_set = generate_occurrence_candidates(snapshot)

    result = derive_question_occurrences(
        snapshot,
        discovery,
        candidate_set=candidate_set,
        accepted_exam_occurrences=(),
    )

    assert result.occurrences == ()
    assert result.complete is False
    assert result.blocked_candidate_count == (
        len(candidate_set.exam_occurrence_candidates) + len(candidate_set.raw_duplicate_candidates)
    )
    assert {finding.code for finding in result.findings} <= {
        QuestionOccurrenceFindingCode.UNREVIEWED_EXAM_OCCURRENCE_CANDIDATE,
        QuestionOccurrenceFindingCode.UNREVIEWED_RAW_DUPLICATE_CANDIDATE,
    }


def test_raw_duplicate_review_prevents_file_copies_from_inflating_occurrences(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    source = "Reading\nPassage: shared\nQuestion 1\nQuestion 2\n"
    (root / "Reading" / "set.txt").write_text(source, encoding="utf-8")
    (root / "Reading" / "set-copy.txt").write_text(source, encoding="utf-8")
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    candidate_set = generate_occurrence_candidates(snapshot)
    exam_candidate = candidate_set.exam_occurrence_candidates[0]
    accepted_exam = ExamOccurrence(
        occurrence_id="exam-occurrence-reviewed-duplicates",
        snapshot_id=snapshot.snapshot_id,
        candidate_id=exam_candidate.candidate_id,
        source_package_id=exam_candidate.source_package_id,
        asset_evidence=tuple(
            evidence.model_copy(
                update={"evidence_kind": OccurrenceEvidenceKind.INDEPENDENT_SITTING}
            )
            for evidence in exam_candidate.asset_evidence
        ),
        decision_id="decision-exam-reviewed",
        reviewer_user_id="reviewer-1",
        accepted_at=datetime(2026, 8, 24, tzinfo=UTC),
    )
    duplicate_candidate = candidate_set.raw_duplicate_candidates[0]
    duplicate_decision = OccurrenceReviewDecision(
        decision_id="decision-duplicate-reviewed",
        snapshot_id=snapshot.snapshot_id,
        subject_type=CandidateSubjectType.RAW_DUPLICATE,
        candidate_id=duplicate_candidate.candidate_id,
        decision=ReviewDecisionValue.ACCEPT,
        reviewer_user_id="reviewer-1",
        trace_id="trace-duplicate-reviewed",
        idempotency_key="idempotency-duplicate-reviewed",
        occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
        evidence=duplicate_candidate.member_evidence,
        reason="reviewed exact-byte file copies",
    )
    duplicate_group = build_raw_duplicate_group(duplicate_candidate, duplicate_decision)

    unresolved = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(accepted_exam,),
        candidate_set=candidate_set,
    )
    assert unresolved.occurrences == ()
    assert unresolved.blocked_candidate_count == 1
    assert unresolved.findings[0].code is (
        QuestionOccurrenceFindingCode.UNREVIEWED_RAW_DUPLICATE_CANDIDATE
    )

    reviewed = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(accepted_exam,),
        accepted_raw_duplicate_groups=(duplicate_group,),
        review_decisions=(duplicate_decision,),
        candidate_set=candidate_set,
    )
    assert reviewed.complete is True
    assert reviewed.blocked_candidate_count == 0
    assert len(reviewed.occurrences) == 2
    assert {item.source_path for item in reviewed.occurrences} == {
        duplicate_group.primary_asset_path
    }


def test_unassigned_discovery_and_source_mismatch_are_blocking(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    path = root / "mystery.txt"
    path.write_text("Question 1", encoding="utf-8")
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    result = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(_accepted(snapshot),),
    )

    assert result.occurrences == ()
    assert result.complete is False
    codes = {finding.code for finding in result.findings}
    assert QuestionOccurrenceFindingCode.UNASSIGNED_SECTION in codes

    mismatch = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(_accepted(snapshot, digest=sha256(b"wrong").hexdigest()),),
    )
    assert mismatch.occurrences == ()
    assert QuestionOccurrenceFindingCode.SOURCE_DIGEST_MISMATCH in {
        finding.code for finding in mismatch.findings
    }


def test_reviewed_section_overlay_is_audited_without_mutating_discovery(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    path = root / "mystery.txt"
    path.write_text("Passage: context\nQuestion 1", encoding="utf-8")
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    original_result = discovery.results[0]
    decision = DiscoverySectionReviewDecision(
        decision_id="section-decision-reviewed",
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery.run_id,
        relative_path=original_result.relative_path,
        assigned_section=DiscoverySection.READING,
        reviewer_user_id="reviewer-1",
        trace_id="trace-section-reviewed",
        idempotency_key="idempotency-section-reviewed",
        occurred_at=datetime(2026, 8, 26, tzinfo=UTC),
        evidence=(
            DiscoveryEvidence(
                evidence_id="section-review-evidence",
                snapshot_id=snapshot.snapshot_id,
                relative_path=original_result.relative_path,
                source_package_id=original_result.source_package_id,
                source_sha256=original_result.source_sha256,
                kind=DiscoveryEvidenceKind.SOURCE_METADATA,
                section=DiscoverySection.READING,
                value="reviewer inspected the source-bound item intent",
            ),
        ),
        reason="The source presents a Reading passage followed by an item.",
    )

    reviewed = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(_accepted(snapshot),),
        section_review_decisions=(decision,),
    )

    assert reviewed.complete is True
    assert reviewed.occurrences
    assert all(item.section is DiscoverySection.READING for item in reviewed.occurrences)
    assert all(
        item.section_review_decision_id == decision.decision_id for item in reviewed.occurrences
    )
    assert discovery.results[0] == original_result
    assert discovery.results[0].assigned_section is None


def test_cross_snapshot_inputs_are_rejected(tmp_path: Path) -> None:
    snapshot, discovery = _reading_fixture(tmp_path)
    other_root = tmp_path / "other"
    other_root.mkdir()
    (other_root / "Reading.txt").write_text("Question 1", encoding="utf-8")
    other_snapshot = freeze_corpus(other_root)
    with pytest.raises(ValueError, match="snapshot"):
        derive_question_occurrences(other_snapshot, discovery, accepted_exam_occurrences=())
