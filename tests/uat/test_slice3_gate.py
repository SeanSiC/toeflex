"""Synthetic Slice 3 UAT/Gate reproducibility and failure evidence."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import run_slice3_gate, run_slice3_uat


def _fixture(root: Path) -> Path:
    corpus = root / "corpus"
    (corpus / "Reading").mkdir(parents=True)
    (corpus / "Reading" / "set.txt").write_text("Question 1\nPassage\n", encoding="utf-8")
    return corpus


def test_synthetic_chain_replays_and_records_honest_blocker(tmp_path: Path) -> None:
    corpus = _fixture(tmp_path)
    output = tmp_path / "uat"

    first = run_slice3_uat.run(source_root=corpus, output_root=output, run_id="uat-test")
    second = run_slice3_uat.run(source_root=corpus, output_root=output, run_id="uat-test")

    assert first == second
    assert first["status"] == "failed"
    assert first["complete"] is False
    assert first["review_required"] is True
    assert first["gate_acceptance"] is False
    assert first["error"] is None
    stages = first["stages"]
    assert isinstance(stages, dict)
    assert all(stage["status"] != "not_run" for stage in stages.values() if isinstance(stage, dict))
    assert Path(output / "run_manifest.json").is_file()
    metrics = first["metrics"]
    assert isinstance(metrics, dict)
    assert metrics["publication_ready"] is False


def test_uat_rejects_contaminated_replay_destination(tmp_path: Path) -> None:
    corpus = _fixture(tmp_path)
    output = tmp_path / "uat"
    run_slice3_uat.run(source_root=corpus, output_root=output, run_id="uat-test")
    (output / "unexpected.json").write_text("{}", encoding="utf-8")

    with pytest.raises(RuntimeError, match="contaminated|partial"):
        run_slice3_uat.run(source_root=corpus, output_root=output, run_id="uat-test")


def test_uat_replay_detects_source_mutation(tmp_path: Path) -> None:
    corpus = _fixture(tmp_path)
    output = tmp_path / "uat"
    run_slice3_uat.run(source_root=corpus, output_root=output, run_id="uat-test")
    (corpus / "Reading" / "set.txt").write_text("changed\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="conflicts"):
        run_slice3_uat.run(source_root=corpus, output_root=output, run_id="uat-test")


def test_omitted_unassigned_evidence_fails_reproducibility_matrix() -> None:
    evaluation = run_slice3_uat.evaluate_reproducibility(
        {
            "discovery_unassigned_count": 3,
            "blueprint_unassigned_occurrence_count": 0,
            "blueprint_complete": True,
            "publication_ready": False,
        }
    )

    unassigned_check = evaluation["unassigned-preserved"]
    assert isinstance(unassigned_check, dict)
    assert unassigned_check["passed"] is False
    assert evaluation["gate_acceptance"] is False


def test_gate_injected_failure_publishes_failed_manifest(tmp_path: Path) -> None:
    output = tmp_path / "gate"

    assert run_slice3_gate.main(["--output", str(output), "--inject-failure", "aggregate"]) == 1
    manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["gate"] == "slice3"
    assert manifest["status"] == "failed"
    assert manifest["complete"] is False
    assert manifest["checks"][-1]["name"] == "aggregate"


def test_gate_runs_diagnostic_replay_before_final_acceptance(tmp_path: Path) -> None:
    checks = run_slice3_gate.default_checks(
        source_root=tmp_path / "corpus",
        output_root=tmp_path / "uat",
        run_id="gate-uat",
    )

    assert tuple(check.name for check in checks) == (
        "aggregate",
        "slice3-targeted",
        "slice3-real-uat",
        "slice3-real-uat-rerun",
        "slice3-acceptance",
    )
    assert "--allow-blocked" in checks[2].argv
    assert "--allow-blocked" in checks[3].argv
    assert "--verify-existing" in checks[4].argv


def test_gate_threads_review_database_through_every_uat_check(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'review.sqlite3').as_posix()}"

    checks = run_slice3_gate.default_checks(
        source_root=tmp_path / "corpus",
        output_root=tmp_path / "uat",
        run_id="gate-reviewed-uat",
        database_url=database_url,
    )

    for check in checks[2:]:
        assert "--database-url" in check.argv
        assert database_url in check.argv
