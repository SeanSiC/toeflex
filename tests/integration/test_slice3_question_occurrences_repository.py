"""Relational replay and source-integrity tests for Question Occurrences."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.corpus_intelligence import (
    CandidateSubjectType,
    CorpusRepositoryConflict,
    OccurrenceEvidenceKind,
    OccurrenceReviewDecision,
    RelationalCorpusDiscoveryRepository,
    RelationalCorpusOccurrenceRepository,
    RelationalCorpusQuestionOccurrenceRepository,
    RelationalCorpusSnapshotRepository,
    ReviewDecisionValue,
    SourceAssetEvidence,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
)

from tools.migrations import apply


def test_question_occurrence_repository_replays_and_preserves_locations_and_features(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    (root / "Reading" / "set.txt").write_text(
        "Reading\nPassage: shared\nQuestion 1\nQuestion 2\n",
        encoding="utf-8",
    )
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    candidate_set = generate_occurrence_candidates(snapshot)
    exam_candidate = candidate_set.exam_occurrence_candidates[0]
    asset = exam_candidate.asset_evidence[0]
    decision = OccurrenceReviewDecision(
        decision_id="decision-accepted",
        snapshot_id=snapshot.snapshot_id,
        subject_type=CandidateSubjectType.EXAM_OCCURRENCE,
        candidate_id=exam_candidate.candidate_id,
        decision=ReviewDecisionValue.ACCEPT,
        reviewer_user_id="reviewer-1",
        trace_id="trace-accepted",
        idempotency_key="idempotency-accepted",
        occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
        evidence=(
            SourceAssetEvidence(
                snapshot_id=asset.snapshot_id,
                relative_path=asset.relative_path,
                source_package_id=asset.source_package_id,
                sha256=asset.sha256,
                evidence_kind=OccurrenceEvidenceKind.INDEPENDENT_SITTING,
                note="reviewer attested this sitting",
            ),
        ),
        reason="independent sitting evidence reviewed",
    )
    database_url = f"sqlite:///{tmp_path / 'question-occurrences.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    RelationalCorpusSnapshotRepository(engine).store_snapshot(snapshot)
    RelationalCorpusOccurrenceRepository(engine).store_candidate_set(snapshot, candidate_set)
    accepted_repository = RelationalCorpusOccurrenceRepository(engine)
    accepted_repository.record_decision(decision)
    RelationalCorpusDiscoveryRepository(engine).store_run(snapshot, discovery)
    derivation = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=accepted_repository.list_occurrences(snapshot.snapshot_id),
    )
    repository = RelationalCorpusQuestionOccurrenceRepository(engine)

    assert derivation.complete is True
    assert repository.store_derivation(snapshot, discovery, derivation) == derivation
    assert repository.store_derivation(snapshot, discovery, derivation) == derivation
    assert repository.get_derivation(derivation.derivation_id) == derivation
    assert repository.list_occurrences(derivation.derivation_id) == derivation.occurrences
    assert repository.list_findings(derivation.derivation_id) == derivation.findings
    with engine.connect() as connection:
        counts = {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "question_occurrence_derivations",
                "question_occurrences",
                "question_occurrence_locations",
                "question_occurrence_features",
                "question_occurrence_findings",
            )
        }
    assert counts["question_occurrence_derivations"] == 1
    assert counts["question_occurrences"] == len(derivation.occurrences)
    assert counts["question_occurrence_locations"] == len(derivation.occurrences)
    assert counts["question_occurrence_features"] == derivation.feature_component_count
    assert counts["question_occurrence_findings"] == len(derivation.findings)

    conflict = derivation.model_copy(update={"derivation_version": "slice3.conflict.v1"})
    with pytest.raises(CorpusRepositoryConflict, match="identity conflicts"):
        repository.store_derivation(snapshot, discovery, conflict)


def test_question_occurrence_repository_preserves_raw_duplicate_blockers(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    source = "Reading\nQuestion 1\n"
    (root / "Reading.txt").write_text(source, encoding="utf-8")
    (root / "Reading-copy.txt").write_text(source, encoding="utf-8")
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    candidate_set = generate_occurrence_candidates(snapshot)
    derivation = derive_question_occurrences(
        snapshot,
        discovery,
        candidate_set=candidate_set,
    )

    database_url = f"sqlite:///{tmp_path / 'blocked.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    RelationalCorpusSnapshotRepository(engine).store_snapshot(snapshot)
    RelationalCorpusDiscoveryRepository(engine).store_run(snapshot, discovery)
    RelationalCorpusOccurrenceRepository(engine).store_candidate_set(snapshot, candidate_set)
    repository = RelationalCorpusQuestionOccurrenceRepository(engine)
    repository.store_derivation(snapshot, discovery, derivation)

    stored = repository.list_findings(derivation.derivation_id)
    raw_duplicate_findings = [
        finding for finding in stored if finding.raw_duplicate_candidate_id is not None
    ]
    assert len(raw_duplicate_findings) == 1
    assert raw_duplicate_findings[0].raw_duplicate_candidate_id == (
        candidate_set.raw_duplicate_candidates[0].candidate_id
    )
