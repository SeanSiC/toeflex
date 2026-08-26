"""Run unpublished coarse discovery from a frozen Corpus Snapshot artifact."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import time
from collections import Counter
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from toeflex_cloud.corpus_intelligence import (
    CorpusSnapshot,
    DiscoveryRun,
    DiscoverySectionReviewDecision,
    RelationalCorpusDiscoveryRepository,
    RelationalCorpusReviewRepository,
    RelationalCorpusSnapshotRepository,
    discover_snapshot,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    REPOSITORY_ROOT / ".local" / "slice3" / "inventory-real-main-review" / "snapshot.json"
)
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "discovery-review"
_BUNDLE_FILES = {
    "artifact_manifest.json",
    "discovery_manifest.json",
    "review_template.json",
    "run_manifest.json",
}


class _ReviewState(TypedDict):
    unresolved_asset_paths: list[str]
    blocking_finding_ids: list[str]
    counts_by_section: dict[str, int]


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _ensure_output_is_safe(output: Path, root: Path | None = None) -> None:
    resolved_output = output.resolve()
    if root is not None and _is_relative_to(resolved_output, root.resolve()):
        raise ValueError("discovery output must not be inside the read-only source root")
    if any(part.casefold() == "sample_data" for part in resolved_output.parts):
        raise ValueError("discovery output must not be written under sample_data")
    if _is_relative_to(resolved_output, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved_output,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local discovery output must be under .local")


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


def _review_state(
    run: DiscoveryRun,
    decisions: tuple[DiscoverySectionReviewDecision, ...],
) -> _ReviewState:
    """Project append-only human decisions without mutating frozen discovery."""

    by_path = {item.relative_path: item for item in decisions}
    unresolved = [
        result.relative_path
        for result in run.results
        if result.assignment_status.value != "proposed"
        and (result.relative_path not in by_path or by_path[result.relative_path].is_ambiguous)
    ]
    resolved_paths = {item.relative_path for item in decisions if not item.is_ambiguous}
    blocking = [
        finding.finding_id
        for finding in run.findings
        if finding.severity.value == "blocking"
        and not (
            finding.relative_path in resolved_paths
            and finding.code.value in {"unassigned_section", "conflicting_section"}
        )
    ]
    counts = Counter(
        effective_section.value
        for result in run.results
        if (
            effective_section := (
                by_path[result.relative_path].assigned_section
                if result.relative_path in by_path
                else result.assigned_section
            )
        )
        is not None
    )
    return _ReviewState(
        unresolved_asset_paths=unresolved,
        blocking_finding_ids=blocking,
        counts_by_section=dict(sorted(counts.items())),
    )


def _write_staged_bundle(
    snapshot: CorpusSnapshot,
    run: DiscoveryRun,
    *,
    output: Path,
    duration_seconds: float,
    persisted: bool,
    section_decisions: tuple[DiscoverySectionReviewDecision, ...],
) -> dict[str, object]:
    review_state = _review_state(run, section_decisions)
    discovery_payload = {
        "artifact_schema_version": "slice3.discovery-results.v1",
        "discovery_run": run.model_dump(mode="json"),
        "snapshot_id": snapshot.snapshot_id,
    }
    review_template = {
        "artifact_schema_version": "slice3.discovery-review-template.v1",
        "complete": run.complete,
        "decisions": [item.model_dump(mode="json") for item in section_decisions],
        "human_review_required": True,
        "message": (
            "Broad discovery is unpublished coarse evidence only. Section proposals, "
            "boundaries, and blocking findings require explicit human review."
        ),
        "review_fields": ["relative_path", "assignment_status", "evidence", "decision", "reason"],
        "snapshot_id": snapshot.snapshot_id,
        "unresolved_asset_paths": review_state["unresolved_asset_paths"],
        "blocking_finding_ids": review_state["blocking_finding_ids"],
    }
    run_manifest: dict[str, object] = {
        "artifact_schema_version": "slice3.discovery-run.v1",
        "complete": run.complete,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": {
            "eligible_asset_count": run.eligible_asset_count,
            "processed_asset_count": run.processed_asset_count,
            "result_count": len(run.results),
            "finding_count": len(run.findings),
            "blocking_finding_count": len(review_state["blocking_finding_ids"]),
            "unassigned_count": len(review_state["unresolved_asset_paths"]),
            "counts_by_status": run.counts_by_status,
            "counts_by_section": review_state["counts_by_section"],
        },
        "persisted": persisted,
        "published": False,
        "review_required": True,
        "run_id": run.run_id,
        "snapshot_id": snapshot.snapshot_id,
        "source_root_label": snapshot.source_root_label,
        "status": run.status.value,
    }
    payloads = {
        "discovery_manifest.json": _json_bytes(discovery_payload),
        "review_template.json": _json_bytes(review_template),
        "run_manifest.json": _json_bytes(run_manifest),
    }
    for name, payload in payloads.items():
        _atomic_write(output / name, payload)
    artifact_manifest = {
        "artifact_schema_version": "slice3.discovery-artifacts.v1",
        "complete": run.complete,
        "files": {
            name: {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
            for name, payload in payloads.items()
        },
        "published": False,
        "run_id": run.run_id,
        "snapshot_id": snapshot.snapshot_id,
    }
    _atomic_write(output / "artifact_manifest.json", _json_bytes(artifact_manifest))
    actual = {path.name for path in output.iterdir() if path.is_file()}
    if actual != _BUNDLE_FILES:
        raise RuntimeError("staged Slice 3 discovery bundle contains unexpected files")
    return run_manifest


def _resolve_existing_bundle(
    output: Path,
    snapshot: CorpusSnapshot,
    run: DiscoveryRun,
    persisted: bool,
    section_decisions: tuple[DiscoverySectionReviewDecision, ...],
) -> dict[str, object]:
    if (
        not output.is_dir()
        or {path.name for path in output.iterdir() if path.is_file()} != _BUNDLE_FILES
    ):
        raise RuntimeError("existing Slice 3 discovery output is partial or contaminated")
    try:
        discovery_bytes = (output / "discovery_manifest.json").read_bytes()
        review_bytes = (output / "review_template.json").read_bytes()
        run_bytes = (output / "run_manifest.json").read_bytes()
        artifact_bytes = (output / "artifact_manifest.json").read_bytes()
        discovery_manifest = json.loads(discovery_bytes)
        review_template = json.loads(review_bytes)
        run_manifest = json.loads(run_bytes)
        artifact_manifest = json.loads(artifact_bytes)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing Slice 3 discovery output is invalid") from exc
    expected_discovery = {
        "artifact_schema_version": "slice3.discovery-results.v1",
        "discovery_run": run.model_dump(mode="json"),
        "snapshot_id": snapshot.snapshot_id,
    }
    review_state = _review_state(run, section_decisions)
    expected_unresolved = review_state["unresolved_asset_paths"]
    expected_blocking = review_state["blocking_finding_ids"]
    expected_metrics = {
        "eligible_asset_count": run.eligible_asset_count,
        "processed_asset_count": run.processed_asset_count,
        "result_count": len(run.results),
        "finding_count": len(run.findings),
        "blocking_finding_count": len(expected_blocking),
        "unassigned_count": len(expected_unresolved),
        "counts_by_status": run.counts_by_status,
        "counts_by_section": review_state["counts_by_section"],
    }
    if (
        discovery_manifest != expected_discovery
        or not isinstance(review_template, dict)
        or review_template.get("artifact_schema_version") != "slice3.discovery-review-template.v1"
        or review_template.get("decisions")
        != [item.model_dump(mode="json") for item in section_decisions]
        or review_template.get("complete") is not run.complete
        or review_template.get("human_review_required") is not True
        or review_template.get("review_fields")
        != ["relative_path", "assignment_status", "evidence", "decision", "reason"]
        or review_template.get("snapshot_id") != snapshot.snapshot_id
        or review_template.get("unresolved_asset_paths") != expected_unresolved
        or review_template.get("blocking_finding_ids") != expected_blocking
        or not isinstance(run_manifest, dict)
        or run_manifest.get("artifact_schema_version") != "slice3.discovery-run.v1"
        or run_manifest.get("complete") is not run.complete
        or run_manifest.get("status") != run.status.value
        or run_manifest.get("review_required") is not True
        or run_manifest.get("run_id") != run.run_id
        or run_manifest.get("snapshot_id") != snapshot.snapshot_id
        or run_manifest.get("source_root_label") != snapshot.source_root_label
        or run_manifest.get("metrics") != expected_metrics
        or run_manifest.get("persisted") is not persisted
        or run_manifest.get("published") is not False
        or not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("artifact_schema_version") != "slice3.discovery-artifacts.v1"
        or artifact_manifest.get("complete") is not run.complete
        or artifact_manifest.get("run_id") != run.run_id
        or artifact_manifest.get("snapshot_id") != snapshot.snapshot_id
        or artifact_manifest.get("published") is not False
    ):
        raise RuntimeError("existing Slice 3 discovery output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict) or set(files) != {
        "discovery_manifest.json",
        "review_template.json",
        "run_manifest.json",
    }:
        raise RuntimeError("existing Slice 3 discovery artifact manifest is invalid")
    for name, payload in {
        "discovery_manifest.json": discovery_bytes,
        "review_template.json": review_bytes,
        "run_manifest.json": run_bytes,
    }.items():
        entry = files.get(name)
        if not isinstance(entry, dict) or entry != {
            "sha256": sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }:
            raise RuntimeError("existing Slice 3 discovery bundle failed integrity verification")
    return run_manifest


def publish_artifact(
    snapshot: CorpusSnapshot,
    run: DiscoveryRun,
    *,
    output: Path,
    duration_seconds: float,
    persisted: bool,
    section_decisions: tuple[DiscoverySectionReviewDecision, ...] = (),
) -> dict[str, object]:
    """Atomically publish one complete, unpublished discovery bundle."""

    if output.exists():
        return _resolve_existing_bundle(output, snapshot, run, persisted, section_decisions)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        manifest = _write_staged_bundle(
            snapshot,
            run,
            output=stage,
            duration_seconds=duration_seconds,
            persisted=persisted,
            section_decisions=section_decisions,
        )
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(
                output,
                snapshot,
                run,
                persisted,
                section_decisions,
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
    root: Path | None = None,
    database_url: str | None = None,
) -> dict[str, object]:
    """Generate and optionally persist coarse discovery from a frozen artifact."""

    snapshot = _load_snapshot(snapshot_path)
    resolved_root = root.expanduser().resolve() if root is not None else None
    if resolved_root is None:
        candidate = REPOSITORY_ROOT / snapshot.source_root_label
        if snapshot.source_root_label == "sample_data" and candidate.is_dir():
            resolved_root = candidate
    _ensure_output_is_safe(output, resolved_root)
    started = time.monotonic()
    discovery_run = discover_snapshot(snapshot, root=resolved_root)
    persisted = False
    section_decisions: tuple[DiscoverySectionReviewDecision, ...] = ()
    if database_url is not None:
        RelationalCorpusSnapshotRepository(database_url).store_snapshot(snapshot)
        RelationalCorpusDiscoveryRepository(database_url).store_run(snapshot, discovery_run)
        section_decisions = RelationalCorpusReviewRepository(database_url).list_section_decisions(
            snapshot.snapshot_id,
            discovery_run.run_id,
        )
        persisted = True
    return publish_artifact(
        snapshot,
        discovery_run,
        output=output,
        duration_seconds=time.monotonic() - started,
        persisted=persisted,
        section_decisions=section_decisions,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-discovery")
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=DEFAULT_SNAPSHOT,
        help="frozen Corpus Snapshot artifact produced by S3-01",
    )
    parser.add_argument(
        "--root",
        type=Path,
        help="optional read-only source root for low-cost extraction",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="ignored/local directory for atomic discovery artifacts",
    )
    parser.add_argument(
        "--database-url",
        help="optional pre-migrated relational database URL for idempotent persistence",
    )
    args = parser.parse_args(argv)
    manifest = run(
        snapshot_path=args.snapshot,
        root=args.root,
        output=args.output,
        database_url=args.database_url,
    )
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
