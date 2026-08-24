"""Atomic, review-required Question Occurrence artifact tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from toeflex_cloud.corpus_intelligence import (
    discover_snapshot,
    freeze_corpus,
    generate_occurrence_candidates,
)

from tools import run_slice3_question_occurrences


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    (root / "Reading" / "set.txt").write_text("Reading\nQuestion 1\n", encoding="utf-8")
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(
        json.dumps(snapshot.artifact_payload(), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    discovery_path = tmp_path / "discovery.json"
    discovery_path.write_text(
        json.dumps(
            {"discovery_run": discovery.model_dump(mode="json")},
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    candidate_path = tmp_path / "candidates.json"
    candidate_path.write_text(
        json.dumps(
            {"candidate_set": generate_occurrence_candidates(snapshot).model_dump(mode="json")},
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return snapshot_path, discovery_path, candidate_path


def test_question_occurrence_cli_reports_true_review_blocker_without_auto_acceptance(
    tmp_path: Path,
) -> None:
    snapshot_path, discovery_path, candidate_path = _inputs(tmp_path)
    output = tmp_path / "runs" / "question-occurrences"

    first = run_slice3_question_occurrences.run(
        snapshot_path=snapshot_path,
        discovery_path=discovery_path,
        candidate_path=candidate_path,
        output=output,
    )
    second = run_slice3_question_occurrences.run(
        snapshot_path=snapshot_path,
        discovery_path=discovery_path,
        candidate_path=candidate_path,
        output=output,
    )

    assert second == first
    assert first["complete"] is False
    assert first["auto_accept"] is False
    assert first["published"] is False
    assert first["review_required"] is True
    metrics = cast(dict[str, int], first["metrics"])
    assert metrics["accepted_exam_occurrence_count"] == 0
    assert metrics["question_occurrence_count"] == 0
    candidate_payload = json.loads(candidate_path.read_text())["candidate_set"]
    assert metrics["blocked_candidate_count"] == len(
        candidate_payload["exam_occurrence_candidates"]
    ) + len(candidate_payload["raw_duplicate_candidates"])
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "occurrence_manifest.json",
        "review_template.json",
        "run_manifest.json",
    }
    review = json.loads((output / "review_template.json").read_text())
    assert review["decisions"] == []
    assert review["human_review_required"] is True


def test_question_occurrence_cli_rejects_tampered_bundle(tmp_path: Path) -> None:
    snapshot_path, discovery_path, candidate_path = _inputs(tmp_path)
    output = tmp_path / "runs" / "tampered"
    run_slice3_question_occurrences.run(
        snapshot_path=snapshot_path,
        discovery_path=discovery_path,
        candidate_path=candidate_path,
        output=output,
    )
    run_path = output / "run_manifest.json"
    run_path.write_text(run_path.read_text().replace('"auto_accept": false', '"auto_accept": true'))
    with pytest.raises(RuntimeError, match="conflicts|integrity"):
        run_slice3_question_occurrences.run(
            snapshot_path=snapshot_path,
            discovery_path=discovery_path,
            candidate_path=candidate_path,
            output=output,
        )
