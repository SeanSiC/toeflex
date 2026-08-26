"""Deterministic, review-safe Question Cluster candidate seams."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from toeflex_cloud.corpus_intelligence import (
    ContentScopeKind,
    DiscoverySection,
    ExamOccurrence,
    OccurrenceEvidenceKind,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionOccurrenceDerivation,
    ReviewDecisionValue,
    SourceAssetEvidence,
    VectorProjection,
    VectorProjectionAccessContext,
    VectorProjectionInput,
    VectorProjectionRecord,
    accept_question_cluster_candidate,
    build_question_cluster_review_decision,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_question_cluster_candidates,
)


def _derivation(tmp_path: Path) -> QuestionOccurrenceDerivation:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    for name in ("a.txt", "b.txt", "c.txt"):
        (root / "Reading" / name).write_text(
            "Reading\nPassage: shared stimulus\nQuestion 1\n",
            encoding="utf-8",
        )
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
    )
    return derive_question_occurrences(snapshot, discovery, accepted_exam_occurrences=accepted)


def _records(
    derivation: QuestionOccurrenceDerivation,
) -> tuple[tuple[VectorProjectionRecord, ...], VectorProjectionAccessContext]:
    projection = VectorProjection()
    context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="platform-worker",
        trace_id="trace-clustering-test",
        purpose="candidate-generation-test",
    )
    projection.rebuild(
        (
            # Candidate generation is deliberately supplied only the visible
            # records returned by the scoped projection seam.
            VectorProjectionInput(
                occurrence=occurrence,
                scope=ProjectionScope(kind=ContentScopeKind.PUBLIC),
            )
            for occurrence in derivation.occurrences
        ),
        context=context,
    )
    return projection.list_records(context), context


def test_cluster_candidates_are_deterministic_and_show_side_by_side_evidence(
    tmp_path: Path,
) -> None:
    derivation = _derivation(tmp_path)
    records, context = _records(derivation)

    first = generate_question_cluster_candidates(records, derivation.occurrences, context=context)
    second = generate_question_cluster_candidates(
        tuple(reversed(records)),
        tuple(reversed(derivation.occurrences)),
        context=context,
    )

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert len(first.candidates) == 1
    candidate = first.candidates[0]
    assert candidate.status.value == "review_required"
    assert candidate.left.occurrence_id != candidate.right.occurrence_id
    assert (
        candidate.left.source_location.relative_path
        != candidate.right.source_location.relative_path
    )
    assert candidate.left.snapshot_id == candidate.snapshot_id
    assert candidate.right.snapshot_id == candidate.snapshot_id
    assert candidate.left.section is candidate.section is candidate.right.section
    assert candidate.similarity_score == 1.0
    assert len(candidate.occurrence_ids) == 3
    assert len(candidate.pair_evidence) == 3
    assert len(candidate.feature_reasons) == 4
    assert candidate.missing_feature_kinds == ("response", "answer")
    assert "item_form" not in candidate.model_dump()
    assert "learning_objective" not in candidate.model_dump()


def test_cluster_candidates_never_cross_sections_or_private_scopes(
    tmp_path: Path,
) -> None:
    derivation = _derivation(tmp_path)
    mixed_occurrences = (
        derivation.occurrences[0].model_copy(
            update={
                "section": DiscoverySection.LISTENING,
                "source_location": derivation.occurrences[0].source_location.model_copy(
                    update={"section": DiscoverySection.LISTENING}
                ),
            }
        ),
        *derivation.occurrences[1:],
    )
    mixed_derivation = derivation.model_copy(update={"occurrences": mixed_occurrences})
    mixed_records, context = _records(mixed_derivation)
    mixed_candidates = generate_question_cluster_candidates(
        mixed_records,
        mixed_derivation.occurrences,
        context=context,
    )
    assert len(mixed_candidates.candidates) == 1
    assert all(
        candidate.section is DiscoverySection.READING for candidate in mixed_candidates.candidates
    )
    assert all(
        candidate.left.section is candidate.right.section
        for candidate in mixed_candidates.candidates
    )

    projection = VectorProjection()
    internal = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="platform-worker",
        trace_id="trace-private-test",
        purpose="private-scope-test",
    )
    scopes = (
        ProjectionScope(kind=ContentScopeKind.PUBLIC),
        ProjectionScope(
            kind=ContentScopeKind.INSTITUTION_PRIVATE,
            institution_id="institution-a",
        ),
        ProjectionScope(
            kind=ContentScopeKind.INSTITUTION_PRIVATE,
            institution_id="institution-b",
        ),
    )
    projection.rebuild(
        tuple(
            VectorProjectionInput(occurrence=item, scope=scope)
            for item, scope in zip(derivation.occurrences, scopes, strict=True)
        ),
        context=internal,
    )
    institution_context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.INSTITUTION,
        actor_user_id="institution-reviewer",
        institution_id="institution-a",
        trace_id="trace-institution-a",
        purpose="institution-cluster-review",
    )
    scoped = generate_question_cluster_candidates(
        projection.list_records(internal),
        derivation.occurrences,
        context=institution_context,
    )
    assert scoped.visible_scopes == ("institution:institution-a", "public")
    assert set(scoped.visible_occurrence_ids) == {
        derivation.occurrences[0].occurrence_id,
        derivation.occurrences[1].occurrence_id,
    }
    assert all(
        "institution-b" not in candidate.model_dump_json() for candidate in scoped.candidates
    )


def test_cluster_acceptance_requires_explicit_review_and_retains_originals(
    tmp_path: Path,
) -> None:
    derivation = _derivation(tmp_path)
    records, context = _records(derivation)
    candidate = generate_question_cluster_candidates(
        records,
        derivation.occurrences,
        context=context,
    ).candidates[0]
    rejected = build_question_cluster_review_decision(
        candidate,
        decision=ReviewDecisionValue.REJECT,
        reviewer_user_id="reviewer-1",
        trace_id="trace-reject",
        idempotency_key="idempotency-reject",
        occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
        reason="different source locations remain unresolved",
    )
    assert rejected.decision.value == "reject"
    try:
        accept_question_cluster_candidate(candidate, rejected)
    except ValueError as exc:
        assert "accept" in str(exc)
    else:
        raise AssertionError("rejected cluster decision must not materialize a cluster")

    accepted = build_question_cluster_review_decision(
        candidate,
        decision=ReviewDecisionValue.ACCEPT,
        reviewer_user_id="reviewer-1",
        trace_id="trace-accept",
        idempotency_key="idempotency-accept",
        occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
        reason="reviewed same-original evidence",
    )
    cluster, memberships = accept_question_cluster_candidate(candidate, accepted)
    assert cluster.member_occurrence_ids == candidate.occurrence_ids
    assert len(memberships) == 3
    assert {membership.occurrence_id for membership in memberships} == set(candidate.occurrence_ids)
