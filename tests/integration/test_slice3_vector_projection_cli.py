"""Atomic review-safe vector projection artifact tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
)

from tools import run_slice3_vector_projection


def _empty_inputs(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    (root / "Reading" / "item.txt").write_text("Reading\nQuestion 1\n", encoding="utf-8")
    frozen = freeze_corpus(root)
    discovery = discover_snapshot(frozen, root=root)
    derivation = derive_question_occurrences(
        frozen,
        discovery,
        candidate_set=generate_occurrence_candidates(frozen),
    )
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(
        json.dumps(frozen.artifact_payload(), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    occurrence = tmp_path / "occurrence.json"
    occurrence.write_text(
        json.dumps(
            {
                "snapshot_id": frozen.snapshot_id,
                "discovery_run_id": derivation.discovery_run_id,
                "derivation": derivation.model_dump(mode="json"),
            }
        ),
        encoding="utf-8",
    )
    return snapshot, occurrence


def test_vector_projection_cli_publishes_empty_review_artifact_idempotently(
    tmp_path: Path,
) -> None:
    snapshot, occurrence = _empty_inputs(tmp_path)
    output = tmp_path / "runs" / "vector"

    first = run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=output,
    )
    second = run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=output,
    )

    assert first == second
    assert first["canonical_occurrence_count"] == 0
    assert first["projection_record_count"] == 0
    assert first["blocker_count"] == 1
    assert first["published"] is False
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "projection_manifest.json",
        "records.json",
        "run_manifest.json",
    }


def test_vector_projection_cli_rejects_tampered_output(tmp_path: Path) -> None:
    snapshot, occurrence = _empty_inputs(tmp_path)
    output = tmp_path / "runs" / "tampered"
    run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=output,
    )
    manifest = output / "run_manifest.json"
    manifest.write_text(manifest.read_text().replace('"published": false', '"published": true'))
    with pytest.raises(RuntimeError, match="conflict|integrity|invalid"):
        run_slice3_vector_projection.run(
            snapshot_path=snapshot,
            occurrence_path=occurrence,
            output=output,
        )


def test_vector_projection_cli_rejects_unexpected_output_entry(tmp_path: Path) -> None:
    snapshot, occurrence = _empty_inputs(tmp_path)
    output = tmp_path / "runs" / "contaminated"
    run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=output,
    )
    (output / "unexpected").mkdir()
    with pytest.raises(RuntimeError, match="partial|contaminated"):
        run_slice3_vector_projection.run(
            snapshot_path=snapshot,
            occurrence_path=occurrence,
            output=output,
        )
