"""SQLite implementation of the transactional projection-outbox port."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from .diagnostics import DiagnosticCode, FoundationOutboxError


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    event_id: str
    topic: str
    payload_json: str
    trace_id: str
    idempotency_key: str
    occurred_at: datetime
    published_at: datetime | None = None

    def __post_init__(self) -> None:
        if not all((self.event_id, self.topic, self.trace_id, self.idempotency_key)):
            raise FoundationOutboxError(
                "outbox event identifiers and topic are required",
                code=DiagnosticCode.OUTBOX_CONFLICT,
                details={"field": "event_id"},
            )
        try:
            json.loads(self.payload_json)
        except (TypeError, ValueError) as exc:
            raise FoundationOutboxError(
                "outbox payload_json must contain valid JSON",
                code=DiagnosticCode.OUTBOX_CONFLICT,
                details={"field": "payload_json"},
            ) from exc

    @classmethod
    def create(
        cls,
        *,
        event_id: str,
        topic: str,
        payload: object,
        trace_id: str,
        idempotency_key: str,
        occurred_at: datetime | None = None,
    ) -> OutboxEvent:
        try:
            payload_json = json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        except (TypeError, ValueError) as exc:
            raise FoundationOutboxError(
                "outbox payload must be JSON serializable",
                code=DiagnosticCode.OUTBOX_CONFLICT,
                details={"field": "payload"},
            ) from exc
        return cls(
            event_id,
            topic,
            payload_json,
            trace_id,
            idempotency_key,
            occurred_at or datetime.now(UTC),
        )


class OutboxPort(Protocol):
    def append(self, event: OutboxEvent) -> OutboxEvent: ...

    def get(self, event_id: str) -> OutboxEvent: ...

    def mark_published(
        self, event_id: str, published_at: datetime | None = None
    ) -> OutboxEvent: ...

    def unpublished(self) -> tuple[OutboxEvent, ...]: ...


_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS projection_outbox (
    event_id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    occurred_at TEXT NOT NULL,
    published_at TEXT NULL
)
"""
_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS ix_projection_outbox_unpublished
ON projection_outbox (published_at, occurred_at)
"""


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


class SQLiteOutbox:
    """A local outbox adapter targeting the shared ``projection_outbox`` table.

    ``connection_or_path`` can be an injected sqlite connection from the
    migration tests or a path for an isolated deterministic adapter test.
    The adapter creates only the agreed outbox table when requested; it does
    not own application migrations.
    """

    def __init__(
        self,
        connection_or_path: sqlite3.Connection | str | Path,
        *,
        ensure_schema: bool = True,
    ) -> None:
        self._owns_connection = not isinstance(connection_or_path, sqlite3.Connection)
        if isinstance(connection_or_path, sqlite3.Connection):
            self.connection = connection_or_path
        else:
            self.connection = sqlite3.connect(str(connection_or_path))
        if ensure_schema:
            self.connection.execute(_CREATE_SQL)
            self.connection.execute(_INDEX_SQL)
            self.connection.commit()

    def _row_to_event(self, row: tuple[object, ...]) -> OutboxEvent:
        event_id, topic, payload_json, trace_id, idempotency_key, occurred_at, published_at = row
        return OutboxEvent(
            str(event_id),
            str(topic),
            str(payload_json),
            str(trace_id),
            str(idempotency_key),
            _parse_timestamp(str(occurred_at)),
            None if published_at is None else _parse_timestamp(str(published_at)),
        )

    def append(self, event: OutboxEvent) -> OutboxEvent:
        try:
            self.connection.execute(
                """
                INSERT INTO projection_outbox
                    (
                        event_id, topic, payload_json, trace_id, idempotency_key,
                        occurred_at, published_at
                    )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.topic,
                    event.payload_json,
                    event.trace_id,
                    event.idempotency_key,
                    _timestamp(event.occurred_at),
                    None if event.published_at is None else _timestamp(event.published_at),
                ),
            )
            self.connection.commit()
            return event
        except sqlite3.IntegrityError as exc:
            self.connection.rollback()
            existing = self._find_by_idempotency(event.idempotency_key)
            if existing is not None and self._same_event(existing, event):
                return existing
            existing_by_id = self._find(event.event_id)
            if existing_by_id is not None and self._same_event(existing_by_id, event):
                return existing_by_id
            raise FoundationOutboxError(
                "outbox idempotency key or event identifier conflicts",
                code=DiagnosticCode.OUTBOX_CONFLICT,
                details={"event_id": event.event_id, "idempotency_key": event.idempotency_key},
            ) from exc
        except sqlite3.Error as exc:
            raise FoundationOutboxError(
                "outbox append failed",
                code=DiagnosticCode.OUTBOX_CONFLICT,
                details={"operation": "append", "event_id": event.event_id},
            ) from exc

    def _same_event(self, left: OutboxEvent, right: OutboxEvent) -> bool:
        return (
            left.event_id == right.event_id
            and left.topic == right.topic
            and left.payload_json == right.payload_json
            and left.trace_id == right.trace_id
            and left.idempotency_key == right.idempotency_key
            and _timestamp(left.occurred_at) == _timestamp(right.occurred_at)
        )

    def _find(self, event_id: str) -> OutboxEvent | None:
        row = self.connection.execute(
            "SELECT event_id, topic, payload_json, trace_id, idempotency_key, "
            "occurred_at, published_at "
            "FROM projection_outbox WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        return None if row is None else self._row_to_event(row)

    def _find_by_idempotency(self, key: str) -> OutboxEvent | None:
        row = self.connection.execute(
            "SELECT event_id, topic, payload_json, trace_id, idempotency_key, "
            "occurred_at, published_at "
            "FROM projection_outbox WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        return None if row is None else self._row_to_event(row)

    def get(self, event_id: str) -> OutboxEvent:
        event = self._find(event_id)
        if event is None:
            raise FoundationOutboxError(
                "outbox event was not found",
                code=DiagnosticCode.OUTBOX_NOT_FOUND,
                details={"event_id": event_id},
            )
        return event

    def mark_published(self, event_id: str, published_at: datetime | None = None) -> OutboxEvent:
        event = self.get(event_id)
        if event.published_at is not None:
            return event
        timestamp = published_at or datetime.now(UTC)
        self.connection.execute(
            "UPDATE projection_outbox SET published_at = ? "
            "WHERE event_id = ? AND published_at IS NULL",
            (_timestamp(timestamp), event_id),
        )
        self.connection.commit()
        return self.get(event_id)

    def unpublished(self) -> tuple[OutboxEvent, ...]:
        rows = self.connection.execute(
            "SELECT event_id, topic, payload_json, trace_id, idempotency_key, "
            "occurred_at, published_at "
            "FROM projection_outbox WHERE published_at IS NULL ORDER BY occurred_at, event_id"
        ).fetchall()
        return tuple(self._row_to_event(row) for row in rows)

    def all(self) -> tuple[OutboxEvent, ...]:
        rows = self.connection.execute(
            "SELECT event_id, topic, payload_json, trace_id, idempotency_key, "
            "occurred_at, published_at "
            "FROM projection_outbox ORDER BY occurred_at, event_id"
        ).fetchall()
        return tuple(self._row_to_event(row) for row in rows)

    def close(self) -> None:
        if self._owns_connection:
            self.connection.close()


RelationalOutbox = SQLiteOutbox


__all__ = ["OutboxEvent", "OutboxPort", "SQLiteOutbox", "RelationalOutbox"]
