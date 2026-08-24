"""Deterministic end-to-end evidence checks for the controlled Slice-1 UAT."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from toeflex_foundation import REQUIRED_FILES, AtomicRunBundlePublisher

from tools.run_slice1_uat import (
    CANONICAL_TABLES,
    OPERATIONAL_TABLES,
    SYNTHETIC_SOURCE,
    run_controlled_uat,
)

EXPECTED_ARTIFACTS = frozenset(
    {
        "assessment_item.json",
        "attempt.json",
        "evaluation.json",
        "initial_plan.json",
        "learning_session.json",
        "lifecycle_events.json",
        "mastery_estimate.json",
        "next_session_plan.json",
        "published_content.json",
        "review_plan.json",
        "source_assets.json",
        "source_package.json",
        "state_counts.json",
        "structured_draft.json",
    }
)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _database_counts(
    database_url: str,
    tables: tuple[str, ...] = CANONICAL_TABLES,
) -> dict[str, int]:
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            return {
                table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
                for table in tables
            }
    finally:
        engine.dispose()


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_controlled_uat_publishes_evidence_and_idempotent_rerun(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'slice1.sqlite3'}"
    output_root = tmp_path / "runs"

    first = run_controlled_uat(database_url, output_root, "slice1-uat-test")
    root = output_root / "slice1-uat-test"
    assert first.path == root
    assert AtomicRunBundlePublisher(output_root).is_complete("slice1-uat-test")
    assert {path.name for path in root.iterdir() if path.is_file()} == set(REQUIRED_FILES)
    assert {
        path.name for path in (root / "artifacts").iterdir() if path.is_file()
    } == EXPECTED_ARTIFACTS

    run_manifest = _json(root / "run_manifest.json")
    source_hash = _sha256(SYNTHETIC_SOURCE)
    assert run_manifest["run_id"] == "slice1-uat-test"
    assert run_manifest["status"] == "complete"
    assert {entry["subject_id"]: entry["sha256"] for entry in run_manifest["source_digests"]} == {
        "synthetic-reading-source-v1": source_hash,
        "uat-content-a-asset": source_hash,
    }

    artifact_hashes = {
        entry["subject_id"]: entry["sha256"] for entry in run_manifest["artifact_hashes"]
    }
    assert set(artifact_hashes) == {f"artifacts/{name}" for name in EXPECTED_ARTIFACTS}
    for relative_name, expected_hash in artifact_hashes.items():
        assert _sha256((root / relative_name).read_bytes()) == expected_hash

    artifact_manifest = _json(root / "artifact_manifest.json")
    assert artifact_manifest["run_id"] == "slice1-uat-test"
    assert {entry["path"]: entry["sha256"] for entry in artifact_manifest["files"]} == {
        relative_name: _sha256((root / relative_name).read_bytes())
        for relative_name in _snapshot(root)
        if relative_name != "artifact_manifest.json"
    }

    input_manifest = _json(root / "input_manifest.json")
    assert input_manifest["sources"] == [
        {
            "asset_id": "uat-content-a-asset",
            "sha256": source_hash,
            "source_id": "synthetic-reading-source-v1",
            "synthetic": True,
        }
    ]

    audit_events = [
        json.loads(line)
        for line in (root / "audit_events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [event["event"] for event in audit_events] == [
        "accept",
        "submit",
        "approve",
        "publish",
        "start_session",
        "submit_attempt",
        "evaluate_attempt",
        "derive_learner_state",
    ]
    assert audit_events[1]["actor_user_id"] == audit_events[2]["actor_user_id"]
    assert audit_events[1]["institution_id"] == audit_events[2]["institution_id"] == "institution-a"
    assert audit_events[1]["idempotency_key"] != audit_events[2]["idempotency_key"]
    assert audit_events[1]["trace_id"] != audit_events[2]["trace_id"]
    assert audit_events[0]["before_state"] == audit_events[0]["after_state"] == "draft"
    assert audit_events[1]["before_state"] == "draft"
    assert audit_events[1]["after_state"] == "ready_for_review"
    assert audit_events[2]["before_state"] == audit_events[2]["after_state"] == "ready_for_review"
    assert audit_events[3]["after_state"] == "published"
    assert all(event["content_version_id"] == "uat-content-a" for event in audit_events[:4])
    assert all(event["content_version_version"] == 1 for event in audit_events[:4])
    assert all(event["occurred_at"] == "2026-08-24T12:00:00+00:00" for event in audit_events)
    assert all(event["before_identity"] == [] for event in audit_events[4:])

    structured_draft = _json(root / "artifacts/structured_draft.json")
    assessment_item = _json(root / "artifacts/assessment_item.json")
    published_content = _json(root / "artifacts/published_content.json")
    initial_plan = _json(root / "artifacts/initial_plan.json")
    session = _json(root / "artifacts/learning_session.json")
    attempt = _json(root / "artifacts/attempt.json")
    evaluation = _json(root / "artifacts/evaluation.json")
    mastery = _json(root / "artifacts/mastery_estimate.json")
    review_plan = _json(root / "artifacts/review_plan.json")
    next_plan = _json(root / "artifacts/next_session_plan.json")

    assert structured_draft["raw_values"]
    assert structured_draft["model_values"]
    assert "raw_values" not in assessment_item
    assert "model_values" not in assessment_item
    assert "raw_values" not in published_content
    assert "model_values" not in published_content
    assert published_content["state"] == "published"
    assert session["plan_id"] == initial_plan["plan_id"]
    assert session["content_versions"] == initial_plan["content_versions"]
    assert attempt["session_id"] == session["session_id"]
    assert attempt["content_version_id"] == published_content["content_version_id"]
    assert attempt["content_version_version"] == published_content["version"] == 1
    assert attempt["assessment_item_id"] == published_content["assessment_item_id"]
    assert attempt["assessment_item_version"] == published_content["assessment_item_version"]
    assert attempt["response_spec_id"] == "uat-content-a-response"
    assert attempt["response_spec_version"] == 1
    assert attempt["scoring_spec_id"] == "uat-content-a-scoring"
    assert attempt["scoring_spec_version"] == 1
    assert evaluation["attempt_id"] == attempt["attempt_id"]
    assert evaluation["attempt_version"] == attempt["version"]
    assert evaluation["content_version_id"] == attempt["content_version_id"]
    assert evaluation["response_spec_version"] == attempt["response_spec_version"]
    assert evaluation["scoring_spec_version"] == attempt["scoring_spec_version"]
    assert evaluation["is_correct"] is False
    assert mastery["estimate"] == 0.4
    assert mastery["attempt_id"] == attempt["attempt_id"]
    assert mastery["evaluation_id"] == evaluation["evaluation_id"]
    assert review_plan["content_versions"] == next_plan["content_versions"]
    assert initial_plan["mastery_estimate_id"] is None
    assert initial_plan["review_plan_id"] is None
    assert next_plan["mastery_estimate_id"] == mastery["mastery_estimate_id"]
    assert next_plan["mastery_estimate_version"] == mastery["version"]
    assert next_plan["review_plan_id"] == review_plan["review_plan_id"]
    assert next_plan["review_plan_version"] == review_plan["version"]
    assert "stimuli" not in next_plan
    assert "response_spec" not in next_plan

    assert audit_events[4]["after_identity"] == [
        {
            "resource_id": session["session_id"],
            "resource_type": "learning_session",
            "version": session["version"],
        }
    ]
    assert audit_events[5]["after_identity"] == [
        {
            "resource_id": attempt["attempt_id"],
            "resource_type": "practice_attempt",
            "version": attempt["version"],
        }
    ]
    assert audit_events[6]["after_identity"] == [
        {
            "resource_id": evaluation["evaluation_id"],
            "resource_type": "practice_evaluation",
            "version": evaluation["version"],
        }
    ]
    assert audit_events[7]["after_identity"] == [
        {
            "resource_id": mastery["mastery_estimate_id"],
            "resource_type": "mastery_estimate",
            "version": mastery["version"],
        },
        {
            "resource_id": review_plan["review_plan_id"],
            "resource_type": "review_plan",
            "version": review_plan["version"],
        },
        {
            "resource_id": next_plan["plan_id"],
            "resource_type": "learning_session_plan",
            "version": next_plan["version"],
        },
    ]
    serialized_audit = json.dumps(audit_events, ensure_ascii=False)
    assert attempt["response"] not in serialized_audit
    assert "stimuli" not in serialized_audit

    metrics = _json(root / "metrics.json")
    assert metrics["evaluation_is_correct"] is False
    assert metrics["mastery_estimate"] == 0.4
    assert metrics["self_review_actions"] == ["submit", "approve"]
    assert metrics["canonical_row_counts"] == _database_counts(database_url)
    assert metrics["operational_row_counts"] == _database_counts(database_url, OPERATIONAL_TABLES)
    assert metrics["operational_row_counts"] == {
        "content_version_lifecycle_heads": 1,
        "slice1_audit_events": 4,
    }

    counts_before = _database_counts(database_url)
    operational_counts_before = _database_counts(database_url, OPERATIONAL_TABLES)
    snapshot_before = _snapshot(root)
    second = run_controlled_uat(database_url, output_root, "slice1-uat-test")
    assert second.path == first.path
    assert second.bundle_sha256 == first.bundle_sha256
    assert _database_counts(database_url) == counts_before
    assert _database_counts(database_url, OPERATIONAL_TABLES) == operational_counts_before
    assert _snapshot(root) == snapshot_before


def test_injected_failure_has_no_complete_or_staging_output(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'slice1-failure.sqlite3'}"
    output_root = tmp_path / "failure-runs"

    with pytest.raises(RuntimeError, match="before publication"):
        run_controlled_uat(
            database_url,
            output_root,
            "slice1-uat-failure",
            inject_failure_before_publish=True,
        )

    assert not output_root.exists()
