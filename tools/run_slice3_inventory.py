"""Freeze and publish a read-only Slice-3 corpus inventory artifact."""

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
    SQLAlchemyCorpusSnapshotRepository,
    freeze_corpus,
    verify_snapshot,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "inventory"


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _ensure_output_is_safe(root: Path, output: Path) -> None:
    resolved_root = root.resolve()
    resolved_output = output.resolve()
    if _is_relative_to(resolved_output, resolved_root):
        raise ValueError("inventory output must not be inside the read-only source root")
    if any(part.casefold() == "sample_data" for part in resolved_output.parts):
        raise ValueError("inventory output must not be written under sample_data")
    if _is_relative_to(resolved_output, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved_output,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local inventory output must be under .local")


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


def publish_artifact(
    snapshot: CorpusSnapshot,
    *,
    output: Path,
    duration_seconds: float,
    persisted: bool,
    source_verified: bool,
) -> dict[str, object]:
    """Publish a complete self-describing bundle with one directory rename."""

    if output.exists():
        return _resolve_existing_bundle(output, snapshot.snapshot_id)

    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        manifest = _write_staged_bundle(
            snapshot,
            output=stage,
            duration_seconds=duration_seconds,
            persisted=persisted,
            source_verified=source_verified,
        )
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(output, snapshot.snapshot_id)
        stage = Path()
        return manifest
    finally:
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def _write_staged_bundle(
    snapshot: CorpusSnapshot,
    *,
    output: Path,
    duration_seconds: float,
    persisted: bool,
    source_verified: bool,
) -> dict[str, object]:
    """Write and validate one hidden staging directory before publication."""

    snapshot_path = output / "snapshot.json"
    snapshot_bytes = _json_bytes(snapshot.artifact_payload())
    _atomic_write(snapshot_path, snapshot_bytes)

    run_manifest: dict[str, object] = {
        "artifact_schema_version": "slice3.inventory-run.v1",
        "complete": True,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": {
            "asset_count": len(snapshot.assets),
            "finding_count": len(snapshot.findings),
            "counts_by_media_type": snapshot.count_by_media_type(),
            "counts_by_status": snapshot.count_by_status(),
            "package_count": len(snapshot.packages),
        },
        "persisted": persisted,
        "run_id": snapshot.snapshot_id,
        "snapshot_id": snapshot.snapshot_id,
        "source_verified": source_verified,
        "source_root_label": snapshot.source_root_label,
        "status": "passed",
    }
    run_path = output / "run_manifest.json"
    run_bytes = _json_bytes(run_manifest)
    _atomic_write(run_path, run_bytes)

    artifact_manifest = {
        "artifact_schema_version": "slice3.inventory-artifacts.v1",
        "complete": True,
        "files": {
            "run_manifest.json": {
                "sha256": sha256(run_bytes).hexdigest(),
                "size_bytes": len(run_bytes),
            },
            "snapshot.json": {
                "sha256": sha256(snapshot_bytes).hexdigest(),
                "size_bytes": len(snapshot_bytes),
            },
        },
        "snapshot_id": snapshot.snapshot_id,
    }
    _atomic_write(output / "artifact_manifest.json", _json_bytes(artifact_manifest))
    expected = {"artifact_manifest.json", "run_manifest.json", "snapshot.json"}
    actual = {path.name for path in output.iterdir() if path.is_file()}
    if actual != expected:
        raise RuntimeError("staged Slice 3 inventory bundle contains unexpected files")
    return run_manifest


def _resolve_existing_bundle(output: Path, snapshot_id: str) -> dict[str, object]:
    """Accept an exact complete replay and reject partial or divergent output."""

    expected = {"artifact_manifest.json", "run_manifest.json", "snapshot.json"}
    if (
        not output.is_dir()
        or {path.name for path in output.iterdir() if path.is_file()} != expected
    ):
        raise RuntimeError("existing Slice 3 inventory output is partial or contaminated")
    try:
        run_bytes = (output / "run_manifest.json").read_bytes()
        snapshot_bytes = (output / "snapshot.json").read_bytes()
        run_manifest = json.loads(run_bytes)
        artifact_manifest = json.loads((output / "artifact_manifest.json").read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing Slice 3 inventory output is invalid") from exc
    if (
        not isinstance(run_manifest, dict)
        or run_manifest.get("complete") is not True
        or run_manifest.get("status") != "passed"
        or run_manifest.get("snapshot_id") != snapshot_id
        or not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("complete") is not True
        or artifact_manifest.get("snapshot_id") != snapshot_id
    ):
        raise RuntimeError("existing Slice 3 inventory output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict):
        raise RuntimeError("existing Slice 3 inventory artifact manifest is invalid")
    for name, payload in {
        "run_manifest.json": run_bytes,
        "snapshot.json": snapshot_bytes,
    }.items():
        entry = files.get(name)
        if not isinstance(entry, dict) or entry != {
            "sha256": sha256(payload).hexdigest(),
            "size_bytes": len(payload),
        }:
            raise RuntimeError("existing Slice 3 inventory bundle failed integrity verification")
    return run_manifest


def run(
    *,
    root: Path,
    output: Path,
    database_url: str | None = None,
    verify: bool = False,
) -> dict[str, object]:
    """Build, optionally persist, and atomically publish one inventory run."""

    _ensure_output_is_safe(root, output)
    started = time.monotonic()
    snapshot = freeze_corpus(root)
    source_verified = False
    if verify:
        verify_snapshot(snapshot, root)
        source_verified = True
    persisted = False
    if database_url is not None:
        SQLAlchemyCorpusSnapshotRepository(database_url).store_snapshot(snapshot)
        persisted = True
    return publish_artifact(
        snapshot,
        output=output,
        duration_seconds=time.monotonic() - started,
        persisted=persisted,
        source_verified=source_verified,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-inventory")
    parser.add_argument(
        "--root",
        type=Path,
        default=REPOSITORY_ROOT / "sample_data",
        help="read-only source corpus root",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="ignored/local directory for atomic run artifacts",
    )
    parser.add_argument(
        "--database-url",
        help="optional pre-migrated relational database URL for idempotent persistence",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="verify the source root again against the just-frozen snapshot",
    )
    args = parser.parse_args(argv)
    manifest = run(
        root=args.root,
        output=args.output,
        database_url=args.database_url,
        verify=args.verify,
    )
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
