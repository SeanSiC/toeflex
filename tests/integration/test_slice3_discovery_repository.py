"""Relational persistence tests for broad discovery results."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.corpus_intelligence import (
    CorpusRepositoryConflict,
    RelationalCorpusDiscoveryRepository,
    RelationalCorpusSnapshotRepository,
    discover_snapshot,
    freeze_corpus,
)

from tools.migrations import apply


def test_discovery_repository_replays_complete_run_and_preserves_findings(
    tmp_path: Path,
) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "reading.txt").write_text("Question 1\nPassage", encoding="utf-8")
    (root / "unknown.pdf").write_bytes(b"pdf")
    snapshot = freeze_corpus(root)
    run = discover_snapshot(snapshot, root=root)

    database_url = f"sqlite:///{tmp_path / 'discovery.sqlite3'}"
    apply(database_url)
    engine = create_engine(database_url)
    RelationalCorpusSnapshotRepository(engine).store_snapshot(snapshot)
    repository = RelationalCorpusDiscoveryRepository(engine)

    assert repository.store_run(snapshot, run) == run
    assert repository.store_run(snapshot, run) == run
    assert repository.get_run(run.run_id) == run
    assert repository.list_results(run.run_id) == run.results
    assert repository.list_findings(run.run_id) == run.findings
    with repository.engine.connect() as connection:
        counts = {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "discovery_runs",
                "discovery_asset_results",
                "discovery_findings",
                "discovery_evidence",
            )
        }
    assert counts["discovery_runs"] == 1
    assert counts["discovery_asset_results"] == len(run.results)
    assert counts["discovery_findings"] == len(run.findings)
    assert counts["discovery_evidence"] == sum(len(result.evidence) for result in run.results)

    conflict = run.model_copy(update={"discovery_version": "slice3.discovery-conflict.v1"})
    with pytest.raises(CorpusRepositoryConflict, match="discovery run identity conflicts"):
        repository.store_run(snapshot, conflict)
