"""Relational source-of-truth persistence for Corpus Snapshots."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import IntegrityError

from toeflex_cloud.relational import relational_engine

from .clustering import (
    QuestionClusteringConflict,
    accept_question_cluster_candidate,
)
from .domain import (
    CandidateSubjectType,
    CorpusDerivedBlueprint,
    CorpusReviewBatchResult,
    CorpusReviewImport,
    CorpusSnapshot,
    CoverageReport,
    DiscoveryAssetResult,
    DiscoveryAssignmentStatus,
    DiscoveryBoundaryKind,
    DiscoveryFinding,
    DiscoveryRun,
    DiscoverySectionReviewDecision,
    ExamOccurrence,
    ExamOccurrenceCandidate,
    InventoryAsset,
    InventoryFinding,
    InventoryStatus,
    OccurrenceCandidateSet,
    OccurrenceReviewDecision,
    QuestionCluster,
    QuestionClusterCandidate,
    QuestionClusterCandidateSet,
    QuestionClusterMembership,
    QuestionClusterOccurrenceEvidence,
    QuestionClusterReviewDecision,
    QuestionOccurrence,
    QuestionOccurrenceDerivation,
    QuestionOccurrenceFinding,
    RawDuplicateCandidate,
    RawDuplicateGroup,
    ReviewDecisionValue,
    SourceAssetEvidence,
    SourcePackageRelationship,
)
from .occurrences import (
    OCCURRENCE_DERIVATION_VERSION,
    OccurrenceReviewConflict,
    build_exam_occurrence,
    build_raw_duplicate_group,
    validate_exam_occurrence_decision,
    validate_raw_duplicate_decision,
)


class CorpusRepositoryConflict(ValueError):
    """A snapshot identity was replayed with different immutable facts."""

    code = "corpus_snapshot_repository_conflict"

    def __init__(self, message: str = "corpus snapshot repository conflict") -> None:
        super().__init__(message)


class CorpusSnapshotNotFound(LookupError):
    """No snapshot exists for the exact requested identity."""


class DiscoverySectionReviewDecisionNotFound(LookupError):
    """No persisted section-review decision exists for the requested identity."""


class CorpusReviewImportNotFound(LookupError):
    """No persisted review-import identity exists for the requested identity."""


class CorpusSnapshotRepository(Protocol):
    """Public relational persistence port for frozen inventories."""

    def store_snapshot(self, snapshot: CorpusSnapshot) -> CorpusSnapshot: ...

    def get_snapshot(self, snapshot_id: str) -> CorpusSnapshot: ...


class CorpusDiscoveryRepository(Protocol):
    """Public relational port for unpublished broad-discovery runs."""

    def store_run(self, snapshot: CorpusSnapshot, run: DiscoveryRun) -> DiscoveryRun: ...

    def get_run(self, run_id: str) -> DiscoveryRun: ...


class CorpusQuestionOccurrenceRepository(Protocol):
    """Public relational port for source-bound Question Occurrences."""

    def store_derivation(
        self,
        snapshot: CorpusSnapshot,
        discovery_run: DiscoveryRun,
        derivation: QuestionOccurrenceDerivation,
    ) -> QuestionOccurrenceDerivation: ...

    def get_derivation(self, derivation_id: str) -> QuestionOccurrenceDerivation: ...


class CorpusQuestionClusterRepository(Protocol):
    """Public relational port for review-only Question Cluster proposals."""

    def store_candidate_set(
        self,
        snapshot: CorpusSnapshot,
        candidate_set: QuestionClusterCandidateSet,
    ) -> QuestionClusterCandidateSet: ...

    def record_decision(
        self,
        decision: QuestionClusterReviewDecision,
    ) -> QuestionClusterReviewDecision: ...


class CorpusReviewRepository(Protocol):
    """Public relational port for one atomic mixed review-draft import."""

    def record_decisions(
        self,
        *,
        occurrence_decisions: Iterable[OccurrenceReviewDecision] = (),
        section_decisions: Iterable[DiscoverySectionReviewDecision] = (),
        cluster_decisions: Iterable[QuestionClusterReviewDecision] = (),
        import_record: CorpusReviewImport | None = None,
    ) -> CorpusReviewBatchResult: ...


class CorpusBlueprintRepository(Protocol):
    """Public relational port for immutable review-only Blueprints."""

    def store_blueprint(
        self,
        snapshot: CorpusSnapshot,
        blueprint: CorpusDerivedBlueprint,
    ) -> CorpusDerivedBlueprint: ...

    def get_blueprint(self, blueprint_id: str) -> CorpusDerivedBlueprint: ...


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _parse[TModel: BaseModel](model_type: type[TModel], payload: object) -> TModel:
    if not isinstance(payload, str):
        raise CorpusRepositoryConflict("stored corpus snapshot payload is invalid")
    try:
        return model_type.model_validate_json(payload)
    except Exception as exc:
        raise CorpusRepositoryConflict("stored corpus snapshot payload is invalid") from exc


@dataclass(frozen=True, slots=True)
class _OccurrenceDecisionPlan:
    decision: OccurrenceReviewDecision
    replayed: bool
    occurrence: ExamOccurrence | None = None
    duplicate_group: RawDuplicateGroup | None = None


@dataclass(frozen=True, slots=True)
class _SectionDecisionPlan:
    decision: DiscoverySectionReviewDecision
    replayed: bool


@dataclass(frozen=True, slots=True)
class _ClusterDecisionPlan:
    decision: QuestionClusterReviewDecision
    replayed: bool
    cluster: QuestionCluster | None = None
    memberships: tuple[QuestionClusterMembership, ...] = ()


class SQLAlchemyCorpusSnapshotRepository:
    """SQLAlchemy Core adapter for the Slice-3 inventory tables.

    Migrations are intentionally owned by the application boundary; this
    constructor never creates or mutates schema objects.
    """

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _row(conn: Connection, snapshot_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT snapshot_id, schema_version, policy_version, source_root_label, "
                    "inventory_json FROM corpus_snapshots WHERE snapshot_id = :snapshot_id"
                ),
                {"snapshot_id": snapshot_id},
            )
            .mappings()
            .first()
        )

    @classmethod
    def _load_snapshot(cls, conn: Connection, snapshot_id: str) -> CorpusSnapshot:
        row = cls._row(conn, snapshot_id)
        if row is None:
            raise CorpusSnapshotNotFound(snapshot_id)
        packages = tuple(
            _parse(SourcePackageRelationship, child["payload_json"])
            for child in conn.execute(
                text(
                    "SELECT payload_json FROM corpus_snapshot_packages "
                    "WHERE snapshot_id = :snapshot_id ORDER BY relative_path"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
        )
        assets = tuple(
            _parse(InventoryAsset, child["payload_json"])
            for child in conn.execute(
                text(
                    "SELECT payload_json FROM corpus_snapshot_assets "
                    "WHERE snapshot_id = :snapshot_id ORDER BY relative_path"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
        )
        findings = tuple(
            _parse(InventoryFinding, child["payload_json"])
            for child in conn.execute(
                text(
                    "SELECT payload_json FROM corpus_snapshot_findings "
                    "WHERE snapshot_id = :snapshot_id ORDER BY relative_path, finding_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
        )
        snapshot = CorpusSnapshot.create(
            source_root_label=row["source_root_label"],
            packages=packages,
            assets=assets,
            findings=findings,
            schema_version=row["schema_version"],
            policy_version=row["policy_version"],
        )
        if snapshot.snapshot_id != row["snapshot_id"]:
            raise CorpusRepositoryConflict("stored corpus snapshot identity does not match rows")
        if _dump(snapshot.canonical_payload()) != row["inventory_json"]:
            raise CorpusRepositoryConflict(
                "stored corpus snapshot canonical inventory is corrupted"
            )
        return snapshot

    @staticmethod
    def _insert_snapshot(conn: Connection, snapshot: CorpusSnapshot) -> None:
        conn.execute(
            text(
                "INSERT INTO corpus_snapshots "
                "(snapshot_id, schema_version, policy_version, source_root_label, inventory_json) "
                "VALUES (:snapshot_id, :schema_version, :policy_version, :source_root_label, "
                ":inventory_json)"
            ),
            {
                "snapshot_id": snapshot.snapshot_id,
                "schema_version": snapshot.schema_version,
                "policy_version": snapshot.policy_version,
                "source_root_label": snapshot.source_root_label,
                "inventory_json": _dump(snapshot.canonical_payload()),
            },
        )
        for package in snapshot.packages:
            conn.execute(
                text(
                    "INSERT INTO corpus_snapshot_packages "
                    "(snapshot_id, source_package_id, relative_path, payload_json) "
                    "VALUES (:snapshot_id, :source_package_id, :relative_path, :payload_json)"
                ),
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "source_package_id": package.source_package_id,
                    "relative_path": package.relative_path,
                    "payload_json": _dump(package.model_dump(mode="json")),
                },
            )
        for asset in snapshot.assets:
            conn.execute(
                text(
                    "INSERT INTO corpus_snapshot_assets "
                    "(snapshot_id, relative_path, source_package_id, size_bytes, media_type, "
                    "sha256, status, payload_json) VALUES (:snapshot_id, :relative_path, "
                    ":source_package_id, :size_bytes, :media_type, :sha256, :status, :payload_json)"
                ),
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "relative_path": asset.relative_path,
                    "source_package_id": asset.source_package_id,
                    "size_bytes": asset.size_bytes,
                    "media_type": asset.media_type,
                    "sha256": asset.sha256,
                    "status": asset.status.value,
                    "payload_json": _dump(asset.model_dump(mode="json")),
                },
            )
        for finding in snapshot.findings:
            conn.execute(
                text(
                    "INSERT INTO corpus_snapshot_findings "
                    "(snapshot_id, finding_id, relative_path, code, severity, message, "
                    "payload_json) "
                    "VALUES (:snapshot_id, :finding_id, :relative_path, :code, :severity, "
                    ":message, :payload_json)"
                ),
                {
                    "snapshot_id": snapshot.snapshot_id,
                    "finding_id": finding.finding_id,
                    "relative_path": finding.relative_path,
                    "code": finding.code.value,
                    "severity": finding.severity.value,
                    "message": finding.message,
                    "payload_json": _dump(finding.model_dump(mode="json")),
                },
            )

    def store_snapshot(self, snapshot: CorpusSnapshot) -> CorpusSnapshot:
        """Persist one immutable snapshot, accepting only identical replay."""

        try:
            with self._engine.begin() as conn:
                existing = self._row(conn, snapshot.snapshot_id)
                if existing is not None:
                    if existing["inventory_json"] != _dump(snapshot.canonical_payload()):
                        raise CorpusRepositoryConflict(
                            "canonical inventory conflicts with snapshot identity"
                        )
                    return self._load_snapshot(conn, snapshot.snapshot_id)
                self._insert_snapshot(conn, snapshot)
                return snapshot
        except IntegrityError as exc:
            # A concurrent identical insert is an idempotent replay; a
            # differing payload remains a conflict after re-reading the row.
            with self._engine.connect() as conn:
                existing = self._row(conn, snapshot.snapshot_id)
                if existing is None:
                    raise CorpusRepositoryConflict from exc
                if existing["inventory_json"] != _dump(snapshot.canonical_payload()):
                    raise CorpusRepositoryConflict from exc
                return self._load_snapshot(conn, snapshot.snapshot_id)

    def save_snapshot(self, snapshot: CorpusSnapshot) -> CorpusSnapshot:
        """Alias used by application services that name writes ``save``."""

        return self.store_snapshot(snapshot)

    def get_snapshot(self, snapshot_id: str) -> CorpusSnapshot:
        with self._engine.connect() as conn:
            return self._load_snapshot(conn, snapshot_id)

    def get(self, snapshot_id: str) -> CorpusSnapshot:
        return self.get_snapshot(snapshot_id)


SQLiteCorpusSnapshotRepository = SQLAlchemyCorpusSnapshotRepository
RelationalCorpusSnapshotRepository = SQLAlchemyCorpusSnapshotRepository


class SQLAlchemyCorpusOccurrenceRepository:
    """Relational adapter for S3-02 candidates, decisions, and accepted facts."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _snapshot_exists(conn: Connection, snapshot_id: str) -> bool:
        row = conn.execute(
            text("SELECT 1 FROM corpus_snapshots WHERE snapshot_id = :snapshot_id"),
            {"snapshot_id": snapshot_id},
        ).first()
        return row is not None

    @staticmethod
    def _candidate_payload(
        conn: Connection,
        table: str,
        candidate_id: str,
    ) -> RowMapping | None:
        row = (
            conn.execute(
                text(
                    f"SELECT snapshot_id, payload_json FROM {table} "
                    "WHERE candidate_id = :candidate_id"
                ),
                {"candidate_id": candidate_id},
            )
            .mappings()
            .first()
        )
        return row

    @staticmethod
    def _validate_asset_evidence(
        conn: Connection,
        snapshot_id: str,
        evidence: tuple[SourceAssetEvidence, ...],
    ) -> None:
        for item in evidence:
            row = (
                conn.execute(
                    text(
                        "SELECT source_package_id, sha256, status FROM corpus_snapshot_assets "
                        "WHERE snapshot_id = :snapshot_id AND relative_path = :relative_path"
                    ),
                    {
                        "snapshot_id": snapshot_id,
                        "relative_path": item.relative_path,
                    },
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or row["source_package_id"] != item.source_package_id
                or row["sha256"] != item.sha256
                or row["status"] != "eligible"
            ):
                raise CorpusRepositoryConflict(
                    f"candidate evidence does not match frozen asset: {item.relative_path}"
                )

    @staticmethod
    def _insert_candidate(
        conn: Connection,
        *,
        table: str,
        snapshot_id: str,
        candidate_id: str,
        payload: str,
        columns: dict[str, object],
    ) -> None:
        existing = SQLAlchemyCorpusOccurrenceRepository._candidate_payload(
            conn,
            table,
            candidate_id,
        )
        if existing is not None:
            if existing["snapshot_id"] != snapshot_id or existing["payload_json"] != payload:
                raise CorpusRepositoryConflict("candidate identity conflicts with immutable facts")
            return
        values: dict[str, object] = {
            "snapshot_id": snapshot_id,
            "candidate_id": candidate_id,
            "payload_json": payload,
        }
        values.update(columns)
        if table == "exam_occurrence_candidates":
            conn.execute(
                text(
                    "INSERT INTO exam_occurrence_candidates "
                    "(candidate_id, snapshot_id, source_package_id, asset_evidence_json, "
                    "derivation_version, status, payload_json) VALUES "
                    "(:candidate_id, :snapshot_id, "
                    ":source_package_id, :asset_evidence_json, :derivation_version, :status, "
                    ":payload_json)"
                ),
                values,
            )
        else:
            conn.execute(
                text(
                    "INSERT INTO raw_duplicate_candidates "
                    "(candidate_id, snapshot_id, candidate_kind, member_evidence_json, "
                    "derivation_version, status, primary_asset_path, payload_json) "
                    "VALUES (:candidate_id, :snapshot_id, :candidate_kind, :member_evidence_json, "
                    ":derivation_version, :status, :primary_asset_path, :payload_json)"
                ),
                values,
            )

    def store_candidate_set(
        self,
        snapshot: CorpusSnapshot,
        candidate_set: OccurrenceCandidateSet,
    ) -> OccurrenceCandidateSet:
        """Persist candidates without creating any accepted business record."""

        if snapshot.snapshot_id != candidate_set.snapshot_id:
            raise CorpusRepositoryConflict("candidate set does not bind the supplied snapshot")
        try:
            with self._engine.begin() as conn:
                if not self._snapshot_exists(conn, snapshot.snapshot_id):
                    raise CorpusSnapshotNotFound(snapshot.snapshot_id)
                for exam_candidate in candidate_set.exam_occurrence_candidates:
                    self._validate_asset_evidence(
                        conn,
                        snapshot.snapshot_id,
                        exam_candidate.asset_evidence,
                    )
                    payload = _dump(exam_candidate.model_dump(mode="json"))
                    self._insert_candidate(
                        conn,
                        table="exam_occurrence_candidates",
                        snapshot_id=snapshot.snapshot_id,
                        candidate_id=exam_candidate.candidate_id,
                        payload=payload,
                        columns={
                            "source_package_id": exam_candidate.source_package_id,
                            "asset_evidence_json": _dump(
                                [
                                    item.model_dump(mode="json")
                                    for item in exam_candidate.asset_evidence
                                ]
                            ),
                            "derivation_version": exam_candidate.derivation_version,
                            "status": exam_candidate.status.value,
                        },
                    )
                for duplicate_candidate in candidate_set.raw_duplicate_candidates:
                    self._validate_asset_evidence(
                        conn,
                        snapshot.snapshot_id,
                        duplicate_candidate.member_evidence,
                    )
                    payload = _dump(duplicate_candidate.model_dump(mode="json"))
                    self._insert_candidate(
                        conn,
                        table="raw_duplicate_candidates",
                        snapshot_id=snapshot.snapshot_id,
                        candidate_id=duplicate_candidate.candidate_id,
                        payload=payload,
                        columns={
                            "candidate_kind": duplicate_candidate.candidate_kind.value,
                            "member_evidence_json": _dump(
                                [
                                    item.model_dump(mode="json")
                                    for item in duplicate_candidate.member_evidence
                                ]
                            ),
                            "derivation_version": duplicate_candidate.derivation_version,
                            "status": duplicate_candidate.status.value,
                            "primary_asset_path": duplicate_candidate.primary_asset_path,
                        },
                    )
        except IntegrityError as exc:
            raise CorpusRepositoryConflict("candidate persistence conflict") from exc
        return candidate_set

    save_candidate_set = store_candidate_set

    def get_candidate_set(self, snapshot_id: str) -> OccurrenceCandidateSet:
        with self._engine.connect() as conn:
            if not self._snapshot_exists(conn, snapshot_id):
                raise CorpusSnapshotNotFound(snapshot_id)
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM exam_occurrence_candidates "
                    "WHERE snapshot_id = :snapshot_id ORDER BY candidate_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            exams = tuple(_parse(ExamOccurrenceCandidate, row["payload_json"]) for row in rows)
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM raw_duplicate_candidates "
                    "WHERE snapshot_id = :snapshot_id ORDER BY candidate_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            duplicates = tuple(_parse(RawDuplicateCandidate, row["payload_json"]) for row in rows)
            derivation_versions = {candidate.derivation_version for candidate in exams + duplicates}
            derivation_version = next(iter(derivation_versions), OCCURRENCE_DERIVATION_VERSION)
            if len(derivation_versions) > 1:
                raise CorpusRepositoryConflict("candidate set has conflicting derivation versions")
            return OccurrenceCandidateSet(
                snapshot_id=snapshot_id,
                exam_occurrence_candidates=exams,
                raw_duplicate_candidates=duplicates,
                derivation_version=derivation_version,
            )

    @staticmethod
    def _decision_by_idempotency(
        conn: Connection,
        snapshot_id: str,
        idempotency_key: str,
    ) -> OccurrenceReviewDecision | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM occurrence_review_decisions "
                    "WHERE snapshot_id = :snapshot_id AND idempotency_key = :idempotency_key"
                ),
                {"snapshot_id": snapshot_id, "idempotency_key": idempotency_key},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(OccurrenceReviewDecision, row["payload_json"])

    @staticmethod
    def _subject_decisions(
        conn: Connection,
        snapshot_id: str,
        subject_type: CandidateSubjectType,
        candidate_id: str,
    ) -> tuple[OccurrenceReviewDecision, ...]:
        rows = conn.execute(
            text(
                "SELECT payload_json FROM occurrence_review_decisions "
                "WHERE snapshot_id = :snapshot_id AND subject_type = :subject_type "
                "AND candidate_id = :candidate_id ORDER BY occurred_at, decision_id"
            ),
            {
                "snapshot_id": snapshot_id,
                "subject_type": subject_type.value,
                "candidate_id": candidate_id,
            },
        ).mappings()
        return tuple(_parse(OccurrenceReviewDecision, row["payload_json"]) for row in rows)

    @staticmethod
    def _candidate(
        conn: Connection,
        decision: OccurrenceReviewDecision,
    ) -> ExamOccurrenceCandidate | RawDuplicateCandidate:
        table = (
            "exam_occurrence_candidates"
            if decision.subject_type is CandidateSubjectType.EXAM_OCCURRENCE
            else "raw_duplicate_candidates"
        )
        row = (
            conn.execute(
                text(
                    f"SELECT payload_json FROM {table} WHERE snapshot_id = :snapshot_id "
                    "AND candidate_id = :candidate_id"
                ),
                {"snapshot_id": decision.snapshot_id, "candidate_id": decision.candidate_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise CorpusSnapshotNotFound(decision.candidate_id)
        if decision.subject_type is CandidateSubjectType.EXAM_OCCURRENCE:
            return _parse(ExamOccurrenceCandidate, row["payload_json"])
        return _parse(RawDuplicateCandidate, row["payload_json"])

    @staticmethod
    def _insert_decision(conn: Connection, decision: OccurrenceReviewDecision) -> None:
        conn.execute(
            text(
                "INSERT INTO occurrence_review_decisions "
                "(decision_id, snapshot_id, subject_type, candidate_id, decision, "
                "reviewer_user_id, "
                "trace_id, idempotency_key, occurred_at, evidence_json, reason, payload_json) "
                "VALUES (:decision_id, :snapshot_id, :subject_type, :candidate_id, :decision, "
                ":reviewer_user_id, :trace_id, :idempotency_key, :occurred_at, :evidence_json, "
                ":reason, :payload_json)"
            ),
            {
                "decision_id": decision.decision_id,
                "snapshot_id": decision.snapshot_id,
                "subject_type": decision.subject_type.value,
                "candidate_id": decision.candidate_id,
                "decision": decision.decision.value,
                "reviewer_user_id": decision.reviewer_user_id,
                "trace_id": decision.trace_id,
                "idempotency_key": decision.idempotency_key,
                "occurred_at": decision.occurred_at.isoformat(),
                "evidence_json": _dump(
                    [item.model_dump(mode="json") for item in decision.evidence]
                ),
                "reason": decision.reason,
                "payload_json": _dump(decision.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_occurrence(conn: Connection, occurrence: ExamOccurrence) -> None:
        conn.execute(
            text(
                "INSERT INTO exam_occurrences "
                "(occurrence_id, snapshot_id, candidate_id, source_package_id, decision_id, "
                "reviewer_user_id, accepted_at, contribution_count, asset_evidence_json, "
                "payload_json) "
                "VALUES (:occurrence_id, :snapshot_id, :candidate_id, :source_package_id, "
                ":decision_id, :reviewer_user_id, :accepted_at, :contribution_count, "
                ":asset_evidence_json, :payload_json)"
            ),
            {
                "occurrence_id": occurrence.occurrence_id,
                "snapshot_id": occurrence.snapshot_id,
                "candidate_id": occurrence.candidate_id,
                "source_package_id": occurrence.source_package_id,
                "decision_id": occurrence.decision_id,
                "reviewer_user_id": occurrence.reviewer_user_id,
                "accepted_at": occurrence.accepted_at.isoformat(),
                "contribution_count": occurrence.contribution_count,
                "asset_evidence_json": _dump(
                    [item.model_dump(mode="json") for item in occurrence.asset_evidence]
                ),
                "payload_json": _dump(occurrence.model_dump(mode="json")),
            },
        )
        for item in occurrence.asset_evidence:
            conn.execute(
                text(
                    "INSERT INTO exam_occurrence_assets "
                    "(occurrence_id, snapshot_id, relative_path, source_package_id, sha256, "
                    "payload_json) "
                    "VALUES (:occurrence_id, :snapshot_id, :relative_path, :source_package_id, "
                    ":sha256, :payload_json)"
                ),
                {
                    "occurrence_id": occurrence.occurrence_id,
                    "snapshot_id": occurrence.snapshot_id,
                    "relative_path": item.relative_path,
                    "source_package_id": item.source_package_id,
                    "sha256": item.sha256,
                    "payload_json": _dump(item.model_dump(mode="json")),
                },
            )

    @staticmethod
    def _insert_group(conn: Connection, group: RawDuplicateGroup) -> None:
        conn.execute(
            text(
                "INSERT INTO raw_duplicate_groups "
                "(group_id, snapshot_id, candidate_id, primary_asset_path, decision_id, "
                "reviewer_user_id, accepted_at, member_evidence_json, payload_json) "
                "VALUES (:group_id, :snapshot_id, :candidate_id, :primary_asset_path, "
                ":decision_id, "
                ":reviewer_user_id, :accepted_at, :member_evidence_json, :payload_json)"
            ),
            {
                "group_id": group.group_id,
                "snapshot_id": group.snapshot_id,
                "candidate_id": group.candidate_id,
                "primary_asset_path": group.primary_asset_path,
                "decision_id": group.decision_id,
                "reviewer_user_id": group.reviewer_user_id,
                "accepted_at": group.accepted_at.isoformat(),
                "member_evidence_json": _dump(
                    [item.model_dump(mode="json") for item in group.member_evidence]
                ),
                "payload_json": _dump(group.model_dump(mode="json")),
            },
        )
        for item in group.member_evidence:
            conn.execute(
                text(
                    "INSERT INTO raw_duplicate_group_members "
                    "(group_id, snapshot_id, relative_path, source_package_id, sha256, "
                    "payload_json) "
                    "VALUES (:group_id, :snapshot_id, :relative_path, :source_package_id, :sha256, "
                    ":payload_json)"
                ),
                {
                    "group_id": group.group_id,
                    "snapshot_id": group.snapshot_id,
                    "relative_path": item.relative_path,
                    "source_package_id": item.source_package_id,
                    "sha256": item.sha256,
                    "payload_json": _dump(item.model_dump(mode="json")),
                },
            )

    @staticmethod
    def _accepted_occurrence_for_decision(
        conn: Connection,
        decision_id: str,
    ) -> ExamOccurrence | None:
        row = (
            conn.execute(
                text("SELECT payload_json FROM exam_occurrences WHERE decision_id = :decision_id"),
                {"decision_id": decision_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(ExamOccurrence, row["payload_json"])

    @staticmethod
    def _accepted_group_for_decision(
        conn: Connection,
        decision_id: str,
    ) -> RawDuplicateGroup | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM raw_duplicate_groups WHERE decision_id = :decision_id"
                ),
                {"decision_id": decision_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(RawDuplicateGroup, row["payload_json"])

    @classmethod
    def _prepare_decision(
        cls,
        conn: Connection,
        decision: OccurrenceReviewDecision,
    ) -> _OccurrenceDecisionPlan:
        """Validate all candidate and evidence invariants without writing."""

        existing = cls._decision_by_idempotency(
            conn,
            decision.snapshot_id,
            decision.idempotency_key,
        )
        if existing is not None:
            if existing != decision:
                raise CorpusRepositoryConflict("review idempotency key conflicts")
            return _OccurrenceDecisionPlan(
                decision=existing,
                replayed=True,
                occurrence=cls._accepted_occurrence_for_decision(conn, existing.decision_id),
                duplicate_group=cls._accepted_group_for_decision(conn, existing.decision_id),
            )
        prior = cls._subject_decisions(
            conn,
            decision.snapshot_id,
            decision.subject_type,
            decision.candidate_id,
        )
        if prior:
            raise CorpusRepositoryConflict("candidate already has an immutable review decision")
        candidate = cls._candidate(conn, decision)
        if isinstance(candidate, ExamOccurrenceCandidate):
            cls._validate_asset_evidence(conn, decision.snapshot_id, candidate.asset_evidence)
            validate_exam_occurrence_decision(candidate, decision)
            accepted = (
                build_exam_occurrence(candidate, decision)
                if decision.decision is ReviewDecisionValue.ACCEPT
                else None
            )
            return _OccurrenceDecisionPlan(
                decision=decision,
                replayed=False,
                occurrence=accepted,
            )

        cls._validate_asset_evidence(conn, decision.snapshot_id, candidate.member_evidence)
        validate_raw_duplicate_decision(candidate, decision)
        accepted_group = (
            build_raw_duplicate_group(candidate, decision)
            if decision.decision is ReviewDecisionValue.ACCEPT
            else None
        )
        if accepted_group is not None:
            for item in accepted_group.member_evidence:
                overlap = conn.execute(
                    text(
                        "SELECT group_id FROM raw_duplicate_group_members WHERE "
                        "snapshot_id = :snapshot_id AND relative_path = :relative_path"
                    ),
                    {
                        "snapshot_id": accepted_group.snapshot_id,
                        "relative_path": item.relative_path,
                    },
                ).first()
                if overlap is not None:
                    raise CorpusRepositoryConflict(
                        "accepted raw duplicate membership overlaps an existing group"
                    )
        return _OccurrenceDecisionPlan(
            decision=decision,
            replayed=False,
            duplicate_group=accepted_group,
        )

    @staticmethod
    def _write_decision_plan(conn: Connection, plan: _OccurrenceDecisionPlan) -> None:
        if plan.replayed:
            return
        SQLAlchemyCorpusOccurrenceRepository._insert_decision(conn, plan.decision)
        if plan.occurrence is not None:
            SQLAlchemyCorpusOccurrenceRepository._insert_occurrence(conn, plan.occurrence)
        if plan.duplicate_group is not None:
            SQLAlchemyCorpusOccurrenceRepository._insert_group(conn, plan.duplicate_group)

    def record_decision(self, decision: OccurrenceReviewDecision) -> OccurrenceReviewDecision:
        """Append a decision and materialize accepted facts atomically."""

        try:
            with self._engine.begin() as conn:
                if not self._snapshot_exists(conn, decision.snapshot_id):
                    raise CorpusSnapshotNotFound(decision.snapshot_id)
                plan = self._prepare_decision(conn, decision)
                self._write_decision_plan(conn, plan)
                return plan.decision
        except IntegrityError as exc:
            raise CorpusRepositoryConflict(
                "review decision conflicts with immutable records"
            ) from exc

    review = record_decision
    record_review_decision = record_decision

    def list_decisions(self, snapshot_id: str) -> tuple[OccurrenceReviewDecision, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM occurrence_review_decisions "
                    "WHERE snapshot_id = :snapshot_id ORDER BY occurred_at, decision_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(OccurrenceReviewDecision, row["payload_json"]) for row in rows)

    def list_occurrences(self, snapshot_id: str) -> tuple[ExamOccurrence, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM exam_occurrences "
                    "WHERE snapshot_id = :snapshot_id ORDER BY occurrence_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(ExamOccurrence, row["payload_json"]) for row in rows)

    def list_raw_duplicate_groups(self, snapshot_id: str) -> tuple[RawDuplicateGroup, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM raw_duplicate_groups "
                    "WHERE snapshot_id = :snapshot_id ORDER BY group_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(RawDuplicateGroup, row["payload_json"]) for row in rows)

    def count_independent_occurrence_contributions(self, snapshot_id: str) -> int:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT COALESCE(SUM(contribution_count), 0) AS count "
                        "FROM exam_occurrences WHERE snapshot_id = :snapshot_id"
                    ),
                    {"snapshot_id": snapshot_id},
                )
                .mappings()
                .one()
            )
            return int(row["count"])

    contribution_count = count_independent_occurrence_contributions


SQLiteCorpusOccurrenceRepository = SQLAlchemyCorpusOccurrenceRepository
RelationalCorpusOccurrenceRepository = SQLAlchemyCorpusOccurrenceRepository


class DiscoveryRunNotFound(LookupError):
    """No persisted broad-discovery run exists for the requested identity."""


class SQLAlchemyCorpusDiscoveryRepository:
    """Relational adapter for deterministic, unpublished discovery results."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _snapshot_exists(conn: Connection, snapshot_id: str) -> bool:
        row = conn.execute(
            text("SELECT 1 FROM corpus_snapshots WHERE snapshot_id = :snapshot_id"),
            {"snapshot_id": snapshot_id},
        ).first()
        return row is not None

    @staticmethod
    def _asset_row(conn: Connection, snapshot_id: str, relative_path: str) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT source_package_id, size_bytes, media_type, sha256, status "
                    "FROM corpus_snapshot_assets WHERE snapshot_id = :snapshot_id "
                    "AND relative_path = :relative_path"
                ),
                {"snapshot_id": snapshot_id, "relative_path": relative_path},
            )
            .mappings()
            .first()
        )

    @classmethod
    def _validate_run_assets(cls, conn: Connection, run: DiscoveryRun) -> None:
        expected_paths = {
            str(row["relative_path"])
            for row in conn.execute(
                text(
                    "SELECT relative_path FROM corpus_snapshot_assets "
                    "WHERE snapshot_id = :snapshot_id AND status = 'eligible'"
                ),
                {"snapshot_id": run.snapshot_id},
            ).mappings()
        }
        actual_paths = set(run.asset_paths)
        if actual_paths != expected_paths:
            raise CorpusRepositoryConflict(
                "discovery run must account for every eligible snapshot asset"
            )
        for result in run.results:
            row = cls._asset_row(conn, run.snapshot_id, result.relative_path)
            if (
                row is None
                or row["status"] != InventoryStatus.ELIGIBLE.value
                or row["source_package_id"] != result.source_package_id
                or row["sha256"] != result.source_sha256
                or row["media_type"] != result.media_type
            ):
                raise CorpusRepositoryConflict(
                    f"discovery result does not match frozen asset: {result.relative_path}"
                )
        if run.eligible_asset_count != len(expected_paths):
            raise CorpusRepositoryConflict("discovery eligible count conflicts with snapshot")
        for finding in run.findings:
            if finding.relative_path not in expected_paths:
                raise CorpusRepositoryConflict(
                    f"discovery finding references an unexpected asset: {finding.relative_path}"
                )

    @staticmethod
    def _run_row(conn: Connection, run_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text("SELECT snapshot_id, payload_json FROM discovery_runs WHERE run_id = :run_id"),
                {"run_id": run_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _insert_result(conn: Connection, run: DiscoveryRun, result: DiscoveryAssetResult) -> None:
        conn.execute(
            text(
                "INSERT INTO discovery_asset_results "
                "(run_id, snapshot_id, relative_path, source_package_id, source_sha256, "
                "media_type, status, assigned_section, assignment_status, "
                "assignment_confidence, coarse_text_sha256, coarse_text_char_count, "
                "coarse_text_excerpt, media_metadata_json, boundaries_json, payload_json) "
                "VALUES (:run_id, :snapshot_id, :relative_path, :source_package_id, "
                ":source_sha256, :media_type, :status, :assigned_section, "
                ":assignment_status, :assignment_confidence, :coarse_text_sha256, "
                ":coarse_text_char_count, :coarse_text_excerpt, :media_metadata_json, "
                ":boundaries_json, :payload_json)"
            ),
            {
                "run_id": run.run_id,
                "snapshot_id": run.snapshot_id,
                "relative_path": result.relative_path,
                "source_package_id": result.source_package_id,
                "source_sha256": result.source_sha256,
                "media_type": result.media_type,
                "status": result.status.value,
                "assigned_section": (
                    result.assigned_section.value if result.assigned_section is not None else None
                ),
                "assignment_status": result.assignment_status.value,
                "assignment_confidence": (
                    result.assignment_confidence.value
                    if result.assignment_confidence is not None
                    else None
                ),
                "coarse_text_sha256": result.coarse_text_sha256,
                "coarse_text_char_count": result.coarse_text_char_count,
                "coarse_text_excerpt": result.coarse_text_excerpt,
                "media_metadata_json": _dump(
                    [item.model_dump(mode="json") for item in result.media_metadata]
                ),
                "boundaries_json": _dump(
                    [item.model_dump(mode="json") for item in result.boundaries]
                ),
                "payload_json": _dump(result.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_finding(conn: Connection, run: DiscoveryRun, finding: DiscoveryFinding) -> None:
        conn.execute(
            text(
                "INSERT INTO discovery_findings "
                "(run_id, snapshot_id, finding_id, relative_path, code, severity, message, "
                "payload_json) VALUES (:run_id, :snapshot_id, :finding_id, :relative_path, "
                ":code, :severity, :message, :payload_json)"
            ),
            {
                "run_id": run.run_id,
                "snapshot_id": run.snapshot_id,
                "finding_id": finding.finding_id,
                "relative_path": finding.relative_path,
                "code": finding.code.value,
                "severity": finding.severity.value,
                "message": finding.message,
                "payload_json": _dump(finding.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_evidence(conn: Connection, run: DiscoveryRun, result: DiscoveryAssetResult) -> None:
        for evidence in result.evidence:
            conn.execute(
                text(
                    "INSERT INTO discovery_evidence "
                    "(run_id, snapshot_id, evidence_id, relative_path, source_package_id, "
                    "source_sha256, kind, section, value, payload_json) VALUES "
                    "(:run_id, :snapshot_id, :evidence_id, :relative_path, "
                    ":source_package_id, :source_sha256, :kind, :section, :value, "
                    ":payload_json)"
                ),
                {
                    "run_id": run.run_id,
                    "snapshot_id": run.snapshot_id,
                    "evidence_id": evidence.evidence_id,
                    "relative_path": evidence.relative_path,
                    "source_package_id": evidence.source_package_id,
                    "source_sha256": evidence.source_sha256,
                    "kind": evidence.kind.value,
                    "section": evidence.section.value if evidence.section is not None else None,
                    "value": evidence.value,
                    "payload_json": _dump(evidence.model_dump(mode="json")),
                },
            )

    def store_run(self, snapshot: CorpusSnapshot, run: DiscoveryRun) -> DiscoveryRun:
        """Persist a run exactly once; differing replays are conflicts."""

        if snapshot.snapshot_id != run.snapshot_id:
            raise CorpusRepositoryConflict("discovery run does not bind the supplied snapshot")
        payload = _dump(run.model_dump(mode="json"))
        try:
            with self._engine.begin() as conn:
                if not self._snapshot_exists(conn, snapshot.snapshot_id):
                    raise CorpusSnapshotNotFound(snapshot.snapshot_id)
                existing = self._run_row(conn, run.run_id)
                if existing is not None:
                    if (
                        existing["snapshot_id"] != snapshot.snapshot_id
                        or existing["payload_json"] != payload
                    ):
                        raise CorpusRepositoryConflict(
                            "discovery run identity conflicts with payload"
                        )
                    return _parse(DiscoveryRun, payload)
                self._validate_run_assets(conn, run)
                conn.execute(
                    text(
                        "INSERT INTO discovery_runs "
                        "(run_id, snapshot_id, discovery_version, status, complete, "
                        "eligible_asset_count, processed_asset_count, result_count, "
                        "finding_count, payload_json) VALUES (:run_id, :snapshot_id, "
                        ":discovery_version, :status, :complete, :eligible_asset_count, "
                        ":processed_asset_count, :result_count, :finding_count, :payload_json)"
                    ),
                    {
                        "run_id": run.run_id,
                        "snapshot_id": run.snapshot_id,
                        "discovery_version": run.discovery_version,
                        "status": run.status.value,
                        "complete": run.complete,
                        "eligible_asset_count": run.eligible_asset_count,
                        "processed_asset_count": run.processed_asset_count,
                        "result_count": len(run.results),
                        "finding_count": len(run.findings),
                        "payload_json": payload,
                    },
                )
                for result in run.results:
                    self._insert_result(conn, run, result)
                    self._insert_evidence(conn, run, result)
                for finding in run.findings:
                    self._insert_finding(conn, run, finding)
        except IntegrityError as exc:
            raise CorpusRepositoryConflict("discovery run persistence conflict") from exc
        return run

    save_run = store_run
    store_discovery_run = store_run
    save_discovery_run = store_run
    store = store_run
    save = store_run

    def get_run(self, run_id: str) -> DiscoveryRun:
        with self._engine.connect() as conn:
            row = self._run_row(conn, run_id)
            if row is None:
                raise DiscoveryRunNotFound(run_id)
            return _parse(DiscoveryRun, row["payload_json"])

    get = get_run

    def list_results(self, run_id: str) -> tuple[DiscoveryAssetResult, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM discovery_asset_results "
                    "WHERE run_id = :run_id ORDER BY relative_path"
                ),
                {"run_id": run_id},
            ).mappings()
            return tuple(_parse(DiscoveryAssetResult, row["payload_json"]) for row in rows)

    def list_findings(self, run_id: str) -> tuple[DiscoveryFinding, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM discovery_findings "
                    "WHERE run_id = :run_id ORDER BY relative_path, finding_id"
                ),
                {"run_id": run_id},
            ).mappings()
            return tuple(_parse(DiscoveryFinding, row["payload_json"]) for row in rows)


SQLiteCorpusDiscoveryRepository = SQLAlchemyCorpusDiscoveryRepository
RelationalCorpusDiscoveryRepository = SQLAlchemyCorpusDiscoveryRepository


class QuestionOccurrenceDerivationNotFound(LookupError):
    """No persisted Question Occurrence derivation exists for the identity."""


class SQLAlchemyCorpusQuestionOccurrenceRepository:
    """Relational adapter for source-bound Question Occurrences and features."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _snapshot_exists(conn: Connection, snapshot_id: str) -> bool:
        return (
            conn.execute(
                text("SELECT 1 FROM corpus_snapshots WHERE snapshot_id = :snapshot_id"),
                {"snapshot_id": snapshot_id},
            ).first()
            is not None
        )

    @staticmethod
    def _discovery_run_payload(conn: Connection, run_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text("SELECT snapshot_id, payload_json FROM discovery_runs WHERE run_id = :run_id"),
                {"run_id": run_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _derivation_row(conn: Connection, derivation_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT snapshot_id, discovery_run_id, payload_json "
                    "FROM question_occurrence_derivations "
                    "WHERE derivation_id = :derivation_id"
                ),
                {"derivation_id": derivation_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _section_review_decision_row(
        conn: Connection,
        decision_id: str,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT decision_id, snapshot_id, discovery_run_id, relative_path, "
                    "payload_json FROM discovery_section_review_decisions "
                    "WHERE decision_id = :decision_id"
                ),
                {"decision_id": decision_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _validate_source_asset(
        conn: Connection,
        snapshot_id: str,
        relative_path: str,
        source_package_id: str,
        source_sha256: str,
    ) -> None:
        row = (
            conn.execute(
                text(
                    "SELECT source_package_id, sha256, status FROM corpus_snapshot_assets "
                    "WHERE snapshot_id = :snapshot_id AND relative_path = :relative_path"
                ),
                {"snapshot_id": snapshot_id, "relative_path": relative_path},
            )
            .mappings()
            .first()
        )
        if (
            row is None
            or row["source_package_id"] != source_package_id
            or row["sha256"] != source_sha256
            or row["status"] != InventoryStatus.ELIGIBLE.value
        ):
            raise CorpusRepositoryConflict(
                f"Question Occurrence source evidence does not match frozen asset: {relative_path}"
            )

    @classmethod
    def _validate_occurrence_inputs(
        cls,
        conn: Connection,
        snapshot: CorpusSnapshot,
        discovery_run: DiscoveryRun,
        derivation: QuestionOccurrenceDerivation,
    ) -> None:
        if not cls._snapshot_exists(conn, snapshot.snapshot_id):
            raise CorpusSnapshotNotFound(snapshot.snapshot_id)
        run_row = cls._discovery_run_payload(conn, discovery_run.run_id)
        if (
            run_row is None
            or run_row["snapshot_id"] != snapshot.snapshot_id
            or run_row["payload_json"] != _dump(discovery_run.model_dump(mode="json"))
        ):
            raise CorpusRepositoryConflict(
                "Question Occurrence derivation requires the persisted discovery run"
            )
        if derivation.snapshot_id != snapshot.snapshot_id:
            raise CorpusRepositoryConflict("Question Occurrence derivation snapshot conflicts")
        if derivation.discovery_run_id != discovery_run.run_id:
            raise CorpusRepositoryConflict("Question Occurrence derivation run conflicts")
        for occurrence in derivation.occurrences:
            exam_row = (
                conn.execute(
                    text(
                        "SELECT snapshot_id, source_package_id, decision_id "
                        "FROM exam_occurrences "
                        "WHERE occurrence_id = :occurrence_id"
                    ),
                    {"occurrence_id": occurrence.exam_occurrence_id},
                )
                .mappings()
                .first()
            )
            if exam_row is None or exam_row["snapshot_id"] != snapshot.snapshot_id:
                raise CorpusRepositoryConflict(
                    "Question Occurrence requires a persisted accepted Exam Occurrence"
                )
            if (
                occurrence.occurrence_review_decision_id is not None
                and occurrence.occurrence_review_decision_id != exam_row["decision_id"]
            ):
                raise CorpusRepositoryConflict(
                    "Question Occurrence occurrence review link does not match accepted evidence"
                )
            location = occurrence.source_location
            exam_asset = (
                conn.execute(
                    text(
                        "SELECT source_package_id, sha256 FROM exam_occurrence_assets "
                        "WHERE occurrence_id = :occurrence_id AND snapshot_id = :snapshot_id "
                        "AND relative_path = :relative_path"
                    ),
                    {
                        "occurrence_id": occurrence.exam_occurrence_id,
                        "snapshot_id": snapshot.snapshot_id,
                        "relative_path": location.relative_path,
                    },
                )
                .mappings()
                .first()
            )
            if (
                exam_asset is None
                or exam_asset["source_package_id"] != occurrence.source_package_id
                or exam_asset["sha256"] != occurrence.source_sha256
            ):
                raise CorpusRepositoryConflict(
                    "Question Occurrence source location is not an accepted Exam Occurrence asset"
                )
            cls._validate_source_asset(
                conn,
                snapshot.snapshot_id,
                location.relative_path,
                occurrence.source_package_id,
                occurrence.source_sha256,
            )
            result = next(
                (
                    result
                    for result in discovery_run.results
                    if result.relative_path == location.relative_path
                ),
                None,
            )
            if (
                result is None
                or result.source_package_id != occurrence.source_package_id
                or result.source_sha256 != occurrence.source_sha256
            ):
                raise CorpusRepositoryConflict(
                    "Question Occurrence location does not match persisted discovery evidence"
                )
            if occurrence.section_review_decision_id is None:
                if (
                    result.assignment_status is not DiscoveryAssignmentStatus.PROPOSED
                    or result.assigned_section is not occurrence.section
                ):
                    raise CorpusRepositoryConflict(
                        "Question Occurrence location does not match persisted discovery evidence"
                    )
            else:
                review_row = cls._section_review_decision_row(
                    conn,
                    occurrence.section_review_decision_id,
                )
                if review_row is None:
                    raise CorpusRepositoryConflict(
                        "Question Occurrence section review link is not persisted"
                    )
                section_decision = _parse(
                    DiscoverySectionReviewDecision,
                    review_row["payload_json"],
                )
                if (
                    section_decision.snapshot_id != snapshot.snapshot_id
                    or section_decision.discovery_run_id != discovery_run.run_id
                    or section_decision.relative_path != location.relative_path
                    or section_decision.is_ambiguous
                    or section_decision.assigned_section is not occurrence.section
                    or section_decision.evidence != result.evidence
                ):
                    raise CorpusRepositoryConflict(
                        "Question Occurrence section review link does not match discovery evidence"
                    )
            boundary = next(
                (
                    boundary
                    for boundary in result.boundaries
                    if boundary.boundary_id == location.boundary_id
                ),
                None,
            )
            if (
                boundary is None
                or boundary.kind is not DiscoveryBoundaryKind.ITEM
                or boundary.ordinal != location.ordinal
                or boundary.start_offset != location.start_offset
                or boundary.end_offset != location.end_offset
                or boundary.label != location.label
            ):
                raise CorpusRepositoryConflict(
                    "Question Occurrence source location boundary is not persisted "
                    "discovery evidence"
                )

    @staticmethod
    def _insert_occurrence(
        conn: Connection,
        derivation: QuestionOccurrenceDerivation,
        occurrence: QuestionOccurrence,
    ) -> None:
        location = occurrence.source_location
        conn.execute(
            text(
                "INSERT INTO question_occurrences "
                "(derivation_id, occurrence_id, snapshot_id, discovery_run_id, "
                "exam_occurrence_id, source_package_id, source_sha256, relative_path, "
                "boundary_id, section, status, derivation_version, "
                "section_review_decision_id, occurrence_review_decision_id, payload_json) VALUES "
                "(:derivation_id, :occurrence_id, :snapshot_id, :discovery_run_id, "
                ":exam_occurrence_id, :source_package_id, :source_sha256, :relative_path, "
                ":boundary_id, :section, :status, :derivation_version, "
                ":section_review_decision_id, :occurrence_review_decision_id, :payload_json)"
            ),
            {
                "derivation_id": derivation.derivation_id,
                "occurrence_id": occurrence.occurrence_id,
                "snapshot_id": occurrence.snapshot_id,
                "discovery_run_id": occurrence.discovery_run_id,
                "exam_occurrence_id": occurrence.exam_occurrence_id,
                "source_package_id": occurrence.source_package_id,
                "source_sha256": occurrence.source_sha256,
                "relative_path": location.relative_path,
                "boundary_id": location.boundary_id,
                "section": occurrence.section.value,
                "status": occurrence.status.value,
                "derivation_version": occurrence.derivation_version,
                "section_review_decision_id": occurrence.section_review_decision_id,
                "occurrence_review_decision_id": occurrence.occurrence_review_decision_id,
                "payload_json": _dump(occurrence.model_dump(mode="json")),
            },
        )
        conn.execute(
            text(
                "INSERT INTO question_occurrence_locations "
                "(derivation_id, occurrence_id, location_id, snapshot_id, discovery_run_id, "
                "boundary_id, relative_path, source_package_id, source_sha256, section, "
                "ordinal, start_offset, end_offset, label, payload_json) VALUES "
                "(:derivation_id, :occurrence_id, :location_id, :snapshot_id, "
                ":discovery_run_id, :boundary_id, :relative_path, :source_package_id, "
                ":source_sha256, :section, :ordinal, :start_offset, :end_offset, :label, "
                ":payload_json)"
            ),
            {
                "derivation_id": derivation.derivation_id,
                "occurrence_id": occurrence.occurrence_id,
                "location_id": location.location_id,
                "snapshot_id": location.snapshot_id,
                "discovery_run_id": location.discovery_run_id,
                "boundary_id": location.boundary_id,
                "relative_path": location.relative_path,
                "source_package_id": location.source_package_id,
                "source_sha256": location.source_sha256,
                "section": location.section.value,
                "ordinal": location.ordinal,
                "start_offset": location.start_offset,
                "end_offset": location.end_offset,
                "label": location.label,
                "payload_json": _dump(location.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_features(
        conn: Connection,
        derivation: QuestionOccurrenceDerivation,
        occurrence: QuestionOccurrence,
    ) -> None:
        for feature in occurrence.features:
            conn.execute(
                text(
                    "INSERT INTO question_occurrence_features "
                    "(derivation_id, occurrence_id, component_id, kind, availability, "
                    "value_sha256, text_excerpt, evidence_json, note, payload_json) VALUES "
                    "(:derivation_id, :occurrence_id, :component_id, :kind, :availability, "
                    ":value_sha256, :text_excerpt, :evidence_json, :note, :payload_json)"
                ),
                {
                    "derivation_id": derivation.derivation_id,
                    "occurrence_id": occurrence.occurrence_id,
                    "component_id": feature.component_id,
                    "kind": feature.kind.value,
                    "availability": feature.availability.value,
                    "value_sha256": feature.value_sha256,
                    "text_excerpt": feature.text_excerpt,
                    "evidence_json": _dump(
                        [item.model_dump(mode="json") for item in feature.evidence]
                    ),
                    "note": feature.note,
                    "payload_json": _dump(feature.model_dump(mode="json")),
                },
            )

    @staticmethod
    def _insert_finding(
        conn: Connection,
        derivation: QuestionOccurrenceDerivation,
        finding: QuestionOccurrenceFinding,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO question_occurrence_findings "
                "(derivation_id, finding_id, snapshot_id, discovery_run_id, code, severity, "
                "message, exam_occurrence_id, exam_occurrence_candidate_id, relative_path, "
                "raw_duplicate_candidate_id, source_evidence_json, discovery_evidence_json, "
                "payload_json) VALUES "
                "(:derivation_id, :finding_id, :snapshot_id, :discovery_run_id, :code, "
                ":severity, :message, :exam_occurrence_id, :exam_occurrence_candidate_id, "
                ":relative_path, :raw_duplicate_candidate_id, :source_evidence_json, "
                ":discovery_evidence_json, :payload_json)"
            ),
            {
                "derivation_id": derivation.derivation_id,
                "finding_id": finding.finding_id,
                "snapshot_id": finding.snapshot_id,
                "discovery_run_id": finding.discovery_run_id,
                "code": finding.code.value,
                "severity": finding.severity.value,
                "message": finding.message,
                "exam_occurrence_id": finding.exam_occurrence_id,
                "exam_occurrence_candidate_id": finding.exam_occurrence_candidate_id,
                "relative_path": finding.relative_path,
                "raw_duplicate_candidate_id": finding.raw_duplicate_candidate_id,
                "source_evidence_json": _dump(
                    [item.model_dump(mode="json") for item in finding.source_evidence]
                ),
                "discovery_evidence_json": _dump(
                    [item.model_dump(mode="json") for item in finding.discovery_evidence]
                ),
                "payload_json": _dump(finding.model_dump(mode="json")),
            },
        )

    def store_derivation(
        self,
        snapshot: CorpusSnapshot,
        discovery_run: DiscoveryRun,
        derivation: QuestionOccurrenceDerivation,
    ) -> QuestionOccurrenceDerivation:
        """Persist source-bound occurrences with idempotent immutable replay."""

        if snapshot.snapshot_id != discovery_run.snapshot_id:
            raise CorpusRepositoryConflict("discovery run does not bind the supplied snapshot")
        payload = _dump(derivation.model_dump(mode="json"))
        try:
            with self._engine.begin() as conn:
                existing = self._derivation_row(conn, derivation.derivation_id)
                if existing is not None:
                    if (
                        existing["snapshot_id"] != snapshot.snapshot_id
                        or existing["discovery_run_id"] != discovery_run.run_id
                        or existing["payload_json"] != payload
                    ):
                        raise CorpusRepositoryConflict(
                            "Question Occurrence derivation identity conflicts with payload"
                        )
                    return _parse(QuestionOccurrenceDerivation, payload)
                self._validate_occurrence_inputs(conn, snapshot, discovery_run, derivation)
                conn.execute(
                    text(
                        "INSERT INTO question_occurrence_derivations "
                        "(derivation_id, snapshot_id, discovery_run_id, derivation_version, "
                        "complete, accepted_exam_occurrence_count, blocked_candidate_count, "
                        "occurrence_count, finding_count, payload_json) VALUES "
                        "(:derivation_id, :snapshot_id, :discovery_run_id, "
                        ":derivation_version, :complete, :accepted_exam_occurrence_count, "
                        ":blocked_candidate_count, :occurrence_count, :finding_count, "
                        ":payload_json)"
                    ),
                    {
                        "derivation_id": derivation.derivation_id,
                        "snapshot_id": derivation.snapshot_id,
                        "discovery_run_id": derivation.discovery_run_id,
                        "derivation_version": derivation.derivation_version,
                        "complete": derivation.complete,
                        "accepted_exam_occurrence_count": derivation.accepted_exam_occurrence_count,
                        "blocked_candidate_count": derivation.blocked_candidate_count,
                        "occurrence_count": len(derivation.occurrences),
                        "finding_count": len(derivation.findings),
                        "payload_json": payload,
                    },
                )
                for occurrence in derivation.occurrences:
                    self._insert_occurrence(conn, derivation, occurrence)
                    self._insert_features(conn, derivation, occurrence)
                for finding in derivation.findings:
                    self._insert_finding(conn, derivation, finding)
        except IntegrityError as exc:
            raise CorpusRepositoryConflict(
                "Question Occurrence derivation persistence conflict"
            ) from exc
        return derivation

    store_set = store_derivation
    store_question_occurrences = store_derivation
    save_derivation = store_derivation

    def get_derivation(self, derivation_id: str) -> QuestionOccurrenceDerivation:
        with self._engine.connect() as conn:
            row = self._derivation_row(conn, derivation_id)
            if row is None:
                raise QuestionOccurrenceDerivationNotFound(derivation_id)
            return _parse(QuestionOccurrenceDerivation, row["payload_json"])

    get_set = get_derivation

    def list_occurrences(self, derivation_id: str) -> tuple[QuestionOccurrence, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM question_occurrences "
                    "WHERE derivation_id = :derivation_id ORDER BY occurrence_id"
                ),
                {"derivation_id": derivation_id},
            ).mappings()
            return tuple(_parse(QuestionOccurrence, row["payload_json"]) for row in rows)

    def list_findings(self, derivation_id: str) -> tuple[QuestionOccurrenceFinding, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM question_occurrence_findings "
                    "WHERE derivation_id = :derivation_id ORDER BY finding_id"
                ),
                {"derivation_id": derivation_id},
            ).mappings()
            return tuple(_parse(QuestionOccurrenceFinding, row["payload_json"]) for row in rows)


class QuestionClusterCandidateSetNotFound(LookupError):
    """No persisted Question Cluster candidate set exists for the identity."""


class QuestionClusterCandidateNotFound(LookupError):
    """No persisted Question Cluster candidate exists for the identity."""


class SQLAlchemyCorpusQuestionClusterRepository:
    """Relational adapter for proposals and explicitly accepted cluster facts."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _snapshot_exists(conn: Connection, snapshot_id: str) -> bool:
        return (
            conn.execute(
                text("SELECT 1 FROM corpus_snapshots WHERE snapshot_id = :snapshot_id"),
                {"snapshot_id": snapshot_id},
            ).first()
            is not None
        )

    @staticmethod
    def _candidate_set_row(conn: Connection, candidate_set_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT snapshot_id, payload_json FROM question_cluster_candidate_sets "
                    "WHERE candidate_set_id = :candidate_set_id"
                ),
                {"candidate_set_id": candidate_set_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _candidate_row(conn: Connection, candidate_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT candidate_set_id, snapshot_id, clustering_version, payload_json "
                    "FROM question_cluster_candidates WHERE candidate_id = :candidate_id"
                ),
                {"candidate_id": candidate_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _decision_by_idempotency(
        conn: Connection,
        snapshot_id: str,
        idempotency_key: str,
    ) -> QuestionClusterReviewDecision | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM question_cluster_decisions "
                    "WHERE snapshot_id = :snapshot_id AND idempotency_key = :idempotency_key"
                ),
                {"snapshot_id": snapshot_id, "idempotency_key": idempotency_key},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(QuestionClusterReviewDecision, row["payload_json"])

    @staticmethod
    def _decision_for_candidate(
        conn: Connection,
        decision: QuestionClusterReviewDecision,
    ) -> QuestionClusterReviewDecision | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM question_cluster_decisions "
                    "WHERE snapshot_id = :snapshot_id "
                    "AND clustering_version = :clustering_version "
                    "AND candidate_id = :candidate_id"
                ),
                {
                    "snapshot_id": decision.snapshot_id,
                    "clustering_version": decision.clustering_version,
                    "candidate_id": decision.candidate_id,
                },
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(QuestionClusterReviewDecision, row["payload_json"])

    @staticmethod
    def _derivation_row(
        conn: Connection,
        snapshot_id: str,
        discovery_run_id: str,
        derivation_version: str,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT payload_json FROM question_occurrence_derivations "
                    "WHERE snapshot_id = :snapshot_id AND discovery_run_id = :discovery_run_id "
                    "AND derivation_version = :derivation_version"
                ),
                {
                    "snapshot_id": snapshot_id,
                    "discovery_run_id": discovery_run_id,
                    "derivation_version": derivation_version,
                },
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _validate_source_asset(
        conn: Connection,
        evidence: QuestionClusterOccurrenceEvidence,
    ) -> None:
        row = (
            conn.execute(
                text(
                    "SELECT source_package_id, sha256, status FROM corpus_snapshot_assets "
                    "WHERE snapshot_id = :snapshot_id AND relative_path = :relative_path"
                ),
                {
                    "snapshot_id": evidence.snapshot_id,
                    "relative_path": evidence.source_relative_path,
                },
            )
            .mappings()
            .first()
        )
        if (
            row is None
            or row["source_package_id"] != evidence.source_package_id
            or row["sha256"] != evidence.source_sha256
            or row["status"] != InventoryStatus.ELIGIBLE.value
        ):
            raise CorpusRepositoryConflict(
                "cluster candidate evidence does not match a frozen eligible source asset"
            )

    @classmethod
    def _validate_candidate_source(
        cls,
        conn: Connection,
        candidate: QuestionClusterCandidate,
    ) -> None:
        for evidence in candidate.source_evidence:
            cls._validate_source_asset(conn, evidence)
            derivation_row = cls._derivation_row(
                conn,
                candidate.snapshot_id,
                evidence.discovery_run_id,
                evidence.derivation_version,
            )
            if derivation_row is None:
                raise CorpusRepositoryConflict(
                    "cluster candidate requires a persisted Question Occurrence derivation"
                )
            derivation = _parse(QuestionOccurrenceDerivation, derivation_row["payload_json"])
            occurrence = next(
                (
                    item
                    for item in derivation.occurrences
                    if item.occurrence_id == evidence.occurrence_id
                ),
                None,
            )
            if occurrence is None:
                raise CorpusRepositoryConflict(
                    "cluster candidate evidence references an unknown Question Occurrence"
                )
            if (
                occurrence.snapshot_id != evidence.snapshot_id
                or occurrence.discovery_run_id != evidence.discovery_run_id
                or occurrence.derivation_version != evidence.derivation_version
                or occurrence.derivation_version != evidence.canonical_version
                or occurrence.section is not evidence.section
                or occurrence.source_package_id != evidence.source_package_id
                or occurrence.source_sha256 != evidence.source_sha256
                or occurrence.source_location != evidence.source_location
            ):
                raise CorpusRepositoryConflict(
                    "cluster candidate evidence does not match persisted Question Occurrence"
                )

    @classmethod
    def _validate_candidate_set_sources(
        cls,
        conn: Connection,
        candidate_set: QuestionClusterCandidateSet,
    ) -> None:
        for candidate in candidate_set.candidates:
            cls._validate_candidate_source(conn, candidate)

    @staticmethod
    def _insert_candidate_set(
        conn: Connection,
        candidate_set: QuestionClusterCandidateSet,
        payload: str,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO question_cluster_candidate_sets "
                "(candidate_set_id, snapshot_id, clustering_version, projection_source_digest, "
                "similarity_threshold, visible_scopes_json, visible_occurrence_ids_json, "
                "candidate_count, "
                "upstream_blocker_count, payload_json) VALUES "
                "(:candidate_set_id, :snapshot_id, :clustering_version, "
                ":projection_source_digest, :similarity_threshold, :visible_scopes_json, "
                ":visible_occurrence_ids_json, "
                ":candidate_count, :upstream_blocker_count, :payload_json)"
            ),
            {
                "candidate_set_id": candidate_set.candidate_set_id,
                "snapshot_id": candidate_set.snapshot_id,
                "clustering_version": candidate_set.clustering_version,
                "projection_source_digest": candidate_set.projection_source_digest,
                "similarity_threshold": candidate_set.similarity_threshold,
                "visible_scopes_json": _dump(candidate_set.visible_scopes),
                "visible_occurrence_ids_json": _dump(candidate_set.visible_occurrence_ids),
                "candidate_count": candidate_set.candidate_count,
                "upstream_blocker_count": candidate_set.upstream_blocker_count,
                "payload_json": payload,
            },
        )

    @staticmethod
    def _insert_candidate(
        conn: Connection,
        candidate_set: QuestionClusterCandidateSet,
        candidate: QuestionClusterCandidate,
    ) -> None:
        left, right = candidate.left, candidate.right
        conn.execute(
            text(
                "INSERT INTO question_cluster_candidates "
                "(candidate_id, candidate_set_id, snapshot_id, clustering_version, section, "
                "scope, scope_kind, institution_id, discovery_run_id, derivation_version, "
                "canonical_version, similarity_threshold, left_occurrence_id, "
                "right_occurrence_id, left_relative_path, "
                "right_relative_path, left_source_sha256, right_source_sha256, similarity_score, "
                "confidence, status, member_count, member_occurrence_ids_json, "
                "pair_evidence_json, payload_json) VALUES "
                "(:candidate_id, :candidate_set_id, :snapshot_id, :clustering_version, :section, "
                ":scope, :scope_kind, :institution_id, :discovery_run_id, :derivation_version, "
                ":canonical_version, :similarity_threshold, :left_occurrence_id, "
                ":right_occurrence_id, "
                ":left_relative_path, :right_relative_path, :left_source_sha256, "
                ":right_source_sha256, :similarity_score, :confidence, :status, :member_count, "
                ":member_occurrence_ids_json, :pair_evidence_json, :payload_json)"
            ),
            {
                "candidate_id": candidate.candidate_id,
                "candidate_set_id": candidate_set.candidate_set_id,
                "snapshot_id": candidate.snapshot_id,
                "clustering_version": candidate.clustering_version,
                "section": candidate.section.value,
                "scope": candidate.scope.key,
                "scope_kind": candidate.scope.kind.value,
                "institution_id": candidate.scope.institution_id,
                "discovery_run_id": candidate.discovery_run_id,
                "derivation_version": candidate.derivation_version,
                "canonical_version": candidate.canonical_version,
                "similarity_threshold": candidate.similarity_threshold,
                "left_occurrence_id": left.occurrence_id,
                "right_occurrence_id": right.occurrence_id,
                "left_relative_path": left.source_relative_path,
                "right_relative_path": right.source_relative_path,
                "left_source_sha256": left.source_sha256,
                "right_source_sha256": right.source_sha256,
                "similarity_score": candidate.similarity_score,
                "confidence": candidate.confidence.value,
                "status": candidate.status.value,
                "member_count": len(candidate.occurrence_ids),
                "member_occurrence_ids_json": _dump(candidate.occurrence_ids),
                "pair_evidence_json": _dump(
                    [item.model_dump(mode="json") for item in candidate.pair_evidence]
                ),
                "payload_json": _dump(candidate.model_dump(mode="json")),
            },
        )

    def store_candidate_set(
        self,
        snapshot: CorpusSnapshot,
        candidate_set: QuestionClusterCandidateSet,
    ) -> QuestionClusterCandidateSet:
        """Persist proposal evidence without materializing any cluster."""

        if snapshot.snapshot_id != candidate_set.snapshot_id:
            raise CorpusRepositoryConflict("cluster candidate set does not bind the snapshot")
        payload = _dump(candidate_set.model_dump(mode="json"))
        try:
            with self._engine.begin() as conn:
                if not self._snapshot_exists(conn, snapshot.snapshot_id):
                    raise CorpusSnapshotNotFound(snapshot.snapshot_id)
                existing = self._candidate_set_row(conn, candidate_set.candidate_set_id)
                if existing is not None:
                    if (
                        existing["snapshot_id"] != snapshot.snapshot_id
                        or existing["payload_json"] != payload
                    ):
                        raise CorpusRepositoryConflict(
                            "cluster candidate set identity conflicts with immutable facts"
                        )
                    return self._load_candidate_set(conn, candidate_set.candidate_set_id)
                self._validate_candidate_set_sources(conn, candidate_set)
                self._insert_candidate_set(conn, candidate_set, payload)
                for candidate in candidate_set.candidates:
                    self._insert_candidate(conn, candidate_set, candidate)
        except IntegrityError as exc:
            raise CorpusRepositoryConflict("cluster candidate persistence conflict") from exc
        return candidate_set

    save_candidate_set = store_candidate_set
    store_set = store_candidate_set

    @staticmethod
    def _load_candidate_set(conn: Connection, candidate_set_id: str) -> QuestionClusterCandidateSet:
        row = SQLAlchemyCorpusQuestionClusterRepository._candidate_set_row(
            conn,
            candidate_set_id,
        )
        if row is None:
            raise QuestionClusterCandidateSetNotFound(candidate_set_id)
        candidate_set = _parse(QuestionClusterCandidateSet, row["payload_json"])
        rows = conn.execute(
            text(
                "SELECT payload_json FROM question_cluster_candidates "
                "WHERE candidate_set_id = :candidate_set_id ORDER BY candidate_id"
            ),
            {"candidate_set_id": candidate_set_id},
        ).mappings()
        children = tuple(_parse(QuestionClusterCandidate, item["payload_json"]) for item in rows)
        if children != tuple(sorted(candidate_set.candidates, key=lambda item: item.candidate_id)):
            raise CorpusRepositoryConflict("stored cluster candidate set children are corrupted")
        return candidate_set

    def get_candidate_set(self, candidate_set_id: str) -> QuestionClusterCandidateSet:
        with self._engine.connect() as conn:
            return self._load_candidate_set(conn, candidate_set_id)

    def list_candidate_sets(self, snapshot_id: str) -> tuple[QuestionClusterCandidateSet, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT candidate_set_id FROM question_cluster_candidate_sets "
                    "WHERE snapshot_id = :snapshot_id ORDER BY candidate_set_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(self._load_candidate_set(conn, row["candidate_set_id"]) for row in rows)

    def get_candidate_set_for_snapshot(
        self,
        snapshot_id: str,
    ) -> QuestionClusterCandidateSet:
        """Return the sole candidate set for a snapshot or reject ambiguity."""

        candidate_sets = self.list_candidate_sets(snapshot_id)
        if not candidate_sets:
            raise QuestionClusterCandidateSetNotFound(snapshot_id)
        if len(candidate_sets) != 1:
            raise CorpusRepositoryConflict("snapshot has multiple Question Cluster candidate sets")
        return candidate_sets[0]

    def get_candidate(self, candidate_id: str) -> QuestionClusterCandidate:
        with self._engine.connect() as conn:
            row = self._candidate_row(conn, candidate_id)
            if row is None:
                raise QuestionClusterCandidateNotFound(candidate_id)
            candidate = _parse(QuestionClusterCandidate, row["payload_json"])
            candidate_set = self._load_candidate_set(conn, row["candidate_set_id"])
            if not any(item == candidate for item in candidate_set.candidates):
                raise CorpusRepositoryConflict(
                    "stored cluster candidate is not bound to its candidate set"
                )
            return candidate

    def list_candidates(self, snapshot_id: str) -> tuple[QuestionClusterCandidate, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM question_cluster_candidates "
                    "WHERE snapshot_id = :snapshot_id ORDER BY candidate_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(QuestionClusterCandidate, row["payload_json"]) for row in rows)

    @staticmethod
    def _insert_decision(
        conn: Connection,
        decision: QuestionClusterReviewDecision,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO question_cluster_decisions "
                "(decision_id, snapshot_id, clustering_version, candidate_id, section, scope, "
                "decision, reviewer_user_id, trace_id, idempotency_key, occurred_at, "
                "evidence_json, reason, payload_json) VALUES "
                "(:decision_id, :snapshot_id, :clustering_version, :candidate_id, :section, "
                ":scope, :decision, :reviewer_user_id, :trace_id, :idempotency_key, "
                ":occurred_at, :evidence_json, :reason, :payload_json)"
            ),
            {
                "decision_id": decision.decision_id,
                "snapshot_id": decision.snapshot_id,
                "clustering_version": decision.clustering_version,
                "candidate_id": decision.candidate_id,
                "section": decision.section.value,
                "scope": decision.scope.key,
                "decision": decision.decision.value,
                "reviewer_user_id": decision.reviewer_user_id,
                "trace_id": decision.trace_id,
                "idempotency_key": decision.idempotency_key,
                "occurred_at": decision.occurred_at.isoformat(),
                "evidence_json": _dump(
                    [item.model_dump(mode="json") for item in decision.evidence]
                ),
                "reason": decision.reason,
                "payload_json": _dump(decision.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_cluster(
        conn: Connection,
        cluster: QuestionCluster,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO question_clusters "
                "(cluster_id, snapshot_id, clustering_version, canonical_version, section, scope, "
                "discovery_run_id, derivation_version, origin_candidate_id, accepted_decision_id, "
                "reviewer_user_id, accepted_at, "
                "member_occurrence_ids_json, member_evidence_json, payload_json) VALUES "
                "(:cluster_id, :snapshot_id, :clustering_version, :canonical_version, :section, "
                ":scope, :discovery_run_id, :derivation_version, :origin_candidate_id, "
                ":accepted_decision_id, :reviewer_user_id, "
                ":accepted_at, :member_occurrence_ids_json, :member_evidence_json, :payload_json)"
            ),
            {
                "cluster_id": cluster.cluster_id,
                "snapshot_id": cluster.snapshot_id,
                "clustering_version": cluster.clustering_version,
                "canonical_version": cluster.canonical_version,
                "section": cluster.section.value,
                "scope": cluster.scope.key,
                "discovery_run_id": cluster.discovery_run_id,
                "derivation_version": cluster.derivation_version,
                "origin_candidate_id": cluster.origin_candidate_id,
                "accepted_decision_id": cluster.accepted_decision_id,
                "reviewer_user_id": cluster.reviewer_user_id,
                "accepted_at": cluster.accepted_at.isoformat(),
                "member_occurrence_ids_json": _dump(cluster.member_occurrence_ids),
                "member_evidence_json": _dump(
                    [item.model_dump(mode="json") for item in cluster.member_evidence]
                ),
                "payload_json": _dump(cluster.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_membership(
        conn: Connection,
        membership: QuestionClusterMembership,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO question_cluster_memberships "
                "(membership_id, cluster_id, occurrence_id, snapshot_id, clustering_version, "
                "canonical_version, discovery_run_id, derivation_version, section, scope, "
                "source_package_id, relative_path, "
                "source_sha256, source_location_json, decision_id, reviewer_user_id, "
                "accepted_at, primary_membership, payload_json) VALUES "
                "(:membership_id, :cluster_id, :occurrence_id, :snapshot_id, "
                ":clustering_version, :canonical_version, :discovery_run_id, "
                ":derivation_version, :section, :scope, :source_package_id, "
                ":relative_path, :source_sha256, :source_location_json, :decision_id, "
                ":reviewer_user_id, :accepted_at, :primary_membership, :payload_json)"
            ),
            {
                "membership_id": membership.membership_id,
                "cluster_id": membership.cluster_id,
                "occurrence_id": membership.occurrence_id,
                "snapshot_id": membership.snapshot_id,
                "clustering_version": membership.clustering_version,
                "canonical_version": membership.canonical_version,
                "discovery_run_id": membership.discovery_run_id,
                "derivation_version": membership.derivation_version,
                "section": membership.section.value,
                "scope": membership.scope.key,
                "source_package_id": membership.source_package_id,
                "relative_path": membership.source_relative_path,
                "source_sha256": membership.source_sha256,
                "source_location_json": _dump(membership.source_location.model_dump(mode="json")),
                "decision_id": membership.decision_id,
                "reviewer_user_id": membership.reviewer_user_id,
                "accepted_at": membership.accepted_at.isoformat(),
                "primary_membership": membership.primary,
                "payload_json": _dump(membership.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _existing_membership(
        conn: Connection,
        membership: QuestionClusterMembership,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT cluster_id, payload_json FROM question_cluster_memberships "
                    "WHERE snapshot_id = :snapshot_id "
                    "AND clustering_version = :clustering_version "
                    "AND scope = :scope "
                    "AND occurrence_id = :occurrence_id"
                ),
                {
                    "snapshot_id": membership.snapshot_id,
                    "clustering_version": membership.clustering_version,
                    "scope": membership.scope.key,
                    "occurrence_id": membership.occurrence_id,
                },
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _accepted_cluster_for_decision(
        conn: Connection,
        decision_id: str,
    ) -> tuple[QuestionCluster | None, tuple[QuestionClusterMembership, ...]]:
        cluster_row = (
            conn.execute(
                text(
                    "SELECT cluster_id, payload_json FROM question_clusters "
                    "WHERE accepted_decision_id = :decision_id"
                ),
                {"decision_id": decision_id},
            )
            .mappings()
            .first()
        )
        if cluster_row is None:
            return None, ()
        cluster = _parse(QuestionCluster, cluster_row["payload_json"])
        membership_rows = conn.execute(
            text(
                "SELECT payload_json FROM question_cluster_memberships "
                "WHERE cluster_id = :cluster_id ORDER BY occurrence_id, membership_id"
            ),
            {"cluster_id": cluster.cluster_id},
        ).mappings()
        memberships = tuple(
            _parse(QuestionClusterMembership, row["payload_json"]) for row in membership_rows
        )
        return cluster, memberships

    @classmethod
    def _prepare_decision(
        cls,
        conn: Connection,
        decision: QuestionClusterReviewDecision,
    ) -> _ClusterDecisionPlan:
        """Validate a cluster decision without writing any rows."""

        existing = cls._decision_by_idempotency(
            conn,
            decision.snapshot_id,
            decision.idempotency_key,
        )
        if existing is not None:
            if existing != decision:
                raise CorpusRepositoryConflict("cluster review idempotency key conflicts")
            cluster, memberships = cls._accepted_cluster_for_decision(
                conn,
                existing.decision_id,
            )
            return _ClusterDecisionPlan(
                decision=existing,
                replayed=True,
                cluster=cluster,
                memberships=memberships,
            )
        candidate_row = cls._candidate_row(conn, decision.candidate_id)
        if candidate_row is None:
            raise QuestionClusterCandidateNotFound(decision.candidate_id)
        candidate = _parse(QuestionClusterCandidate, candidate_row["payload_json"])
        candidate_set = cls._load_candidate_set(conn, candidate_row["candidate_set_id"])
        if not any(
            item.candidate_id == candidate.candidate_id and item == candidate
            for item in candidate_set.candidates
        ):
            raise CorpusRepositoryConflict(
                "stored cluster candidate is not bound to its candidate set"
            )
        if (
            candidate.snapshot_id != decision.snapshot_id
            or candidate.clustering_version != decision.clustering_version
            or candidate.section is not decision.section
            or candidate.scope.key != decision.scope.key
            or decision.evidence != candidate.source_evidence
        ):
            raise CorpusRepositoryConflict(
                "cluster review decision does not bind exact candidate evidence"
            )
        prior = cls._decision_for_candidate(conn, decision)
        if prior is not None:
            if prior != decision:
                raise CorpusRepositoryConflict(
                    "a candidate cannot receive conflicting review decisions"
                )
            cluster, memberships = cls._accepted_cluster_for_decision(
                conn,
                prior.decision_id,
            )
            return _ClusterDecisionPlan(
                decision=prior,
                replayed=True,
                cluster=cluster,
                memberships=memberships,
            )
        cls._validate_candidate_source(conn, candidate)
        if decision.decision is not ReviewDecisionValue.ACCEPT:
            return _ClusterDecisionPlan(decision=decision, replayed=False)
        try:
            cluster, memberships = accept_question_cluster_candidate(candidate, decision)
        except QuestionClusteringConflict as exc:
            raise CorpusRepositoryConflict(str(exc)) from exc
        for membership in memberships:
            existing_membership = cls._existing_membership(conn, membership)
            if existing_membership is not None:
                raise CorpusRepositoryConflict(
                    "accepted cluster would overlap an existing primary membership"
                )
        return _ClusterDecisionPlan(
            decision=decision,
            replayed=False,
            cluster=cluster,
            memberships=memberships,
        )

    @staticmethod
    def _write_decision_plan(conn: Connection, plan: _ClusterDecisionPlan) -> None:
        if plan.replayed:
            return
        SQLAlchemyCorpusQuestionClusterRepository._insert_decision(conn, plan.decision)
        if plan.cluster is not None:
            SQLAlchemyCorpusQuestionClusterRepository._insert_cluster(conn, plan.cluster)
            for membership in plan.memberships:
                SQLAlchemyCorpusQuestionClusterRepository._insert_membership(conn, membership)

    def record_decision(
        self,
        decision: QuestionClusterReviewDecision,
    ) -> QuestionClusterReviewDecision:
        """Append an audited decision and atomically materialize accepted members."""

        try:
            with self._engine.begin() as conn:
                if not self._snapshot_exists(conn, decision.snapshot_id):
                    raise CorpusSnapshotNotFound(decision.snapshot_id)
                plan = self._prepare_decision(conn, decision)
                self._write_decision_plan(conn, plan)
                return plan.decision
        except IntegrityError as exc:
            raise CorpusRepositoryConflict("cluster review persistence conflict") from exc

    store_decision = record_decision
    record_review_decision = record_decision
    save_decision = record_decision

    def get_decision(self, decision_id: str) -> QuestionClusterReviewDecision:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT payload_json FROM question_cluster_decisions "
                        "WHERE decision_id = :decision_id"
                    ),
                    {"decision_id": decision_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise CorpusRepositoryConflict("Question Cluster decision was not found")
            return _parse(QuestionClusterReviewDecision, row["payload_json"])

    def list_decisions(self, snapshot_id: str) -> tuple[QuestionClusterReviewDecision, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM question_cluster_decisions "
                    "WHERE snapshot_id = :snapshot_id ORDER BY occurred_at, decision_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(QuestionClusterReviewDecision, row["payload_json"]) for row in rows)

    def get_cluster(self, cluster_id: str) -> QuestionCluster:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT payload_json FROM question_clusters WHERE cluster_id = :cluster_id"
                    ),
                    {"cluster_id": cluster_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise CorpusRepositoryConflict("Question Cluster was not found")
            return _parse(QuestionCluster, row["payload_json"])

    def list_clusters(self, snapshot_id: str) -> tuple[QuestionCluster, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM question_clusters "
                    "WHERE snapshot_id = :snapshot_id ORDER BY cluster_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(QuestionCluster, row["payload_json"]) for row in rows)

    def list_memberships(
        self,
        snapshot_id: str,
        clustering_version: str | None = None,
    ) -> tuple[QuestionClusterMembership, ...]:
        query = (
            "SELECT payload_json FROM question_cluster_memberships WHERE snapshot_id = :snapshot_id"
        )
        parameters: dict[str, object] = {"snapshot_id": snapshot_id}
        if clustering_version is not None:
            query += " AND clustering_version = :clustering_version"
            parameters["clustering_version"] = clustering_version
        query += " ORDER BY occurrence_id, membership_id"
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), parameters).mappings()
            return tuple(_parse(QuestionClusterMembership, row["payload_json"]) for row in rows)


class SQLAlchemyCorpusReviewRepository:
    """One-transaction adapter for mixed review-draft decisions.

    This seam composes the existing occurrence and clustering validators on the
    same connection. Discovery section decisions are stored as an append-only
    overlay; the frozen ``DiscoveryRun`` rows are never updated here.
    """

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _section_decision_by_idempotency(
        conn: Connection,
        snapshot_id: str,
        idempotency_key: str,
    ) -> DiscoverySectionReviewDecision | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM discovery_section_review_decisions "
                    "WHERE snapshot_id = :snapshot_id AND idempotency_key = :idempotency_key"
                ),
                {"snapshot_id": snapshot_id, "idempotency_key": idempotency_key},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(DiscoverySectionReviewDecision, row["payload_json"])

    @staticmethod
    def _section_decision_for_subject(
        conn: Connection,
        decision: DiscoverySectionReviewDecision,
    ) -> DiscoverySectionReviewDecision | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM discovery_section_review_decisions "
                    "WHERE snapshot_id = :snapshot_id AND discovery_run_id = :run_id "
                    "AND relative_path = :relative_path"
                ),
                {
                    "snapshot_id": decision.snapshot_id,
                    "run_id": decision.discovery_run_id,
                    "relative_path": decision.relative_path,
                },
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(DiscoverySectionReviewDecision, row["payload_json"])

    @staticmethod
    def _section_run_result(
        conn: Connection,
        decision: DiscoverySectionReviewDecision,
    ) -> DiscoveryAssetResult:
        run_row = (
            conn.execute(
                text("SELECT snapshot_id, payload_json FROM discovery_runs WHERE run_id = :run_id"),
                {"run_id": decision.discovery_run_id},
            )
            .mappings()
            .first()
        )
        if run_row is None:
            raise DiscoveryRunNotFound(decision.discovery_run_id)
        if run_row["snapshot_id"] != decision.snapshot_id:
            raise CorpusRepositoryConflict("section decision does not bind its discovery run")
        run = _parse(DiscoveryRun, run_row["payload_json"])
        if run.snapshot_id != decision.snapshot_id or run.run_id != decision.discovery_run_id:
            raise CorpusRepositoryConflict("stored discovery run identity is inconsistent")
        result = next(
            (item for item in run.results if item.relative_path == decision.relative_path),
            None,
        )
        if result is None:
            raise CorpusRepositoryConflict(
                "section decision references a path absent from the frozen discovery run"
            )
        result_row = (
            conn.execute(
                text(
                    "SELECT snapshot_id, payload_json FROM discovery_asset_results "
                    "WHERE run_id = :run_id AND relative_path = :relative_path"
                ),
                {
                    "run_id": decision.discovery_run_id,
                    "relative_path": decision.relative_path,
                },
            )
            .mappings()
            .first()
        )
        if (
            result_row is None
            or result_row["snapshot_id"] != decision.snapshot_id
            or _parse(DiscoveryAssetResult, result_row["payload_json"]) != result
        ):
            raise CorpusRepositoryConflict("stored discovery result is inconsistent with its run")
        return result

    @classmethod
    def _prepare_section_decision(
        cls,
        conn: Connection,
        decision: DiscoverySectionReviewDecision,
    ) -> _SectionDecisionPlan:
        existing = cls._section_decision_by_idempotency(
            conn,
            decision.snapshot_id,
            decision.idempotency_key,
        )
        if existing is not None:
            if existing != decision:
                raise CorpusRepositoryConflict("section review idempotency key conflicts")
            return _SectionDecisionPlan(decision=existing, replayed=True)
        prior = cls._section_decision_for_subject(conn, decision)
        if prior is not None:
            raise CorpusRepositoryConflict(
                "discovery asset already has an immutable section review decision"
            )
        result = cls._section_run_result(conn, decision)
        if (
            result.snapshot_id != decision.snapshot_id
            or result.run_id != decision.discovery_run_id
            or result.relative_path != decision.relative_path
            or decision.evidence != result.evidence
        ):
            raise CorpusRepositoryConflict(
                "section review decision does not bind exact discovery evidence"
            )
        if any(
            evidence.source_package_id != result.source_package_id
            or evidence.source_sha256 != result.source_sha256
            for evidence in decision.evidence
        ):
            raise CorpusRepositoryConflict("section review evidence does not bind the source asset")
        return _SectionDecisionPlan(decision=decision, replayed=False)

    @staticmethod
    def _insert_section_decision(
        conn: Connection,
        decision: DiscoverySectionReviewDecision,
    ) -> None:
        conn.execute(
            text(
                "INSERT INTO discovery_section_review_decisions "
                "(decision_id, snapshot_id, discovery_run_id, relative_path, assigned_section, "
                "ambiguous, reviewer_user_id, trace_id, idempotency_key, occurred_at, "
                "evidence_json, reason, payload_json) VALUES "
                "(:decision_id, :snapshot_id, :discovery_run_id, :relative_path, "
                ":assigned_section, :ambiguous, :reviewer_user_id, :trace_id, "
                ":idempotency_key, :occurred_at, :evidence_json, :reason, :payload_json)"
            ),
            {
                "decision_id": decision.decision_id,
                "snapshot_id": decision.snapshot_id,
                "discovery_run_id": decision.discovery_run_id,
                "relative_path": decision.relative_path,
                "assigned_section": (
                    decision.assigned_section.value
                    if decision.assigned_section is not None
                    else None
                ),
                "ambiguous": decision.ambiguous,
                "reviewer_user_id": decision.reviewer_user_id,
                "trace_id": decision.trace_id,
                "idempotency_key": decision.idempotency_key,
                "occurred_at": decision.occurred_at.isoformat(),
                "evidence_json": _dump(
                    [item.model_dump(mode="json") for item in decision.evidence]
                ),
                "reason": decision.reason,
                "payload_json": _dump(decision.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _import_by_idempotency(
        conn: Connection,
        snapshot_id: str,
        idempotency_key: str,
    ) -> CorpusReviewImport | None:
        row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM corpus_review_imports "
                    "WHERE snapshot_id = :snapshot_id AND idempotency_key = :idempotency_key"
                ),
                {"snapshot_id": snapshot_id, "idempotency_key": idempotency_key},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(CorpusReviewImport, row["payload_json"])

    @staticmethod
    def _import_by_id(conn: Connection, import_id: str) -> CorpusReviewImport | None:
        row = (
            conn.execute(
                text("SELECT payload_json FROM corpus_review_imports WHERE import_id = :import_id"),
                {"import_id": import_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else _parse(CorpusReviewImport, row["payload_json"])

    @staticmethod
    def _insert_import(conn: Connection, review_import: CorpusReviewImport) -> None:
        conn.execute(
            text(
                "INSERT INTO corpus_review_imports "
                "(import_id, snapshot_id, idempotency_key, payload_digest, reviewer_user_id, "
                "occurred_at, decision_ids_json, payload_json) VALUES "
                "(:import_id, :snapshot_id, :idempotency_key, :payload_digest, "
                ":reviewer_user_id, :occurred_at, :decision_ids_json, :payload_json)"
            ),
            {
                "import_id": review_import.import_id,
                "snapshot_id": review_import.snapshot_id,
                "idempotency_key": review_import.idempotency_key,
                "payload_digest": review_import.payload_digest,
                "reviewer_user_id": review_import.reviewer_user_id,
                "occurred_at": review_import.occurred_at.isoformat(),
                "decision_ids_json": _dump(review_import.decision_ids),
                "payload_json": _dump(review_import.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _decision_rows_by_id(conn: Connection, decision_id: str) -> tuple[str, ...]:
        tables = (
            "occurrence_review_decisions",
            "discovery_section_review_decisions",
            "question_cluster_decisions",
        )
        return tuple(
            table
            for table in tables
            if conn.execute(
                text(f"SELECT 1 FROM {table} WHERE decision_id = :decision_id"),
                {"decision_id": decision_id},
            ).first()
            is not None
        )

    @staticmethod
    def _decision_rows_by_idempotency(
        conn: Connection,
        snapshot_id: str,
        idempotency_key: str,
    ) -> tuple[str, ...]:
        tables = (
            "occurrence_review_decisions",
            "discovery_section_review_decisions",
            "question_cluster_decisions",
        )
        return tuple(
            table
            for table in tables
            if conn.execute(
                text(
                    f"SELECT 1 FROM {table} WHERE snapshot_id = :snapshot_id "
                    "AND idempotency_key = :idempotency_key"
                ),
                {"snapshot_id": snapshot_id, "idempotency_key": idempotency_key},
            ).first()
            is not None
        )

    def record_decisions(
        self,
        *,
        occurrence_decisions: Iterable[OccurrenceReviewDecision] = (),
        section_decisions: Iterable[DiscoverySectionReviewDecision] = (),
        cluster_decisions: Iterable[QuestionClusterReviewDecision] = (),
        import_record: CorpusReviewImport | None = None,
        review_import: CorpusReviewImport | None = None,
    ) -> CorpusReviewBatchResult:
        """Validate and atomically record a mixed review import."""

        if import_record is not None and review_import is not None:
            if import_record != review_import:
                raise CorpusRepositoryConflict("review import aliases conflict")
        review_import = import_record if import_record is not None else review_import
        occurrences = tuple(occurrence_decisions)
        sections = tuple(section_decisions)
        clusters = tuple(cluster_decisions)
        all_decisions: tuple[
            OccurrenceReviewDecision
            | DiscoverySectionReviewDecision
            | QuestionClusterReviewDecision,
            ...,
        ] = (*occurrences, *sections, *clusters)
        if not all_decisions:
            raise CorpusRepositoryConflict("review decision batch cannot be empty")
        if any(not isinstance(item, OccurrenceReviewDecision) for item in occurrences):
            raise CorpusRepositoryConflict("occurrence decision batch contains an invalid record")
        if any(not isinstance(item, DiscoverySectionReviewDecision) for item in sections):
            raise CorpusRepositoryConflict("section decision batch contains an invalid record")
        if any(not isinstance(item, QuestionClusterReviewDecision) for item in clusters):
            raise CorpusRepositoryConflict("cluster decision batch contains an invalid record")
        expected_snapshot = all_decisions[0].snapshot_id
        if any(item.snapshot_id != expected_snapshot for item in all_decisions):
            raise CorpusRepositoryConflict("review decisions must bind one snapshot")
        if len({item.decision_id for item in all_decisions}) != len(all_decisions):
            raise CorpusRepositoryConflict("review decision identities must be unique in a batch")
        if len({item.idempotency_key for item in all_decisions}) != len(all_decisions):
            raise CorpusRepositoryConflict("review idempotency keys must be unique in a batch")
        if review_import is not None:
            ordered_ids = tuple(item.decision_id for item in all_decisions)
            if review_import.snapshot_id != expected_snapshot or set(
                review_import.decision_ids
            ) != set(ordered_ids):
                raise CorpusRepositoryConflict("review import does not bind the decision batch")
            if any(
                item.reviewer_user_id != review_import.reviewer_user_id for item in all_decisions
            ):
                raise CorpusRepositoryConflict(
                    "review import reviewer must match every decision reviewer"
                )

        try:
            with self._engine.begin() as conn:
                if not SQLAlchemyCorpusOccurrenceRepository._snapshot_exists(
                    conn,
                    expected_snapshot,
                ):
                    raise CorpusSnapshotNotFound(expected_snapshot)

                existing_import: CorpusReviewImport | None = None
                if review_import is not None:
                    existing_import = self._import_by_idempotency(
                        conn,
                        review_import.snapshot_id,
                        review_import.idempotency_key,
                    )
                    import_by_id = self._import_by_id(conn, review_import.import_id)
                    if existing_import is not None and existing_import != review_import:
                        raise CorpusRepositoryConflict("review import idempotency key conflicts")
                    if import_by_id is not None and import_by_id != review_import:
                        raise CorpusRepositoryConflict("review import identity conflicts")

                local_keys: set[str] = set()
                for item in all_decisions:
                    if item.idempotency_key in local_keys:
                        raise CorpusRepositoryConflict(
                            "review idempotency keys must be unique in a batch"
                        )
                    local_keys.add(item.idempotency_key)
                    id_rows = self._decision_rows_by_id(conn, item.decision_id)
                    expected_table = (
                        "occurrence_review_decisions"
                        if isinstance(item, OccurrenceReviewDecision)
                        else (
                            "discovery_section_review_decisions"
                            if isinstance(item, DiscoverySectionReviewDecision)
                            else "question_cluster_decisions"
                        )
                    )
                    if any(table != expected_table for table in id_rows):
                        raise CorpusRepositoryConflict(
                            "review decision identity conflicts across decision kinds"
                        )
                    key_rows = self._decision_rows_by_idempotency(
                        conn,
                        expected_snapshot,
                        item.idempotency_key,
                    )
                    if any(table != expected_table for table in key_rows):
                        raise CorpusRepositoryConflict(
                            "review idempotency key conflicts across decision kinds"
                        )

                # Complete validation phase: no insert occurs before every
                # candidate, evidence, replay, and overlap plan is ready.
                occurrence_plans = tuple(
                    SQLAlchemyCorpusOccurrenceRepository._prepare_decision(conn, item)
                    for item in occurrences
                )
                section_plans = tuple(
                    self._prepare_section_decision(conn, item) for item in sections
                )
                cluster_plans = tuple(
                    SQLAlchemyCorpusQuestionClusterRepository._prepare_decision(conn, item)
                    for item in clusters
                )
                planned_group_paths: set[str] = set()
                for occurrence_plan in occurrence_plans:
                    if occurrence_plan.duplicate_group is None or occurrence_plan.replayed:
                        continue
                    paths = {
                        item.relative_path
                        for item in occurrence_plan.duplicate_group.member_evidence
                    }
                    if planned_group_paths.intersection(paths):
                        raise CorpusRepositoryConflict(
                            "accepted raw duplicate memberships overlap in one batch"
                        )
                    planned_group_paths.update(paths)
                planned_cluster_members: set[tuple[str, str, str, str]] = set()
                for cluster_plan in cluster_plans:
                    if cluster_plan.replayed:
                        continue
                    for membership in cluster_plan.memberships:
                        key = (
                            membership.snapshot_id,
                            membership.clustering_version,
                            membership.scope.key,
                            membership.occurrence_id,
                        )
                        if key in planned_cluster_members:
                            raise CorpusRepositoryConflict(
                                "accepted cluster memberships overlap in one batch"
                            )
                        planned_cluster_members.add(key)

                for occurrence_plan in occurrence_plans:
                    SQLAlchemyCorpusOccurrenceRepository._write_decision_plan(conn, occurrence_plan)
                for section_plan in section_plans:
                    if not section_plan.replayed:
                        self._insert_section_decision(conn, section_plan.decision)
                for cluster_plan in cluster_plans:
                    SQLAlchemyCorpusQuestionClusterRepository._write_decision_plan(
                        conn, cluster_plan
                    )
                if review_import is not None and existing_import is None:
                    self._insert_import(conn, review_import)

                return CorpusReviewBatchResult(
                    snapshot_id=expected_snapshot,
                    recorded_count=(
                        sum(not plan.replayed for plan in occurrence_plans)
                        + sum(not plan.replayed for plan in section_plans)
                        + sum(not plan.replayed for plan in cluster_plans)
                    ),
                    replayed_count=(
                        sum(plan.replayed for plan in occurrence_plans)
                        + sum(plan.replayed for plan in section_plans)
                        + sum(plan.replayed for plan in cluster_plans)
                    ),
                    decision_ids=(
                        review_import.decision_ids
                        if review_import is not None
                        else tuple(item.decision_id for item in all_decisions)
                    ),
                    occurrence_decisions=tuple(plan.decision for plan in occurrence_plans),
                    section_decisions=tuple(plan.decision for plan in section_plans),
                    cluster_decisions=tuple(plan.decision for plan in cluster_plans),
                    accepted_occurrences=tuple(
                        plan.occurrence for plan in occurrence_plans if plan.occurrence is not None
                    ),
                    accepted_duplicate_groups=tuple(
                        plan.duplicate_group
                        for plan in occurrence_plans
                        if plan.duplicate_group is not None
                    ),
                    accepted_clusters=tuple(
                        plan.cluster for plan in cluster_plans if plan.cluster is not None
                    ),
                    accepted_memberships=tuple(
                        membership for plan in cluster_plans for membership in plan.memberships
                    ),
                    review_import=review_import,
                )
        except OccurrenceReviewConflict as exc:
            raise CorpusRepositoryConflict(str(exc)) from exc
        except IntegrityError as exc:
            raise CorpusRepositoryConflict("mixed review persistence conflict") from exc

    record_batch = record_decisions
    record_review_decisions = record_decisions
    record_decision_batch = record_decisions

    def list_section_decisions(
        self,
        snapshot_id: str,
        discovery_run_id: str | None = None,
    ) -> tuple[DiscoverySectionReviewDecision, ...]:
        query = (
            "SELECT payload_json FROM discovery_section_review_decisions "
            "WHERE snapshot_id = :snapshot_id"
        )
        params: dict[str, object] = {"snapshot_id": snapshot_id}
        if discovery_run_id is not None:
            query += " AND discovery_run_id = :discovery_run_id"
            params["discovery_run_id"] = discovery_run_id
        query += " ORDER BY occurred_at, decision_id"
        with self._engine.connect() as conn:
            rows = conn.execute(text(query), params).mappings()
            return tuple(
                _parse(DiscoverySectionReviewDecision, row["payload_json"]) for row in rows
            )

    def get_section_decision(self, decision_id: str) -> DiscoverySectionReviewDecision:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT payload_json FROM discovery_section_review_decisions "
                        "WHERE decision_id = :decision_id"
                    ),
                    {"decision_id": decision_id},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise DiscoverySectionReviewDecisionNotFound(decision_id)
            return _parse(DiscoverySectionReviewDecision, row["payload_json"])

    def get_import(self, import_id: str) -> CorpusReviewImport:
        with self._engine.connect() as conn:
            review_import = self._import_by_id(conn, import_id)
            if review_import is None:
                raise CorpusReviewImportNotFound(import_id)
            return review_import

    def list_imports(self, snapshot_id: str) -> tuple[CorpusReviewImport, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM corpus_review_imports "
                    "WHERE snapshot_id = :snapshot_id ORDER BY occurred_at, import_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(_parse(CorpusReviewImport, row["payload_json"]) for row in rows)


SQLiteCorpusReviewRepository = SQLAlchemyCorpusReviewRepository
RelationalCorpusReviewRepository = SQLAlchemyCorpusReviewRepository
SQLAlchemyCorpusReviewDecisionRepository = SQLAlchemyCorpusReviewRepository
RelationalCorpusReviewDecisionRepository = SQLAlchemyCorpusReviewRepository
SQLiteCorpusReviewDecisionRepository = SQLAlchemyCorpusReviewRepository


class CorpusBlueprintNotFound(LookupError):
    """No persisted Blueprint exists for the requested identity."""


class SQLAlchemyCorpusBlueprintRepository:
    """Relational adapter for immutable Blueprint and Coverage Report facts."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _snapshot_exists(conn: Connection, snapshot_id: str) -> bool:
        return (
            conn.execute(
                text("SELECT 1 FROM corpus_snapshots WHERE snapshot_id = :snapshot_id"),
                {"snapshot_id": snapshot_id},
            ).first()
            is not None
        )

    @staticmethod
    def _blueprint_row(conn: Connection, blueprint_id: str) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT derivation_id, candidate_set_id, payload_json "
                    "FROM corpus_blueprints "
                    "WHERE blueprint_id = :blueprint_id"
                ),
                {"blueprint_id": blueprint_id},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _validate_denominator_rows(
        conn: Connection,
        blueprint: CorpusDerivedBlueprint,
    ) -> None:
        """Bind public denominator evidence to persisted discovery and occurrence rows."""

        derivation_row = (
            conn.execute(
                text(
                    "SELECT snapshot_id, discovery_run_id, derivation_id, derivation_version, "
                    "payload_json FROM question_occurrence_derivations "
                    "WHERE derivation_id = :derivation_id"
                ),
                {"derivation_id": blueprint.derivation_id},
            )
            .mappings()
            .first()
        )
        if derivation_row is None:
            raise CorpusRepositoryConflict(
                "Blueprint denominator requires a persisted Question Occurrence derivation"
            )
        if (
            derivation_row["snapshot_id"] != blueprint.snapshot_id
            or derivation_row["discovery_run_id"] != blueprint.discovery_run_id
            or derivation_row["derivation_id"] != blueprint.derivation_id
            or derivation_row["derivation_version"] != blueprint.derivation_version
        ):
            raise CorpusRepositoryConflict(
                "Blueprint denominator derivation does not match immutable bindings"
            )
        derivation = _parse(QuestionOccurrenceDerivation, derivation_row["payload_json"])
        required_upstream_blockers = derivation.blocked_count
        candidate_set_row = (
            conn.execute(
                text(
                    "SELECT candidate_set_id, snapshot_id, clustering_version, payload_json "
                    "FROM question_cluster_candidate_sets "
                    "WHERE candidate_set_id = :candidate_set_id"
                ),
                {"candidate_set_id": blueprint.candidate_set_id},
            )
            .mappings()
            .first()
        )
        if candidate_set_row is None:
            raise CorpusRepositoryConflict(
                "Blueprint denominator requires a persisted Question Cluster candidate set"
            )
        candidate_set = _parse(QuestionClusterCandidateSet, candidate_set_row["payload_json"])
        if (
            candidate_set_row["candidate_set_id"] != candidate_set.candidate_set_id
            or candidate_set.candidate_set_id != blueprint.candidate_set_id
            or candidate_set.snapshot_id != blueprint.snapshot_id
            or candidate_set_row["snapshot_id"] != blueprint.snapshot_id
            or candidate_set.clustering_version != blueprint.clustering_version
            or candidate_set_row["clustering_version"] != blueprint.clustering_version
        ):
            raise CorpusRepositoryConflict(
                "Blueprint denominator candidate set does not match immutable bindings"
            )
        required_upstream_blockers = max(
            required_upstream_blockers,
            candidate_set.upstream_blocker_count,
        )
        if blueprint.coverage_report.upstream_blocker_count < required_upstream_blockers:
            raise CorpusRepositoryConflict("Blueprint omits persisted upstream blockers")

        if blueprint.scope.key != "public":
            return
        discovery_row = (
            conn.execute(
                text("SELECT payload_json FROM discovery_runs WHERE run_id = :run_id"),
                {"run_id": blueprint.discovery_run_id},
            )
            .mappings()
            .first()
        )
        if discovery_row is None:
            raise CorpusRepositoryConflict(
                "Blueprint denominator requires a persisted discovery run"
            )
        discovery = _parse(DiscoveryRun, discovery_row["payload_json"])
        reviewed_sections = conn.execute(
            text(
                "SELECT relative_path FROM discovery_section_review_decisions "
                "WHERE snapshot_id = :snapshot_id AND discovery_run_id = :discovery_run_id "
                "AND ambiguous = 0 AND assigned_section IS NOT NULL"
            ),
            {
                "snapshot_id": blueprint.snapshot_id,
                "discovery_run_id": blueprint.discovery_run_id,
            },
        ).mappings()
        reviewed_paths = {row["relative_path"] for row in reviewed_sections}
        persisted_unassigned = sum(
            result.assigned_section is None and result.relative_path not in reviewed_paths
            for result in discovery.results
        )
        if blueprint.coverage_report.unassigned_occurrence_count != persisted_unassigned:
            raise CorpusRepositoryConflict("Blueprint omits persisted unassigned findings")
        counts = {
            report_entry.section.value: sum(
                occurrence.section is report_entry.section for occurrence in derivation.occurrences
            )
            for report_entry in blueprint.coverage_report.sections
        }
        if any(
            section.valid_occurrence_count != counts[section.section.value]
            for section in blueprint.coverage_report.sections
        ):
            raise CorpusRepositoryConflict(
                "Blueprint denominator does not match persisted Question Occurrences"
            )

    @staticmethod
    def _validate_source_rows(
        conn: Connection,
        blueprint: CorpusDerivedBlueprint,
    ) -> None:
        """Ensure every ranked row is backed by persisted reviewed evidence."""

        for ranked in blueprint.ranked_clusters:
            cluster_row = (
                conn.execute(
                    text(
                        "SELECT payload_json FROM question_clusters WHERE cluster_id = :cluster_id"
                    ),
                    {"cluster_id": ranked.cluster_id},
                )
                .mappings()
                .first()
            )
            if cluster_row is None:
                raise CorpusRepositoryConflict(
                    "Blueprint ranking references a non-persisted Question Cluster"
                )
            cluster = _parse(QuestionCluster, cluster_row["payload_json"])
            if (
                cluster.snapshot_id != blueprint.snapshot_id
                or cluster.clustering_version != blueprint.clustering_version
                or cluster.section is not ranked.section
                or cluster.scope.key != ranked.scope.key
                or tuple(sorted(cluster.member_occurrence_ids))
                != tuple(sorted(ranked.member_occurrence_ids))
                or cluster.accepted_decision_id != ranked.accepted_decision_id
            ):
                raise CorpusRepositoryConflict(
                    "Blueprint ranking does not bind persisted cluster facts"
                )
            decision_row = (
                conn.execute(
                    text(
                        "SELECT payload_json FROM question_cluster_decisions "
                        "WHERE decision_id = :decision_id"
                    ),
                    {"decision_id": ranked.accepted_decision_id},
                )
                .mappings()
                .first()
            )
            if decision_row is None:
                raise CorpusRepositoryConflict(
                    "Blueprint ranking is missing accepted review decision evidence"
                )
            decision = _parse(QuestionClusterReviewDecision, decision_row["payload_json"])
            if (
                decision.decision.value != "accept"
                or decision.snapshot_id != blueprint.snapshot_id
                or decision.clustering_version != blueprint.clustering_version
                or decision.candidate_id != cluster.origin_candidate_id
                or decision.section is not ranked.section
                or decision.scope.key != ranked.scope.key
            ):
                raise CorpusRepositoryConflict("Blueprint ranking requires an accepted decision")
            membership_rows = conn.execute(
                text(
                    "SELECT occurrence_id, source_sha256, relative_path "
                    "FROM question_cluster_memberships WHERE cluster_id = :cluster_id "
                    "ORDER BY occurrence_id"
                ),
                {"cluster_id": ranked.cluster_id},
            ).mappings()
            persisted_memberships = tuple(membership_rows)
            expected_paths = dict(
                zip(ranked.member_occurrence_ids, ranked.member_source_paths, strict=True)
            )
            expected_digests = dict(
                zip(ranked.member_occurrence_ids, ranked.member_source_sha256s, strict=True)
            )
            if (
                tuple(row["occurrence_id"] for row in persisted_memberships)
                != tuple(sorted(ranked.member_occurrence_ids))
                or tuple(expected_paths[row["occurrence_id"]] for row in persisted_memberships)
                != tuple(row["relative_path"] for row in persisted_memberships)
                or tuple(expected_digests[row["occurrence_id"]] for row in persisted_memberships)
                != tuple(row["source_sha256"] for row in persisted_memberships)
            ):
                raise CorpusRepositoryConflict(
                    "Blueprint ranking does not bind persisted membership evidence"
                )

    @staticmethod
    def _insert_blueprint(conn: Connection, blueprint: CorpusDerivedBlueprint) -> None:
        scope = blueprint.scope
        conn.execute(
            text(
                "INSERT INTO corpus_blueprints "
                "(blueprint_id, schema_version, snapshot_id, discovery_run_id, derivation_id, "
                "candidate_set_id, "
                "derivation_version, canonical_version, clustering_version, policy_version, "
                "scope, scope_kind, institution_id, source_digest, accepted_decision_ids_json, "
                "ranked_cluster_count, unassigned_occurrence_count, upstream_blocker_count, "
                "complete, review_required, published, payload_json) VALUES "
                "(:blueprint_id, :schema_version, :snapshot_id, :discovery_run_id, :derivation_id, "
                ":candidate_set_id, "
                ":derivation_version, :canonical_version, :clustering_version, :policy_version, "
                ":scope, :scope_kind, :institution_id, :source_digest, "
                ":accepted_decision_ids_json, :ranked_cluster_count, "
                ":unassigned_occurrence_count, :upstream_blocker_count, :complete, "
                ":review_required, :published, :payload_json)"
            ),
            {
                "blueprint_id": blueprint.blueprint_id,
                "schema_version": blueprint.schema_version,
                "snapshot_id": blueprint.snapshot_id,
                "discovery_run_id": blueprint.discovery_run_id,
                "derivation_id": blueprint.derivation_id,
                "candidate_set_id": blueprint.candidate_set_id,
                "derivation_version": blueprint.derivation_version,
                "canonical_version": blueprint.canonical_version,
                "clustering_version": blueprint.clustering_version,
                "policy_version": blueprint.policy_version,
                "scope": scope.key,
                "scope_kind": scope.kind.value,
                "institution_id": scope.institution_id,
                "source_digest": blueprint.source_digest,
                "accepted_decision_ids_json": _dump(blueprint.accepted_decision_ids),
                "ranked_cluster_count": len(blueprint.ranked_clusters),
                "unassigned_occurrence_count": (
                    blueprint.coverage_report.unassigned_occurrence_count
                ),
                "upstream_blocker_count": blueprint.coverage_report.upstream_blocker_count,
                "complete": blueprint.complete,
                "review_required": blueprint.review_required,
                "published": blueprint.published,
                "payload_json": _dump(blueprint.model_dump(mode="json")),
            },
        )

    @staticmethod
    def _insert_report(conn: Connection, report: CoverageReport) -> None:
        conn.execute(
            text(
                "INSERT INTO coverage_reports "
                "(report_id, blueprint_id, snapshot_id, discovery_run_id, derivation_version, "
                "canonical_version, clustering_version, policy_version, scope, source_digest, "
                "unassigned_occurrence_count, upstream_blocker_count, blocker_codes_json, "
                "complete, planned, publication_ready, payload_json) VALUES "
                "(:report_id, :blueprint_id, :snapshot_id, :discovery_run_id, "
                ":derivation_version, :canonical_version, :clustering_version, :policy_version, "
                ":scope, :source_digest, :unassigned_occurrence_count, :upstream_blocker_count, "
                ":blocker_codes_json, :complete, :planned, :publication_ready, :payload_json)"
            ),
            {
                "report_id": report.report_id,
                "blueprint_id": report.blueprint_id,
                "snapshot_id": report.snapshot_id,
                "discovery_run_id": report.discovery_run_id,
                "derivation_version": report.derivation_version,
                "canonical_version": report.canonical_version,
                "clustering_version": report.clustering_version,
                "policy_version": report.policy_version,
                "scope": report.scope.key,
                "source_digest": report.source_digest,
                "unassigned_occurrence_count": report.unassigned_occurrence_count,
                "upstream_blocker_count": report.upstream_blocker_count,
                "blocker_codes_json": _dump([code.value for code in report.blocker_codes]),
                "complete": report.complete,
                "planned": report.planned,
                "publication_ready": report.publication_ready,
                "payload_json": _dump(report.model_dump(mode="json")),
            },
        )
        for section in report.sections:
            conn.execute(
                text(
                    "INSERT INTO blueprint_sections "
                    "(blueprint_id, report_id, section, valid_occurrence_count, "
                    "unresolved_occurrence_count, denominator, planned_occurrence_count, "
                    "planned_coverage, publication_ready_occurrence_count, "
                    "publication_ready_coverage, required_coverage, selected_cluster_ids_json, "
                    "blocker_codes_json, coverage_met, payload_json) VALUES "
                    "(:blueprint_id, :report_id, :section, :valid_occurrence_count, "
                    ":unresolved_occurrence_count, :denominator, :planned_occurrence_count, "
                    ":planned_coverage, :publication_ready_occurrence_count, "
                    ":publication_ready_coverage, :required_coverage, "
                    ":selected_cluster_ids_json, :blocker_codes_json, :coverage_met, "
                    ":payload_json)"
                ),
                {
                    "blueprint_id": report.blueprint_id,
                    "report_id": report.report_id,
                    "section": section.section.value,
                    "valid_occurrence_count": section.valid_occurrence_count,
                    "unresolved_occurrence_count": section.unresolved_occurrence_count,
                    "denominator": section.denominator,
                    "planned_occurrence_count": section.planned_occurrence_count,
                    "planned_coverage": section.planned_coverage,
                    "publication_ready_occurrence_count": (
                        section.publication_ready_occurrence_count
                    ),
                    "publication_ready_coverage": section.publication_ready_coverage,
                    "required_coverage": section.required_coverage,
                    "selected_cluster_ids_json": _dump(section.selected_cluster_ids),
                    "blocker_codes_json": _dump([code.value for code in section.blocker_codes]),
                    "coverage_met": section.coverage_met,
                    "payload_json": _dump(section.model_dump(mode="json")),
                },
            )

    @staticmethod
    def _insert_ranked_clusters(
        conn: Connection,
        blueprint: CorpusDerivedBlueprint,
    ) -> None:
        for ranked in blueprint.ranked_clusters:
            conn.execute(
                text(
                    "INSERT INTO blueprint_ranked_clusters "
                    "(blueprint_id, cluster_id, snapshot_id, clustering_version, policy_version, "
                    "section, scope, rank, frequency, selected, member_occurrence_ids_json, "
                    "member_source_paths_json, member_source_sha256s_json, accepted_decision_id, "
                    "accepted_decision_evidence_digest, payload_json) VALUES "
                    "(:blueprint_id, :cluster_id, :snapshot_id, :clustering_version, "
                    ":policy_version, :section, :scope, :rank, :frequency, :selected, "
                    ":member_occurrence_ids_json, :member_source_paths_json, "
                    ":member_source_sha256s_json, :accepted_decision_id, "
                    ":accepted_decision_evidence_digest, :payload_json)"
                ),
                {
                    "blueprint_id": blueprint.blueprint_id,
                    "cluster_id": ranked.cluster_id,
                    "snapshot_id": ranked.snapshot_id,
                    "clustering_version": ranked.clustering_version,
                    "policy_version": ranked.policy_version,
                    "section": ranked.section.value,
                    "scope": ranked.scope.key,
                    "rank": ranked.rank,
                    "frequency": ranked.frequency,
                    "selected": ranked.selected,
                    "member_occurrence_ids_json": _dump(ranked.member_occurrence_ids),
                    "member_source_paths_json": _dump(ranked.member_source_paths),
                    "member_source_sha256s_json": _dump(ranked.member_source_sha256s),
                    "accepted_decision_id": ranked.accepted_decision_id,
                    "accepted_decision_evidence_digest": ranked.accepted_decision_evidence_digest,
                    "payload_json": _dump(ranked.model_dump(mode="json")),
                },
            )

    @staticmethod
    def _load_blueprint(conn: Connection, blueprint_id: str) -> CorpusDerivedBlueprint:
        row = SQLAlchemyCorpusBlueprintRepository._blueprint_row(conn, blueprint_id)
        if row is None:
            raise CorpusBlueprintNotFound(blueprint_id)
        blueprint = _parse(CorpusDerivedBlueprint, row["payload_json"])
        if (
            row["derivation_id"] != blueprint.derivation_id
            or row["candidate_set_id"] != blueprint.candidate_set_id
        ):
            raise CorpusRepositoryConflict("stored Blueprint source binding is corrupted")
        report_row = (
            conn.execute(
                text(
                    "SELECT payload_json FROM coverage_reports WHERE blueprint_id = :blueprint_id"
                ),
                {"blueprint_id": blueprint_id},
            )
            .mappings()
            .first()
        )
        if report_row is None:
            raise CorpusRepositoryConflict("stored Blueprint coverage report is missing")
        report = _parse(CoverageReport, report_row["payload_json"])
        section_rows = conn.execute(
            text(
                "SELECT payload_json FROM blueprint_sections "
                "WHERE blueprint_id = :blueprint_id ORDER BY "
                "CASE section WHEN 'reading' THEN 1 WHEN 'listening' THEN 2 "
                "WHEN 'speaking' THEN 3 WHEN 'writing' THEN 4 END"
            ),
            {"blueprint_id": blueprint_id},
        ).mappings()
        sections = tuple(
            _parse(type(report.sections[0]), section_row["payload_json"])
            for section_row in section_rows
        )
        if sections != report.sections:
            raise CorpusRepositoryConflict("stored Blueprint section rows are corrupted")
        ranked_rows = conn.execute(
            text(
                "SELECT payload_json FROM blueprint_ranked_clusters "
                "WHERE blueprint_id = :blueprint_id ORDER BY "
                "CASE section WHEN 'reading' THEN 1 WHEN 'listening' THEN 2 "
                "WHEN 'speaking' THEN 3 WHEN 'writing' THEN 4 END, rank, cluster_id"
            ),
            {"blueprint_id": blueprint_id},
        ).mappings()
        ranked = (
            tuple(
                _parse(type(blueprint.ranked_clusters[0]), ranked_row["payload_json"])
                for ranked_row in ranked_rows
            )
            if blueprint.ranked_clusters
            else ()
        )
        if ranked != blueprint.ranked_clusters:
            raise CorpusRepositoryConflict("stored Blueprint ranking rows are corrupted")
        if report != blueprint.coverage_report:
            raise CorpusRepositoryConflict("stored Blueprint report binding is corrupted")
        return blueprint

    def store_blueprint(
        self,
        snapshot: CorpusSnapshot,
        blueprint: CorpusDerivedBlueprint,
    ) -> CorpusDerivedBlueprint:
        if snapshot.snapshot_id != blueprint.snapshot_id:
            raise CorpusRepositoryConflict("Blueprint does not bind the supplied snapshot")
        payload = _dump(blueprint.model_dump(mode="json"))
        try:
            with self._engine.begin() as conn:
                if not self._snapshot_exists(conn, snapshot.snapshot_id):
                    raise CorpusSnapshotNotFound(snapshot.snapshot_id)
                existing = self._blueprint_row(conn, blueprint.blueprint_id)
                if existing is not None:
                    if existing["payload_json"] != payload:
                        raise CorpusRepositoryConflict(
                            "Blueprint identity conflicts with immutable facts"
                        )
                    return self._load_blueprint(conn, blueprint.blueprint_id)
                self._validate_denominator_rows(conn, blueprint)
                self._validate_source_rows(conn, blueprint)
                self._insert_blueprint(conn, blueprint)
                self._insert_report(conn, blueprint.coverage_report)
                self._insert_ranked_clusters(conn, blueprint)
        except IntegrityError as exc:
            raise CorpusRepositoryConflict("Blueprint persistence conflict") from exc
        return blueprint

    save_blueprint = store_blueprint
    store = store_blueprint

    def get_blueprint(self, blueprint_id: str) -> CorpusDerivedBlueprint:
        with self._engine.connect() as conn:
            return self._load_blueprint(conn, blueprint_id)

    def list_blueprints(self, snapshot_id: str) -> tuple[CorpusDerivedBlueprint, ...]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT blueprint_id FROM corpus_blueprints "
                    "WHERE snapshot_id = :snapshot_id ORDER BY blueprint_id"
                ),
                {"snapshot_id": snapshot_id},
            ).mappings()
            return tuple(self._load_blueprint(conn, row["blueprint_id"]) for row in rows)


SQLiteCorpusBlueprintRepository = SQLAlchemyCorpusBlueprintRepository
RelationalCorpusBlueprintRepository = SQLAlchemyCorpusBlueprintRepository


SQLiteCorpusQuestionClusterRepository = SQLAlchemyCorpusQuestionClusterRepository
RelationalCorpusQuestionClusterRepository = SQLAlchemyCorpusQuestionClusterRepository


SQLiteCorpusQuestionOccurrenceRepository = SQLAlchemyCorpusQuestionOccurrenceRepository
RelationalCorpusQuestionOccurrenceRepository = SQLAlchemyCorpusQuestionOccurrenceRepository


__all__ = [
    "CorpusRepositoryConflict",
    "CorpusSnapshotNotFound",
    "DiscoverySectionReviewDecisionNotFound",
    "CorpusReviewImportNotFound",
    "CorpusSnapshotRepository",
    "CorpusDiscoveryRepository",
    "CorpusQuestionOccurrenceRepository",
    "CorpusQuestionClusterRepository",
    "CorpusReviewRepository",
    "CorpusBlueprintRepository",
    "CorpusBlueprintNotFound",
    "DiscoveryRunNotFound",
    "RelationalCorpusDiscoveryRepository",
    "RelationalCorpusSnapshotRepository",
    "SQLAlchemyCorpusDiscoveryRepository",
    "RelationalCorpusOccurrenceRepository",
    "SQLAlchemyCorpusOccurrenceRepository",
    "SQLAlchemyCorpusSnapshotRepository",
    "SQLiteCorpusOccurrenceRepository",
    "SQLiteCorpusSnapshotRepository",
    "SQLiteCorpusDiscoveryRepository",
    "QuestionOccurrenceDerivationNotFound",
    "RelationalCorpusQuestionOccurrenceRepository",
    "SQLAlchemyCorpusQuestionOccurrenceRepository",
    "SQLiteCorpusQuestionOccurrenceRepository",
    "QuestionClusterCandidateSetNotFound",
    "QuestionClusterCandidateNotFound",
    "RelationalCorpusQuestionClusterRepository",
    "SQLAlchemyCorpusQuestionClusterRepository",
    "SQLiteCorpusQuestionClusterRepository",
    "RelationalCorpusReviewRepository",
    "SQLAlchemyCorpusReviewRepository",
    "SQLiteCorpusReviewRepository",
    "RelationalCorpusReviewDecisionRepository",
    "SQLAlchemyCorpusReviewDecisionRepository",
    "SQLiteCorpusReviewDecisionRepository",
    "RelationalCorpusBlueprintRepository",
    "SQLAlchemyCorpusBlueprintRepository",
    "SQLiteCorpusBlueprintRepository",
]
