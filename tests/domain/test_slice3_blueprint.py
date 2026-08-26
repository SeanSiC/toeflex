"""Deterministic Blueprint ranking and coverage evidence tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    BlueprintBlockerCode,
    BlueprintDerivationConflict,
    BlueprintSectionInput,
    ContentScopeKind,
    CorpusDerivedBlueprint,
    DiscoverySection,
    ExamOccurrence,
    OccurrenceEvidenceKind,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionCluster,
    QuestionClusterMembership,
    QuestionClusterReviewDecision,
    QuestionOccurrenceDerivation,
    ReviewDecisionValue,
    SourceAssetEvidence,
    VectorProjection,
    VectorProjectionAccessContext,
    VectorProjectionInput,
    accept_question_cluster_candidate,
    build_question_cluster_review_decision,
    derive_corpus_blueprint,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_question_cluster_candidates,
)


def _fixture(
    tmp_path: Path,
) -> tuple[
    QuestionOccurrenceDerivation,
    tuple[QuestionCluster, ...],
    tuple[QuestionClusterMembership, ...],
    tuple[QuestionClusterReviewDecision, ...],
]:
    root = tmp_path / "corpus"
    for section in DiscoverySection:
        section_dir = root / section.value.title()
        section_dir.mkdir(parents=True)
        for ordinal in (1, 2):
            (section_dir / f"set-{ordinal}.txt").write_text(
                f"{section.value.title()}\nPassage: shared stimulus\nQuestion 1\n",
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
    derivation = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=accepted,
    )
    context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="blueprint-worker",
        trace_id="trace-blueprint",
        purpose="derive-blueprint-test",
    )
    projection = VectorProjection()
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
    candidates = generate_question_cluster_candidates(
        projection.list_records(context),
        derivation.occurrences,
        context=context,
        snapshot_id=snapshot.snapshot_id,
    )
    clusters: list[QuestionCluster] = []
    memberships: list[QuestionClusterMembership] = []
    decisions = []
    for candidate in candidates.candidates:
        decision = build_question_cluster_review_decision(
            candidate,
            decision=ReviewDecisionValue.ACCEPT,
            reviewer_user_id="cluster-reviewer",
            trace_id=f"trace-{candidate.candidate_id}",
            idempotency_key=f"idempotency-{candidate.candidate_id}",
            occurred_at=datetime(2026, 8, 24, tzinfo=UTC),
            reason="reviewed source-bound same-original evidence",
        )
        cluster, cluster_memberships = accept_question_cluster_candidate(candidate, decision)
        clusters.append(cluster)
        memberships.extend(cluster_memberships)
        decisions.append(decision)
    return derivation, tuple(clusters), tuple(memberships), tuple(decisions)


def _blueprint(
    derivation: QuestionOccurrenceDerivation,
    clusters: tuple[QuestionCluster, ...],
    memberships: tuple[QuestionClusterMembership, ...],
    decisions: tuple[QuestionClusterReviewDecision, ...],
    *,
    section_inputs: tuple[BlueprintSectionInput, ...] = (),
    unassigned_occurrence_count: int = 0,
    scope: ProjectionScope | None = None,
    visible_occurrence_ids: tuple[str, ...] | None = None,
    required_coverage: float = 0.8,
) -> CorpusDerivedBlueprint:
    return derive_corpus_blueprint(
        snapshot_id=derivation.snapshot_id,
        derivation=derivation,
        candidate_set_id="cluster-candidate-set-domain-fixture",
        clusters=clusters,
        memberships=memberships,
        decisions=decisions,
        section_inputs=section_inputs,
        unassigned_occurrence_count=unassigned_occurrence_count,
        scope=scope or ProjectionScope(kind=ContentScopeKind.PUBLIC),
        visible_occurrence_ids=visible_occurrence_ids,
        required_coverage=required_coverage,
    )


def test_blueprint_ranks_all_four_sections_and_keeps_publication_separate(
    tmp_path: Path,
) -> None:
    derivation, clusters, memberships, decisions = _fixture(tmp_path)
    first = _blueprint(derivation, clusters, memberships, decisions)
    second = _blueprint(
        derivation,
        tuple(reversed(clusters)),
        tuple(reversed(memberships)),
        tuple(reversed(decisions)),
    )

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.complete is True
    assert [item.section for item in first.coverage_report.sections] == list(DiscoverySection)
    assert all(
        item.coverage_met and item.planned_coverage == 1.0
        for item in first.coverage_report.sections
    )
    assert all(
        item.publication_ready_occurrence_count == 0 and item.publication_ready_coverage == 0.0
        for item in first.coverage_report.sections
    )
    assert all(item.frequency == 2 for item in first.ranked_clusters)
    assert all(item.selected for item in first.ranked_clusters)


def test_unresolved_and_unassigned_findings_block_without_section_guessing(tmp_path: Path) -> None:
    derivation, clusters, memberships, decisions = _fixture(tmp_path)
    baseline = _blueprint(derivation, clusters, memberships, decisions)
    unresolved = _blueprint(
        derivation,
        clusters,
        memberships,
        decisions,
        section_inputs=(
            BlueprintSectionInput(
                section=DiscoverySection.READING,
                unresolved_occurrence_count=1,
            ),
        ),
        unassigned_occurrence_count=1,
    )
    reading_report = unresolved.coverage_report.sections[0]
    assert reading_report.denominator == 3
    assert reading_report.planned_occurrence_count == 2
    assert reading_report.planned_coverage < baseline.coverage_report.sections[0].planned_coverage
    assert reading_report.blocker_codes == (BlueprintBlockerCode.COVERAGE_BELOW_TARGET,)
    assert unresolved.coverage_report.unassigned_occurrence_count == 1
    assert BlueprintBlockerCode.UNASSIGNED_OCCURRENCES in unresolved.blocker_codes


def test_visible_occurrence_without_reviewed_primary_membership_stays_in_denominator(
    tmp_path: Path,
) -> None:
    derivation, clusters, memberships, decisions = _fixture(tmp_path)
    reading_cluster = next(item for item in clusters if item.section is DiscoverySection.READING)
    result = _blueprint(
        derivation,
        tuple(item for item in clusters if item is not reading_cluster),
        tuple(item for item in memberships if item.cluster_id != reading_cluster.cluster_id),
        tuple(
            item for item in decisions if item.candidate_id != reading_cluster.origin_candidate_id
        ),
    )
    reading_report = result.coverage_report.sections[0]
    assert reading_report.denominator == 2
    assert reading_report.planned_coverage == 0.0
    assert BlueprintBlockerCode.COVERAGE_BELOW_TARGET in reading_report.blocker_codes
    assert result.complete is False


def test_unclustered_occurrences_stay_in_denominator_without_forcing_full_coverage(
    tmp_path: Path,
) -> None:
    derivation, clusters, memberships, decisions = _fixture(tmp_path)
    extras = tuple(
        next(item for item in derivation.occurrences if item.section is section).model_copy(
            update={"occurrence_id": f"unclustered-{section.value}"}
        )
        for section in DiscoverySection
    )
    expanded = derivation.model_copy(update={"occurrences": (*derivation.occurrences, *extras)})
    result = _blueprint(
        expanded,
        clusters,
        memberships,
        decisions,
        required_coverage=0.6,
    )

    assert result.complete is True
    assert all(section.denominator == 3 for section in result.coverage_report.sections)
    assert all(
        section.planned_occurrence_count == 2 and section.planned_coverage > 0.6
        for section in result.coverage_report.sections
    )


def test_private_blueprint_requires_explicit_scope_and_does_not_leak_public_ids(
    tmp_path: Path,
) -> None:
    derivation, clusters, memberships, decisions = _fixture(tmp_path)
    private_scope = ProjectionScope(
        kind=ContentScopeKind.INSTITUTION_PRIVATE,
        institution_id="institution-a",
    )
    private_cluster = next(item for item in clusters if item.section is DiscoverySection.READING)
    private_evidence = tuple(
        item.model_copy(update={"scope": private_scope}) for item in private_cluster.member_evidence
    )
    original_cluster_id = private_cluster.cluster_id
    private_cluster_id = f"private-{private_cluster.cluster_id}"
    private_cluster = private_cluster.model_copy(
        update={
            "cluster_id": private_cluster_id,
            "scope": private_scope,
            "member_evidence": private_evidence,
        }
    )
    private_memberships = tuple(
        item.model_copy(
            update={
                "cluster_id": private_cluster_id,
                "membership_id": f"private-{item.membership_id}",
                "scope": private_scope,
            }
        )
        for item in memberships
        if item.cluster_id == original_cluster_id
    )
    private_decision = next(
        item for item in decisions if item.candidate_id == private_cluster.origin_candidate_id
    ).model_copy(
        update={
            "scope": private_scope,
            "evidence": private_evidence,
        }
    )
    with pytest.raises(BlueprintDerivationConflict, match="explicit visible"):
        _blueprint(
            derivation,
            (private_cluster,),
            private_memberships,
            (private_decision,),
            scope=private_scope,
        )
    public = _blueprint(
        derivation,
        clusters + (private_cluster,),
        memberships,
        decisions + (private_decision,),
    )
    assert private_cluster.cluster_id not in {item.cluster_id for item in public.ranked_clusters}
    private = _blueprint(
        derivation,
        (private_cluster,),
        private_memberships,
        (private_decision,),
        scope=private_scope,
        visible_occurrence_ids=tuple(item.occurrence_id for item in private_memberships),
    )
    assert all(item.scope.key == private_scope.key for item in private.ranked_clusters)
