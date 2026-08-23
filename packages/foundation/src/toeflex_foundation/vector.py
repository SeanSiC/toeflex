"""Disposable, scoped in-memory vector projection."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from .diagnostics import DiagnosticCode, FoundationVectorError


@dataclass(frozen=True, slots=True)
class VectorRecord:
    """A projection row copied from an authoritative canonical version."""

    record_id: str
    values: tuple[float, ...]
    canonical_version: str
    content_scope: str
    metadata: Mapping[str, str]

    def __init__(
        self,
        record_id: str,
        values: Sequence[float],
        canonical_version: str,
        content_scope: str,
        metadata: Mapping[str, str] | None = None,
    ) -> None:
        if not record_id or not canonical_version or not content_scope:
            raise FoundationVectorError(
                "vector record identifiers and scope are required",
                code=DiagnosticCode.VECTOR_CONFLICT,
                details={"field": "record_id" if not record_id else "content_scope"},
            )
        copied = tuple(float(value) for value in values)
        if not copied:
            raise FoundationVectorError(
                "vector record must contain at least one dimension",
                code=DiagnosticCode.VECTOR_DIMENSION_MISMATCH,
                details={"field": "values"},
            )
        object.__setattr__(self, "record_id", record_id)
        object.__setattr__(self, "values", copied)
        object.__setattr__(self, "canonical_version", canonical_version)
        object.__setattr__(self, "content_scope", content_scope)
        object.__setattr__(self, "metadata", dict(metadata or {}))

    @property
    def id(self) -> str:
        return self.record_id

    @property
    def version(self) -> str:
        return self.canonical_version

    @property
    def scope(self) -> str:
        return self.content_scope


@dataclass(frozen=True, slots=True)
class VectorMatch:
    record: VectorRecord
    score: float


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    numerator = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return numerator / (left_norm * right_norm)


class InMemoryVectorIndex:
    """A rebuildable projection that never becomes an authority.

    ``rebuild`` validates and copies the complete candidate set before one
    swap, so a failed rebuild leaves the previous disposable projection
    unchanged and can never mutate the caller's canonical input collection.
    """

    def __init__(self) -> None:
        self._records: dict[str, VectorRecord] = {}
        self._dimension: int | None = None

    @property
    def dimension(self) -> int | None:
        return self._dimension

    def __len__(self) -> int:
        return len(self._records)

    def upsert(self, record: VectorRecord) -> None:
        if self._dimension is not None and len(record.values) != self._dimension:
            raise FoundationVectorError(
                "vector dimensions do not match the projection",
                code=DiagnosticCode.VECTOR_DIMENSION_MISMATCH,
                details={"expected": self._dimension, "actual": len(record.values)},
            )
        self._records[record.record_id] = VectorRecord(
            record.record_id,
            record.values,
            record.canonical_version,
            record.content_scope,
            record.metadata,
        )
        self._dimension = len(record.values)

    def rebuild(self, records: Iterable[VectorRecord]) -> None:
        candidate: dict[str, VectorRecord] = {}
        dimension: int | None = None
        for source_record in records:
            copied = VectorRecord(
                source_record.record_id,
                source_record.values,
                source_record.canonical_version,
                source_record.content_scope,
                source_record.metadata,
            )
            if dimension is None:
                dimension = len(copied.values)
            elif len(copied.values) != dimension:
                raise FoundationVectorError(
                    "vector dimensions do not match during rebuild",
                    code=DiagnosticCode.VECTOR_DIMENSION_MISMATCH,
                    details={"expected": dimension, "actual": len(copied.values)},
                )
            previous = candidate.get(copied.record_id)
            if previous is not None and previous != copied:
                raise FoundationVectorError(
                    "rebuild contains conflicting records with one identifier",
                    code=DiagnosticCode.VECTOR_CONFLICT,
                    details={"field": "record_id"},
                )
            candidate[copied.record_id] = copied
        self._records = candidate
        self._dimension = dimension

    def rebuild_from(self, source: Iterable[VectorRecord]) -> None:
        """Rebuild from an injected authoritative reader."""

        self.rebuild(source)

    rebuild_from_authoritative = rebuild_from

    def drop(self) -> None:
        self._records = {}
        self._dimension = None

    clear = drop

    def records(self) -> tuple[VectorRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records))

    def search(
        self,
        query: Sequence[float],
        *,
        content_scope: str | None = None,
        scope: str | None = None,
        limit: int = 5,
    ) -> tuple[VectorMatch, ...]:
        if content_scope is not None and scope is not None and content_scope != scope:
            raise FoundationVectorError(
                "content_scope and scope disagree",
                code=DiagnosticCode.VECTOR_CONFLICT,
                details={"field": "content_scope"},
            )
        content_scope = content_scope if content_scope is not None else scope
        if self._dimension is not None and len(query) != self._dimension:
            raise FoundationVectorError(
                "query dimensions do not match the projection",
                code=DiagnosticCode.VECTOR_DIMENSION_MISMATCH,
                details={"expected": self._dimension, "actual": len(query)},
            )
        if limit < 0:
            raise FoundationVectorError(
                "search limit cannot be negative",
                code=DiagnosticCode.VECTOR_CONFLICT,
                details={"field": "limit"},
            )
        private_scopes = {
            record.content_scope
            for record in self._records.values()
            if record.content_scope != "public"
        }
        if content_scope is None and private_scopes:
            raise FoundationVectorError(
                "an explicit content scope is required for private vector search",
                code=DiagnosticCode.VECTOR_SCOPE_REQUIRED,
                details={"field": "content_scope"},
            )
        selected = (
            record
            for record in self._records.values()
            if content_scope is None or record.content_scope == content_scope
        )
        ranked = sorted(
            (VectorMatch(record, _cosine(query, record.values)) for record in selected),
            key=lambda match: (-match.score, match.record.record_id),
        )
        return tuple(ranked[:limit])

    query = search


RebuildableVectorIndex = InMemoryVectorIndex


__all__ = ["VectorRecord", "VectorMatch", "InMemoryVectorIndex", "RebuildableVectorIndex"]
