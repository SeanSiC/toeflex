"""Relational persistence for immutable practice sessions, attempts, and evaluations."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import IntegrityError

from toeflex_cloud.content_library.domain import ContentVersionRef
from toeflex_cloud.identity_institution.authorization import PrivateResourceNotFound
from toeflex_cloud.relational import relational_engine

from .domain import Attempt, Evaluation, LearningSession


class PracticeConflict(ValueError):
    """An immutable practice identity or retry key conflicts with stored data."""

    code = "practice_evaluation_conflict"
    message = "practice evaluation conflict"

    def __init__(self) -> None:
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class AuditResourceIdentity:
    """An exact resource identity carried by a business audit event."""

    resource_type: str
    resource_id: str
    version: int


@dataclass(frozen=True, slots=True)
class BusinessAuditEvent:
    """Durable metadata for one non-content business-changing operation."""

    event_id: str
    operation: str
    actor_user_id: str
    institution_id: str
    trace_id: str
    idempotency_key: str
    occurred_at: datetime
    before_identity: tuple[AuditResourceIdentity, ...]
    after_identity: tuple[AuditResourceIdentity, ...]
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    session: LearningSession
    actor_user_id: str
    trace_id: str
    idempotency_key: str
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    attempt: Attempt
    actor_user_id: str
    trace_id: str
    idempotency_key: str
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class EvaluationRecord:
    evaluation: Evaluation
    actor_user_id: str
    trace_id: str
    idempotency_key: str
    occurred_at: datetime


class PracticeRepository(Protocol):
    """Persistence port used by the practice/evaluation service."""

    def session_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> SessionRecord | None: ...

    def get_session(
        self,
        session_id: str,
        version: int,
        institution_id: str,
    ) -> LearningSession: ...

    def store_session(
        self,
        session: LearningSession,
        *,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> LearningSession: ...

    def attempt_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> AttemptRecord | None: ...

    def get_attempt(
        self,
        attempt_id: str,
        version: int,
        institution_id: str,
    ) -> Attempt: ...

    def store_attempt(
        self,
        attempt: Attempt,
        *,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> Attempt: ...

    def evaluation_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> EvaluationRecord | None: ...

    def next_evaluation_version(self, evaluation_id: str, institution_id: str) -> int: ...

    def append_evaluation(
        self,
        evaluation: Evaluation,
        *,
        learner_id: str,
        institution_id: str,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> Evaluation: ...

    def evaluations(
        self,
        attempt_id: str,
        attempt_version: int,
        institution_id: str,
    ) -> tuple[Evaluation, ...]: ...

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
        raise PracticeConflict
    return model_type.model_validate_json(payload)


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PrivateResourceNotFound
    return value


def _version(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PrivateResourceNotFound
    return value


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("business audit timestamps require an explicit UTC offset")
    return value.astimezone(UTC).isoformat()


def _parse_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise PracticeConflict from exc
    else:
        raise PracticeConflict
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PracticeConflict
    return parsed.astimezone(UTC)


def _identity_json(values: tuple[AuditResourceIdentity, ...]) -> str:
    return json.dumps(
        [
            {
                "resource_type": value.resource_type,
                "resource_id": value.resource_id,
                "version": value.version,
            }
            for value in values
        ],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _parse_identities(value: object) -> tuple[AuditResourceIdentity, ...]:
    if not isinstance(value, str):
        raise PracticeConflict
    try:
        raw = json.loads(value)
    except json.JSONDecodeError as exc:
        raise PracticeConflict from exc
    if not isinstance(raw, list):
        raise PracticeConflict
    if any(not isinstance(item, dict) for item in raw):
        raise PracticeConflict
    try:
        identities = tuple(
            AuditResourceIdentity(
                resource_type=str(item["resource_type"]),
                resource_id=str(item["resource_id"]),
                version=int(item["version"]),
            )
            for item in raw
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PracticeConflict from exc
    if any(
        not identity.resource_type.strip()
        or not identity.resource_id.strip()
        or identity.version <= 0
        for identity in identities
    ):
        raise PracticeConflict
    return identities


def _audit_event_row_by_idempotency(
    conn: Connection,
    idempotency_key: str,
    institution_id: str,
    actor_user_id: str,
) -> RowMapping | None:
    return (
        conn.execute(
            text(
                "SELECT event_order, event_id, operation, actor_user_id, institution_id, "
                "trace_id, idempotency_key, occurred_at, before_identity_json, "
                "after_identity_json, reason FROM slice1_audit_events "
                "WHERE idempotency_key = :idempotency_key AND institution_id = :institution_id "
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


def _audit_event_from_row(row: Mapping[Any, Any]) -> BusinessAuditEvent:
    return BusinessAuditEvent(
        event_id=str(row["event_id"]),
        operation=str(row["operation"]),
        actor_user_id=str(row["actor_user_id"]),
        institution_id=str(row["institution_id"]),
        trace_id=str(row["trace_id"]),
        idempotency_key=str(row["idempotency_key"]),
        occurred_at=_parse_timestamp(row["occurred_at"]),
        before_identity=_parse_identities(row["before_identity_json"]),
        after_identity=_parse_identities(row["after_identity_json"]),
        reason=None if row["reason"] is None else str(row["reason"]),
    )


def _audit_event_matches(
    existing: BusinessAuditEvent,
    requested: BusinessAuditEvent,
) -> bool:
    """Compare retry inputs while preserving the first stored timestamp."""

    return existing == requested.__class__(
        event_id=requested.event_id,
        operation=requested.operation,
        actor_user_id=requested.actor_user_id,
        institution_id=requested.institution_id,
        trace_id=requested.trace_id,
        idempotency_key=requested.idempotency_key,
        occurred_at=existing.occurred_at,
        before_identity=requested.before_identity,
        after_identity=requested.after_identity,
        reason=requested.reason,
    )


def _insert_audit_event(conn: Connection, event: BusinessAuditEvent) -> None:
    existing = (
        conn.execute(
            text(
                "SELECT event_id, operation, actor_user_id, institution_id, trace_id, "
                "idempotency_key, occurred_at, before_identity_json, after_identity_json, "
                "reason FROM slice1_audit_events WHERE event_id = :event_id"
            ),
            {"event_id": event.event_id},
        )
        .mappings()
        .first()
    )
    if existing is not None:
        stored = _audit_event_from_row(existing)
        if not _audit_event_matches(stored, event):
            raise PracticeConflict
        return
    conn.execute(
        text(
            "INSERT INTO slice1_audit_events "
            "(event_id, operation, actor_user_id, institution_id, trace_id, "
            "idempotency_key, occurred_at, before_identity_json, after_identity_json, reason) "
            "VALUES (:event_id, :operation, :actor_user_id, :institution_id, :trace_id, "
            ":idempotency_key, :occurred_at, :before_identity_json, :after_identity_json, "
            ":reason)"
        ),
        {
            "event_id": event.event_id,
            "operation": event.operation,
            "actor_user_id": event.actor_user_id,
            "institution_id": event.institution_id,
            "trace_id": event.trace_id,
            "idempotency_key": event.idempotency_key,
            "occurred_at": _timestamp(event.occurred_at),
            "before_identity_json": _identity_json(event.before_identity),
            "after_identity_json": _identity_json(event.after_identity),
            "reason": event.reason,
        },
    )


def _validate_audit_event(
    event: BusinessAuditEvent,
    *,
    operation: str,
    actor_user_id: str,
    institution_id: str,
    trace_id: str,
    idempotency_key: str,
    after_identity: tuple[AuditResourceIdentity, ...],
) -> None:
    if (
        event.operation != operation
        or event.actor_user_id != actor_user_id
        or event.institution_id != institution_id
        or event.trace_id != trace_id
        or event.idempotency_key != idempotency_key
        or event.before_identity
        or event.after_identity != after_identity
    ):
        raise PracticeConflict


def _metadata_matches(
    actor_user_id: str,
    trace_id: str,
    idempotency_key: str,
    *,
    expected_actor_user_id: str,
    expected_trace_id: str,
    expected_idempotency_key: str,
) -> bool:
    return (
        actor_user_id == expected_actor_user_id
        and trace_id == expected_trace_id
        and idempotency_key == expected_idempotency_key
    )


class SQLAlchemyPracticeRepository:
    """SQLAlchemy Core adapter; migrations remain the schema authority."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _session_row(
        conn: Connection,
        session_id: str,
        version: int,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT session_id, version, learner_id, institution_id, plan_id, "
                    "plan_version, content_versions_json, actor_user_id, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM learning_sessions "
                    "WHERE session_id = :session_id AND version = :version"
                ),
                {"session_id": session_id, "version": version},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _session_row_by_idempotency(
        conn: Connection,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT session_id, version, learner_id, institution_id, plan_id, "
                    "plan_version, content_versions_json, actor_user_id, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM learning_sessions "
                    "WHERE idempotency_key = :idempotency_key AND institution_id = :institution_id "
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
    def _attempt_row(
        conn: Connection,
        attempt_id: str,
        version: int,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT attempt_id, version, learner_id, institution_id, session_id, "
                    "session_version, assessment_item_id, assessment_item_version, "
                    "response_spec_id, response_spec_version, scoring_spec_id, "
                    "scoring_spec_version, content_version_id, content_version_version, "
                    "response, actor_user_id, "
                    "trace_id, idempotency_key, occurred_at, payload_json FROM practice_attempts "
                    "WHERE attempt_id = :attempt_id AND version = :version"
                ),
                {"attempt_id": attempt_id, "version": version},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _attempt_row_by_idempotency(
        conn: Connection,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT attempt_id, version, learner_id, institution_id, session_id, "
                    "session_version, assessment_item_id, assessment_item_version, "
                    "response_spec_id, response_spec_version, scoring_spec_id, "
                    "scoring_spec_version, content_version_id, content_version_version, "
                    "response, actor_user_id, "
                    "trace_id, idempotency_key, occurred_at, payload_json FROM practice_attempts "
                    "WHERE idempotency_key = :idempotency_key AND institution_id = :institution_id "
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
    def _evaluation_row(
        conn: Connection,
        evaluation_id: str,
        version: int,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT evaluation_id, version, learner_id, institution_id, attempt_id, "
                    "attempt_version, assessment_item_id, assessment_item_version, "
                    "response_spec_id, response_spec_version, content_version_id, "
                    "content_version_version, scoring_spec_id, "
                    "scoring_spec_version, kind, is_correct, actor_user_id, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM practice_evaluations "
                    "WHERE evaluation_id = :evaluation_id AND version = :version"
                ),
                {"evaluation_id": evaluation_id, "version": version},
            )
            .mappings()
            .first()
        )

    @staticmethod
    def _evaluation_row_by_idempotency(
        conn: Connection,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> RowMapping | None:
        return (
            conn.execute(
                text(
                    "SELECT evaluation_id, version, learner_id, institution_id, attempt_id, "
                    "attempt_version, assessment_item_id, assessment_item_version, "
                    "response_spec_id, response_spec_version, content_version_id, "
                    "content_version_version, scoring_spec_id, "
                    "scoring_spec_version, kind, is_correct, actor_user_id, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM practice_evaluations "
                    "WHERE idempotency_key = :idempotency_key AND institution_id = :institution_id "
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
    def _session_from_row(row: Mapping[Any, Any]) -> SessionRecord:
        session = _parse(LearningSession, row["payload_json"])
        if (
            session.session_id != row["session_id"]
            or session.version != row["version"]
            or session.learner_id != row["learner_id"]
            or session.institution_id != row["institution_id"]
            or session.plan_id != row["plan_id"]
            or session.plan_version != row["plan_version"]
            or session.content_versions != tuple(_parse_content_refs(row["content_versions_json"]))
        ):
            raise PracticeConflict
        return SessionRecord(
            session=session,
            actor_user_id=str(row["actor_user_id"]),
            trace_id=str(row["trace_id"]),
            idempotency_key=str(row["idempotency_key"]),
            occurred_at=_parse_timestamp(row["occurred_at"]),
        )

    @staticmethod
    def _attempt_from_row(row: Mapping[Any, Any]) -> AttemptRecord:
        attempt = _parse(Attempt, row["payload_json"])
        if (
            attempt.attempt_id != row["attempt_id"]
            or attempt.version != row["version"]
            or attempt.learner_id != row["learner_id"]
            or attempt.institution_id != row["institution_id"]
            or attempt.session_id != row["session_id"]
            or attempt.session_version != row["session_version"]
            or attempt.assessment_item_id != row["assessment_item_id"]
            or attempt.assessment_item_version != row["assessment_item_version"]
            or attempt.response_spec_id != row["response_spec_id"]
            or attempt.response_spec_version != row["response_spec_version"]
            or attempt.scoring_spec_id != row["scoring_spec_id"]
            or attempt.scoring_spec_version != row["scoring_spec_version"]
            or attempt.content_version_id != row["content_version_id"]
            or attempt.content_version_version != row["content_version_version"]
            or attempt.response != row["response"]
        ):
            raise PracticeConflict
        return AttemptRecord(
            attempt=attempt,
            actor_user_id=str(row["actor_user_id"]),
            trace_id=str(row["trace_id"]),
            idempotency_key=str(row["idempotency_key"]),
            occurred_at=_parse_timestamp(row["occurred_at"]),
        )

    @staticmethod
    def _evaluation_from_row(row: Mapping[Any, Any]) -> EvaluationRecord:
        evaluation = _parse(Evaluation, row["payload_json"])
        if evaluation.evaluation_id != row["evaluation_id"] or evaluation.version != row["version"]:
            raise PracticeConflict
        if (
            evaluation.attempt_id != row["attempt_id"]
            or evaluation.attempt_version != row["attempt_version"]
            or evaluation.assessment_item_id != row["assessment_item_id"]
            or evaluation.assessment_item_version != row["assessment_item_version"]
            or evaluation.response_spec_id != row["response_spec_id"]
            or evaluation.response_spec_version != row["response_spec_version"]
            or evaluation.content_version_id != row["content_version_id"]
            or evaluation.content_version_version != row["content_version_version"]
            or evaluation.scoring_spec_id != row["scoring_spec_id"]
            or evaluation.scoring_spec_version != row["scoring_spec_version"]
            or evaluation.kind != row["kind"]
            or evaluation.is_correct != bool(row["is_correct"])
        ):
            raise PracticeConflict
        return EvaluationRecord(
            evaluation=evaluation,
            actor_user_id=str(row["actor_user_id"]),
            trace_id=str(row["trace_id"]),
            idempotency_key=str(row["idempotency_key"]),
            occurred_at=_parse_timestamp(row["occurred_at"]),
        )

    @staticmethod
    def _session_matches(
        record: SessionRecord,
        session: LearningSession,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
    ) -> bool:
        return record.session == session and _metadata_matches(
            record.actor_user_id,
            record.trace_id,
            record.idempotency_key,
            expected_actor_user_id=actor_user_id,
            expected_trace_id=trace_id,
            expected_idempotency_key=idempotency_key,
        )

    @staticmethod
    def _attempt_matches(
        record: AttemptRecord,
        attempt: Attempt,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
    ) -> bool:
        return record.attempt == attempt and _metadata_matches(
            record.actor_user_id,
            record.trace_id,
            record.idempotency_key,
            expected_actor_user_id=actor_user_id,
            expected_trace_id=trace_id,
            expected_idempotency_key=idempotency_key,
        )

    @staticmethod
    def _evaluation_matches(
        record: EvaluationRecord,
        evaluation: Evaluation,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
    ) -> bool:
        return record.evaluation == evaluation and _metadata_matches(
            record.actor_user_id,
            record.trace_id,
            record.idempotency_key,
            expected_actor_user_id=actor_user_id,
            expected_trace_id=trace_id,
            expected_idempotency_key=idempotency_key,
        )

    def session_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> SessionRecord | None:
        key = _identifier(idempotency_key)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._session_row_by_idempotency(
                conn,
                key,
                institution,
                _identifier(actor_user_id),
            )
            return None if row is None else self._session_from_row(row)

    def get_session(self, session_id: str, version: int, institution_id: str) -> LearningSession:
        session = _identifier(session_id)
        session_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._session_row(conn, session, session_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._session_from_row(row).session

    def store_session(
        self,
        session: LearningSession,
        *,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> LearningSession:
        _validate_audit_event(
            audit_event,
            operation="start_session",
            actor_user_id=actor_user_id,
            institution_id=session.institution_id,
            trace_id=trace_id,
            idempotency_key=idempotency_key,
            after_identity=(
                AuditResourceIdentity("learning_session", session.session_id, session.version),
            ),
        )
        try:
            with self._engine.begin() as conn:
                existing_key = self._session_row_by_idempotency(
                    conn,
                    idempotency_key,
                    session.institution_id,
                    actor_user_id,
                )
                if existing_key is not None:
                    record = self._session_from_row(existing_key)
                    if not self._session_matches(
                        record,
                        session,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise PracticeConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        session.institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None or not _audit_event_matches(
                        _audit_event_from_row(existing_audit), audit_event
                    ):
                        raise PracticeConflict
                    return record.session
                existing_identity = self._session_row(conn, session.session_id, session.version)
                if existing_identity is not None:
                    record = self._session_from_row(existing_identity)
                    if not self._session_matches(
                        record,
                        session,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise PracticeConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        session.institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None or not _audit_event_matches(
                        _audit_event_from_row(existing_audit), audit_event
                    ):
                        raise PracticeConflict
                    return record.session
                conn.execute(
                    text(
                        "INSERT INTO learning_sessions "
                        "(session_id, version, learner_id, institution_id, plan_id, plan_version, "
                        "content_versions_json, actor_user_id, trace_id, idempotency_key, "
                        "occurred_at, payload_json) "
                        "VALUES (:session_id, :version, :learner_id, :institution_id, :plan_id, "
                        ":plan_version, :content_versions_json, :actor_user_id, :trace_id, "
                        ":idempotency_key, :occurred_at, :payload_json)"
                    ),
                    {
                        "session_id": session.session_id,
                        "version": session.version,
                        "learner_id": session.learner_id,
                        "institution_id": session.institution_id,
                        "plan_id": session.plan_id,
                        "plan_version": session.plan_version,
                        "content_versions_json": json.dumps(
                            [ref.model_dump(mode="json") for ref in session.content_versions],
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        "actor_user_id": actor_user_id,
                        "trace_id": trace_id,
                        "idempotency_key": idempotency_key,
                        "occurred_at": _timestamp(audit_event.occurred_at),
                        "payload_json": _dump(session),
                    },
                )
                _insert_audit_event(conn, audit_event)
                return session
        except IntegrityError as exc:
            raise PracticeConflict from exc

    def attempt_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> AttemptRecord | None:
        key = _identifier(idempotency_key)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._attempt_row_by_idempotency(
                conn,
                key,
                institution,
                _identifier(actor_user_id),
            )
            return None if row is None else self._attempt_from_row(row)

    def get_attempt(self, attempt_id: str, version: int, institution_id: str) -> Attempt:
        attempt = _identifier(attempt_id)
        attempt_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._attempt_row(conn, attempt, attempt_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._attempt_from_row(row).attempt

    def store_attempt(
        self,
        attempt: Attempt,
        *,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> Attempt:
        _validate_audit_event(
            audit_event,
            operation="submit_attempt",
            actor_user_id=actor_user_id,
            institution_id=attempt.institution_id,
            trace_id=trace_id,
            idempotency_key=idempotency_key,
            after_identity=(
                AuditResourceIdentity("practice_attempt", attempt.attempt_id, attempt.version),
            ),
        )
        try:
            with self._engine.begin() as conn:
                existing_key = self._attempt_row_by_idempotency(
                    conn,
                    idempotency_key,
                    attempt.institution_id,
                    actor_user_id,
                )
                if existing_key is not None:
                    record = self._attempt_from_row(existing_key)
                    if not self._attempt_matches(
                        record,
                        attempt,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise PracticeConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        attempt.institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None or not _audit_event_matches(
                        _audit_event_from_row(existing_audit), audit_event
                    ):
                        raise PracticeConflict
                    return record.attempt
                existing_identity = self._attempt_row(conn, attempt.attempt_id, attempt.version)
                if existing_identity is not None:
                    record = self._attempt_from_row(existing_identity)
                    if not self._attempt_matches(
                        record,
                        attempt,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise PracticeConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        attempt.institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None or not _audit_event_matches(
                        _audit_event_from_row(existing_audit), audit_event
                    ):
                        raise PracticeConflict
                    return record.attempt
                conn.execute(
                    text(
                        "INSERT INTO practice_attempts "
                        "(attempt_id, version, learner_id, institution_id, session_id, "
                        "session_version, assessment_item_id, assessment_item_version, "
                        "response_spec_id, response_spec_version, scoring_spec_id, "
                        "scoring_spec_version, content_version_id, content_version_version, "
                        "response, actor_user_id, "
                        "trace_id, idempotency_key, occurred_at, payload_json) VALUES "
                        "(:attempt_id, :version, "
                        ":learner_id, :institution_id, :session_id, :session_version, "
                        ":assessment_item_id, :assessment_item_version, :response_spec_id, "
                        ":response_spec_version, :scoring_spec_id, :scoring_spec_version, "
                        ":content_version_id, "
                        ":content_version_version, :response, :actor_user_id, :trace_id, "
                        ":idempotency_key, :occurred_at, :payload_json)"
                    ),
                    {
                        "attempt_id": attempt.attempt_id,
                        "version": attempt.version,
                        "learner_id": attempt.learner_id,
                        "institution_id": attempt.institution_id,
                        "session_id": attempt.session_id,
                        "session_version": attempt.session_version,
                        "assessment_item_id": attempt.assessment_item_id,
                        "assessment_item_version": attempt.assessment_item_version,
                        "response_spec_id": attempt.response_spec_id,
                        "response_spec_version": attempt.response_spec_version,
                        "scoring_spec_id": attempt.scoring_spec_id,
                        "scoring_spec_version": attempt.scoring_spec_version,
                        "content_version_id": attempt.content_version_id,
                        "content_version_version": attempt.content_version_version,
                        "response": attempt.response,
                        "actor_user_id": actor_user_id,
                        "trace_id": trace_id,
                        "idempotency_key": idempotency_key,
                        "occurred_at": _timestamp(audit_event.occurred_at),
                        "payload_json": _dump(attempt),
                    },
                )
                _insert_audit_event(conn, audit_event)
                return attempt
        except IntegrityError as exc:
            raise PracticeConflict from exc

    def evaluation_by_idempotency(
        self,
        idempotency_key: str,
        institution_id: str,
        actor_user_id: str,
    ) -> EvaluationRecord | None:
        key = _identifier(idempotency_key)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._evaluation_row_by_idempotency(
                conn,
                key,
                institution,
                _identifier(actor_user_id),
            )
            return None if row is None else self._evaluation_from_row(row)

    def get_evaluation(
        self,
        evaluation_id: str,
        version: int,
        institution_id: str,
    ) -> Evaluation:
        evaluation = _identifier(evaluation_id)
        evaluation_version = _version(version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = self._evaluation_row(conn, evaluation, evaluation_version)
            if row is None or row["institution_id"] != institution:
                raise PrivateResourceNotFound
            return self._evaluation_from_row(row).evaluation

    def next_evaluation_version(self, evaluation_id: str, institution_id: str) -> int:
        evaluation = _identifier(evaluation_id)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT COALESCE(MAX(version), 0) + 1 AS next_version "
                        "FROM practice_evaluations WHERE evaluation_id = :evaluation_id "
                        "AND institution_id = :institution_id"
                    ),
                    {"evaluation_id": evaluation, "institution_id": institution},
                )
                .mappings()
                .one()
            )
            return int(row["next_version"])

    def append_evaluation(
        self,
        evaluation: Evaluation,
        *,
        learner_id: str,
        institution_id: str,
        actor_user_id: str,
        trace_id: str,
        idempotency_key: str,
        audit_event: BusinessAuditEvent,
    ) -> Evaluation:
        _validate_audit_event(
            audit_event,
            operation="evaluate_attempt",
            actor_user_id=actor_user_id,
            institution_id=institution_id,
            trace_id=trace_id,
            idempotency_key=idempotency_key,
            after_identity=(
                AuditResourceIdentity(
                    "practice_evaluation", evaluation.evaluation_id, evaluation.version
                ),
            ),
        )
        try:
            with self._engine.begin() as conn:
                existing_key = self._evaluation_row_by_idempotency(
                    conn,
                    idempotency_key,
                    institution_id,
                    actor_user_id,
                )
                if existing_key is not None:
                    record = self._evaluation_from_row(existing_key)
                    if not self._evaluation_matches(
                        record,
                        evaluation,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise PracticeConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None or not _audit_event_matches(
                        _audit_event_from_row(existing_audit), audit_event
                    ):
                        raise PracticeConflict
                    return record.evaluation
                next_version = conn.execute(
                    text(
                        "SELECT COALESCE(MAX(version), 0) + 1 AS next_version "
                        "FROM practice_evaluations WHERE evaluation_id = :evaluation_id "
                        "AND institution_id = :institution_id"
                    ),
                    {
                        "evaluation_id": evaluation.evaluation_id,
                        "institution_id": institution_id,
                    },
                ).scalar_one()
                if evaluation.version != int(next_version):
                    raise PracticeConflict
                existing_identity = self._evaluation_row(
                    conn,
                    evaluation.evaluation_id,
                    evaluation.version,
                )
                if existing_identity is not None:
                    record = self._evaluation_from_row(existing_identity)
                    if not self._evaluation_matches(
                        record,
                        evaluation,
                        actor_user_id,
                        trace_id,
                        idempotency_key,
                    ):
                        raise PracticeConflict
                    existing_audit = _audit_event_row_by_idempotency(
                        conn,
                        idempotency_key,
                        institution_id,
                        actor_user_id,
                    )
                    if existing_audit is None or not _audit_event_matches(
                        _audit_event_from_row(existing_audit), audit_event
                    ):
                        raise PracticeConflict
                    return record.evaluation
                conn.execute(
                    text(
                        "INSERT INTO practice_evaluations "
                        "(evaluation_id, version, learner_id, institution_id, attempt_id, "
                        "attempt_version, assessment_item_id, assessment_item_version, "
                        "response_spec_id, response_spec_version, content_version_id, "
                        "content_version_version, scoring_spec_id, "
                        "scoring_spec_version, kind, is_correct, actor_user_id, trace_id, "
                        "idempotency_key, occurred_at, payload_json) VALUES "
                        "(:evaluation_id, :version, "
                        ":learner_id, :institution_id, :attempt_id, :attempt_version, "
                        ":assessment_item_id, :assessment_item_version, :response_spec_id, "
                        ":response_spec_version, :content_version_id, "
                        ":content_version_version, :scoring_spec_id, :scoring_spec_version, "
                        ":kind, :is_correct, :actor_user_id, :trace_id, :idempotency_key, "
                        ":occurred_at, :payload_json)"
                    ),
                    {
                        "evaluation_id": evaluation.evaluation_id,
                        "version": evaluation.version,
                        "learner_id": learner_id,
                        "institution_id": institution_id,
                        "attempt_id": evaluation.attempt_id,
                        "attempt_version": evaluation.attempt_version,
                        "assessment_item_id": evaluation.assessment_item_id,
                        "assessment_item_version": evaluation.assessment_item_version,
                        "response_spec_id": evaluation.response_spec_id,
                        "response_spec_version": evaluation.response_spec_version,
                        "content_version_id": evaluation.content_version_id,
                        "content_version_version": evaluation.content_version_version,
                        "scoring_spec_id": evaluation.scoring_spec_id,
                        "scoring_spec_version": evaluation.scoring_spec_version,
                        "kind": evaluation.kind,
                        "is_correct": evaluation.is_correct,
                        "actor_user_id": actor_user_id,
                        "trace_id": trace_id,
                        "idempotency_key": idempotency_key,
                        "occurred_at": _timestamp(audit_event.occurred_at),
                        "payload_json": _dump(evaluation),
                    },
                )
                _insert_audit_event(conn, audit_event)
                return evaluation
        except IntegrityError as exc:
            raise PracticeConflict from exc

    def evaluations(
        self,
        attempt_id: str,
        attempt_version: int,
        institution_id: str,
    ) -> tuple[Evaluation, ...]:
        attempt = _identifier(attempt_id)
        version = _version(attempt_version)
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            attempt_row = self._attempt_row(conn, attempt, version)
            if attempt_row is None or attempt_row["institution_id"] != institution:
                raise PrivateResourceNotFound
            rows = conn.execute(
                text(
                    "SELECT evaluation_id, version, learner_id, institution_id, attempt_id, "
                    "attempt_version, assessment_item_id, assessment_item_version, "
                    "response_spec_id, response_spec_version, content_version_id, "
                    "content_version_version, scoring_spec_id, "
                    "scoring_spec_version, kind, is_correct, actor_user_id, trace_id, "
                    "idempotency_key, occurred_at, payload_json FROM practice_evaluations "
                    "WHERE attempt_id = :attempt_id AND attempt_version = :attempt_version "
                    "AND institution_id = :institution_id ORDER BY version"
                ),
                {
                    "attempt_id": attempt,
                    "attempt_version": version,
                    "institution_id": institution,
                },
            ).mappings()
            return tuple(self._evaluation_from_row(row).evaluation for row in rows)

    def audit_events(self, institution_id: str) -> tuple[BusinessAuditEvent, ...]:
        institution = _identifier(institution_id)
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT event_id, operation, actor_user_id, institution_id, trace_id, "
                    "idempotency_key, occurred_at, before_identity_json, after_identity_json, "
                    "reason FROM slice1_audit_events WHERE institution_id = :institution_id "
                    "ORDER BY event_order"
                ),
                {"institution_id": institution},
            ).mappings()
            return tuple(_audit_event_from_row(row) for row in rows)


SQLitePracticeRepository = SQLAlchemyPracticeRepository

__all__ = [
    "AuditResourceIdentity",
    "AttemptRecord",
    "BusinessAuditEvent",
    "EvaluationRecord",
    "PracticeConflict",
    "PracticeRepository",
    "SQLAlchemyPracticeRepository",
    "SQLitePracticeRepository",
    "SessionRecord",
]


def _parse_content_refs(payload: object) -> tuple[ContentVersionRef, ...]:
    """Parse refs through the public frozen model."""
    if not isinstance(payload, str):
        raise PracticeConflict
    raw = json.loads(payload)
    if not isinstance(raw, list):
        raise PracticeConflict
    return tuple(ContentVersionRef.model_validate(item) for item in raw)
