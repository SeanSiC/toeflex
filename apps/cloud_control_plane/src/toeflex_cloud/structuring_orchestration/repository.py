"""Relational persistence port for Slice 2 job orchestration."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import Engine, text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import IntegrityError
from toeflex_contracts import ArtifactManifest, ErrorOutcome

from toeflex_cloud.relational import relational_engine

from .domain import (
    JobState,
    OrchestrationConflict,
    OrchestrationNotFound,
    ProcessingNodeRegistration,
    StructuringAttempt,
    StructuringJobEvent,
    StructuringJobRecord,
    StructuringJobRequest,
)


class StructuringOrchestrationRepository(Protocol):
    """Atomic persistence operations required by the lifecycle service."""

    def register_node(
        self, registration: ProcessingNodeRegistration
    ) -> ProcessingNodeRegistration: ...

    def node(self, node_id: str) -> ProcessingNodeRegistration: ...

    def create_job(
        self,
        record: StructuringJobRecord,
        event: StructuringJobEvent,
    ) -> StructuringJobRecord: ...

    def job(self, job_id: str, institution_scope_id: str) -> StructuringJobRecord: ...

    def queued_jobs(self) -> tuple[StructuringJobRecord, ...]: ...

    def active_jobs(self) -> tuple[StructuringJobRecord, ...]: ...

    def save_job(
        self,
        record: StructuringJobRecord,
        *,
        expected_state: JobState,
        event: StructuringJobEvent,
    ) -> StructuringJobRecord: ...

    def events(
        self,
        job_id: str,
        institution_scope_id: str,
    ) -> tuple[StructuringJobEvent, ...]: ...


class SQLAlchemyStructuringOrchestrationRepository:
    """SQLAlchemy Core adapter; migrations remain the schema authority."""

    def __init__(self, engine: Engine | str) -> None:
        self._engine = relational_engine(engine)

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _node_from_row(row: RowMapping) -> ProcessingNodeRegistration:
        return ProcessingNodeRegistration.model_validate_json(row["profile_json"])

    @staticmethod
    def _attempt_from_row(row: RowMapping) -> StructuringAttempt:
        return StructuringAttempt.model_validate_json(row["payload_json"])

    def _job_from_row(
        self,
        conn: Connection,
        row: RowMapping,
    ) -> StructuringJobRecord:
        attempts = tuple(
            self._attempt_from_row(attempt)
            for attempt in conn.execute(
                text(
                    "SELECT payload_json FROM structuring_attempts "
                    "WHERE job_id = :job_id ORDER BY attempt_number"
                ),
                {"job_id": row["job_id"]},
            ).mappings()
        )
        request = StructuringJobRequest.model_validate_json(row["request_json"])
        result = (
            None
            if row["result_json"] is None
            else ArtifactManifest.model_validate_json(row["result_json"])
        )
        failure = (
            None
            if row["failure_json"] is None
            else ErrorOutcome.model_validate_json(row["failure_json"])
        )
        return StructuringJobRecord(
            request=request,
            state=row["state"],
            attempts=attempts,
            result=result,
            failure=failure,
            created_at=self._timestamp(row["created_at"]),
            updated_at=self._timestamp(row["updated_at"]),
        )

    @staticmethod
    def _timestamp(value: datetime | str) -> datetime:
        if isinstance(value, datetime):
            return value
        return datetime.fromisoformat(value)

    @staticmethod
    def _timestamp_text(value: datetime) -> str:
        return value.astimezone(UTC).isoformat()

    @staticmethod
    def _event_from_row(row: RowMapping) -> StructuringJobEvent:
        return StructuringJobEvent.model_validate_json(row["payload_json"])

    def register_node(
        self,
        registration: ProcessingNodeRegistration,
    ) -> ProcessingNodeRegistration:
        try:
            with self._engine.begin() as conn:
                row = (
                    conn.execute(
                        text("SELECT profile_json FROM processing_nodes WHERE node_id = :node_id"),
                        {"node_id": registration.node_id},
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    conn.execute(
                        text(
                            "INSERT INTO processing_nodes "
                            "(node_id, profile_id, profile_version, state, registered_at, "
                            "last_seen_at, profile_json) VALUES "
                            "(:node_id, :profile_id, :profile_version, :state, :registered_at, "
                            ":last_seen_at, :profile_json)"
                        ),
                        {
                            "node_id": registration.node_id,
                            "profile_id": registration.capability.profile_id,
                            "profile_version": registration.capability.profile_version,
                            "state": registration.state,
                            "registered_at": self._timestamp_text(registration.registered_at),
                            "last_seen_at": self._timestamp_text(registration.last_seen_at),
                            "profile_json": registration.model_dump_json(),
                        },
                    )
                    return registration
                existing = self._node_from_row(row)
                updated = registration.model_copy(update={"registered_at": existing.registered_at})
                conn.execute(
                    text(
                        "UPDATE processing_nodes SET profile_id = :profile_id, "
                        "profile_version = :profile_version, state = :state, "
                        "last_seen_at = :last_seen_at, profile_json = :profile_json "
                        "WHERE node_id = :node_id"
                    ),
                    {
                        "node_id": updated.node_id,
                        "profile_id": updated.capability.profile_id,
                        "profile_version": updated.capability.profile_version,
                        "state": updated.state,
                        "last_seen_at": self._timestamp_text(updated.last_seen_at),
                        "profile_json": updated.model_dump_json(),
                    },
                )
                return updated
        except IntegrityError as exc:
            raise OrchestrationConflict from exc

    def node(self, node_id: str) -> ProcessingNodeRegistration:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    text("SELECT profile_json FROM processing_nodes WHERE node_id = :node_id"),
                    {"node_id": node_id},
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise OrchestrationNotFound
            return self._node_from_row(row)

    def create_job(
        self,
        record: StructuringJobRecord,
        event: StructuringJobEvent,
    ) -> StructuringJobRecord:
        request = record.request
        try:
            with self._engine.begin() as conn:
                idempotent = (
                    conn.execute(
                        text(
                            "SELECT * FROM structuring_jobs WHERE institution_scope_id = :scope "
                            "AND idempotency_key = :key"
                        ),
                        {
                            "scope": request.institution_scope_id,
                            "key": request.idempotency_key,
                        },
                    )
                    .mappings()
                    .one_or_none()
                )
                if idempotent is not None:
                    existing = self._job_from_row(conn, idempotent)
                    if existing.request != request:
                        raise OrchestrationConflict
                    return existing
                conn.execute(
                    text(
                        "INSERT INTO structuring_jobs "
                        "(job_id, institution_scope_id, source_package_id, idempotency_key, "
                        "state, current_attempt_number, request_json, result_json, failure_json, "
                        "created_at, updated_at) VALUES "
                        "(:job_id, :scope, :package_id, :key, :state, 0, :request_json, NULL, "
                        "NULL, :created_at, :updated_at)"
                    ),
                    {
                        "job_id": request.job_id,
                        "scope": request.institution_scope_id,
                        "package_id": request.source_package_id,
                        "key": request.idempotency_key,
                        "state": record.state,
                        "request_json": request.model_dump_json(),
                        "created_at": self._timestamp_text(record.created_at),
                        "updated_at": self._timestamp_text(record.updated_at),
                    },
                )
                self._insert_event(conn, event)
                return record
        except IntegrityError as exc:
            raise OrchestrationConflict from exc

    def _job_row(
        self,
        conn: Connection,
        job_id: str,
        institution_scope_id: str,
    ) -> RowMapping:
        row = (
            conn.execute(
                text(
                    "SELECT * FROM structuring_jobs WHERE job_id = :job_id "
                    "AND institution_scope_id = :scope"
                ),
                {"job_id": job_id, "scope": institution_scope_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise OrchestrationNotFound
        return row

    def job(self, job_id: str, institution_scope_id: str) -> StructuringJobRecord:
        with self._engine.connect() as conn:
            return self._job_from_row(
                conn,
                self._job_row(conn, job_id, institution_scope_id),
            )

    def _jobs_in_states(self, states: tuple[JobState, ...]) -> tuple[StructuringJobRecord, ...]:
        placeholders = ", ".join(f":state_{index}" for index in range(len(states)))
        parameters = {f"state_{index}": state for index, state in enumerate(states)}
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT * FROM structuring_jobs WHERE state IN ({placeholders}) "
                    "ORDER BY created_at, job_id"
                ),
                parameters,
            ).mappings()
            return tuple(self._job_from_row(conn, row) for row in rows)

    def queued_jobs(self) -> tuple[StructuringJobRecord, ...]:
        return self._jobs_in_states(("queued",))

    def active_jobs(self) -> tuple[StructuringJobRecord, ...]:
        return self._jobs_in_states(("leased", "running"))

    def save_job(
        self,
        record: StructuringJobRecord,
        *,
        expected_state: JobState,
        event: StructuringJobEvent,
    ) -> StructuringJobRecord:
        current_attempt = record.attempts[-1] if record.attempts else None
        try:
            with self._engine.begin() as conn:
                updated = conn.execute(
                    text(
                        "UPDATE structuring_jobs SET state = :state, "
                        "current_attempt_number = :attempt_number, result_json = :result_json, "
                        "failure_json = :failure_json, updated_at = :updated_at "
                        "WHERE job_id = :job_id AND institution_scope_id = :scope "
                        "AND state = :expected_state"
                    ),
                    {
                        "state": record.state,
                        "attempt_number": len(record.attempts),
                        "result_json": (
                            record.result.model_dump_json() if record.result is not None else None
                        ),
                        "failure_json": (
                            record.failure.model_dump_json() if record.failure is not None else None
                        ),
                        "updated_at": self._timestamp_text(record.updated_at),
                        "job_id": record.request.job_id,
                        "scope": record.request.institution_scope_id,
                        "expected_state": expected_state,
                    },
                )
                if updated.rowcount != 1:
                    raise OrchestrationConflict
                if current_attempt is not None:
                    self._store_attempt(conn, record, current_attempt)
                self._insert_event(conn, event)
                return record
        except IntegrityError as exc:
            raise OrchestrationConflict from exc

    @staticmethod
    def _store_attempt(
        conn: Connection,
        record: StructuringJobRecord,
        attempt: StructuringAttempt,
    ) -> None:
        exists = conn.execute(
            text("SELECT attempt_id FROM structuring_attempts WHERE attempt_id = :attempt_id"),
            {"attempt_id": attempt.attempt_id},
        ).scalar_one_or_none()
        parameters = {
            "attempt_id": attempt.attempt_id,
            "job_id": record.request.job_id,
            "scope": record.request.institution_scope_id,
            "attempt_number": attempt.attempt_number,
            "node_id": attempt.node_id,
            "state": attempt.state,
            "lease_id": attempt.leased_job.lease.lease_id,
            "lease_deadline": attempt.leased_job.lease.deadline.astimezone(UTC).isoformat(),
            "payload_json": attempt.model_dump_json(),
        }
        if exists is None:
            conn.execute(
                text(
                    "INSERT INTO structuring_attempts "
                    "(attempt_id, job_id, institution_scope_id, attempt_number, node_id, state, "
                    "lease_id, lease_deadline, payload_json) VALUES "
                    "(:attempt_id, :job_id, :scope, :attempt_number, :node_id, :state, "
                    ":lease_id, :lease_deadline, :payload_json)"
                ),
                parameters,
            )
            return
        conn.execute(
            text(
                "UPDATE structuring_attempts SET state = :state, "
                "payload_json = :payload_json WHERE attempt_id = :attempt_id "
                "AND job_id = :job_id AND institution_scope_id = :scope"
            ),
            parameters,
        )

    @staticmethod
    def _insert_event(conn: Connection, event: StructuringJobEvent) -> None:
        conn.execute(
            text(
                "INSERT INTO structuring_job_events "
                "(event_id, job_id, institution_scope_id, attempt_id, event_type, state, "
                "trace_id, occurred_at, payload_json) VALUES "
                "(:event_id, :job_id, :scope, :attempt_id, :event_type, :state, "
                ":trace_id, :occurred_at, :payload_json)"
            ),
            {
                "event_id": event.event_id,
                "job_id": event.job_id,
                "scope": event.institution_scope_id,
                "attempt_id": event.attempt_id,
                "event_type": event.event_type,
                "state": event.state,
                "trace_id": event.trace_id,
                "occurred_at": event.occurred_at.astimezone(UTC).isoformat(),
                "payload_json": event.model_dump_json(),
            },
        )

    def events(
        self,
        job_id: str,
        institution_scope_id: str,
    ) -> tuple[StructuringJobEvent, ...]:
        with self._engine.connect() as conn:
            self._job_row(conn, job_id, institution_scope_id)
            rows = conn.execute(
                text(
                    "SELECT payload_json FROM structuring_job_events "
                    "WHERE job_id = :job_id AND institution_scope_id = :scope "
                    "ORDER BY occurred_at, event_id"
                ),
                {"job_id": job_id, "scope": institution_scope_id},
            ).mappings()
            return tuple(self._event_from_row(row) for row in rows)


SQLiteStructuringOrchestrationRepository = SQLAlchemyStructuringOrchestrationRepository

__all__ = [
    "SQLAlchemyStructuringOrchestrationRepository",
    "SQLiteStructuringOrchestrationRepository",
    "StructuringOrchestrationRepository",
]
