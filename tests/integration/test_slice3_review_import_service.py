"""Audited local review-draft import integration tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.corpus_intelligence import (
    RelationalCorpusOccurrenceRepository,
    RelationalCorpusReviewRepository,
)
from toeflex_cloud.corpus_intelligence.review_import import (
    GateS3RunResult,
    LocalReviewDraft,
    ReviewArtifactError,
    ReviewAuthorizationError,
    ReviewImportConflict,
    ReviewImportContext,
    ReviewImportError,
    ReviewImportService,
    load_review_bundle,
)

from tools import run_slice3_uat
from tools.migrations import apply

_REVIEWED_AT = datetime(2026, 8, 26, 8, 0, tzinfo=UTC)


class _GateRunner:
    def __init__(self, review_bundle_root: Path) -> None:
        self.review_bundle_root = review_bundle_root
        self.calls: list[tuple[str, str]] = []

    def run(self, *, import_id: str, database_url: str) -> GateS3RunResult:
        self.calls.append((import_id, database_url))
        return GateS3RunResult(
            status="review_required",
            output_root=str(self.review_bundle_root.parent / "gate"),
            review_bundle_root=str(self.review_bundle_root),
            exit_code=1,
        )


class _PassedGateRunner:
    def __init__(self, non_reviewable_root: Path) -> None:
        self.non_reviewable_root = non_reviewable_root
        self.calls: list[tuple[str, str]] = []

    def run(self, *, import_id: str, database_url: str) -> GateS3RunResult:
        self.calls.append((import_id, database_url))
        return GateS3RunResult(
            status="passed",
            output_root=str(self.non_reviewable_root.parent / "gate"),
            review_bundle_root=str(self.non_reviewable_root),
            exit_code=0,
        )


def _bundle(tmp_path: Path) -> Path:
    source = tmp_path / "corpus"
    (source / "pack-one").mkdir(parents=True)
    (source / "pack-one" / "reading.txt").write_text(
        "Reading passage and question evidence.",
        encoding="utf-8",
    )
    (source / "pack-one" / "mystery.txt").write_text(
        "uncategorized source evidence",
        encoding="utf-8",
    )
    bundle = tmp_path / "review-bundle"
    run_slice3_uat.run(
        source_root=source,
        output_root=bundle,
        run_id="review-import-fixture",
    )
    return bundle


def _draft(
    bundle_root: Path, *, reason: str = "reviewed against the source files"
) -> LocalReviewDraft:
    bundle = load_review_bundle(bundle_root)
    exam = bundle.occurrence_candidates.exam_occurrence_candidates[0]
    mystery = next(
        item for item in bundle.discovery_run.results if item.relative_path.endswith("mystery.txt")
    )
    return LocalReviewDraft.model_validate(
        {
            "artifact_schema_version": "toeflex.local-review-draft.v1",
            "draft_only": True,
            "human_review_required": True,
            "message": "Draft only; this does not publish content.",
            "published": False,
            "snapshot_id": bundle.snapshot.snapshot_id,
            "clustering_version": bundle.cluster_candidates.clustering_version,
            "source_bundle_schema_version": "toeflex.corpus-review-bundle.v1",
            "decisions": [
                {
                    "candidate_id": exam.candidate_id,
                    "subject_type": "exam_review",
                    "decision": "accept",
                    "reviewer_user_id": "reviewer-1",
                    "occurred_at": _REVIEWED_AT.isoformat(),
                    "reason": reason,
                    "evidence": [
                        {
                            "relative_path": item.relative_path,
                            "source_package_id": item.source_package_id,
                            "sha256": item.sha256,
                            "location": item.relative_path,
                            "evidence_kind": item.evidence_kind.value,
                        }
                        for item in exam.asset_evidence
                    ],
                },
                {
                    "candidate_id": f"assignment:{mystery.relative_path}",
                    "subject_type": "assignment_review",
                    "decision": "reading",
                    "reviewer_user_id": "reviewer-1",
                    "occurred_at": _REVIEWED_AT.isoformat(),
                    "reason": "the reviewer confirmed this is reading material",
                    "evidence": [
                        {
                            "relative_path": mystery.relative_path,
                            "source_package_id": mystery.source_package_id,
                            "sha256": mystery.source_sha256,
                            "location": mystery.relative_path,
                            "evidence_kind": mystery.evidence[0].kind.value,
                        }
                    ],
                },
            ],
        }
    )


def _context() -> ReviewImportContext:
    return ReviewImportContext(
        reviewer_user_id="reviewer-1",
        trace_id="trace-1",
        idempotency_key="toeflex-review-v1-test",
    )


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"


def test_import_records_mixed_batch_then_runs_gate_and_replays_exactly(tmp_path: Path) -> None:
    bundle_root = _bundle(tmp_path)
    database_url = f"sqlite:///{tmp_path / 'review.sqlite3'}"
    apply(database_url)
    gate = _GateRunner(bundle_root)
    service = ReviewImportService(
        review_bundle_root=bundle_root,
        database_url=database_url,
        allowed_reviewer_user_ids=frozenset({"reviewer-1"}),
        gate_runner=gate,
    )
    base_draft = _draft(bundle_root)
    draft = base_draft.model_copy(update={"decisions": tuple(reversed(base_draft.decisions))})

    first = service.import_draft(draft, _context())
    replay = service.import_draft(draft, _context())

    assert first.status == "review_required"
    assert first.imported_decision_count == 2
    assert first.replayed_decision_count == 0
    assert replay.imported_decision_count == 0
    assert replay.replayed_decision_count == 2
    assert len(gate.calls) == 2
    occurrence_repository = RelationalCorpusOccurrenceRepository(database_url)
    assert len(occurrence_repository.list_occurrences(draft.snapshot_id)) == 1
    review_repository = RelationalCorpusReviewRepository(database_url)
    section_decisions = review_repository.list_section_decisions(draft.snapshot_id)
    assert len(section_decisions) == 1
    assert section_decisions[0].assigned_section is not None
    assert section_decisions[0].assigned_section.value == "reading"
    occurrence_decisions = occurrence_repository.list_decisions(draft.snapshot_id)
    imported = review_repository.get_import(first.import_id)
    assert imported.decision_ids == (
        section_decisions[0].decision_id,
        occurrence_decisions[0].decision_id,
    )
    rerun = run_slice3_uat.run(
        source_root=tmp_path / "corpus",
        output_root=tmp_path / "uat-after-review",
        run_id="uat-after-review",
        database_url=database_url,
    )
    metrics = rerun["metrics"]
    assert isinstance(metrics, dict)
    assert metrics["discovery_unassigned_count"] == 0
    assert metrics["exam_occurrence_candidate_count"] == 1
    assert metrics["unresolved_candidate_count"] == 0


def test_import_rejects_tampering_and_identity_mismatch_before_gate(tmp_path: Path) -> None:
    bundle_root = _bundle(tmp_path)
    database_url = f"sqlite:///{tmp_path / 'review.sqlite3'}"
    apply(database_url)
    gate = _GateRunner(bundle_root)
    service = ReviewImportService(
        review_bundle_root=bundle_root,
        database_url=database_url,
        allowed_reviewer_user_ids=frozenset({"reviewer-1"}),
        gate_runner=gate,
    )
    draft = _draft(bundle_root)
    mismatched = _context().model_copy(update={"reviewer_user_id": "reviewer-2"})
    with pytest.raises(ReviewAuthorizationError):
        service.import_draft(draft, mismatched)
    assert gate.calls == []

    first = draft.decisions[0]
    for update in (
        {"location": "tampered/source-location"},
        {"evidence_kind": "tampered_evidence_kind"},
    ):
        changed_evidence = first.evidence[0].model_copy(update=update)
        changed_decision = first.model_copy(
            update={"evidence": (changed_evidence, *first.evidence[1:])}
        )
        changed_draft = draft.model_copy(
            update={"decisions": (changed_decision, *draft.decisions[1:])}
        )
        with pytest.raises(ReviewImportError, match="review evidence does not match"):
            service.import_draft(changed_draft, _context())
    assert gate.calls == []

    candidate_manifest = bundle_root / "occurrences" / "candidate_manifest.json"
    candidate_manifest.write_bytes(candidate_manifest.read_bytes() + b" ")
    with pytest.raises(ReviewArtifactError):
        service.import_draft(draft, _context())
    assert gate.calls == []
    with create_engine(database_url).connect() as connection:
        count = connection.execute(text("SELECT COUNT(*) FROM corpus_review_imports")).scalar_one()
    assert count == 0


def test_bundle_rejects_synced_stage_run_manifest_tampering(tmp_path: Path) -> None:
    bundle_root = _bundle(tmp_path)
    stage_run_path = bundle_root / "occurrences" / "run_manifest.json"
    stage_run = json.loads(stage_run_path.read_bytes())
    stage_run["snapshot_id"] = "0" * 64
    stage_run["status"] = "tampered"
    stage_run_bytes = _json_bytes(stage_run)
    stage_run_path.write_bytes(stage_run_bytes)

    stage_artifact_path = bundle_root / "occurrences" / "artifact_manifest.json"
    stage_artifact = json.loads(stage_artifact_path.read_bytes())
    stage_artifact["files"]["run_manifest.json"] = {
        "sha256": sha256(stage_run_bytes).hexdigest(),
        "size_bytes": len(stage_run_bytes),
    }
    stage_artifact_bytes = _json_bytes(stage_artifact)
    stage_artifact_path.write_bytes(stage_artifact_bytes)

    root_artifact_path = bundle_root / "artifact_manifest.json"
    root_artifact = json.loads(root_artifact_path.read_bytes())
    root_artifact["files"]["occurrences/run_manifest.json"] = {
        "sha256": sha256(stage_run_bytes).hexdigest(),
        "size_bytes": len(stage_run_bytes),
    }
    root_artifact["files"]["occurrences/artifact_manifest.json"] = {
        "sha256": sha256(stage_artifact_bytes).hexdigest(),
        "size_bytes": len(stage_artifact_bytes),
    }
    root_artifact_bytes = _json_bytes(root_artifact)
    root_artifact_path.write_bytes(root_artifact_bytes)

    root_run_path = bundle_root / "run_manifest.json"
    root_run = json.loads(root_run_path.read_bytes())
    root_run["artifact_manifest_sha256"] = sha256(root_artifact_bytes).hexdigest()
    root_run["stages"]["occurrences"]["snapshot_id"] = "0" * 64
    root_run["stages"]["occurrences"]["status"] = "tampered"
    root_run_path.write_bytes(_json_bytes(root_run))

    with pytest.raises(ReviewArtifactError, match="stage binding|snapshot binding"):
        load_review_bundle(bundle_root)


def test_bundle_rejects_synced_stage_artifact_manifest_tampering(tmp_path: Path) -> None:
    bundle_root = _bundle(tmp_path)
    stage_artifact_path = bundle_root / "occurrences" / "artifact_manifest.json"
    stage_artifact = json.loads(stage_artifact_path.read_bytes())
    stage_artifact["snapshot_id"] = "0" * 64
    stage_artifact["complete"] = False
    stage_artifact_bytes = _json_bytes(stage_artifact)
    stage_artifact_path.write_bytes(stage_artifact_bytes)

    root_artifact_path = bundle_root / "artifact_manifest.json"
    root_artifact = json.loads(root_artifact_path.read_bytes())
    root_artifact["files"]["occurrences/artifact_manifest.json"] = {
        "sha256": sha256(stage_artifact_bytes).hexdigest(),
        "size_bytes": len(stage_artifact_bytes),
    }
    root_artifact_bytes = _json_bytes(root_artifact)
    root_artifact_path.write_bytes(root_artifact_bytes)

    root_run_path = bundle_root / "run_manifest.json"
    root_run = json.loads(root_run_path.read_bytes())
    root_run["artifact_manifest_sha256"] = sha256(root_artifact_bytes).hexdigest()
    root_run_path.write_bytes(_json_bytes(root_run))

    with pytest.raises(ReviewArtifactError, match="stage artifact binding"):
        load_review_bundle(bundle_root)


def test_changed_payload_cannot_reuse_import_idempotency_key(tmp_path: Path) -> None:
    bundle_root = _bundle(tmp_path)
    database_url = f"sqlite:///{tmp_path / 'review.sqlite3'}"
    apply(database_url)
    service = ReviewImportService(
        review_bundle_root=bundle_root,
        database_url=database_url,
        allowed_reviewer_user_ids=frozenset({"reviewer-1"}),
        gate_runner=_GateRunner(bundle_root),
    )
    service.import_draft(_draft(bundle_root), _context())

    with pytest.raises(ReviewImportConflict):
        service.import_draft(_draft(bundle_root, reason="changed review conclusion"), _context())


def test_passed_gate_keeps_exact_import_retry_replayable(tmp_path: Path) -> None:
    bundle_root = _bundle(tmp_path)
    database_url = f"sqlite:///{tmp_path / 'review.sqlite3'}"
    apply(database_url)
    passed_root = tmp_path / "passed-uat"
    passed_root.mkdir()
    gate = _PassedGateRunner(passed_root)
    service = ReviewImportService(
        review_bundle_root=bundle_root,
        database_url=database_url,
        allowed_reviewer_user_ids=frozenset({"reviewer-1"}),
        gate_runner=gate,
    )
    draft = _draft(bundle_root)

    first = service.import_draft(draft, _context())
    replay = service.import_draft(draft, _context())

    assert first.status == "gate_passed"
    assert first.imported_decision_count == 2
    assert replay.status == "gate_passed"
    assert replay.replayed_decision_count == 2
    assert len(gate.calls) == 2
