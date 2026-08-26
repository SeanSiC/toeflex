"""Atomic mixed review-import persistence tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from toeflex_cloud.corpus_intelligence import (
    CandidateSubjectType,
    CorpusRepositoryConflict,
    CorpusReviewImport,
    CorpusSnapshot,
    DiscoveryRun,
    DiscoverySection,
    DiscoverySectionReviewDecision,
    ExamOccurrenceCandidate,
    OccurrenceCandidateSet,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    RelationalCorpusDiscoveryRepository,
    RelationalCorpusOccurrenceRepository,
    RelationalCorpusQuestionOccurrenceRepository,
    RelationalCorpusReviewRepository,
    RelationalCorpusSnapshotRepository,
    ReviewDecisionValue,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
)

from tools.migrations import apply

_REVIEW_TIME = datetime(2026, 8, 26, 12, 0, tzinfo=UTC)


def _fixture(
    tmp_path: Path,
) -> tuple[Engine, CorpusSnapshot, DiscoveryRun, OccurrenceCandidateSet]:
    root = tmp_path / "corpus"
    (root / "pack-a").mkdir(parents=True)
    (root / "pack-b").mkdir(parents=True)
    (root / "pack-a" / "a.txt").write_text(
        "Passage: context A\nQuestion 1\n",
        encoding="utf-8",
    )
    (root / "pack-b" / "b.txt").write_text(
        "Passage: context B\nQuestion 1\n",
        encoding="utf-8",
    )
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    candidate_set = generate_occurrence_candidates(snapshot)
    database_url = f"sqlite:///{tmp_path / 'review.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    RelationalCorpusSnapshotRepository(engine).store_snapshot(snapshot)
    RelationalCorpusOccurrenceRepository(engine).store_candidate_set(snapshot, candidate_set)
    RelationalCorpusDiscoveryRepository(engine).store_run(snapshot, discovery)
    return engine, snapshot, discovery, candidate_set


def _occurrence_decision(
    snapshot_id: str,
    candidate: ExamOccurrenceCandidate,
    suffix: str,
) -> OccurrenceReviewDecision:
    return OccurrenceReviewDecision(
        decision_id=f"occurrence-decision-{suffix}",
        snapshot_id=snapshot_id,
        subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
        candidate_id=candidate.candidate_id,
        decision=ReviewDecisionValue.ACCEPT,
        reviewer_user_id="reviewer-1",
        trace_id=f"trace-{suffix}",
        idempotency_key=f"idempotency-{suffix}",
        occurred_at=_REVIEW_TIME,
        evidence=tuple(
            item.model_copy(
                update={
                    "evidence_kind": OccurrenceEvidenceKind.INDEPENDENT_SITTING,
                    "note": "reviewer confirmed an independent sitting",
                }
            )
            for item in candidate.asset_evidence
        ),
        reason=f"reviewed occurrence {suffix}",
    )


def _section_decision(
    snapshot_id: str,
    discovery: DiscoveryRun,
    suffix: str,
) -> DiscoverySectionReviewDecision:
    result = discovery.results[0]
    return DiscoverySectionReviewDecision(
        decision_id=f"section-decision-{suffix}",
        snapshot_id=snapshot_id,
        discovery_run_id=discovery.run_id,
        relative_path=result.relative_path,
        assigned_section=DiscoverySection.READING,
        reviewer_user_id="reviewer-1",
        trace_id=f"section-trace-{suffix}",
        idempotency_key=f"section-idempotency-{suffix}",
        occurred_at=_REVIEW_TIME,
        evidence=result.evidence,
        reason="reviewed exact discovery evidence for section assignment",
    )


def _import(
    snapshot_id: str,
    decision_ids: tuple[str, ...],
    suffix: str,
) -> CorpusReviewImport:
    return CorpusReviewImport(
        import_id=f"review-import-{suffix}",
        snapshot_id=snapshot_id,
        idempotency_key=f"review-import-key-{suffix}",
        payload_digest="2" * 64,
        reviewer_user_id="reviewer-1",
        occurred_at=_REVIEW_TIME,
        decision_ids=decision_ids,
    )


def test_mixed_review_import_is_atomic_and_exact_retry_is_replay(tmp_path: Path) -> None:
    engine, snapshot, discovery, candidate_set = _fixture(tmp_path)
    repository = RelationalCorpusReviewRepository(engine)
    occurrence = _occurrence_decision(
        snapshot.snapshot_id,
        candidate_set.exam_occurrence_candidates[0],
        "one",
    )
    section = _section_decision(snapshot.snapshot_id, discovery, "one")
    review_import = _import(
        snapshot.snapshot_id,
        (occurrence.decision_id, section.decision_id),
        "one",
    )

    recorded = repository.record_decisions(
        occurrence_decisions=(occurrence,),
        section_decisions=(section,),
        import_record=review_import,
    )
    assert recorded.recorded_count == 2
    assert recorded.replayed_count == 0
    assert len(recorded.accepted_occurrences) == 1
    assert repository.list_section_decisions(snapshot.snapshot_id) == (section,)
    assert repository.list_imports(snapshot.snapshot_id) == (review_import,)

    derivation = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=recorded.accepted_occurrences,
        section_review_decisions=(section,),
    )
    RelationalCorpusQuestionOccurrenceRepository(engine).store_derivation(
        snapshot,
        discovery,
        derivation,
    )

    replayed = repository.record_decisions(
        occurrence_decisions=(occurrence,),
        section_decisions=(section,),
        import_record=review_import,
    )
    assert replayed.recorded_count == 0
    assert replayed.replayed_count == 2
    assert len(replayed.accepted_occurrences) == 1

    changed_import = review_import.model_copy(update={"payload_digest": "3" * 64})
    with pytest.raises(CorpusRepositoryConflict, match="import"):
        repository.record_decisions(
            occurrence_decisions=(occurrence,),
            section_decisions=(section,),
            import_record=changed_import,
        )

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM discovery_section_review_decisions")
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(text("SELECT COUNT(*) FROM corpus_review_imports")).scalar_one() == 1
        )
        links = (
            connection.execute(
                text(
                    "SELECT section_review_decision_id, occurrence_review_decision_id "
                    "FROM question_occurrences WHERE derivation_id = :derivation_id"
                ),
                {"derivation_id": derivation.derivation_id},
            )
            .mappings()
            .all()
        )
    assert links
    assert all(
        row["section_review_decision_id"] == section.decision_id
        and row["occurrence_review_decision_id"] == occurrence.decision_id
        for row in links
    )


def test_late_invalid_decision_rolls_back_earlier_plans(tmp_path: Path) -> None:
    engine, snapshot, _discovery, candidate_set = _fixture(tmp_path)
    repository = RelationalCorpusReviewRepository(engine)
    valid = _occurrence_decision(
        snapshot.snapshot_id,
        candidate_set.exam_occurrence_candidates[0],
        "valid",
    )
    invalid = _occurrence_decision(
        snapshot.snapshot_id,
        candidate_set.exam_occurrence_candidates[1],
        "invalid",
    )
    invalid_evidence = invalid.evidence[0].model_copy(update={"sha256": "3" * 64})
    invalid = invalid.model_copy(update={"evidence": (invalid_evidence,)})

    with pytest.raises(CorpusRepositoryConflict, match="evidence"):
        repository.record_decisions(occurrence_decisions=(valid, invalid))

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT COUNT(*) FROM occurrence_review_decisions")
            ).scalar_one()
            == 0
        )
        assert connection.execute(text("SELECT COUNT(*) FROM exam_occurrences")).scalar_one() == 0
