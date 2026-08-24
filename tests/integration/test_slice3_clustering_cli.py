"""Atomic, unpublished Question Cluster artifact tests."""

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

from tools import run_slice3_clustering, run_slice3_vector_projection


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
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return snapshot, occurrence


def test_clustering_cli_publishes_empty_review_artifact_idempotently(
    tmp_path: Path,
) -> None:
    snapshot, occurrence = _empty_inputs(tmp_path)
    projection = tmp_path / "projection"
    run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=projection,
    )
    output = tmp_path / "clustering"
    first = run_slice3_clustering.run(
        snapshot_path=snapshot,
        occurrences_path=occurrence,
        projection_path=projection,
        output=output,
    )
    second = run_slice3_clustering.run(
        snapshot_path=snapshot,
        occurrences_path=occurrence,
        projection_path=projection,
        output=output,
    )

    assert first == second
    assert first["metrics"] == {
        "accepted_cluster_count": 0,
        "accepted_membership_count": 0,
        "blocker_count": 1,
        "candidate_count": 0,
        "unresolved_candidate_count": 0,
        "upstream_blocker_count": 1,
        "visible_occurrence_count": 0,
    }
    assert first["review_required"] is True
    assert first["published"] is False
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "candidate_manifest.json",
        "cluster_manifest.json",
        "review_template.json",
        "run_manifest.json",
    }


def test_clustering_cli_rejects_tampered_or_contaminated_output(tmp_path: Path) -> None:
    snapshot, occurrence = _empty_inputs(tmp_path)
    projection = tmp_path / "projection"
    run_slice3_vector_projection.run(
        snapshot_path=snapshot,
        occurrence_path=occurrence,
        output=projection,
    )
    output = tmp_path / "clustering"
    run_slice3_clustering.run(
        snapshot_path=snapshot,
        occurrences_path=occurrence,
        projection_path=projection,
        output=output,
    )
    manifest = output / "run_manifest.json"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace('"published": false', '"published": true'),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="conflict|integrity|invalid"):
        run_slice3_clustering.run(
            snapshot_path=snapshot,
            occurrences_path=occurrence,
            projection_path=projection,
            output=output,
        )

    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace('"published": true', '"published": false'),
        encoding="utf-8",
    )
    (output / "unexpected").mkdir()
    with pytest.raises(RuntimeError, match="partial|contaminated"):
        run_slice3_clustering.run(
            snapshot_path=snapshot,
            occurrences_path=occurrence,
            projection_path=projection,
            output=output,
        )
