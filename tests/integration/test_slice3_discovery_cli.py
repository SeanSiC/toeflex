"""Atomic ignored-artifact tests for the broad-discovery CLI seam."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from toeflex_cloud.corpus_intelligence import (
    DiscoverySection,
    DiscoverySectionReviewDecision,
    discover_snapshot,
    freeze_corpus,
)

from tools.run_slice3_discovery import _review_state, run


def test_discovery_cli_replays_an_unpublished_bundle_atomically(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "Reading" / "set.txt").parent.mkdir()
    (root / "Reading" / "set.txt").write_text("Question 1\nPassage", encoding="utf-8")
    (root / "unknown.pdf").write_bytes(b"pdf")
    snapshot = freeze_corpus(root)
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(
        json.dumps(snapshot.artifact_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    output = tmp_path / "review"

    first = run(snapshot_path=snapshot_path, root=root, output=output)
    second = run(snapshot_path=snapshot_path, root=root, output=output)

    assert first["run_id"] == second["run_id"]
    assert first["complete"] is True
    assert first["published"] is False
    assert first["review_required"] is True
    assert {path.name for path in output.iterdir()} == {
        "artifact_manifest.json",
        "discovery_manifest.json",
        "review_template.json",
        "run_manifest.json",
    }
    discovery_payload = json.loads((output / "discovery_manifest.json").read_text())
    assert str(root) not in json.dumps(discovery_payload)
    review_payload = json.loads((output / "review_template.json").read_text())
    assert review_payload["decisions"] == []
    assert review_payload["human_review_required"] is True


def test_discovery_cli_rejects_source_root_output(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "notes.txt").write_text("notes", encoding="utf-8")
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(
        json.dumps(freeze_corpus(root).artifact_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="inside the read-only source root"):
        run(snapshot_path=snapshot_path, root=root, output=root / "output")


def test_discovery_cli_rejects_tampered_review_semantics(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "Reading.txt").write_text("Question 1\nPassage", encoding="utf-8")
    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(
        json.dumps(freeze_corpus(root).artifact_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    output = tmp_path / "review"
    run(snapshot_path=snapshot_path, root=root, output=output)

    review_path = output / "review_template.json"
    review = json.loads(review_path.read_text())
    review["human_review_required"] = False
    review_bytes = (
        json.dumps(review, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    )
    review_path.write_bytes(review_bytes)
    artifact_path = output / "artifact_manifest.json"
    artifact = json.loads(artifact_path.read_text())
    artifact["files"]["review_template.json"] = {
        "sha256": sha256(review_bytes).hexdigest(),
        "size_bytes": len(review_bytes),
    }
    artifact_path.write_text(
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="output conflicts"):
        run(snapshot_path=snapshot_path, root=root, output=output)


def test_reviewed_section_replaces_machine_assignment_in_counts(tmp_path: Path) -> None:
    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    (root / "Reading" / "set.txt").write_text(
        "Reading passage and question evidence.",
        encoding="utf-8",
    )
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    result = discovery.results[0]
    decision = DiscoverySectionReviewDecision(
        decision_id="section-decision-count-overlay",
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery.run_id,
        relative_path=result.relative_path,
        assigned_section=DiscoverySection.WRITING,
        reviewer_user_id="reviewer-1",
        trace_id="trace-count-overlay",
        idempotency_key="idempotency-count-overlay",
        occurred_at=datetime(2026, 8, 26, tzinfo=UTC),
        evidence=result.evidence,
        reason="The reviewer confirmed the effective section for this source asset.",
    )

    state = _review_state(discovery, (decision,))

    assert state["counts_by_section"] == {"writing": 1}
