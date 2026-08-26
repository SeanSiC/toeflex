"""Deterministic, disposable vector projection for Question Occurrences.

The relational Question Occurrence derivation remains authoritative.  This
module only adapts its source-bound feature evidence to the existing
``InMemoryVectorIndex`` seam and applies explicit scope filtering before every
institution-facing read.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from hashlib import sha256

from toeflex_foundation.vector import InMemoryVectorIndex, VectorRecord

from .domain import (
    VECTOR_PROJECTION_DIMENSION,
    VECTOR_PROJECTION_VERSION,
    FeatureAvailability,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionFeatureComponent,
    QuestionFeatureKind,
    QuestionOccurrence,
    VectorProjectionAccessContext,
    VectorProjectionAuditEvent,
    VectorProjectionFeatureDigest,
    VectorProjectionInput,
    VectorProjectionMatch,
    VectorProjectionRebuildResult,
    VectorProjectionRecord,
    VectorProjectionStatus,
)


class VectorProjectionConflict(ValueError):
    """Projection inputs or generations conflict with immutable source facts."""


class VectorProjectionUnavailable(RuntimeError):
    """The disposable projection has been dropped and must be rebuilt."""


def _stable_id(prefix: str, *parts: str) -> str:
    return f"{prefix}-" + sha256("\0".join(parts).encode("utf-8")).hexdigest()[:40]


def _feature_map(
    occurrence: QuestionOccurrence,
) -> dict[QuestionFeatureKind, QuestionFeatureComponent]:
    return {feature.kind: feature for feature in occurrence.features}


def _feature_digests(occurrence: QuestionOccurrence) -> tuple[VectorProjectionFeatureDigest, ...]:
    features = _feature_map(occurrence)
    return tuple(
        VectorProjectionFeatureDigest(
            kind=kind,
            availability=features[kind].availability,
            value_sha256=features[kind].value_sha256,
            included=features[kind].availability is FeatureAvailability.AVAILABLE,
        )
        for kind in QuestionFeatureKind
    )


def _canonical_source_payload(
    inputs: tuple[VectorProjectionInput, ...],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in sorted(
        inputs,
        key=lambda value: (value.occurrence.occurrence_id, value.scope.key),
    ):
        occurrence = item.occurrence
        rows.append(
            {
                "occurrence_id": occurrence.occurrence_id,
                "snapshot_id": occurrence.snapshot_id,
                "discovery_run_id": occurrence.discovery_run_id,
                "derivation_version": occurrence.derivation_version,
                "canonical_version": occurrence.derivation_version,
                "section": occurrence.section.value,
                "scope": item.scope.key,
                "institution_id": item.scope.institution_id,
                "source_package_id": occurrence.source_package_id,
                "source_relative_path": occurrence.source_location.relative_path,
                "source_sha256": occurrence.source_sha256,
                "feature_digests": [
                    feature.model_dump(mode="json") for feature in _feature_digests(occurrence)
                ],
            }
        )
    return rows


def projection_source_digest(inputs: Iterable[VectorProjectionInput]) -> str:
    """Hash projection policy, source identity, and feature facts, never vectors."""

    materialized = tuple(inputs)
    payload = json.dumps(
        {
            "projection_dimension": VECTOR_PROJECTION_DIMENSION,
            "projection_version": VECTOR_PROJECTION_VERSION,
            "records": _canonical_source_payload(materialized),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(payload).hexdigest()


def _tokens(text: str) -> tuple[str, ...]:
    values = tuple(re.findall(r"\w+", text.casefold(), flags=re.UNICODE))
    return values or (text.casefold(),)


def vectorize_text(text: str) -> tuple[float, ...]:
    """Create a deterministic fixed-width hash vector from original text only."""

    values = [0.0] * VECTOR_PROJECTION_DIMENSION
    for token in _tokens(text):
        digest = sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % VECTOR_PROJECTION_DIMENSION
        values[index] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(value * value for value in values))
    return tuple(value / norm for value in values) if norm else tuple(values)


def _vectorize_occurrence(occurrence: QuestionOccurrence) -> tuple[float, ...]:
    values = [0.0] * VECTOR_PROJECTION_DIMENSION
    weights = {
        QuestionFeatureKind.ORIGINAL_CONTENT: 1.0,
        QuestionFeatureKind.STIMULUS: 0.8,
        QuestionFeatureKind.RESPONSE: 0.7,
        QuestionFeatureKind.ANSWER: 0.7,
    }
    features = _feature_map(occurrence)
    for kind in QuestionFeatureKind:
        feature = features[kind]
        if feature.availability is not FeatureAvailability.AVAILABLE:
            continue
        if not feature.text_excerpt or feature.value_sha256 is None:
            raise VectorProjectionConflict("available source feature is incomplete")
        if sha256(feature.text_excerpt.encode("utf-8")).hexdigest() != feature.value_sha256:
            raise VectorProjectionConflict("source feature digest does not match its text")
        weighted = vectorize_text(feature.text_excerpt)
        for index, value in enumerate(weighted):
            values[index] += value * weights[kind]
    norm = math.sqrt(sum(value * value for value in values))
    return tuple(value / norm for value in values) if norm else tuple(values)


def generate_projection_input(
    occurrence: QuestionOccurrence,
    scope: ProjectionScope,
) -> VectorProjectionInput:
    """Bind one source-bound occurrence to an explicit effective Content Scope."""

    return VectorProjectionInput(occurrence=occurrence, scope=scope)


def _record(item: VectorProjectionInput) -> VectorProjectionRecord:
    occurrence = item.occurrence
    return VectorProjectionRecord(
        projection_record_id=_stable_id(
            "vector-record",
            occurrence.occurrence_id,
            occurrence.snapshot_id,
            occurrence.discovery_run_id,
            occurrence.derivation_version,
            item.scope.key,
        ),
        occurrence_id=occurrence.occurrence_id,
        snapshot_id=occurrence.snapshot_id,
        discovery_run_id=occurrence.discovery_run_id,
        derivation_version=occurrence.derivation_version,
        canonical_version=occurrence.derivation_version,
        section=occurrence.section,
        scope=item.scope,
        institution_id=item.scope.institution_id,
        source_package_id=occurrence.source_package_id,
        source_relative_path=occurrence.source_location.relative_path,
        source_sha256=occurrence.source_sha256,
        feature_digests=_feature_digests(occurrence),
        values=_vectorize_occurrence(occurrence),
    )


class VectorProjection:
    """A rebuildable authorization-scoped adapter over the foundation index."""

    def __init__(self) -> None:
        self._index = InMemoryVectorIndex()
        self._records: dict[str, VectorProjectionRecord] = {}
        self._source_digest: str | None = None
        self._status = VectorProjectionStatus.DROPPED
        self._generation = 0
        self._events: list[VectorProjectionAuditEvent] = []

    @property
    def status(self) -> VectorProjectionStatus:
        return self._status

    @property
    def source_digest(self) -> str | None:
        return self._source_digest

    @property
    def generation_id(self) -> str | None:
        return (
            None
            if self._source_digest is None
            else _stable_id("vector-generation", self._source_digest)
        )

    def _require_internal(
        self,
        context: VectorProjectionAccessContext | None,
        action: str,
    ) -> VectorProjectionAccessContext:
        if context is None or context.mode is not ProjectionAccessMode.PLATFORM_INTERNAL:
            raise VectorProjectionConflict(f"{action} requires explicit platform-internal context")
        return context

    def _audit(
        self,
        context: VectorProjectionAccessContext,
        action: str,
        visible_scopes: tuple[str, ...],
    ) -> None:
        self._events.append(
            VectorProjectionAuditEvent(
                event_id=_stable_id(
                    "vector-audit",
                    str(len(self._events)),
                    action,
                    context.trace_id,
                ),
                action=action,
                mode=context.mode,
                actor_user_id=context.actor_user_id,
                institution_id=context.institution_id,
                trace_id=context.trace_id,
                purpose=context.purpose,
                visible_scopes=visible_scopes,
            )
        )

    def rebuild(
        self,
        inputs: Iterable[VectorProjectionInput],
        *,
        context: VectorProjectionAccessContext | None = None,
    ) -> VectorProjectionRebuildResult:
        """Build a complete candidate generation, then swap it atomically."""

        internal = self._require_internal(context, "projection rebuild")
        materialized = tuple(inputs)
        occurrence_ids = [item.occurrence.occurrence_id for item in materialized]
        if len(set(occurrence_ids)) != len(occurrence_ids):
            raise VectorProjectionConflict("one Question Occurrence cannot be projected twice")
        source_digest = projection_source_digest(materialized)
        candidate_records = tuple(
            _record(item)
            for item in sorted(
                materialized,
                key=lambda value: (value.occurrence.occurrence_id, value.scope.key),
            )
        )
        candidate_index = InMemoryVectorIndex()
        candidate_index.rebuild(
            VectorRecord(
                record.projection_record_id,
                record.values,
                record.canonical_version,
                record.effective_content_scope,
                {
                    "occurrence_id": record.occurrence_id,
                    "snapshot_id": record.snapshot_id,
                    "discovery_run_id": record.discovery_run_id,
                    "section": record.section.value,
                    "source_sha256": record.source_sha256,
                },
            )
            for record in candidate_records
        )
        previous_digest = self._source_digest
        self._index = candidate_index
        self._records = {record.projection_record_id: record for record in candidate_records}
        self._source_digest = source_digest
        self._generation += 1
        self._status = (
            VectorProjectionStatus.READY if candidate_records else VectorProjectionStatus.EMPTY
        )
        self._audit(
            internal,
            "rebuild",
            tuple(sorted({record.effective_content_scope for record in candidate_records})),
        )
        return VectorProjectionRebuildResult(
            generation_id=self.generation_id or _stable_id("vector-generation", source_digest),
            status=self._status,
            source_digest=source_digest,
            source_digest_before=previous_digest,
            canonical_occurrence_count=len(materialized),
            projection_record_count=len(candidate_records),
            missing_feature_count=sum(
                feature.availability is FeatureAvailability.MISSING
                for record in candidate_records
                for feature in record.feature_digests
            ),
        )

    rebuild_from = rebuild

    def drop(self, *, context: VectorProjectionAccessContext | None = None) -> None:
        """Drop the disposable generation without touching source records."""

        internal = self._require_internal(context, "projection drop")
        self._index.drop()
        self._records = {}
        self._status = VectorProjectionStatus.DROPPED
        self._audit(internal, "drop", ())

    clear = drop

    def _visible_scopes(self, context: VectorProjectionAccessContext) -> tuple[str, ...]:
        if context.mode is ProjectionAccessMode.INSTITUTION:
            assert context.institution_id is not None
            return ("public", f"institution:{context.institution_id}")
        if context.institution_id is not None:
            return ("public", f"institution:{context.institution_id}")
        return tuple(sorted({record.effective_content_scope for record in self._records.values()}))

    def _require_available(self) -> None:
        if self._status is VectorProjectionStatus.DROPPED:
            raise VectorProjectionUnavailable("projection unavailable")

    def list_records(
        self,
        context: VectorProjectionAccessContext,
    ) -> tuple[VectorProjectionRecord, ...]:
        self._require_available()
        scopes = self._visible_scopes(context)
        self._audit(context, "list", scopes)
        return tuple(
            self._records[key]
            for key in sorted(self._records)
            if self._records[key].effective_content_scope in scopes
        )

    def count(self, context: VectorProjectionAccessContext) -> int:
        return len(self.list_records(context))

    def search(
        self,
        query: Sequence[float],
        context: VectorProjectionAccessContext,
        *,
        limit: int = 5,
    ) -> tuple[VectorProjectionMatch, ...]:
        self._require_available()
        if limit < 0:
            raise VectorProjectionConflict("projection search limit cannot be negative")
        if len(query) != VECTOR_PROJECTION_DIMENSION:
            raise VectorProjectionConflict("projection query has an unexpected dimension")
        scopes = self._visible_scopes(context)
        self._audit(context, "search", scopes)
        matches: list[VectorProjectionMatch] = []
        for scope in scopes:
            for match in self._index.search(query, content_scope=scope, limit=len(self._records)):
                record = self._records.get(match.record.record_id)
                if record is not None:
                    matches.append(VectorProjectionMatch(record=record, score=match.score))
        return tuple(
            sorted(matches, key=lambda item: (-item.score, item.record.projection_record_id))[
                :limit
            ]
        )

    query = search

    def search_text(
        self,
        text: str,
        context: VectorProjectionAccessContext,
        *,
        limit: int = 5,
    ) -> tuple[VectorProjectionMatch, ...]:
        return self.search(vectorize_text(text), context, limit=limit)

    def audit_events(
        self,
        context: VectorProjectionAccessContext | None = None,
    ) -> tuple[VectorProjectionAuditEvent, ...]:
        """Return internal audit evidence without vector or source text payloads."""

        self._require_internal(context, "projection audit read")
        return tuple(self._events)


ProjectionContentScope = ProjectionScope
VectorProjectionScope = ProjectionScope


__all__ = [
    "VectorProjectionConflict",
    "VectorProjectionUnavailable",
    "projection_source_digest",
    "vectorize_text",
    "generate_projection_input",
    "VectorProjection",
    "VectorProjectionMatch",
    "ProjectionContentScope",
    "VectorProjectionScope",
]
