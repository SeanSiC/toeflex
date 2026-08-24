"""Deterministic, scoped, disposable vector projection seams."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    ContentScopeKind,
    DiscoverySection,
    ExamOccurrence,
    OccurrenceEvidenceKind,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionOccurrenceDerivation,
    SourceAssetEvidence,
    VectorProjection,
    VectorProjectionAccessContext,
    VectorProjectionConflict,
    VectorProjectionInput,
    VectorProjectionRecord,
    VectorProjectionUnavailable,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
)


def _occurrences(tmp_path: Path) -> QuestionOccurrenceDerivation:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    for name, text in (
        ("public.txt", "Reading\nPassage: shared\nQuestion 1 public\n"),
        ("private-a.txt", "Reading\nPassage: shared\nQuestion 1 private a\n"),
        ("private-b.txt", "Reading\nPassage: shared\nQuestion 1 private b\n"),
    ):
        (root / "Reading" / name).write_text(text, encoding="utf-8")
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    accepted = tuple(
        ExamOccurrence(
            occurrence_id=f"exam-{asset.relative_path.replace('/', '-')}",
            snapshot_id=snapshot.snapshot_id,
            candidate_id=f"candidate-{asset.relative_path.replace('/', '-')}",
            source_package_id=asset.source_package_id,
            asset_evidence=(
                SourceAssetEvidence(
                    snapshot_id=snapshot.snapshot_id,
                    relative_path=asset.relative_path,
                    source_package_id=asset.source_package_id,
                    sha256=asset.sha256,
                    evidence_kind=OccurrenceEvidenceKind.INDEPENDENT_SITTING,
                    note="reviewed synthetic sitting",
                ),
            ),
            decision_id=f"decision-{asset.relative_path.replace('/', '-')}",
            reviewer_user_id="reviewer-1",
            accepted_at=datetime(2026, 8, 24, tzinfo=UTC),
        )
        for asset in snapshot.assets
        if asset.status.value == "eligible"
    )
    return derive_question_occurrences(snapshot, discovery, accepted_exam_occurrences=accepted)


def _inputs(derivation: QuestionOccurrenceDerivation) -> tuple[VectorProjectionInput, ...]:
    scopes = (
        ProjectionScope(kind=ContentScopeKind.PUBLIC),
        ProjectionScope(kind=ContentScopeKind.INSTITUTION_PRIVATE, institution_id="institution-a"),
        ProjectionScope(kind=ContentScopeKind.INSTITUTION_PRIVATE, institution_id="institution-b"),
    )
    return tuple(
        VectorProjectionInput(occurrence=occurrence, scope=scopes[index])
        for index, occurrence in enumerate(derivation.occurrences)
    )


def _context(
    mode: ProjectionAccessMode,
    *,
    institution_id: str | None = None,
    trace_id: str = "trace-vector-1",
) -> VectorProjectionAccessContext:
    return VectorProjectionAccessContext(
        mode=mode,
        actor_user_id="actor-1",
        institution_id=institution_id,
        trace_id=trace_id,
        purpose="synthetic-vector-test",
    )


def test_projection_is_deterministic_and_isolates_private_scopes(tmp_path: Path) -> None:
    derivation = _occurrences(tmp_path)
    inputs = _inputs(derivation)
    projection = VectorProjection()

    internal = _context(ProjectionAccessMode.PLATFORM_INTERNAL)
    first = projection.rebuild(inputs, context=internal)
    second = projection.rebuild(tuple(reversed(inputs)), context=internal)

    assert first.source_digest == second.source_digest
    assert (
        projection.count(_context(ProjectionAccessMode.INSTITUTION, institution_id="institution-a"))
        == 2
    )
    assert (
        projection.count(_context(ProjectionAccessMode.INSTITUTION, institution_id="institution-b"))
        == 2
    )
    a_ids = {
        record.occurrence_id
        for record in projection.list_records(
            _context(ProjectionAccessMode.INSTITUTION, institution_id="institution-a")
        )
    }
    b_ids = {
        record.occurrence_id
        for record in projection.list_records(
            _context(ProjectionAccessMode.INSTITUTION, institution_id="institution-b")
        )
    }
    assert not (a_ids & {inputs[2].occurrence.occurrence_id})
    assert not (b_ids & {inputs[1].occurrence.occurrence_id})
    a_matches = projection.search_text(
        "private a",
        _context(ProjectionAccessMode.INSTITUTION, institution_id="institution-a"),
        limit=10,
    )
    b_matches = projection.search_text(
        "private b",
        _context(ProjectionAccessMode.INSTITUTION, institution_id="institution-b"),
        limit=10,
    )
    assert all(match.record.scope.institution_id in {None, "institution-a"} for match in a_matches)
    assert all(match.record.scope.institution_id in {None, "institution-b"} for match in b_matches)
    assert [event.action for event in projection.audit_events(internal)] == [
        "rebuild",
        "rebuild",
        "list",
        "list",
        "list",
        "list",
        "search",
        "search",
    ]


def test_other_institution_cannot_change_visible_count_or_ranking(tmp_path: Path) -> None:
    derivation = _occurrences(tmp_path)
    inputs = _inputs(derivation)
    internal = _context(ProjectionAccessMode.PLATFORM_INTERNAL)
    institution_a = _context(
        ProjectionAccessMode.INSTITUTION,
        institution_id="institution-a",
    )
    visible_inputs = tuple(
        item for item in inputs if item.scope.institution_id in {None, "institution-a"}
    )
    projection = VectorProjection()
    projection.rebuild(visible_inputs, context=internal)
    before_ids = tuple(record.occurrence_id for record in projection.list_records(institution_a))
    before_ranking = tuple(
        (match.record.occurrence_id, match.score)
        for match in projection.search_text("shared question", institution_a, limit=10)
    )

    projection.rebuild(inputs, context=internal)
    after_ids = tuple(record.occurrence_id for record in projection.list_records(institution_a))
    after_ranking = tuple(
        (match.record.occurrence_id, match.score)
        for match in projection.search_text("shared question", institution_a, limit=10)
    )

    assert after_ids == before_ids
    assert after_ranking == before_ranking


def test_projection_drop_rebuild_preserves_source_and_missing_features(tmp_path: Path) -> None:
    derivation = _occurrences(tmp_path)
    inputs = _inputs(derivation)
    projection = VectorProjection()
    before = derivation.model_dump_json()
    internal = _context(ProjectionAccessMode.PLATFORM_INTERNAL)
    rebuilt = projection.rebuild(inputs, context=internal)
    projection.drop(context=internal)

    with pytest.raises(VectorProjectionUnavailable, match="projection unavailable"):
        projection.count(_context(ProjectionAccessMode.INSTITUTION, institution_id="institution-a"))

    restored = projection.rebuild(inputs, context=internal)
    assert before == derivation.model_dump_json()
    assert restored.source_digest_before == rebuilt.source_digest
    assert restored.source_digest == rebuilt.source_digest
    record = projection.list_records(
        _context(ProjectionAccessMode.INSTITUTION, institution_id="institution-a")
    )[0]
    assert {feature.kind.value for feature in record.feature_digests} == {
        "original_content",
        "stimulus",
        "response",
        "answer",
    }
    assert {feature.kind.value for feature in record.feature_digests if not feature.included} == {
        "response",
        "answer",
    }
    assert "item_form" not in record.model_dump()
    assert "learning_objective" not in record.model_dump()


def test_scope_and_platform_access_require_explicit_context(tmp_path: Path) -> None:
    derivation = _occurrences(tmp_path)
    projection = VectorProjection()
    with pytest.raises(VectorProjectionConflict, match="platform-internal context"):
        projection.rebuild(_inputs(derivation))
    projection.rebuild(
        _inputs(derivation), context=_context(ProjectionAccessMode.PLATFORM_INTERNAL)
    )

    with pytest.raises(ValueError, match="institution owner"):
        ProjectionScope(kind=ContentScopeKind.INSTITUTION_PRIVATE)
    with pytest.raises(ValueError, match="institution id"):
        VectorProjectionAccessContext(
            mode=ProjectionAccessMode.INSTITUTION,
            actor_user_id="actor-1",
            trace_id="trace-1",
            purpose="test",
        )
    internal = _context(ProjectionAccessMode.PLATFORM_INTERNAL, trace_id="trace-internal")
    assert projection.count(internal) == 3
    assert projection.audit_events(internal)[-1].trace_id == "trace-internal"
    with pytest.raises(VectorProjectionConflict, match="platform-internal context"):
        projection.audit_events(
            _context(ProjectionAccessMode.INSTITUTION, institution_id="institution-a")
        )


def test_projection_record_rejects_unbound_scope_and_source() -> None:
    with pytest.raises(ValueError):
        VectorProjectionRecord(
            projection_record_id="record-1",
            occurrence_id="occurrence-1",
            snapshot_id="0" * 64,
            discovery_run_id="run-1",
            derivation_version="slice3.question-occurrences.v1",
            canonical_version="slice3.question-occurrences.v1",
            section=DiscoverySection.READING,
            scope=ProjectionScope(kind=ContentScopeKind.PUBLIC, institution_id="wrong"),
            source_package_id="package-1",
            source_relative_path="Reading/item.txt",
            source_sha256="0" * 64,
            feature_digests=(),
            values=(0.0, 1.0),
        )
