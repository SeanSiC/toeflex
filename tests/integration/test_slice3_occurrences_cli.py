"""Atomic and review-explicit S3-02 CLI artifact tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import freeze_corpus

from tools import run_slice3_occurrences


def _snapshot_artifact(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    (root / "package-a").mkdir(parents=True)
    (root / "package-a" / "reading.pdf").write_bytes(b"same")
    (root / "package-a" / "reading-copy.pdf").write_bytes(b"same")
    snapshot = freeze_corpus(root)
    artifact = tmp_path / "snapshot.json"
    artifact.write_bytes(
        json.dumps(snapshot.artifact_payload(), ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    return artifact


def test_occurrence_run_publishes_stable_review_required_bundle(tmp_path: Path) -> None:
    snapshot_path = _snapshot_artifact(tmp_path)
    output = tmp_path / "runs" / "occurrences"

    first = run_slice3_occurrences.run(snapshot_path=snapshot_path, output=output)
    second = run_slice3_occurrences.run(snapshot_path=snapshot_path, output=output)

    assert second == first
    assert first["review_required"] is True
    assert first["real_candidates_reviewed"] is False
    assert first["metrics"] == {
        "accepted_count": 0,
        "ambiguous_count": 0,
        "candidate_count": 2,
        "exam_occurrence_candidate_count": 1,
        "raw_duplicate_candidate_count": 1,
        "rejected_count": 0,
        "unresolved_count": 2,
    }
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "candidate_manifest.json",
        "review_template.json",
        "run_manifest.json",
    }
    review_template = json.loads((output / "review_template.json").read_text())
    assert review_template["decisions"] == []
    assert review_template["human_review_required"] is True
    candidate_manifest = json.loads((output / "candidate_manifest.json").read_text())
    assert candidate_manifest["candidate_set"]["snapshot_id"] == first["snapshot_id"]


def test_occurrence_run_leaves_no_visible_partial_bundle_on_rename_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot_path = _snapshot_artifact(tmp_path)
    output = tmp_path / "runs" / "failed"

    def fail_rename(source: Path, destination: Path) -> None:
        raise OSError(f"cannot rename {source} to {destination}")

    monkeypatch.setattr("tools.run_slice3_occurrences.os.rename", fail_rename)
    with pytest.raises(OSError, match="cannot rename"):
        run_slice3_occurrences.run(snapshot_path=snapshot_path, output=output)

    assert not output.exists()
    assert not list(output.parent.glob(f".{output.name}.staging-*"))


def test_occurrence_run_rejects_source_and_tracked_repository_outputs(tmp_path: Path) -> None:
    snapshot_path = _snapshot_artifact(tmp_path)
    with pytest.raises(ValueError, match="sample_data"):
        run_slice3_occurrences.run(
            snapshot_path=snapshot_path,
            output=run_slice3_occurrences.REPOSITORY_ROOT / "sample_data" / "occurrences",
        )
    with pytest.raises(ValueError, match="must be under .local"):
        run_slice3_occurrences.run(
            snapshot_path=snapshot_path,
            output=run_slice3_occurrences.REPOSITORY_ROOT / "occurrences-output",
        )
