"""Relational persistence and conflict tests for S3-01."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.corpus_intelligence import (
    CorpusRepositoryConflict,
    CorpusSnapshotNotFound,
    SQLiteCorpusSnapshotRepository,
    freeze_corpus,
)

from tools.migrations import apply


def test_snapshot_repository_persists_complete_inventory_and_replays_idempotently(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    (root / "pack").mkdir(parents=True)
    (root / "pack" / "reading.pdf").write_bytes(b"reading")
    (root / "pack" / "source.rar").write_bytes(b"archive")
    snapshot = freeze_corpus(root)

    database = tmp_path / "corpus.sqlite3"
    database_url = f"sqlite:///{database}"
    apply(database_url)
    repository = SQLiteCorpusSnapshotRepository(create_engine(database_url))

    assert repository.store_snapshot(snapshot) == snapshot
    assert repository.store_snapshot(snapshot) == snapshot
    assert repository.get_snapshot(snapshot.snapshot_id) == snapshot
    with repository.engine.connect() as connection:
        counts = {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "corpus_snapshots",
                "corpus_snapshot_packages",
                "corpus_snapshot_assets",
                "corpus_snapshot_findings",
            )
        }
    assert counts == {
        "corpus_snapshots": 1,
        "corpus_snapshot_packages": 1,
        "corpus_snapshot_assets": 2,
        "corpus_snapshot_findings": 1,
    }


def test_snapshot_repository_rejects_conflicting_replay_and_unknown_identity(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "reading.pdf").write_bytes(b"reading")
    snapshot = freeze_corpus(root)
    database_url = f"sqlite:///{tmp_path / 'corpus.sqlite3'}"
    apply(database_url)
    repository = SQLiteCorpusSnapshotRepository(create_engine(database_url))
    repository.store_snapshot(snapshot)

    with repository.engine.begin() as connection:
        connection.execute(
            text("UPDATE corpus_snapshots SET inventory_json = :payload WHERE snapshot_id = :id"),
            {"payload": "{}", "id": snapshot.snapshot_id},
        )
    with pytest.raises(CorpusRepositoryConflict, match="canonical inventory"):
        repository.store_snapshot(snapshot)
    with pytest.raises(CorpusSnapshotNotFound):
        repository.get_snapshot("f" * 64)
