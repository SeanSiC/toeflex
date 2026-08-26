"""Deterministic, review-only Blueprint and coverage derivation."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from hashlib import sha256

from .domain import (
    BLUEPRINT_POLICY_VERSION,
    BLUEPRINT_REQUIRED_COVERAGE,
    BLUEPRINT_SCHEMA_VERSION,
    BlueprintBlockerCode,
    BlueprintRankedCluster,
    BlueprintSectionCoverage,
    BlueprintSectionInput,
    ContentScopeKind,
    CorpusDerivedBlueprint,
    CoverageReport,
    DiscoverySection,
    ProjectionScope,
    QuestionCluster,
    QuestionClusterMembership,
    QuestionClusterReviewDecision,
    QuestionOccurrence,
    QuestionOccurrenceDerivation,
)


class BlueprintDerivationConflict(ValueError):
    """Inputs cannot produce a reproducible Blueprint without guessing."""


_PUBLIC_SCOPE = ProjectionScope(kind=ContentScopeKind.PUBLIC)


def _canonical_digest(value: object) -> str:
    return sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _stable_id(prefix: str, digest: str) -> str:
    return f"{prefix}-" + digest[:40]


def _section_inputs(
    values: Iterable[BlueprintSectionInput],
    derivation: QuestionOccurrenceDerivation,
    visible_ids: set[str],
) -> dict[DiscoverySection, BlueprintSectionInput]:
    supplied = tuple(values)
    by_section: dict[DiscoverySection, BlueprintSectionInput] = {}
    for value in supplied:
        if value.section in by_section:
            raise BlueprintDerivationConflict("section denominator facts must be unique")
        by_section[value.section] = value
    occurrence_counts = Counter(
        occurrence.section
        for occurrence in derivation.occurrences
        if occurrence.occurrence_id in visible_ids
    )
    result: dict[DiscoverySection, BlueprintSectionInput] = {}
    for section in DiscoverySection:
        supplied_value = by_section.get(section)
        if supplied_value is None:
            supplied_value = BlueprintSectionInput(section=section)
        actual = occurrence_counts.get(section, 0)
        if supplied_value.valid_occurrence_count is not None:
            if supplied_value.valid_occurrence_count != actual:
                raise BlueprintDerivationConflict(
                    f"valid {section.value} occurrence count does not match the visible derivation"
                )
            valid_count = supplied_value.valid_occurrence_count
        else:
            valid_count = actual
        result[section] = supplied_value.model_copy(update={"valid_occurrence_count": valid_count})
    extra = set(by_section).difference(DiscoverySection)
    if extra:
        raise BlueprintDerivationConflict("section denominator facts contain an unknown section")
    return result


def _decision_digest(
    decision: QuestionClusterReviewDecision | None,
    cluster: QuestionCluster,
) -> str:
    if decision is not None:
        return _canonical_digest(decision.model_dump(mode="json"))
    # The accepted cluster is already persisted with its immutable decision id
    # and complete member evidence.  A missing decision payload is retained as
    # an auditable digest rather than guessed as a new review decision.
    return _canonical_digest(
        {
            "accepted_decision_id": cluster.accepted_decision_id,
            "cluster_id": cluster.cluster_id,
            "member_evidence": [
                evidence.model_dump(mode="json") for evidence in cluster.member_evidence
            ],
        }
    )


def _validate_cluster(
    cluster: QuestionCluster,
    memberships: tuple[QuestionClusterMembership, ...],
    *,
    snapshot_id: str,
    clustering_version: str,
    scope: ProjectionScope,
    visible_occurrences: Mapping[str, QuestionOccurrence],
    derivation: QuestionOccurrenceDerivation,
) -> None:
    if (
        cluster.snapshot_id != snapshot_id
        or cluster.clustering_version != clustering_version
        or cluster.scope.key != scope.key
        or cluster.discovery_run_id != derivation.discovery_run_id
        or cluster.derivation_version != derivation.derivation_version
    ):
        raise BlueprintDerivationConflict("cluster does not bind the Blueprint sources")
    occurrence_ids = tuple(sorted(cluster.member_occurrence_ids))
    membership_ids = tuple(sorted(item.occurrence_id for item in memberships))
    if occurrence_ids != membership_ids:
        raise BlueprintDerivationConflict("cluster membership evidence is incomplete")
    for membership in memberships:
        occurrence = visible_occurrences.get(membership.occurrence_id)
        if occurrence is None:
            raise BlueprintDerivationConflict(
                "cluster membership is outside the explicitly visible Blueprint scope"
            )
        # The object is intentionally checked through stable attributes instead
        # of accepting a path-only frequency claim.
        if (
            membership.snapshot_id != snapshot_id
            or membership.clustering_version != clustering_version
            or membership.scope.key != scope.key
            or membership.section is not cluster.section
            or membership.source_relative_path != occurrence.source_location.relative_path
            or membership.source_sha256 != occurrence.source_sha256
            or membership.source_package_id != occurrence.source_package_id
            or membership.discovery_run_id != derivation.discovery_run_id
            or membership.derivation_version != derivation.derivation_version
            or membership.canonical_version != cluster.canonical_version
        ):
            raise BlueprintDerivationConflict("cluster membership does not bind its occurrence")


def derive_corpus_blueprint(
    *,
    snapshot_id: str,
    derivation: QuestionOccurrenceDerivation,
    candidate_set_id: str,
    clusters: Iterable[QuestionCluster] = (),
    memberships: Iterable[QuestionClusterMembership] = (),
    decisions: Iterable[QuestionClusterReviewDecision] = (),
    section_inputs: Iterable[BlueprintSectionInput] = (),
    scope: ProjectionScope = _PUBLIC_SCOPE,
    visible_occurrence_ids: Iterable[str] | None = None,
    clustering_version: str | None = None,
    policy_version: str = BLUEPRINT_POLICY_VERSION,
    required_coverage: float = BLUEPRINT_REQUIRED_COVERAGE,
    unassigned_occurrence_count: int = 0,
    upstream_blocker_count: int = 0,
) -> CorpusDerivedBlueprint:
    """Derive a deterministic Blueprint from accepted, source-bound memberships.

    The caller must provide the explicitly visible occurrence ids for an
    institution-private scope.  Unassigned occurrences are intentionally a
    global blocker and are never assigned to a section by this function.
    """

    if not 0.0 <= required_coverage <= 1.0:
        raise BlueprintDerivationConflict("required coverage must be between zero and one")
    if unassigned_occurrence_count < 0 or upstream_blocker_count < 0:
        raise BlueprintDerivationConflict("Blueprint blocker counts cannot be negative")
    if derivation.snapshot_id != snapshot_id:
        raise BlueprintDerivationConflict("Question Occurrence derivation does not bind snapshot")
    selected_clustering_version = clustering_version or "slice3.question-clustering.v1"
    if scope.is_private and visible_occurrence_ids is None:
        raise BlueprintDerivationConflict(
            "institution-private Blueprint derivation requires explicit visible occurrences"
        )
    if visible_occurrence_ids is None:
        visible_ids = {occurrence.occurrence_id for occurrence in derivation.occurrences}
    else:
        visible_ids = set(visible_occurrence_ids)
        if not visible_ids.issubset(
            {occurrence.occurrence_id for occurrence in derivation.occurrences}
        ):
            raise BlueprintDerivationConflict("visible Blueprint occurrences are unknown")
    visible_occurrences = {
        occurrence.occurrence_id: occurrence
        for occurrence in derivation.occurrences
        if occurrence.occurrence_id in visible_ids
    }
    denominator_inputs = _section_inputs(section_inputs, derivation, visible_ids)
    cluster_values = tuple(clusters)
    membership_values = tuple(memberships)
    decision_values = tuple(decision for decision in decisions if decision.scope.key == scope.key)
    decision_by_id = {decision.decision_id: decision for decision in decision_values}
    if len(decision_by_id) != len(decision_values):
        raise BlueprintDerivationConflict("cluster decision identities must be unique")
    clusters_by_id = {cluster.cluster_id: cluster for cluster in cluster_values}
    if len(clusters_by_id) != len(cluster_values):
        raise BlueprintDerivationConflict("Blueprint cluster identities must be unique")
    memberships_by_cluster: dict[str, list[QuestionClusterMembership]] = {}
    for membership in membership_values:
        if membership.scope.key != scope.key:
            continue
        memberships_by_cluster.setdefault(membership.cluster_id, []).append(membership)
    scoped_clusters = tuple(
        sorted(
            (cluster for cluster in cluster_values if cluster.scope.key == scope.key),
            key=lambda item: item.cluster_id,
        )
    )
    if any(
        decision.snapshot_id != snapshot_id
        or decision.clustering_version != selected_clustering_version
        or decision.scope.key != scope.key
        for decision in decision_values
    ):
        raise BlueprintDerivationConflict("cluster decisions do not bind the Blueprint scope")

    eligible_clusters: list[tuple[QuestionCluster, tuple[QuestionClusterMembership, ...], str]] = []
    assigned_ids: set[str] = set()
    missing_decision = False
    for cluster in scoped_clusters:
        cluster_memberships = tuple(
            sorted(
                memberships_by_cluster.get(cluster.cluster_id, ()),
                key=lambda item: item.occurrence_id,
            )
        )
        _validate_cluster(
            cluster,
            cluster_memberships,
            snapshot_id=snapshot_id,
            clustering_version=selected_clustering_version,
            scope=scope,
            visible_occurrences=visible_occurrences,
            derivation=derivation,
        )
        overlap = assigned_ids.intersection(item.occurrence_id for item in cluster_memberships)
        if overlap:
            raise BlueprintDerivationConflict("accepted primary cluster memberships overlap")
        assigned_ids.update(item.occurrence_id for item in cluster_memberships)
        decision = decision_by_id.get(cluster.accepted_decision_id)
        if decision is not None and decision.decision.value != "accept":
            raise BlueprintDerivationConflict("Blueprint clusters require accepted decisions")
        if decision is not None and decision.candidate_id != cluster.origin_candidate_id:
            raise BlueprintDerivationConflict("cluster decision does not bind its origin candidate")
        if decision is not None:
            decision_evidence = {evidence.occurrence_id: evidence for evidence in decision.evidence}
            if tuple(sorted(decision_evidence)) != tuple(sorted(cluster.member_occurrence_ids)):
                raise BlueprintDerivationConflict(
                    "accepted decision evidence does not retain every cluster occurrence"
                )
            membership_by_occurrence = {
                membership.occurrence_id: membership for membership in cluster_memberships
            }
            for occurrence_id, evidence in decision_evidence.items():
                membership = membership_by_occurrence[occurrence_id]
                if (
                    evidence.snapshot_id != membership.snapshot_id
                    or evidence.section is not membership.section
                    or evidence.scope.key != membership.scope.key
                    or evidence.source_relative_path != membership.source_relative_path
                    or evidence.source_sha256 != membership.source_sha256
                ):
                    raise BlueprintDerivationConflict(
                        "accepted decision evidence does not bind cluster source evidence"
                    )
        if decision is None:
            missing_decision = True
        eligible_clusters.append(
            (cluster, cluster_memberships, _decision_digest(decision, cluster))
        )

    occurrence_sections = {
        occurrence_id: occurrence.section
        for occurrence_id, occurrence in visible_occurrences.items()
    }
    section_ranked: dict[DiscoverySection, list[BlueprintRankedCluster]] = {
        section: [] for section in DiscoverySection
    }
    # Build a canonical source digest before assigning the derived Blueprint id.
    source_payload = {
        "snapshot_id": snapshot_id,
        "discovery_run_id": derivation.discovery_run_id,
        "derivation_id": derivation.derivation_id,
        "candidate_set_id": candidate_set_id,
        "derivation_version": derivation.derivation_version,
        "canonical_version": derivation.occurrences[0].derivation_version
        if derivation.occurrences
        else derivation.derivation_version,
        "clustering_version": selected_clustering_version,
        "policy_version": policy_version,
        "required_coverage": required_coverage,
        "scope": scope.model_dump(mode="json"),
        "visible_occurrences": [
            {
                "occurrence_id": occurrence.occurrence_id,
                "section": occurrence.section.value,
                "source_package_id": occurrence.source_package_id,
                "relative_path": occurrence.source_location.relative_path,
                "source_sha256": occurrence.source_sha256,
            }
            for occurrence in sorted(
                visible_occurrences.values(), key=lambda item: item.occurrence_id
            )
        ],
        "section_inputs": [item.model_dump(mode="json") for item in denominator_inputs.values()],
        "clusters": [
            {
                "cluster": cluster.model_dump(mode="json"),
                "memberships": [item.model_dump(mode="json") for item in memberships_for_cluster],
                "decision_digest": digest,
            }
            for cluster, memberships_for_cluster, digest in eligible_clusters
        ],
        "decisions": [
            decision.model_dump(mode="json")
            for decision in sorted(decision_values, key=lambda item: item.decision_id)
        ],
        "unassigned_occurrence_count": unassigned_occurrence_count,
        "upstream_blocker_count": upstream_blocker_count,
        "derivation_blocked_count": derivation.blocked_count,
    }
    source_digest = _canonical_digest(source_payload)
    blueprint_id = _stable_id("blueprint", source_digest)

    # Validate that each accepted membership is a source-bound occurrence in
    # the same section.  Frequency is the membership count, never file count.
    for cluster, cluster_memberships, decision_digest in eligible_clusters:
        if any(
            occurrence_sections[item.occurrence_id] is not cluster.section
            for item in cluster_memberships
        ):
            raise BlueprintDerivationConflict("cluster membership crosses sections")
        frequency = len(cluster_memberships)
        section_ranked[cluster.section].append(
            BlueprintRankedCluster(
                blueprint_id=blueprint_id,
                snapshot_id=snapshot_id,
                clustering_version=selected_clustering_version,
                policy_version=policy_version,
                discovery_run_id=cluster.discovery_run_id,
                derivation_version=cluster.derivation_version,
                canonical_version=cluster.canonical_version,
                section=cluster.section,
                scope=cluster.scope,
                cluster_id=cluster.cluster_id,
                rank=1,
                frequency=frequency,
                selected=False,
                member_occurrence_ids=tuple(item.occurrence_id for item in cluster_memberships),
                member_source_paths=tuple(
                    item.source_relative_path for item in cluster_memberships
                ),
                member_source_sha256s=tuple(item.source_sha256 for item in cluster_memberships),
                accepted_decision_id=cluster.accepted_decision_id,
                accepted_decision_evidence_digest=decision_digest,
            )
        )

    ranked_clusters: list[BlueprintRankedCluster] = []
    section_reports: list[BlueprintSectionCoverage] = []
    blocker_codes: set[BlueprintBlockerCode] = set()
    if unassigned_occurrence_count:
        blocker_codes.add(BlueprintBlockerCode.UNASSIGNED_OCCURRENCES)
    if upstream_blocker_count or derivation.blocked_count:
        blocker_codes.add(BlueprintBlockerCode.UPSTREAM_BLOCKERS)
    if not derivation.complete:
        blocker_codes.add(BlueprintBlockerCode.DERIVATION_INCOMPLETE)
    if missing_decision:
        blocker_codes.add(BlueprintBlockerCode.MISSING_DECISION_EVIDENCE)

    for section in DiscoverySection:
        candidates = sorted(
            section_ranked[section], key=lambda item: (-item.frequency, item.cluster_id)
        )
        denominator_input = denominator_inputs[section]
        denominator = (
            denominator_input.valid_occurrence_count or 0
        ) + denominator_input.unresolved_occurrence_count
        cumulative = 0
        selected_ids: list[str] = []
        updated: list[BlueprintRankedCluster] = []
        for rank, candidate in enumerate(candidates, start=1):
            should_select = denominator > 0 and cumulative / denominator < required_coverage
            if should_select:
                cumulative += candidate.frequency
                selected_ids.append(candidate.cluster_id)
            updated.append(candidate.model_copy(update={"rank": rank, "selected": should_select}))
        ranked_clusters.extend(updated)
        coverage = cumulative / denominator if denominator else 0.0
        coverage_met = denominator > 0 and coverage >= required_coverage
        section_blockers: set[BlueprintBlockerCode] = set()
        if not coverage_met:
            section_blockers.add(BlueprintBlockerCode.COVERAGE_BELOW_TARGET)
            blocker_codes.add(BlueprintBlockerCode.COVERAGE_BELOW_TARGET)
        section_reports.append(
            BlueprintSectionCoverage(
                section=section,
                valid_occurrence_count=denominator_input.valid_occurrence_count or 0,
                unresolved_occurrence_count=denominator_input.unresolved_occurrence_count,
                denominator=denominator,
                planned_occurrence_count=cumulative,
                planned_coverage=coverage,
                publication_ready_occurrence_count=0,
                publication_ready_coverage=0.0,
                required_coverage=required_coverage,
                selected_cluster_ids=tuple(selected_ids),
                blocker_codes=tuple(sorted(section_blockers, key=lambda item: item.value)),
                coverage_met=coverage_met,
            )
        )
    ranked_clusters = sorted(
        ranked_clusters,
        key=lambda item: (
            tuple(DiscoverySection).index(item.section),
            item.rank,
            item.cluster_id,
        ),
    )
    if any(section.blocker_codes for section in section_reports):
        blocker_codes.update(
            blocker for section in section_reports for blocker in section.blocker_codes
        )
    complete = not blocker_codes and all(section.coverage_met for section in section_reports)
    report_id = _stable_id("coverage-report", source_digest)
    report = CoverageReport(
        report_id=report_id,
        blueprint_id=blueprint_id,
        snapshot_id=snapshot_id,
        discovery_run_id=derivation.discovery_run_id,
        derivation_version=derivation.derivation_version,
        canonical_version=(
            derivation.occurrences[0].derivation_version
            if derivation.occurrences
            else derivation.derivation_version
        ),
        clustering_version=selected_clustering_version,
        policy_version=policy_version,
        scope=scope,
        source_digest=source_digest,
        sections=tuple(section_reports),
        unassigned_occurrence_count=unassigned_occurrence_count,
        upstream_blocker_count=max(upstream_blocker_count, derivation.blocked_count),
        blocker_codes=tuple(sorted(blocker_codes, key=lambda item: item.value)),
        complete=complete,
    )
    return CorpusDerivedBlueprint(
        blueprint_id=blueprint_id,
        schema_version=BLUEPRINT_SCHEMA_VERSION,
        snapshot_id=snapshot_id,
        discovery_run_id=derivation.discovery_run_id,
        derivation_id=derivation.derivation_id,
        candidate_set_id=candidate_set_id,
        derivation_version=derivation.derivation_version,
        canonical_version=report.canonical_version,
        clustering_version=selected_clustering_version,
        policy_version=policy_version,
        scope=scope,
        source_digest=source_digest,
        accepted_decision_ids=tuple(
            sorted(cluster.accepted_decision_id for cluster in scoped_clusters)
        ),
        ranked_clusters=tuple(ranked_clusters),
        coverage_report=report,
        blocker_codes=tuple(sorted(blocker_codes, key=lambda item: item.value)),
        complete=complete,
    )


build_corpus_blueprint = derive_corpus_blueprint


__all__ = [
    "BlueprintDerivationConflict",
    "derive_corpus_blueprint",
    "build_corpus_blueprint",
]
