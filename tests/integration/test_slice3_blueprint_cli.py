"""Atomic, unpublished Blueprint artifact tests."""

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

from tools import (
    run_slice3_blueprint,
    run_slice3_clustering,
    run_slice3_discovery,
    run_slice3_vector_projection,
)


def _empty_inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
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
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    discovery_output = tmp_path / "discovery"
    run_slice3_discovery.run(
        snapshot_path=snapshot,
        output=discovery_output,
        root=root,
    )
    return snapshot, occurrence, discovery_output


def test_blueprint_cli_publishes_empty_blocked_artifact_idempotently(tmp_path: Path) -> None:
    snapshot, occurrence, discovery = _empty_inputs(tmp_path)
    projection = tmp_path / "projection"
    run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=projection,
    )
    clustering = tmp_path / "clustering"
    run_slice3_clustering.run(
        snapshot_path=snapshot,
        occurrences_path=occurrence,
        projection_path=projection,
        output=clustering,
    )
    output = tmp_path / "blueprint"
    first = run_slice3_blueprint.run(
        snapshot_path=snapshot,
        discovery_path=discovery,
        occurrences_path=occurrence,
        clustering_path=clustering,
        output=output,
    )
    second = run_slice3_blueprint.run(
        snapshot_path=snapshot,
        discovery_path=discovery,
        occurrences_path=occurrence,
        clustering_path=clustering,
        output=output,
    )

    assert first == second
    assert first["complete"] is False
    metrics = first["metrics"]
    assert isinstance(metrics, dict)
    assert metrics["blocker_count"] == 1
    assert metrics["ranked_cluster_count"] == 0
    assert metrics["planned_coverage_by_section"] == {
        "reading": 0.0,
        "listening": 0.0,
        "speaking": 0.0,
        "writing": 0.0,
    }
    assert first["publication_ready"] is False
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "blueprint.json",
        "coverage_report.json",
        "ranking.json",
        "review_template.json",
        "run_manifest.json",
    }


def test_blueprint_cli_rejects_tampered_or_contaminated_output(tmp_path: Path) -> None:
    snapshot, occurrence, discovery = _empty_inputs(tmp_path)
    projection = tmp_path / "projection"
    run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=projection,
    )
    clustering = tmp_path / "clustering"
    run_slice3_clustering.run(
        snapshot_path=snapshot,
        occurrences_path=occurrence,
        projection_path=projection,
        output=clustering,
    )
    output = tmp_path / "blueprint"
    run_slice3_blueprint.run(
        snapshot_path=snapshot,
        discovery_path=discovery,
        occurrences_path=occurrence,
        clustering_path=clustering,
        output=output,
    )
    manifest = output / "run_manifest.json"
    original = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        original.replace('"published": false', '"published": true'), encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="conflict|integrity|invalid"):
        run_slice3_blueprint.run(
            snapshot_path=snapshot,
            discovery_path=discovery,
            occurrences_path=occurrence,
            clustering_path=clustering,
            output=output,
        )

    manifest.write_text(original, encoding="utf-8")
    (output / "unexpected").mkdir()
    with pytest.raises(RuntimeError, match="partial|contaminated"):
        run_slice3_blueprint.run(
            snapshot_path=snapshot,
            discovery_path=discovery,
            occurrences_path=occurrence,
            clustering_path=clustering,
            output=output,
        )
