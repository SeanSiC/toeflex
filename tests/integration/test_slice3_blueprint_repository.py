"""Relational Blueprint persistence, source binding, and replay tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, text
from toeflex_cloud.corpus_intelligence import (
    BlueprintSectionInput,
    CandidateSubjectType,
    ContentScopeKind,
    CorpusRepositoryConflict,
    CorpusSnapshot,
    DiscoverySection,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionClusterCandidateSet,
    QuestionClusterReviewDecision,
    QuestionOccurrenceDerivation,
    RelationalCorpusBlueprintRepository,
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
    derive_corpus_blueprint,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
    generate_question_cluster_candidates,
)

from tools.migrations import _config, apply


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
        tuple(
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


def test_blueprint_repository_replays_and_rejects_conflicting_identity(tmp_path: Path) -> None:
    engine, snapshot, candidate_set, derivation, _records, _context = _fixture(tmp_path)
    clusters = RelationalCorpusQuestionClusterRepository(engine)
    clusters.store_candidate_set(snapshot, candidate_set)
    decision = _decision(candidate_set.candidates[0].candidate_id, candidate_set)
    clusters.record_decision(decision)
    blueprint = derive_corpus_blueprint(
        snapshot_id=snapshot.snapshot_id,
        derivation=derivation,
        candidate_set_id=candidate_set.candidate_set_id,
        clusters=clusters.list_clusters(snapshot.snapshot_id),
        memberships=clusters.list_memberships(snapshot.snapshot_id),
        decisions=clusters.list_decisions(snapshot.snapshot_id),
        section_inputs=(
            BlueprintSectionInput(
                section=DiscoverySection.READING,
                unresolved_occurrence_count=1,
            ),
        ),
        scope=ProjectionScope(kind=ContentScopeKind.PUBLIC),
        clustering_version=candidate_set.clustering_version,
    )
    repository = RelationalCorpusBlueprintRepository(engine)
    assert repository.store_blueprint(snapshot, blueprint) == blueprint
    assert repository.store_blueprint(snapshot, blueprint) == blueprint
    assert repository.get_blueprint(blueprint.blueprint_id) == blueprint
    assert repository.list_blueprints(snapshot.snapshot_id) == (blueprint,)

    conflict = blueprint.model_copy(update={"accepted_decision_ids": ("conflicting-decision",)})
    with pytest.raises(CorpusRepositoryConflict, match="identity conflicts"):
        repository.store_blueprint(snapshot, conflict)

    fabricated_denominator = derive_corpus_blueprint(
        snapshot_id=snapshot.snapshot_id,
        derivation=derivation,
        candidate_set_id=candidate_set.candidate_set_id,
        clusters=clusters.list_clusters(snapshot.snapshot_id),
        memberships=clusters.list_memberships(snapshot.snapshot_id),
        decisions=clusters.list_decisions(snapshot.snapshot_id),
        scope=ProjectionScope(kind=ContentScopeKind.PUBLIC),
        clustering_version=candidate_set.clustering_version,
        unassigned_occurrence_count=1,
    )
    with pytest.raises(CorpusRepositoryConflict, match="unassigned"):
        repository.store_blueprint(snapshot, fabricated_denominator)


def test_blueprint_migration_head_is_available(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'blueprint-migration.sqlite3'}"
    apply(database_url)


def test_review_migration_backfills_existing_blueprint_source_bindings(
    tmp_path: Path,
) -> None:
    engine, snapshot, candidate_set, derivation, _records, _context = _fixture(tmp_path)
    clusters = RelationalCorpusQuestionClusterRepository(engine)
    clusters.store_candidate_set(snapshot, candidate_set)
    clusters.record_decision(_decision(candidate_set.candidates[0].candidate_id, candidate_set))
    blueprint = derive_corpus_blueprint(
        snapshot_id=snapshot.snapshot_id,
        derivation=derivation,
        candidate_set_id=candidate_set.candidate_set_id,
        clusters=clusters.list_clusters(snapshot.snapshot_id),
        memberships=clusters.list_memberships(snapshot.snapshot_id),
        decisions=clusters.list_decisions(snapshot.snapshot_id),
        scope=ProjectionScope(kind=ContentScopeKind.PUBLIC),
        clustering_version=candidate_set.clustering_version,
    )
    RelationalCorpusBlueprintRepository(engine).store_blueprint(snapshot, blueprint)
    database_url = str(engine.url)
    engine.dispose()

    command.downgrade(_config(database_url), "20260824_0012")
    with create_engine(database_url).begin() as connection:
        payload = json.loads(
            connection.execute(
                text(
                    "SELECT payload_json FROM corpus_blueprints WHERE blueprint_id = :blueprint_id"
                ),
                {"blueprint_id": blueprint.blueprint_id},
            ).scalar_one()
        )
        payload.pop("derivation_id")
        payload.pop("candidate_set_id")
        connection.execute(
            text(
                "UPDATE corpus_blueprints SET payload_json = :payload_json "
                "WHERE blueprint_id = :blueprint_id"
            ),
            {
                "blueprint_id": blueprint.blueprint_id,
                "payload_json": json.dumps(payload, sort_keys=True, separators=(",", ":")),
            },
        )

    command.upgrade(_config(database_url), "head")
    restored = RelationalCorpusBlueprintRepository(database_url).get_blueprint(
        blueprint.blueprint_id
    )
    assert restored.derivation_id == derivation.derivation_id
    assert restored.candidate_set_id == candidate_set.candidate_set_id
