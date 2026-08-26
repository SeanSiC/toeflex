"""Derive unpublished Question Occurrences from reviewed Exam Occurrences."""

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
    DiscoveryRun,
    DiscoverySectionReviewDecision,
    ExamOccurrence,
    OccurrenceCandidateSet,
    OccurrenceReviewDecision,
    QuestionOccurrenceDerivation,
    RawDuplicateGroup,
    RelationalCorpusDiscoveryRepository,
    RelationalCorpusOccurrenceRepository,
    RelationalCorpusQuestionOccurrenceRepository,
    RelationalCorpusReviewRepository,
    RelationalCorpusSnapshotRepository,
    derive_question_occurrences,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    REPOSITORY_ROOT / ".local" / "slice3" / "inventory-real-main-review" / "snapshot.json"
)
DEFAULT_DISCOVERY = (
    REPOSITORY_ROOT / ".local" / "slice3" / "discovery-real-review" / "discovery_manifest.json"
)
DEFAULT_CANDIDATES = (
    REPOSITORY_ROOT / ".local" / "slice3" / "occurrences-real-review" / "candidate_manifest.json"
)
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "question-occurrences-review"
_BUNDLE_FILES = {
    "artifact_manifest.json",
    "occurrence_manifest.json",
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
    resolved_output = output.resolve()
    if any(part.casefold() == "sample_data" for part in resolved_output.parts):
        raise ValueError("Question Occurrence output must not be written under sample_data")
    if _is_relative_to(resolved_output, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved_output,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local Question Occurrence output must be under .local")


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
        return CorpusSnapshot.model_validate_json(path.read_bytes())
    except (OSError, TypeError, ValueError) as exc:
        raise RuntimeError(f"invalid frozen Corpus Snapshot artifact: {path}") from exc


def _load_discovery(path: Path, snapshot: CorpusSnapshot) -> DiscoveryRun:
    try:
        payload = json.loads(path.read_bytes())
        run_payload = payload["discovery_run"]
        run = DiscoveryRun.model_validate_json(json.dumps(run_payload, ensure_ascii=False))
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid broad-discovery artifact: {path}") from exc
    if run.snapshot_id != snapshot.snapshot_id:
        raise RuntimeError("broad-discovery artifact does not bind the supplied snapshot")
    return run


def _load_candidates(path: Path, snapshot: CorpusSnapshot) -> OccurrenceCandidateSet:
    try:
        payload = json.loads(path.read_bytes())
        candidate_set = OccurrenceCandidateSet.model_validate_json(
            json.dumps(payload["candidate_set"], ensure_ascii=False)
        )
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid Exam Occurrence candidate artifact: {path}") from exc
    if candidate_set.snapshot_id != snapshot.snapshot_id:
        raise RuntimeError("Exam Occurrence candidates do not bind the supplied snapshot")
    return candidate_set


def _metrics(derivation: QuestionOccurrenceDerivation) -> dict[str, int]:
    available = sum(
        feature.availability.value == "available"
        for occurrence in derivation.occurrences
        for feature in occurrence.features
    )
    missing = sum(
        feature.availability.value == "missing"
        for occurrence in derivation.occurrences
        for feature in occurrence.features
    )
    degraded = sum(
        feature.availability.value == "degraded"
        for occurrence in derivation.occurrences
        for feature in occurrence.features
    )
    return {
        "accepted_exam_occurrence_count": derivation.accepted_exam_occurrence_count,
        "question_occurrence_count": derivation.question_occurrence_count,
        "blocked_candidate_count": derivation.blocked_candidate_count,
        "blocked_finding_count": derivation.blocked_count,
        "feature_component_count": derivation.feature_component_count,
        "available_feature_count": available,
        "degraded_feature_count": degraded,
        "missing_feature_count": missing,
    }


def _write_staged_bundle(
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    derivation: QuestionOccurrenceDerivation,
    *,
    output: Path,
    duration_seconds: float,
    persisted: bool,
) -> dict[str, object]:
    occurrence_payload = {
        "artifact_schema_version": "slice3.question-occurrence-results.v1",
        "discovery_run_id": discovery_run.run_id,
        "derivation": derivation.model_dump(mode="json"),
        "snapshot_id": snapshot.snapshot_id,
    }
    review_template = {
        "artifact_schema_version": "slice3.question-occurrence-review-template.v1",
        "complete": derivation.complete,
        "decisions": [],
        "human_review_required": True,
        "message": (
            "Question Occurrences remain source-bound review-required observations. "
            "No candidate or occurrence was automatically accepted."
        ),
        "published": False,
        "review_fields": ["occurrence_id", "source_location", "features", "decision", "reason"],
        "snapshot_id": snapshot.snapshot_id,
        "blocked_finding_ids": [finding.finding_id for finding in derivation.findings],
    }
    run_manifest: dict[str, object] = {
        "artifact_schema_version": "slice3.question-occurrence-run.v1",
        "complete": derivation.complete,
        "derivation_id": derivation.derivation_id,
        "discovery_run_id": discovery_run.run_id,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": _metrics(derivation),
        "auto_accept": False,
        "persisted": persisted,
        "published": False,
        "review_required": True,
        "snapshot_id": snapshot.snapshot_id,
        "status": "complete" if derivation.complete else "blocked",
    }
    payloads = {
        "occurrence_manifest.json": _json_bytes(occurrence_payload),
        "review_template.json": _json_bytes(review_template),
        "run_manifest.json": _json_bytes(run_manifest),
    }
    for name, payload in payloads.items():
        _atomic_write(output / name, payload)
    artifact_manifest = {
        "artifact_schema_version": "slice3.question-occurrence-artifacts.v1",
        "complete": derivation.complete,
        "files": {
            name: {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
            for name, payload in payloads.items()
        },
        "published": False,
        "run_id": derivation.derivation_id,
        "snapshot_id": snapshot.snapshot_id,
    }
    _atomic_write(output / "artifact_manifest.json", _json_bytes(artifact_manifest))
    if {path.name for path in output.iterdir() if path.is_file()} != _BUNDLE_FILES:
        raise RuntimeError("staged Question Occurrence bundle contains unexpected files")
    return run_manifest


def _resolve_existing_bundle(
    output: Path,
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    derivation: QuestionOccurrenceDerivation,
    persisted: bool,
) -> dict[str, object]:
    if (
        not output.is_dir()
        or {path.name for path in output.iterdir() if path.is_file()} != _BUNDLE_FILES
    ):
        raise RuntimeError("existing Question Occurrence output is partial or contaminated")
    try:
        occurrence_bytes = (output / "occurrence_manifest.json").read_bytes()
        review_bytes = (output / "review_template.json").read_bytes()
        run_bytes = (output / "run_manifest.json").read_bytes()
        artifact_bytes = (output / "artifact_manifest.json").read_bytes()
        occurrence_manifest = json.loads(occurrence_bytes)
        review_template = json.loads(review_bytes)
        run_manifest = json.loads(run_bytes)
        artifact_manifest = json.loads(artifact_bytes)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing Question Occurrence output is invalid") from exc
    expected_occurrence = {
        "artifact_schema_version": "slice3.question-occurrence-results.v1",
        "discovery_run_id": discovery_run.run_id,
        "derivation": derivation.model_dump(mode="json"),
        "snapshot_id": snapshot.snapshot_id,
    }
    expected_metrics = _metrics(derivation)
    if (
        occurrence_manifest != expected_occurrence
        or not isinstance(review_template, dict)
        or set(review_template)
        != {
            "artifact_schema_version",
            "blocked_finding_ids",
            "complete",
            "decisions",
            "human_review_required",
            "message",
            "published",
            "review_fields",
            "snapshot_id",
        }
        or review_template.get("artifact_schema_version")
        != "slice3.question-occurrence-review-template.v1"
        or review_template.get("complete") is not derivation.complete
        or review_template.get("decisions") != []
        or review_template.get("human_review_required") is not True
        or review_template.get("published") is not False
        or review_template.get("snapshot_id") != snapshot.snapshot_id
        or review_template.get("blocked_finding_ids")
        != [finding.finding_id for finding in derivation.findings]
        or not isinstance(run_manifest, dict)
        or set(run_manifest)
        != {
            "artifact_schema_version",
            "auto_accept",
            "complete",
            "derivation_id",
            "discovery_run_id",
            "duration_seconds",
            "metrics",
            "persisted",
            "published",
            "review_required",
            "snapshot_id",
            "status",
        }
        or run_manifest.get("artifact_schema_version") != "slice3.question-occurrence-run.v1"
        or run_manifest.get("complete") is not derivation.complete
        or run_manifest.get("derivation_id") != derivation.derivation_id
        or run_manifest.get("discovery_run_id") != discovery_run.run_id
        or run_manifest.get("metrics") != expected_metrics
        or run_manifest.get("auto_accept") is not False
        or run_manifest.get("persisted") is not persisted
        or run_manifest.get("published") is not False
        or run_manifest.get("review_required") is not True
        or run_manifest.get("status") != ("complete" if derivation.complete else "blocked")
        or not isinstance(artifact_manifest, dict)
        or set(artifact_manifest)
        != {
            "artifact_schema_version",
            "complete",
            "files",
            "published",
            "run_id",
            "snapshot_id",
        }
        or artifact_manifest.get("artifact_schema_version")
        != "slice3.question-occurrence-artifacts.v1"
        or artifact_manifest.get("complete") is not derivation.complete
        or artifact_manifest.get("run_id") != derivation.derivation_id
        or artifact_manifest.get("snapshot_id") != snapshot.snapshot_id
        or artifact_manifest.get("published") is not False
    ):
        raise RuntimeError("existing Question Occurrence output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict) or set(files) != {
        "occurrence_manifest.json",
        "review_template.json",
        "run_manifest.json",
    }:
        raise RuntimeError("existing Question Occurrence artifact manifest is invalid")
    for name, payload in {
        "occurrence_manifest.json": occurrence_bytes,
        "review_template.json": review_bytes,
        "run_manifest.json": run_bytes,
    }.items():
        entry = files.get(name)
        if not isinstance(entry, dict) or entry != {
            "sha256": sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }:
            raise RuntimeError("existing Question Occurrence bundle failed integrity verification")
    return run_manifest


def publish_artifact(
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    derivation: QuestionOccurrenceDerivation,
    *,
    output: Path,
    duration_seconds: float,
    persisted: bool,
) -> dict[str, object]:
    """Atomically publish one unpublished Question Occurrence bundle."""

    if output.exists():
        return _resolve_existing_bundle(
            output,
            snapshot,
            discovery_run,
            derivation,
            persisted,
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        manifest = _write_staged_bundle(
            snapshot,
            discovery_run,
            derivation,
            output=stage,
            duration_seconds=duration_seconds,
            persisted=persisted,
        )
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(
                output,
                snapshot,
                discovery_run,
                derivation,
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
    discovery_path: Path,
    output: Path,
    candidate_path: Path | None = None,
    database_url: str | None = None,
) -> dict[str, object]:
    """Derive and optionally persist Question Occurrences without review writes."""

    _ensure_output_is_safe(output)
    started = time.monotonic()
    snapshot = _load_snapshot(snapshot_path)
    discovery_run = _load_discovery(discovery_path, snapshot)
    selected_candidate_path = candidate_path
    if selected_candidate_path is None and snapshot.source_root_label == "sample_data":
        selected_candidate_path = DEFAULT_CANDIDATES if DEFAULT_CANDIDATES.exists() else None
    candidate_set = (
        _load_candidates(selected_candidate_path, snapshot)
        if selected_candidate_path is not None
        else None
    )
    accepted: tuple[ExamOccurrence, ...] = ()
    duplicate_groups: tuple[RawDuplicateGroup, ...] = ()
    decisions: tuple[OccurrenceReviewDecision, ...] = ()
    section_decisions: tuple[DiscoverySectionReviewDecision, ...] = ()
    persisted = False
    if database_url is not None:
        RelationalCorpusSnapshotRepository(database_url).store_snapshot(snapshot)
        RelationalCorpusDiscoveryRepository(database_url).store_run(snapshot, discovery_run)
        occurrence_repository = RelationalCorpusOccurrenceRepository(database_url)
        accepted = occurrence_repository.list_occurrences(snapshot.snapshot_id)
        duplicate_groups = occurrence_repository.list_raw_duplicate_groups(snapshot.snapshot_id)
        decisions = occurrence_repository.list_decisions(snapshot.snapshot_id)
        section_decisions = RelationalCorpusReviewRepository(database_url).list_section_decisions(
            snapshot.snapshot_id,
            discovery_run.run_id,
        )
    derivation = derive_question_occurrences(
        snapshot,
        discovery_run,
        accepted_exam_occurrences=accepted,
        accepted_raw_duplicate_groups=duplicate_groups,
        review_decisions=decisions,
        section_review_decisions=section_decisions,
        candidate_set=candidate_set,
    )
    if database_url is not None:
        RelationalCorpusQuestionOccurrenceRepository(database_url).store_derivation(
            snapshot,
            discovery_run,
            derivation,
        )
        persisted = True
    return publish_artifact(
        snapshot,
        discovery_run,
        derivation,
        output=output,
        duration_seconds=time.monotonic() - started,
        persisted=persisted,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-question-occurrences")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--discovery", type=Path, default=DEFAULT_DISCOVERY)
    parser.add_argument(
        "--candidates",
        type=Path,
        help="optional S3-02 candidate artifact; unreviewed candidates remain blocked",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--database-url", help="optional pre-migrated relational database URL")
    args = parser.parse_args(argv)
    manifest = run(
        snapshot_path=args.snapshot,
        discovery_path=args.discovery,
        candidate_path=args.candidates,
        output=args.output,
        database_url=args.database_url,
    )
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
