"""Relational S3-02 candidate, review, and accepted-fact seams."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.corpus_intelligence import (
    CandidateSubjectType,
    CorpusRepositoryConflict,
    CorpusSnapshot,
    OccurrenceCandidateSet,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    RelationalCorpusOccurrenceRepository,
    RelationalCorpusSnapshotRepository,
    ReviewDecisionValue,
    SourceAssetEvidence,
    freeze_corpus,
    generate_occurrence_candidates,
    propose_alternate_format_candidate,
)

from tools.migrations import apply

_REVIEW_TIME = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)


def _snapshot(tmp_path: Path) -> CorpusSnapshot:
    root = tmp_path / "corpus"
    (root / "pack-a").mkdir(parents=True)
    (root / "pack-b").mkdir()
    (root / "pack-a" / "reading.pdf").write_bytes(b"same-source")
    (root / "pack-a" / "reading-copy.pdf").write_bytes(b"same-source")
    (root / "pack-b" / "reading.pdf").write_bytes(b"same-source")
    (root / "pack-b" / "listening.mp3").write_bytes(b"different-source")
    return freeze_corpus(root)


def _decision(
    *,
    snapshot_id: str,
    candidate_id: str,
    subject_type: CandidateSubjectType,
    decision: ReviewDecisionValue,
    evidence: tuple[SourceAssetEvidence, ...],
    suffix: str,
) -> OccurrenceReviewDecision:
    return OccurrenceReviewDecision(
        decision_id=f"decision-{suffix}",
        snapshot_id=snapshot_id,
        subject_type=subject_type,
        candidate_id=candidate_id,
        decision=decision,
        reviewer_user_id="reviewer-1",
        trace_id=f"trace-{suffix}",
        idempotency_key=f"idempotency-{suffix}",
        occurred_at=_REVIEW_TIME,
        evidence=evidence,
        reason=f"manual review for {suffix}",
    )


def test_repository_persists_candidates_and_materializes_only_explicit_review(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path)
    database_url = f"sqlite:///{tmp_path / 'corpus.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    snapshot_repository = RelationalCorpusSnapshotRepository(engine)
    repository = RelationalCorpusOccurrenceRepository(engine)
    snapshot_repository.store_snapshot(snapshot)

    candidate_set = generate_occurrence_candidates(snapshot)
    repository.store_candidate_set(snapshot, candidate_set)
    repository.store_candidate_set(snapshot, candidate_set)
    assert repository.get_candidate_set(snapshot.snapshot_id) == candidate_set
    assert repository.list_occurrences(snapshot.snapshot_id) == ()
    assert repository.list_raw_duplicate_groups(snapshot.snapshot_id) == ()
    with repository.engine.connect() as connection:
        counts = {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "exam_occurrence_candidates",
                "raw_duplicate_candidates",
                "occurrence_review_decisions",
            )
        }
    assert counts == {
        "exam_occurrence_candidates": 2,
        "raw_duplicate_candidates": 1,
        "occurrence_review_decisions": 0,
    }

    rejected_candidate = next(
        candidate
        for candidate in candidate_set.exam_occurrence_candidates
        if any(item.relative_path.startswith("pack-b/") for item in candidate.asset_evidence)
    )
    rejected = _decision(
        snapshot_id=snapshot.snapshot_id,
        candidate_id=rejected_candidate.candidate_id,
        subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
        decision=ReviewDecisionValue.REJECT,
        evidence=rejected_candidate.asset_evidence,
        suffix="reject",
    )
    assert repository.record_decision(rejected) == rejected
    assert repository.record_decision(rejected) == rejected
    with pytest.raises(CorpusRepositoryConflict, match="already has an immutable"):
        repository.record_decision(
            rejected.model_copy(
                update={
                    "decision_id": "decision-conflict",
                    "idempotency_key": "idempotency-conflict",
                    "decision": ReviewDecisionValue.ACCEPT,
                }
            )
        )
    with pytest.raises(CorpusRepositoryConflict, match="already has an immutable"):
        repository.record_decision(
            rejected.model_copy(
                update={
                    "decision_id": "decision-duplicate-reject",
                    "idempotency_key": "idempotency-duplicate-reject",
                }
            )
        )
    assert repository.list_occurrences(snapshot.snapshot_id) == ()

    accepted_candidate = next(
        candidate
        for candidate in candidate_set.exam_occurrence_candidates
        if any(item.relative_path.startswith("pack-a/") for item in candidate.asset_evidence)
    )
    independent_evidence = tuple(
        evidence.model_copy(
            update={
                "evidence_kind": OccurrenceEvidenceKind.INDEPENDENT_SITTING,
                "note": "reviewer confirmed one independent sitting",
            }
        )
        for evidence in accepted_candidate.asset_evidence
    )
    accepted_decision = _decision(
        snapshot_id=snapshot.snapshot_id,
        candidate_id=accepted_candidate.candidate_id,
        subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
        decision=ReviewDecisionValue.ACCEPT,
        evidence=independent_evidence,
        suffix="accept-occurrence",
    )
    repository.record_decision(accepted_decision)
    occurrences = repository.list_occurrences(snapshot.snapshot_id)
    assert len(occurrences) == 1
    assert {item.relative_path for item in occurrences[0].source_assets} == {
        "pack-a/reading-copy.pdf",
        "pack-a/reading.pdf",
    }
    assert repository.count_independent_occurrence_contributions(snapshot.snapshot_id) == 1

    duplicate_candidate = candidate_set.raw_duplicate_candidates[0]
    duplicate_decision = _decision(
        snapshot_id=snapshot.snapshot_id,
        candidate_id=duplicate_candidate.candidate_id,
        subject_type=CandidateSubjectType.RAW_DUPLICATE,
        decision=ReviewDecisionValue.ACCEPT,
        evidence=duplicate_candidate.member_evidence,
        suffix="accept-duplicate",
    )
    repository.record_decision(duplicate_decision)
    groups = repository.list_raw_duplicate_groups(snapshot.snapshot_id)
    assert len(groups) == 1
    assert {item.relative_path for item in groups[0].source_assets} == {
        "pack-a/reading-copy.pdf",
        "pack-a/reading.pdf",
        "pack-b/reading.pdf",
    }
    with repository.engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT COUNT(*) FROM raw_duplicate_group_members "
                    "WHERE snapshot_id = :snapshot_id"
                ),
                {"snapshot_id": snapshot.snapshot_id},
            ).scalar_one()
            == 3
        )
    assert repository.count_independent_occurrence_contributions(snapshot.snapshot_id) == 1


def test_repository_rejects_overlapping_accepted_duplicate_membership(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path)
    database_url = f"sqlite:///{tmp_path / 'corpus.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    RelationalCorpusSnapshotRepository(engine).store_snapshot(snapshot)
    repository = RelationalCorpusOccurrenceRepository(engine)
    exact_set = generate_occurrence_candidates(snapshot)
    alternate = propose_alternate_format_candidate(
        snapshot,
        ["pack-a/reading.pdf", "pack-b/listening.mp3"],
        evidence_note="reviewer supplied alternate-format evidence",
    )
    candidate_set = OccurrenceCandidateSet(
        snapshot_id=snapshot.snapshot_id,
        exam_occurrence_candidates=exact_set.exam_occurrence_candidates,
        raw_duplicate_candidates=exact_set.raw_duplicate_candidates + (alternate,),
        derivation_version=exact_set.derivation_version,
    )
    repository.store_candidate_set(snapshot, candidate_set)
    exact = candidate_set.raw_duplicate_candidates[0]
    repository.record_decision(
        _decision(
            snapshot_id=snapshot.snapshot_id,
            candidate_id=exact.candidate_id,
            subject_type=CandidateSubjectType.RAW_DUPLICATE,
            decision=ReviewDecisionValue.ACCEPT,
            evidence=exact.member_evidence,
            suffix="first-group",
        )
    )
    with pytest.raises(CorpusRepositoryConflict, match="overlaps"):
        repository.record_decision(
            _decision(
                snapshot_id=snapshot.snapshot_id,
                candidate_id=alternate.candidate_id,
                subject_type=CandidateSubjectType.RAW_DUPLICATE,
                decision=ReviewDecisionValue.ACCEPT,
                evidence=alternate.member_evidence,
                suffix="overlap-group",
            )
        )
    assert len(repository.list_raw_duplicate_groups(snapshot.snapshot_id)) == 1
