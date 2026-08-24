"""Shared relational-engine safeguards for the cloud control plane."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, create_engine, event


def _enable_sqlite_foreign_keys(
    dbapi_connection: Any,
    _connection_record: Any,
) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def relational_engine(engine: Engine | str) -> Engine:
    """Return an engine whose SQLite connections enforce declared foreign keys."""

    resolved = create_engine(engine) if isinstance(engine, str) else engine
    if resolved.dialect.name != "sqlite":
        return resolved
    if not event.contains(resolved, "connect", _enable_sqlite_foreign_keys):
        event.listen(resolved, "connect", _enable_sqlite_foreign_keys)
        with resolved.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    return resolved


__all__ = ["relational_engine"]
