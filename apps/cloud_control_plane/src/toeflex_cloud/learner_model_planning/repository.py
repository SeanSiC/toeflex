"""Relational persistence for immutable learner-state derivations."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import IntegrityError

from toeflex_cloud.identity_institution.authorization import PrivateResourceNotFound
from toeflex_cloud.practice_evaluation.repository import (
    AuditResourceIdentity,
    BusinessAuditEvent,
    _audit_event_from_row,
    _audit_event_matches,
    _audit_event_row_by_idempotency,
    _insert_audit_event,
    _parse_timestamp,
    _timestamp,
)
from toeflex_cloud.relational import relational_engine

from .domain import LearningSessionPlan, MasteryEstimate, ReviewPlan


class LearnerStateConflict(ValueError):
    """An immutable learner-state identity or retry key conflicts with stored data."""

    code = "learner_state_conflict"
    message = "learner state conflict"

    def __init__(self) -> None:
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class LearnerStateAggregate:
    """The three records committed as one learner-state derivation."""

    mastery_estimate: MasteryEstimate
    review_plan: ReviewPlan
    next_session_plan: LearningSessionPlan


@dataclass(frozen=True, slots=True)
class LearnerStateRecord:
    aggregate: LearnerStateAggregate
    actor_user_id: str
    trace_id: str
    idempotency_key: str
    occurred_at: datetime


class LearnerStateRepository(Protocol):
    """Persistence port used by deterministic learner-state derivation."""

    def aggregate_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> LearnerStateRecord | None: ...

    def get_aggregate(
        self,
        mastery_estimate_id: str,
        version: int,
        institution_id: str,
    ) -> LearnerStateAggregate: ...

    def get_review_plan(
        self,
        review_plan_id: str,
        version: int,
        institution_id: str,
    ) -> ReviewPlan: ...

    def get_session_plan(
        self,
        plan_id: str,
        version: int,
        institution_id: str,
    ) -> LearningSessionPlan: ...

    def next_mastery_version(
        self,
        mastery_estimate_id: str,
        institution_id: str,
    ) -> int: ...

    def next_review_version(self, review_plan_id: str, institution_id: str) -> int: ...

    def next_session_plan_version(self, plan_id: str, institution_id: str) -> int: ...

    def store_aggregate(
        self,
        aggregate: LearnerStateAggregate,
        *,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> LearnerStateAggregate: ...

    def audit_events(self, institution_id: str) -> tuple[BusinessAuditEvent, ...]: ...


def _dump(model: BaseModel) -> str:
    return json.dumps(
        model.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _parse[TModel: BaseModel](model_type: type[TModel], payload: object) -> TModel:
    if not isinstance(payload, str):
        raise LearnerStateConflict
    return model_type.model_validate_json(payload)


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PrivateResourceNotFound
    return value


def _version(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PrivateResourceNotFound
    return value


def _refs_json(refs: tuple[Any, ...]) -> str:
    return json.dumps(
        [ref.model_dump(mode="json") for ref in refs],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _parse_refs(payload: object) -> tuple[Any, ...]:
    if not isinstance(payload, str):
        raise LearnerStateConflict
    try:
        raw = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LearnerStateConflict from exc
    if not isinstance(raw, list):
        raise LearnerStateConflict
    from toeflex_cloud.content_library.domain import ContentVersionRef

    return tuple(ContentVersionRef.model_validate(value) for value in raw)


def _validate_audit_event(
    event: BusinessAuditEvent,
    *,
    actor_user_id: str,
    institution_id: str,
    trace_id: str,
    idempotency_key: str,
    aggregate: LearnerStateAggregate,
) -> None:
    expected = (
        AuditResourceIdentity(
            "mastery_estimate",
            aggregate.mastery_estimate.mastery_estimate_id,
            aggregate.mastery_estimate.version,
        ),
        AuditResourceIdentity(
            "review_plan",
            aggregate.review_plan.review_plan_id,
            aggregate.review_plan.version,
        ),
        AuditResourceIdentity(
            "learning_session_plan",
            aggregate.next_session_plan.plan_id,
            aggregate.next_session_plan.version,
        ),
    )
    if (
        event.operation != "derive_learner_state"
        or event.actor_user_id != actor_user_id
        or event.institution_id != institution_id
        or event.trace_id != trace_id
        or event.idempotency_key != idempotency_key
        or event.before_identity
        or event.after_identity != expected
    ):
        raise LearnerStateConflict


class SQLAlchemyLearnerStateRepository:
    """SQLAlchemy Core adapter; migrations remain the schema authority."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _mastery_row(
        conn: Connection,
        mastery_estimate_id: str,
        version: int,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT mastery_estimate_id, version, learner_id, institution_id, "
                    "learning_objective_id, learning_objective_version, attempt_id, "
                    "attempt_version, evaluation_id, evaluation_version, estimate, "
                    "review_plan_id, review_plan_version, session_plan_id, "
                    "session_plan_version, actor_user_id, trace_id, idempotency_key, occurred_at, "
                    "payload_json FROM mastery_estimates WHERE mastery_estimate_id = "
                    ":mastery_estimate_id AND version = :version"
                ),
                {"mastery_estimate_id": mastery_estimate_id, "version": version},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _mastery_row_by_idempotency(
        conn: Connection,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT mastery_estimate_id, version, learner_id, institution_id, "
                    "learning_objective_id, learning_objective_version, attempt_id, "
                    "attempt_version, evaluation_id, evaluation_version, estimate, "
                    "review_plan_id, review_plan_version, session_plan_id, "
                    "session_plan_version, actor_user_id, trace_id, idempotency_key, occurred_at, "
                    "payload_json FROM mastery_estimates WHERE idempotency_key = "
                    ":idempotency_key AND institution_id = :institution_id "
                    "AND actor_user_id = :actor_user_id"
                ),
                {
                    "idempotency_key": idempotency_key,
                    "institution_id": institution_id,
                    "actor_user_id": actor_user_id,
                },
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _review_row(
        conn: Connection,
        review_plan_id: str,
        version: int,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT review_plan_id, version, learner_id, institution_id, "
                    "mastery_estimate_id, mastery_estimate_version, content_versions_json, "
                    "actor_user_id, trace_id, idempotency_key, occurred_at, payload_json "
                    "FROM review_plans "
                    "WHERE review_plan_id = :review_plan_id AND version = :version"
                ),
                {"review_plan_id": review_plan_id, "version": version},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _plan_row(
        conn: Connection,
        plan_id: str,
        version: int,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT plan_id, version, learner_id, institution_id, "
                    "mastery_estimate_id, mastery_estimate_version, review_plan_id, "
                    "review_plan_version, content_versions_json, actor_user_id, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM learning_session_plans "
                    "WHERE plan_id = :plan_id AND version = :version"
                ),
                {"plan_id": plan_id, "version": version},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _mastery_from_row(row: Mapping[Any, Any]) -> MasteryEstimate:
        mastery = _parse(MasteryEstimate, row["payload_json"])
        if (
            mastery.mastery_estimate_id != row["mastery_estimate_id"]
            or mastery.version != row["version"]
            or mastery.learner_id != row["learner_id"]
            or mastery.institution_id != row["institution_id"]
            or mastery.learning_objective_id != row["learning_objective_id"]
            or mastery.learning_objective_version != row["learning_objective_version"]
            or mastery.attempt_id != row["attempt_id"]
            or mastery.attempt_version != row["attempt_version"]
            or mastery.evaluation_id != row["evaluation_id"]
            or mastery.evaluation_version != row["evaluation_version"]
            or mastery.estimate != row["estimate"]
        ):
            raise LearnerStateConflict
        return mastery

    @staticmethod
    def _review_from_row(row: Mapping[Any, Any]) -> ReviewPlan:
        review = _parse(ReviewPlan, row["payload_json"])
        if (
            review.review_plan_id != row["review_plan_id"]
            or review.version != row["version"]
            or review.learner_id != row["learner_id"]
            or review.institution_id != row["institution_id"]
            or review.mastery_estimate_id != row["mastery_estimate_id"]
            or review.mastery_estimate_version != row["mastery_estimate_version"]
            or review.content_versions != _parse_refs(row["content_versions_json"])
        ):
            raise LearnerStateConflict
        return review

    @staticmethod
    def _plan_from_row(row: Mapping[Any, Any]) -> LearningSessionPlan:
        plan = _parse(LearningSessionPlan, row["payload_json"])
        if (
            plan.plan_id != row["plan_id"]
            or plan.version != row["version"]
            or plan.learner_id != row["learner_id"]
            or plan.institution_id != row["institution_id"]
            or plan.mastery_estimate_id != row["mastery_estimate_id"]
            or plan.mastery_estimate_version != row["mastery_estimate_version"]
            or plan.review_plan_id != row["review_plan_id"]
            or plan.review_plan_version != row["review_plan_version"]
            or plan.content_versions != _parse_refs(row["content_versions_json"])
        ):
            raise LearnerStateConflict
        return plan

    def _aggregate_from_mastery_row(
        self,
        conn: Connection,
        row: Mapping[Any, Any],
    ) -> LearnerStateRecord:
        mastery = self._mastery_from_row(row)
        review_row = self._review_row(
            conn,
            str(row["review_plan_id"]),
            _version(row["review_plan_version"]),
        )
        plan_row = self._plan_row(
            conn,
            str(row["session_plan_id"]),
            _version(row["session_plan_version"]),
        )
        if (
            review_row is None
            or plan_row is None
            or review_row["institution_id"] != row["institution_id"]
            or plan_row["institution_id"] != row["institution_id"]
            or _parse_timestamp(review_row["occurred_at"]) != _parse_timestamp(row["occurred_at"])
            or _parse_timestamp(plan_row["occurred_at"]) != _parse_timestamp(row["occurred_at"])
        ):
            raise LearnerStateConflict
        aggregate = LearnerStateAggregate(
            mastery_estimate=mastery,
            review_plan=self._review_from_row(review_row),
            next_session_plan=self._plan_from_row(plan_row),
        )
        return LearnerStateRecord(
            aggregate=aggregate,
            actor_user_id=str(row["actor_user_id"]),
            trace_id=str(row["trace_id"]),
            idempotency_key=str(row["idempotency_key"]),
            occurred_at=_parse_timestamp(row["occurred_at"]),
        )

    @staticmethod
    def _record_matches(
        record: LearnerStateRecord,
        aggregate: LearnerStateAggregate,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
    ) -> bool:
        return (
            record.aggregate == aggregate
            and record.actor_user_id == actor_user_id
            and record.trace_id == trace_id
            and record.idempotency_key == idempotency_key
        )

    def aggregate_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> LearnerStateRecord | None:
        key = _identifier(idempotency_key)
        institution = _identifier(institution_id)
        actor = _identifier(actor_user_id)
        with self._engine.connect() as conn:
            row = self._mastery_row_by_idempotency(conn, key, institution, actor)
            return None if row is None else self._aggregate_from_mastery_row(conn, row)

    def get_mastery(
        self,
        mastery_estimate_id: str,
        version: int,
        institution_id: str,
    ) -> MasteryEstimate:
        identity = _identifier(mastery_estimate_id)
        exact_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._mastery_row(conn, identity, exact_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._mastery_from_row(row)

    def get_review_plan(
        self,
        review_plan_id: str,
        version: int,
        institution_id: str,
    ) -> ReviewPlan:
        identity = _identifier(review_plan_id)
        exact_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._review_row(conn, identity, exact_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._review_from_row(row)

    def get_session_plan(
        self,
        plan_id: str,
        version: int,
        institution_id: str,
    ) -> LearningSessionPlan:
        identity = _identifier(plan_id)
        exact_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._plan_row(conn, identity, exact_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._plan_from_row(row)

    def get_aggregate(
        self,
        mastery_estimate_id: str,
        version: int,
        institution_id: str,
    ) -> LearnerStateAggregate:
        identity = _identifier(mastery_estimate_id)
        exact_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._mastery_row(conn, identity, exact_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._aggregate_from_mastery_row(conn, row).aggregate

    @staticmethod
    def _next_version(
        conn: Connection,
        table: str,
        identity_column: str,
        identity: str,
        institution_id: str,
    ) -> int:
        row = conn.execute(
            text(
                f"SELECT COALESCE(MAX(version), 0) + 1 AS next_version FROM {table} "
                f"WHERE {identity_column} = :identity AND institution_id = :institution_id"
            ),
            {"identity": identity, "institution_id": institution_id},
        ).scalar_one()
        return int(row)

    def next_mastery_version(self, mastery_estimate_id: str, institution_id: str) -> int:
        identity = _identifier(mastery_estimate_id)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            return self._next_version(
                conn, "mastery_estimates", "mastery_estimate_id", identity, institution
            )

    def next_review_version(self, review_plan_id: str, institution_id: str) -> int:
        identity = _identifier(review_plan_id)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            return self._next_version(conn, "review_plans", "review_plan_id", identity, institution)

    def next_session_plan_version(self, plan_id: str, institution_id: str) -> int:
        identity = _identifier(plan_id)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            return self._next_version(
                conn,
                "learning_session_plans",
                "plan_id",
                identity,
                institution,
            )

    def store_aggregate(
        self,
        aggregate: LearnerStateAggregate,
        *,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> LearnerStateAggregate:
        mastery = aggregate.mastery_estimate
        review = aggregate.review_plan
        plan = aggregate.next_session_plan
        if (
            mastery.institution_id != review.institution_id
            or mastery.institution_id != plan.institution_id
            or mastery.learner_id != review.learner_id
            or mastery.learner_id != plan.learner_id
            or review.mastery_estimate_id != mastery.mastery_estimate_id
            or review.mastery_estimate_version != mastery.version
            or plan.mastery_estimate_id != mastery.mastery_estimate_id
            or plan.mastery_estimate_version != mastery.version
            or plan.review_plan_id != review.review_plan_id
            or plan.review_plan_version != review.version
        ):
            raise LearnerStateConflict
        _validate_audit_event(
            audit_event,
            actor_user_id=actor_user_id,
            institution_id=mastery.institution_id,
            trace_id=trace_id,
            idempotency_key=idempotency_key,
            aggregate=aggregate,
        )
        try:
            with self._engine.begin() as conn:
                existing_key = self._mastery_row_by_idempotency(
                    conn,
                    idempotency_key,
                    mastery.institution_id,
                    actor_user_id,
                )
                if existing_key is not None:
                    record = self._aggregate_from_mastery_row(conn, existing_key)
                    if not self._record_matches(
                        record,
                        aggregate,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise LearnerStateConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        mastery.institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None:
                        raise LearnerStateConflict
                    try:
                        audit_matches = _audit_event_matches(
                            _audit_event_from_row(existing_audit), audit_event
                        )
                    except KeyError, TypeError, ValueError:
                        audit_matches = False
                    if not audit_matches:
                        raise LearnerStateConflict
                    return record.aggregate

                expected_mastery = self._next_version(
                    conn,
                    "mastery_estimates",
                    "mastery_estimate_id",
                    mastery.mastery_estimate_id,
                    mastery.institution_id,
                )
                expected_review = self._next_version(
                    conn,
                    "review_plans",
                    "review_plan_id",
                    review.review_plan_id,
                    review.institution_id,
                )
                expected_plan = self._next_version(
                    conn,
                    "learning_session_plans",
                    "plan_id",
                    plan.plan_id,
                    plan.institution_id,
                )
                if (
                    mastery.version != expected_mastery
                    or review.version != expected_review
                    or plan.version != expected_plan
                ):
                    raise LearnerStateConflict

                existing_mastery = self._mastery_row(
                    conn, mastery.mastery_estimate_id, mastery.version
                )
                existing_review = self._review_row(conn, review.review_plan_id, review.version)
                existing_plan = self._plan_row(conn, plan.plan_id, plan.version)
                if (
                    existing_mastery is not None
                    or existing_review is not None
                    or existing_plan is not None
                ):
                    raise LearnerStateConflict

                conn.execute(
                    text(
                        "INSERT INTO mastery_estimates (mastery_estimate_id, version, learner_id, "
                        "institution_id, learning_objective_id, learning_objective_version, "
                        "attempt_id, attempt_version, evaluation_id, evaluation_version, estimate, "
                        "review_plan_id, review_plan_version, session_plan_id, "
                        "session_plan_version, actor_user_id, trace_id, idempotency_key, "
                        "occurred_at, payload_json) VALUES "
                        "(:mastery_estimate_id, :version, :learner_id, :institution_id, "
                        ":learning_objective_id, :learning_objective_version, :attempt_id, "
                        ":attempt_version, :evaluation_id, :evaluation_version, :estimate, "
                        ":review_plan_id, :review_plan_version, :session_plan_id, "
                        ":session_plan_version, :actor_user_id, :trace_id, :idempotency_key, "
                        ":occurred_at, :payload_json)"
                    ),
                    {
                        "mastery_estimate_id": mastery.mastery_estimate_id,
                        "version": mastery.version,
                        "learner_id": mastery.learner_id,
                        "institution_id": mastery.institution_id,
                        "learning_objective_id": mastery.learning_objective_id,
                        "learning_objective_version": mastery.learning_objective_version,
                        "attempt_id": mastery.attempt_id,
                        "attempt_version": mastery.attempt_version,
                        "evaluation_id": mastery.evaluation_id,
                        "evaluation_version": mastery.evaluation_version,
                        "estimate": mastery.estimate,
                        "review_plan_id": review.review_plan_id,
                        "review_plan_version": review.version,
                        "session_plan_id": plan.plan_id,
                        "session_plan_version": plan.version,
                        "actor_user_id": actor_user_id,
                        "trace_id": trace_id,
                        "idempotency_key": idempotency_key,
                        "occurred_at": _timestamp(audit_event.occurred_at),
                        "payload_json": _dump(mastery),
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO review_plans (review_plan_id, version, learner_id, "
                        "institution_id, mastery_estimate_id, mastery_estimate_version, "
                        "content_versions_json, actor_user_id, trace_id, idempotency_key, "
                        "occurred_at, payload_json) VALUES (:review_plan_id, :version, "
                        ":learner_id, "
                        ":institution_id, :mastery_estimate_id, :mastery_estimate_version, "
                        ":content_versions_json, :actor_user_id, :trace_id, :idempotency_key, "
                        ":occurred_at, :payload_json)"
                    ),
                    {
                        "review_plan_id": review.review_plan_id,
                        "version": review.version,
                        "learner_id": review.learner_id,
                        "institution_id": review.institution_id,
                        "mastery_estimate_id": review.mastery_estimate_id,
                        "mastery_estimate_version": review.mastery_estimate_version,
                        "content_versions_json": _refs_json(review.content_versions),
                        "actor_user_id": actor_user_id,
                        "trace_id": trace_id,
                        "idempotency_key": idempotency_key,
                        "occurred_at": _timestamp(audit_event.occurred_at),
                        "payload_json": _dump(review),
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO learning_session_plans (plan_id, version, learner_id, "
                        "institution_id, mastery_estimate_id, mastery_estimate_version, "
                        "review_plan_id, review_plan_version, content_versions_json, "
                        "actor_user_id, trace_id, idempotency_key, occurred_at, payload_json) "
                        "VALUES "
                        "(:plan_id, :version, :learner_id, :institution_id, "
                        ":mastery_estimate_id, :mastery_estimate_version, :review_plan_id, "
                        ":review_plan_version, :content_versions_json, :actor_user_id, "
                        ":trace_id, :idempotency_key, :occurred_at, :payload_json)"
                    ),
                    {
                        "plan_id": plan.plan_id,
                        "version": plan.version,
                        "learner_id": plan.learner_id,
                        "institution_id": plan.institution_id,
                        "mastery_estimate_id": plan.mastery_estimate_id,
                        "mastery_estimate_version": plan.mastery_estimate_version,
                        "review_plan_id": plan.review_plan_id,
                        "review_plan_version": plan.review_plan_version,
                        "content_versions_json": _refs_json(plan.content_versions),
                        "actor_user_id": actor_user_id,
                        "trace_id": trace_id,
                        "idempotency_key": idempotency_key,
                        "occurred_at": _timestamp(audit_event.occurred_at),
                        "payload_json": _dump(plan),
                    },
                )
                _insert_audit_event(conn, audit_event)
                return aggregate
        except IntegrityError as exc:
            raise LearnerStateConflict from exc

    def audit_events(self, institution_id: str) -> tuple[BusinessAuditEvent, ...]:
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        "SELECT event_order, event_id, operation, actor_user_id, institution_id, "
                        "trace_id, idempotency_key, occurred_at, before_identity_json, "
                        "after_identity_json, reason FROM slice1_audit_events "
                        "WHERE institution_id = :institution_id ORDER BY event_order"
                    ),
                    {"institution_id": institution},
                )
                .mappings()
                .all()
            )
            return tuple(_audit_event_from_row(row) for row in rows)


SQLiteLearnerStateRepository = SQLAlchemyLearnerStateRepository

__all__ = [
    "LearnerStateAggregate",
    "LearnerStateConflict",
    "LearnerStateRecord",
    "LearnerStateRepository",
    "SQLAlchemyLearnerStateRepository",
    "SQLiteLearnerStateRepository",
]
