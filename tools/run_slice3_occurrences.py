"""Generate review-required Slice-3 occurrence candidate artifacts."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import time
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path

from toeflex_cloud.corpus_intelligence import (
    CorpusSnapshot,
    OccurrenceCandidateSet,
    OccurrenceReviewDecision,
    SQLAlchemyCorpusOccurrenceRepository,
    SQLAlchemyCorpusSnapshotRepository,
    generate_occurrence_candidates,
    review_metrics,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    REPOSITORY_ROOT / ".local" / "slice3" / "inventory-real-main-review" / "snapshot.json"
)
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "occurrences-review"
_BUNDLE_FILES = {
    "artifact_manifest.json",
    "candidate_manifest.json",
    "review_template.json",
    "run_manifest.json",
}


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _ensure_output_is_safe(output: Path) -> None:
    """Reject source-like and tracked repository destinations."""

    resolved_output = output.resolve()
    if any(part.casefold() == "sample_data" for part in resolved_output.parts):
        raise ValueError("occurrence output must not be written under sample_data")
    if _is_relative_to(resolved_output, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved_output,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local occurrence output must be under .local")


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"


def _load_snapshot(path: Path) -> CorpusSnapshot:
    try:
        payload = path.read_bytes()
        return CorpusSnapshot.model_validate_json(payload)
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError(f"invalid frozen Corpus Snapshot artifact: {path}") from exc


def _write_staged_bundle(
    snapshot: CorpusSnapshot,
    *,
    candidate_set: OccurrenceCandidateSet,
    decisions: tuple[OccurrenceReviewDecision, ...],
    output: Path,
    duration_seconds: float,
    persisted: bool,
) -> dict[str, object]:
    candidate_payload = candidate_set.model_dump(mode="json")
    metrics = review_metrics(candidate_set, decisions)
    candidate_manifest = {
        "artifact_schema_version": "slice3.occurrence-candidates.v1",
        "complete": True,
        "candidate_set": candidate_payload,
        "snapshot_id": snapshot.snapshot_id,
    }
    review_template = {
        "artifact_schema_version": "slice3.occurrence-review-template.v1",
        "complete": True,
        "decision_fields": [
            "decision_id",
            "snapshot_id",
            "subject_type",
            "candidate_id",
            "decision",
            "reviewer_user_id",
            "trace_id",
            "idempotency_key",
            "occurred_at",
            "evidence",
            "reason",
        ],
        "decisions": [decision.model_dump(mode="json") for decision in decisions],
        "human_review_required": True,
        "message": (
            "Candidates are deterministic proposals only. Recorded decisions are audited "
            "human inputs; no candidate is automatically accepted."
        ),
        "snapshot_id": snapshot.snapshot_id,
    }
    run_manifest: dict[str, object] = {
        "artifact_schema_version": "slice3.occurrence-run.v1",
        "complete": True,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": {
            **metrics,
            "exam_occurrence_candidate_count": len(candidate_set.exam_occurrence_candidates),
            "raw_duplicate_candidate_count": len(candidate_set.raw_duplicate_candidates),
        },
        "persisted": persisted,
        "real_candidates_reviewed": bool(decisions),
        "review_required": bool(metrics["unresolved_count"] or metrics["ambiguous_count"]),
        "run_id": snapshot.snapshot_id,
        "snapshot_id": snapshot.snapshot_id,
        "status": "passed",
    }

    payloads = {
        "candidate_manifest.json": _json_bytes(candidate_manifest),
        "review_template.json": _json_bytes(review_template),
        "run_manifest.json": _json_bytes(run_manifest),
    }
    for name, payload in payloads.items():
        _atomic_write(output / name, payload)
    artifact_manifest = {
        "artifact_schema_version": "slice3.occurrence-artifacts.v1",
        "complete": True,
        "files": {
            name: {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
            for name, payload in payloads.items()
        },
        "snapshot_id": snapshot.snapshot_id,
    }
    _atomic_write(output / "artifact_manifest.json", _json_bytes(artifact_manifest))
    actual = {path.name for path in output.iterdir() if path.is_file()}
    if actual != _BUNDLE_FILES:
        raise RuntimeError("staged Slice 3 occurrence bundle contains unexpected files")
    return run_manifest


def _resolve_existing_bundle(
    output: Path,
    snapshot_id: str,
    candidate_set: OccurrenceCandidateSet,
    decisions: tuple[OccurrenceReviewDecision, ...],
    persisted: bool,
) -> dict[str, object]:
    """Accept only a complete, byte-integrity-checked idempotent replay."""

    if (
        not output.is_dir()
        or {path.name for path in output.iterdir() if path.is_file()} != _BUNDLE_FILES
    ):
        raise RuntimeError("existing Slice 3 occurrence output is partial or contaminated")
    try:
        run_bytes = (output / "run_manifest.json").read_bytes()
        candidate_bytes = (output / "candidate_manifest.json").read_bytes()
        review_bytes = (output / "review_template.json").read_bytes()
        artifact_manifest = json.loads((output / "artifact_manifest.json").read_bytes())
        run_manifest = json.loads(run_bytes)
        candidate_manifest = json.loads(candidate_bytes)
        review_template = json.loads(review_bytes)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing Slice 3 occurrence output is invalid") from exc
    if (
        not isinstance(run_manifest, dict)
        or run_manifest.get("complete") is not True
        or run_manifest.get("status") != "passed"
        or run_manifest.get("snapshot_id") != snapshot_id
        or run_manifest.get("persisted") is not persisted
        or run_manifest.get("real_candidates_reviewed") is not bool(decisions)
        or not isinstance(candidate_manifest, dict)
        or candidate_manifest.get("complete") is not True
        or candidate_manifest.get("snapshot_id") != snapshot_id
        or candidate_manifest.get("candidate_set") != candidate_set.model_dump(mode="json")
        or not isinstance(review_template, dict)
        or review_template.get("complete") is not True
        or review_template.get("snapshot_id") != snapshot_id
        or review_template.get("decisions")
        != [decision.model_dump(mode="json") for decision in decisions]
        or not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("complete") is not True
        or artifact_manifest.get("snapshot_id") != snapshot_id
    ):
        raise RuntimeError("existing Slice 3 occurrence output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict):
        raise RuntimeError("existing Slice 3 occurrence artifact manifest is invalid")
    for name, payload in {
        "candidate_manifest.json": candidate_bytes,
        "review_template.json": review_bytes,
        "run_manifest.json": run_bytes,
    }.items():
        entry = files.get(name)
        if not isinstance(entry, dict) or entry != {
            "sha256": sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }:
            raise RuntimeError("existing Slice 3 occurrence bundle failed integrity verification")
    return run_manifest


def publish_artifact(
    snapshot: CorpusSnapshot,
    candidate_set: OccurrenceCandidateSet,
    *,
    decisions: tuple[OccurrenceReviewDecision, ...] = (),
    output: Path,
    duration_seconds: float,
    persisted: bool,
) -> dict[str, object]:
    """Publish a complete candidate/review bundle using one directory rename."""

    if output.exists():
        return _resolve_existing_bundle(
            output,
            snapshot.snapshot_id,
            candidate_set,
            decisions,
            persisted,
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        manifest = _write_staged_bundle(
            snapshot,
            candidate_set=candidate_set,
            decisions=decisions,
            output=stage,
            duration_seconds=duration_seconds,
            persisted=persisted,
        )
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(
                output,
                snapshot.snapshot_id,
                candidate_set,
                decisions,
                persisted,
            )
        stage = Path()
        return manifest
    finally:
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def run(
    *,
    snapshot_path: Path,
    output: Path,
    database_url: str | None = None,
) -> dict[str, object]:
    """Generate and optionally persist candidates from one frozen artifact."""

    _ensure_output_is_safe(output)
    started = time.monotonic()
    snapshot = _load_snapshot(snapshot_path)
    candidate_set = generate_occurrence_candidates(snapshot)
    decisions: tuple[OccurrenceReviewDecision, ...] = ()
    persisted = False
    if database_url is not None:
        SQLAlchemyCorpusSnapshotRepository(database_url).store_snapshot(snapshot)
        repository = SQLAlchemyCorpusOccurrenceRepository(database_url)
        repository.store_candidate_set(
            snapshot,
            candidate_set,
        )
        decisions = repository.list_decisions(snapshot.snapshot_id)
        persisted = True
    return publish_artifact(
        snapshot,
        candidate_set,
        decisions=decisions,
        output=output,
        duration_seconds=time.monotonic() - started,
        persisted=persisted,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-occurrences")
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=DEFAULT_SNAPSHOT,
        help="frozen Corpus Snapshot artifact produced by S3-01",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="ignored/local directory for atomic review artifacts",
    )
    parser.add_argument(
        "--database-url",
        help="optional pre-migrated relational database URL for idempotent persistence",
    )
    args = parser.parse_args(argv)
    manifest = run(
        snapshot_path=args.snapshot,
        output=args.output,
        database_url=args.database_url,
    )
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
