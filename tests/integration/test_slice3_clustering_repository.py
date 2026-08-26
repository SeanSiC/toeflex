"""Relational audit, replay, and overlap tests for Question Clusters."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from toeflex_cloud.corpus_intelligence import (
    CandidateSubjectType,
    ContentScopeKind,
    CorpusRepositoryConflict,
    CorpusSnapshot,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionClusterCandidateSet,
    QuestionClusterReviewDecision,
    QuestionOccurrenceDerivation,
    RelationalCorpusDiscoveryRepository,
    RelationalCorpusOccurrenceRepository,
    RelationalCorpusQuestionClusterRepository,
    RelationalCorpusQuestionOccurrenceRepository,
    RelationalCorpusSnapshotRepository,
    ReviewDecisionValue,
    VectorProjection,
    VectorProjectionAccessContext,
    VectorProjectionInput,
    VectorProjectionRecord,
    build_question_cluster_review_decision,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
    generate_question_cluster_candidates,
)

from tools.migrations import apply


def _fixture(
    tmp_path: Path,
) -> tuple[
    Engine,
    CorpusSnapshot,
    QuestionClusterCandidateSet,
    QuestionOccurrenceDerivation,
    tuple[VectorProjectionRecord, ...],
    VectorProjectionAccessContext,
]:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    for name in ("a.txt", "b.txt", "c.txt"):
        (root / "Reading" / name).write_text(
            "Reading\nPassage: shared stimulus\nQuestion 1\n",
            encoding="utf-8",
        )
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    occurrence_candidates = generate_occurrence_candidates(snapshot)
    database_url = f"sqlite:///{tmp_path / 'clusters.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    RelationalCorpusSnapshotRepository(engine).store_snapshot(snapshot)
    occurrence_repository = RelationalCorpusOccurrenceRepository(engine)
    occurrence_repository.store_candidate_set(snapshot, occurrence_candidates)
    for candidate in occurrence_candidates.exam_occurrence_candidates:
        decision = OccurrenceReviewDecision(
            decision_id=f"exam-decision-{candidate.candidate_id}",
            snapshot_id=snapshot.snapshot_id,
            subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
            candidate_id=candidate.candidate_id,
            decision=ReviewDecisionValue.ACCEPT,
            reviewer_user_id="exam-reviewer",
            trace_id=f"exam-trace-{candidate.candidate_id}",
            idempotency_key=f"exam-idempotency-{candidate.candidate_id}",
            occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
            evidence=tuple(
                item.model_copy(
                    update={"evidence_kind": OccurrenceEvidenceKind.INDEPENDENT_SITTING}
                )
                for item in candidate.asset_evidence
            ),
            reason="reviewed independent sitting evidence",
        )
        occurrence_repository.record_decision(decision)
    RelationalCorpusDiscoveryRepository(engine).store_run(snapshot, discovery)
    derivation = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=occurrence_repository.list_occurrences(snapshot.snapshot_id),
    )
    RelationalCorpusQuestionOccurrenceRepository(engine).store_derivation(
        snapshot,
        discovery,
        derivation,
    )
    projection = VectorProjection()
    context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="cluster-test",
        trace_id="cluster-test-trace",
        purpose="cluster-test-projection",
    )
    projection.rebuild(
        (
            VectorProjectionInput(
                occurrence=occurrence,
                scope=ProjectionScope(kind=ContentScopeKind.PUBLIC),
            )
            for occurrence in derivation.occurrences
        ),
        context=context,
    )
    records = projection.list_records(context)
    candidates = generate_question_cluster_candidates(
        records,
        derivation.occurrences,
        context=context,
        snapshot_id=snapshot.snapshot_id,
    )
    return engine, snapshot, candidates, derivation, records, context


def _decision(
    candidate_id: str,
    candidate_set: QuestionClusterCandidateSet,
) -> QuestionClusterReviewDecision:
    candidate = next(item for item in candidate_set.candidates if item.candidate_id == candidate_id)
    return build_question_cluster_review_decision(
        candidate,
        decision=ReviewDecisionValue.ACCEPT,
        reviewer_user_id="cluster-reviewer",
        trace_id=f"cluster-trace-{candidate.candidate_id}",
        idempotency_key=f"cluster-idempotency-{candidate.candidate_id}",
        occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
        reason="reviewed both original source locations and feature evidence",
    )


def test_cluster_repository_replays_acceptance_and_rejects_overlap(tmp_path: Path) -> None:
    engine, snapshot, candidate_set, derivation, records, context = _fixture(tmp_path)
    repository = RelationalCorpusQuestionClusterRepository(engine)

    assert repository.store_candidate_set(snapshot, candidate_set) == candidate_set
    assert repository.store_candidate_set(snapshot, candidate_set) == candidate_set
    assert repository.list_candidates(snapshot.snapshot_id) == candidate_set.candidates

    overlapping_set = generate_question_cluster_candidates(
        records,
        derivation.occurrences,
        context=context,
        snapshot_id=snapshot.snapshot_id,
        similarity_threshold=0.5,
    )
    assert (
        overlapping_set.candidates[0].occurrence_ids == candidate_set.candidates[0].occurrence_ids
    )
    repository.store_candidate_set(snapshot, overlapping_set)

    first_decision = _decision(candidate_set.candidates[0].candidate_id, candidate_set)
    assert repository.record_decision(first_decision) == first_decision
    assert repository.record_decision(first_decision) == first_decision
    assert len(repository.list_clusters(snapshot.snapshot_id)) == 1
    assert len(repository.list_memberships(snapshot.snapshot_id)) == 3

    second_decision = _decision(overlapping_set.candidates[0].candidate_id, overlapping_set)
    with pytest.raises(CorpusRepositoryConflict, match="overlap"):
        repository.record_decision(second_decision)

    conflict = first_decision.model_copy(
        update={"reason": "conflicting audit reason", "idempotency_key": "other-key"}
    )
    with pytest.raises(CorpusRepositoryConflict, match="conflicting review"):
        repository.record_decision(conflict)

    with engine.connect() as connection:
        counts = {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "question_cluster_candidate_sets",
                "question_cluster_candidates",
                "question_cluster_decisions",
                "question_clusters",
                "question_cluster_memberships",
            )
        }
    assert counts == {
        "question_cluster_candidate_sets": 2,
        "question_cluster_candidates": 2,
        "question_cluster_decisions": 1,
        "question_clusters": 1,
        "question_cluster_memberships": 3,
    }
