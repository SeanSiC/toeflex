"""Deterministic, review-only Question Cluster candidate generation."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from datetime import datetime
from hashlib import sha256

from .domain import (
    QUESTION_CLUSTER_SIMILARITY_THRESHOLD,
    QUESTION_CLUSTERING_VERSION,
    DiscoveryConfidence,
    FeatureAvailability,
    ProjectionAccessMode,
    QuestionCluster,
    QuestionClusterCandidate,
    QuestionClusterCandidateSet,
    QuestionClusterFeatureReason,
    QuestionClusterMembership,
    QuestionClusterOccurrenceEvidence,
    QuestionClusterPairEvidence,
    QuestionClusterReviewDecision,
    QuestionFeatureKind,
    QuestionOccurrence,
    ReviewDecisionValue,
    VectorProjectionAccessContext,
    VectorProjectionRecord,
)


class QuestionClusteringConflict(ValueError):
    """Candidate inputs cannot be combined without weakening review or scope rules."""


def _stable_id(prefix: str, *parts: str) -> str:
    return f"{prefix}-" + sha256("\0".join(parts).encode("utf-8")).hexdigest()[:40]


def _cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    if len(left) != len(right):
        raise QuestionClusteringConflict("projection records have incompatible dimensions")
    numerator = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return max(-1.0, min(1.0, numerator / (left_norm * right_norm)))


def _visible_scope_keys(
    context: VectorProjectionAccessContext,
    records: tuple[VectorProjectionRecord, ...],
) -> tuple[str, ...]:
    if context.mode is ProjectionAccessMode.INSTITUTION:
        assert context.institution_id is not None
        return ("public", f"institution:{context.institution_id}")
    if context.institution_id is not None:
        return ("public", f"institution:{context.institution_id}")
    return tuple(sorted({record.effective_content_scope for record in records}))


def _projection_digest(records: tuple[VectorProjectionRecord, ...]) -> str:
    payload = [
        {
            "projection_record_id": record.projection_record_id,
            "occurrence_id": record.occurrence_id,
            "snapshot_id": record.snapshot_id,
            "discovery_run_id": record.discovery_run_id,
            "derivation_version": record.derivation_version,
            "canonical_version": record.canonical_version,
            "section": record.section.value,
            "scope": record.effective_content_scope,
            "institution_id": record.institution_id,
            "source_package_id": record.source_package_id,
            "source_relative_path": record.source_relative_path,
            "source_sha256": record.source_sha256,
            "feature_digests": [
                feature.model_dump(mode="json") for feature in record.feature_digests
            ],
            "values": record.values,
        }
        for record in sorted(records, key=lambda item: item.projection_record_id)
    ]
    return sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def _feature_reasons(
    left: QuestionOccurrence,
    right: QuestionOccurrence,
) -> tuple[tuple[QuestionClusterFeatureReason, ...], tuple[QuestionFeatureKind, ...]]:
    left_features = {feature.kind: feature for feature in left.features}
    right_features = {feature.kind: feature for feature in right.features}
    reasons: list[QuestionClusterFeatureReason] = []
    missing: list[QuestionFeatureKind] = []
    for kind in QuestionFeatureKind:
        left_feature = left_features[kind]
        right_feature = right_features[kind]
        left_available = left_feature.availability is FeatureAvailability.AVAILABLE
        right_available = right_feature.availability is FeatureAvailability.AVAILABLE
        if not left_available or not right_available:
            missing.append(kind)
            reason = (
                f"{kind.value} evidence is unavailable on "
                f"{'left' if not left_available else 'right'} side"
            )
            supports = False
        elif left_feature.value_sha256 == right_feature.value_sha256:
            reason = f"{kind.value} exact source digests match"
            supports = True
        else:
            reason = f"{kind.value} exact source digests differ"
            supports = False
        reasons.append(
            QuestionClusterFeatureReason(
                kind=kind,
                left_availability=left_feature.availability,
                right_availability=right_feature.availability,
                left_value_sha256=left_feature.value_sha256,
                right_value_sha256=right_feature.value_sha256,
                supports_membership=supports,
                reason=reason,
            )
        )
    return tuple(reasons), tuple(missing)


def _confidence(
    score: float,
    reasons: tuple[QuestionClusterFeatureReason, ...],
) -> DiscoveryConfidence:
    original = next(
        reason for reason in reasons if reason.kind is QuestionFeatureKind.ORIGINAL_CONTENT
    )
    if score >= 0.95 and original.supports_membership:
        return DiscoveryConfidence.HIGH
    if score >= 0.9:
        return DiscoveryConfidence.MEDIUM
    return DiscoveryConfidence.LOW


def _occurrence_evidence(
    record: VectorProjectionRecord,
    occurrence: QuestionOccurrence,
) -> QuestionClusterOccurrenceEvidence:
    return QuestionClusterOccurrenceEvidence(
        occurrence_id=occurrence.occurrence_id,
        snapshot_id=occurrence.snapshot_id,
        discovery_run_id=occurrence.discovery_run_id,
        derivation_version=occurrence.derivation_version,
        canonical_version=record.canonical_version,
        section=occurrence.section,
        source_package_id=occurrence.source_package_id,
        source_relative_path=occurrence.source_location.relative_path,
        source_sha256=occurrence.source_sha256,
        source_location=occurrence.source_location,
        projection_record_id=record.projection_record_id,
        scope=record.scope,
        feature_digests=record.feature_digests,
    )


def _validate_record(
    record: VectorProjectionRecord,
    occurrence: QuestionOccurrence,
) -> None:
    if (
        record.occurrence_id != occurrence.occurrence_id
        or record.snapshot_id != occurrence.snapshot_id
        or record.discovery_run_id != occurrence.discovery_run_id
        or record.derivation_version != occurrence.derivation_version
        or record.canonical_version != occurrence.derivation_version
        or record.section is not occurrence.section
        or record.source_package_id != occurrence.source_package_id
        or record.source_relative_path != occurrence.source_location.relative_path
        or record.source_sha256 != occurrence.source_sha256
    ):
        raise QuestionClusteringConflict(
            "projection record does not match its source-bound Question Occurrence"
        )


def generate_question_cluster_candidates(
    records: Iterable[VectorProjectionRecord],
    occurrences: Iterable[QuestionOccurrence],
    *,
    context: VectorProjectionAccessContext,
    clustering_version: str = QUESTION_CLUSTERING_VERSION,
    similarity_threshold: float = QUESTION_CLUSTER_SIMILARITY_THRESHOLD,
    upstream_blocker_count: int = 0,
    snapshot_id: str | None = None,
) -> QuestionClusterCandidateSet:
    """Generate deterministic component candidates from one visible record set.

    Candidates are restricted to one effective scope and one discovery section.  This
    conservative boundary means a private record can never influence another private
    scope, and a public/private comparison cannot silently create a mixed-owner cluster.
    """

    if not 0.0 <= similarity_threshold <= 1.0:
        raise QuestionClusteringConflict(
            "cluster similarity threshold must be between zero and one"
        )
    if upstream_blocker_count < 0:
        raise QuestionClusteringConflict("upstream blocker count cannot be negative")
    materialized = tuple(records)
    occurrence_values = tuple(occurrences)
    occurrence_map = {occurrence.occurrence_id: occurrence for occurrence in occurrence_values}
    if len(occurrence_map) != len(occurrence_values):
        raise QuestionClusteringConflict("Question Occurrence identities must be unique")
    visible_scopes = _visible_scope_keys(context, materialized)
    visible_records = tuple(
        record for record in materialized if record.effective_content_scope in visible_scopes
    )
    if len({record.projection_record_id for record in visible_records}) != len(visible_records):
        raise QuestionClusteringConflict("projection record identities must be unique")
    for record in visible_records:
        occurrence = occurrence_map.get(record.occurrence_id)
        if occurrence is None:
            raise QuestionClusteringConflict("projection record has no visible source occurrence")
        _validate_record(record, occurrence)
    if len({record.occurrence_id for record in visible_records}) != len(visible_records):
        raise QuestionClusteringConflict("one occurrence cannot have multiple visible projections")
    visible_snapshot_ids = {record.snapshot_id for record in visible_records}
    if len(visible_snapshot_ids) > 1:
        raise QuestionClusteringConflict("cluster inputs cannot cross Corpus Snapshots")
    source_snapshot_id = snapshot_id or next(
        (occurrence.snapshot_id for occurrence in occurrence_values),
        next(iter(visible_snapshot_ids), "0" * 64),
    )
    if any(record.snapshot_id != source_snapshot_id for record in visible_records):
        raise QuestionClusteringConflict("cluster inputs do not bind the requested snapshot")

    ordered_records = tuple(
        sorted(
            visible_records,
            key=lambda item: (
                item.scope.key,
                item.section.value,
                item.occurrence_id,
            ),
        )
    )
    groups: dict[tuple[str, str, str, str, str], list[VectorProjectionRecord]] = {}
    for record in ordered_records:
        groups.setdefault(
            (
                record.scope.key,
                record.snapshot_id,
                record.discovery_run_id,
                record.derivation_version,
                record.section.value,
            ),
            [],
        ).append(record)

    projection_source_digest = _projection_digest(visible_records)
    candidates: list[QuestionClusterCandidate] = []
    for group_key in sorted(groups):
        group = groups[group_key]
        edges: list[
            tuple[
                VectorProjectionRecord,
                VectorProjectionRecord,
                QuestionClusterPairEvidence,
            ]
        ] = []
        for index, left_record in enumerate(group):
            for right_record in group[index + 1 :]:
                score = _cosine(left_record.values, right_record.values)
                if score < similarity_threshold:
                    continue
                left_occurrence = occurrence_map[left_record.occurrence_id]
                right_occurrence = occurrence_map[right_record.occurrence_id]
                left, right = sorted(
                    (
                        (left_record, left_occurrence),
                        (right_record, right_occurrence),
                    ),
                    key=lambda item: item[0].occurrence_id,
                )
                reasons, missing = _feature_reasons(left[1], right[1])
                edges.append(
                    (
                        left[0],
                        right[0],
                        QuestionClusterPairEvidence(
                            left_occurrence_id=left[0].occurrence_id,
                            right_occurrence_id=right[0].occurrence_id,
                            similarity_score=score,
                            confidence=_confidence(score, reasons),
                            feature_reasons=reasons,
                            missing_feature_kinds=missing,
                        ),
                    )
                )

        parents = {record.occurrence_id: record.occurrence_id for record in group}

        def find(occurrence_id: str, parent_map: dict[str, str]) -> str:
            while parent_map[occurrence_id] != occurrence_id:
                parent_map[occurrence_id] = parent_map[parent_map[occurrence_id]]
                occurrence_id = parent_map[occurrence_id]
            return occurrence_id

        def union(left_id: str, right_id: str, parent_map: dict[str, str]) -> None:
            left_root = find(left_id, parent_map)
            right_root = find(right_id, parent_map)
            if left_root == right_root:
                return
            lower, higher = sorted((left_root, right_root))
            parent_map[higher] = lower

        for left_record, right_record, _ in edges:
            union(left_record.occurrence_id, right_record.occurrence_id, parents)

        components: dict[str, list[VectorProjectionRecord]] = {}
        for record in group:
            components.setdefault(find(record.occurrence_id, parents), []).append(record)
        ordered_components = (
            tuple(sorted(items, key=lambda item: item.occurrence_id))
            for items in components.values()
        )
        for component in sorted(
            ordered_components,
            key=lambda items: tuple(item.occurrence_id for item in items),
        ):
            if len(component) < 2:
                continue
            member_ids = tuple(item.occurrence_id for item in component)
            component_pairs = tuple(
                sorted(
                    (
                        pair
                        for left_record, right_record, pair in edges
                        if left_record.occurrence_id in member_ids
                        and right_record.occurrence_id in member_ids
                    ),
                    key=lambda pair: (pair.left_occurrence_id, pair.right_occurrence_id),
                )
            )
            representative = component_pairs[0]
            member_evidence = tuple(
                _occurrence_evidence(record, occurrence_map[record.occurrence_id])
                for record in component
            )
            evidence_map = {item.occurrence_id: item for item in member_evidence}
            left_evidence = evidence_map[representative.left_occurrence_id]
            right_evidence = evidence_map[representative.right_occurrence_id]
            candidates.append(
                QuestionClusterCandidate(
                    candidate_id=_stable_id(
                        "cluster-candidate",
                        component[0].snapshot_id,
                        clustering_version,
                        component[0].scope.key,
                        *member_ids,
                        f"{similarity_threshold:.12g}",
                        projection_source_digest,
                    ),
                    snapshot_id=component[0].snapshot_id,
                    clustering_version=clustering_version,
                    projection_source_digest=projection_source_digest,
                    discovery_run_id=component[0].discovery_run_id,
                    derivation_version=component[0].derivation_version,
                    canonical_version=component[0].canonical_version,
                    section=component[0].section,
                    scope=component[0].scope,
                    left=left_evidence,
                    right=right_evidence,
                    additional_members=tuple(
                        item
                        for item in member_evidence
                        if item.occurrence_id
                        not in {
                            representative.left_occurrence_id,
                            representative.right_occurrence_id,
                        }
                    ),
                    similarity_score=representative.similarity_score,
                    confidence=representative.confidence,
                    feature_reasons=representative.feature_reasons,
                    missing_feature_kinds=representative.missing_feature_kinds,
                    pair_evidence=component_pairs,
                    similarity_threshold=similarity_threshold,
                )
            )

    visible_occurrence_ids = tuple(sorted(record.occurrence_id for record in visible_records))
    visible_scope_values = tuple(sorted(visible_scopes))
    candidate_set_id = _stable_id(
        "cluster-candidate-set",
        source_snapshot_id,
        clustering_version,
        projection_source_digest,
        f"{similarity_threshold:.12g}",
        str(upstream_blocker_count),
        *visible_scope_values,
    )
    return QuestionClusterCandidateSet(
        candidate_set_id=candidate_set_id,
        snapshot_id=source_snapshot_id,
        clustering_version=clustering_version,
        projection_source_digest=projection_source_digest,
        similarity_threshold=similarity_threshold,
        visible_scopes=visible_scope_values,
        visible_occurrence_ids=visible_occurrence_ids,
        candidates=tuple(sorted(candidates, key=lambda candidate: candidate.candidate_id)),
        upstream_blocker_count=upstream_blocker_count,
    )


def build_question_cluster_review_decision(
    candidate: QuestionClusterCandidate,
    *,
    decision: ReviewDecisionValue,
    reviewer_user_id: str,
    trace_id: str,
    idempotency_key: str,
    occurred_at: datetime,
    reason: str,
) -> QuestionClusterReviewDecision:
    """Bind a human decision to every member and retained pair comparison."""

    return QuestionClusterReviewDecision(
        decision_id=_stable_id(
            "cluster-decision",
            candidate.snapshot_id,
            candidate.clustering_version,
            candidate.candidate_id,
            idempotency_key,
        ),
        snapshot_id=candidate.snapshot_id,
        clustering_version=candidate.clustering_version,
        candidate_id=candidate.candidate_id,
        section=candidate.section,
        scope=candidate.scope,
        decision=decision,
        reviewer_user_id=reviewer_user_id,
        trace_id=trace_id,
        idempotency_key=idempotency_key,
        occurred_at=occurred_at,
        evidence=candidate.source_evidence,
        reason=reason,
    )


def accept_question_cluster_candidate(
    candidate: QuestionClusterCandidate,
    decision: QuestionClusterReviewDecision,
) -> tuple[QuestionCluster, tuple[QuestionClusterMembership, ...]]:
    """Materialize one accepted component; persistence enforces overlap atomically."""

    if decision.decision is not ReviewDecisionValue.ACCEPT:
        raise QuestionClusteringConflict("only an explicit accept decision materializes a cluster")
    if (
        decision.snapshot_id != candidate.snapshot_id
        or decision.clustering_version != candidate.clustering_version
        or decision.candidate_id != candidate.candidate_id
        or decision.section is not candidate.section
        or decision.scope.key != candidate.scope.key
        or tuple(item.occurrence_id for item in decision.evidence) != candidate.occurrence_ids
    ):
        raise QuestionClusteringConflict("cluster decision does not match its candidate evidence")
    cluster_id = _stable_id(
        "question-cluster",
        candidate.snapshot_id,
        candidate.clustering_version,
        candidate.scope.key,
        candidate.candidate_id,
    )
    cluster = QuestionCluster(
        cluster_id=cluster_id,
        snapshot_id=candidate.snapshot_id,
        clustering_version=candidate.clustering_version,
        canonical_version=candidate.canonical_version,
        discovery_run_id=candidate.discovery_run_id,
        derivation_version=candidate.derivation_version,
        section=candidate.section,
        scope=candidate.scope,
        origin_candidate_id=candidate.candidate_id,
        accepted_decision_id=decision.decision_id,
        reviewer_user_id=decision.reviewer_user_id,
        accepted_at=decision.occurred_at,
        member_occurrence_ids=candidate.occurrence_ids,
        member_evidence=candidate.source_evidence,
    )
    memberships = tuple(
        QuestionClusterMembership(
            membership_id=_stable_id(
                "cluster-membership",
                cluster.cluster_id,
                evidence.occurrence_id,
            ),
            cluster_id=cluster.cluster_id,
            occurrence_id=evidence.occurrence_id,
            snapshot_id=evidence.snapshot_id,
            clustering_version=candidate.clustering_version,
            canonical_version=evidence.canonical_version,
            discovery_run_id=evidence.discovery_run_id,
            derivation_version=evidence.derivation_version,
            section=evidence.section,
            scope=evidence.scope,
            source_package_id=evidence.source_package_id,
            source_relative_path=evidence.source_relative_path,
            source_sha256=evidence.source_sha256,
            source_location=evidence.source_location,
            decision_id=decision.decision_id,
            reviewer_user_id=decision.reviewer_user_id,
            accepted_at=decision.occurred_at,
        )
        for evidence in candidate.source_evidence
    )
    return cluster, memberships


__all__ = [
    "QuestionClusteringConflict",
    "generate_question_cluster_candidates",
    "build_question_cluster_review_decision",
    "accept_question_cluster_candidate",
]
