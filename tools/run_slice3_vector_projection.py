"""Build an unpublished, rebuildable vector projection from Question Occurrences."""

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
from typing import cast

from toeflex_cloud.corpus_intelligence import (
    ContentScopeKind,
    ProjectionAccessMode,
    ProjectionScope,
    QuestionOccurrenceDerivation,
    QuestionOccurrenceStatus,
    VectorProjection,
    VectorProjectionAccessContext,
    VectorProjectionRebuildResult,
    VectorProjectionRecord,
    generate_projection_input,
)
from toeflex_cloud.corpus_intelligence.domain import CorpusSnapshot

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    REPOSITORY_ROOT / ".local" / "slice3" / "inventory-real-main-review" / "snapshot.json"
)
DEFAULT_OCCURRENCE = (
    REPOSITORY_ROOT
    / ".local"
    / "slice3"
    / "question-occurrences-real-main-review"
    / "occurrence_manifest.json"
)
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "vector-projection-review"
_BUNDLE_FILES = {
    "artifact_manifest.json",
    "projection_manifest.json",
    "records.json",
    "run_manifest.json",
}


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _ensure_output_is_safe(output: Path) -> None:
    resolved = output.resolve()
    if any(part.casefold() == "sample_data" for part in resolved.parts):
        raise ValueError("vector projection output must not be written under sample_data")
    if _is_relative_to(resolved, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved, (REPOSITORY_ROOT / ".local").resolve()
    ):
        raise ValueError("repository-local vector projection output must be under .local")


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"


def _has_exact_bundle_entries(path: Path) -> bool:
    entries = tuple(path.iterdir())
    return {entry.name for entry in entries} == _BUNDLE_FILES and all(
        entry.is_file() for entry in entries
    )


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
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


def _load_snapshot(path: Path) -> CorpusSnapshot:
    try:
        return CorpusSnapshot.model_validate_json(path.read_bytes())
    except (OSError, TypeError, ValueError) as exc:
        raise RuntimeError(f"invalid frozen Corpus Snapshot artifact: {path}") from exc


def _load_derivation(path: Path, snapshot: CorpusSnapshot) -> QuestionOccurrenceDerivation:
    try:
        payload = json.loads(path.read_bytes())
        derivation = QuestionOccurrenceDerivation.model_validate_json(
            json.dumps(payload["derivation"], ensure_ascii=False)
        )
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid Question Occurrence artifact: {path}") from exc
    expected_id = QuestionOccurrenceDerivation.create(
        snapshot_id=derivation.snapshot_id,
        discovery_run_id=derivation.discovery_run_id,
        derivation_version=derivation.derivation_version,
        accepted_exam_occurrence_count=derivation.accepted_exam_occurrence_count,
        blocked_candidate_count=derivation.blocked_candidate_count,
        occurrences=derivation.occurrences,
        findings=derivation.findings,
    ).derivation_id
    if derivation.snapshot_id != snapshot.snapshot_id or derivation.derivation_id != expected_id:
        raise RuntimeError("Question Occurrence artifact does not bind its frozen snapshot")
    return derivation


def _parse_scope(value: str | None) -> ProjectionScope | None:
    if value is None:
        return None
    if value == "public":
        return ProjectionScope(kind=ContentScopeKind.PUBLIC)
    prefix = "institution:"
    if value.startswith(prefix) and value.removeprefix(prefix):
        return ProjectionScope(
            kind=ContentScopeKind.INSTITUTION_PRIVATE,
            institution_id=value.removeprefix(prefix),
        )
    raise ValueError("vector projection scope must be public or institution:<id>")


def _metrics(
    derivation: QuestionOccurrenceDerivation,
    projection_record_count: int,
    missing_feature_count: int,
) -> dict[str, int]:
    return {
        "canonical_occurrence_count": len(derivation.occurrences),
        "projection_record_count": projection_record_count,
        "blocker_count": len(derivation.findings),
        "missing_feature_count": missing_feature_count,
    }


def _bundle_payloads(
    derivation: QuestionOccurrenceDerivation,
    *,
    scope: ProjectionScope | None,
    result: VectorProjectionRebuildResult,
    records: tuple[VectorProjectionRecord, ...],
    duration_seconds: float,
) -> dict[str, bytes]:
    result_payload = result.model_dump(mode="json")
    record_payloads = [record.model_dump(mode="json") for record in records]
    metrics = _metrics(
        derivation,
        int(result_payload["projection_record_count"]),
        int(result_payload["missing_feature_count"]),
    )
    projection_manifest = {
        "artifact_schema_version": "slice3.vector-projection.v1",
        "blockers": [finding.model_dump(mode="json") for finding in derivation.findings],
        "complete": not derivation.findings and result_payload["status"] != "dropped",
        "derivation_id": derivation.derivation_id,
        "discovery_run_id": derivation.discovery_run_id,
        "metrics": metrics,
        "projection": result_payload,
        "published": False,
        "scope": scope.model_dump(mode="json") if scope is not None else None,
        "snapshot_id": derivation.snapshot_id,
    }
    records_payload = {
        "artifact_schema_version": "slice3.vector-projection-records.v1",
        "derivation_id": derivation.derivation_id,
        "records": record_payloads,
        "snapshot_id": derivation.snapshot_id,
    }
    run_manifest = {
        "artifact_schema_version": "slice3.vector-projection-run.v1",
        "blocker_count": len(derivation.findings),
        "canonical_occurrence_count": len(derivation.occurrences),
        "complete": not derivation.findings and result_payload["status"] != "dropped",
        "derivation_id": derivation.derivation_id,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": metrics,
        "projected": True,
        "published": False,
        "projection_record_count": int(result_payload["projection_record_count"]),
        "review_required": bool(derivation.findings)
        or any(
            occurrence.status is QuestionOccurrenceStatus.REVIEW_REQUIRED
            for occurrence in derivation.occurrences
        ),
        "snapshot_id": derivation.snapshot_id,
        "status": result_payload["status"],
    }
    return {
        "projection_manifest.json": _json_bytes(projection_manifest),
        "records.json": _json_bytes(records_payload),
        "run_manifest.json": _json_bytes(run_manifest),
    }


def _resolve_existing_bundle(
    output: Path,
    payloads: dict[str, bytes],
    *,
    derivation: QuestionOccurrenceDerivation,
) -> dict[str, object]:
    if not output.is_dir() or not _has_exact_bundle_entries(output):
        raise RuntimeError("existing vector projection output is partial or contaminated")
    try:
        run_manifest = json.loads((output / "run_manifest.json").read_bytes())
        artifact_manifest = json.loads((output / "artifact_manifest.json").read_bytes())
        projection_manifest = json.loads((output / "projection_manifest.json").read_bytes())
        stored_payloads = {name: (output / name).read_bytes() for name in payloads}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing vector projection output is invalid") from exc
    expected_run = json.loads(payloads["run_manifest.json"])
    expected_projection = json.loads(payloads["projection_manifest.json"])
    stored_run_for_compare = dict(run_manifest) if isinstance(run_manifest, dict) else {}
    expected_run_for_compare = dict(expected_run)
    stored_run_for_compare.pop("duration_seconds", None)
    expected_run_for_compare.pop("duration_seconds", None)
    if (
        stored_run_for_compare != expected_run_for_compare
        or projection_manifest != expected_projection
        or not isinstance(artifact_manifest, dict)
        or set(artifact_manifest) != {"artifact_schema_version", "files", "published", "run_id"}
        or artifact_manifest.get("artifact_schema_version")
        != "slice3.vector-projection-artifacts.v1"
        or artifact_manifest.get("published") is not False
        or artifact_manifest.get("run_id") != derivation.derivation_id
    ):
        raise RuntimeError("existing vector projection output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(payloads):
        raise RuntimeError("existing vector projection artifact manifest is invalid")
    for name in payloads:
        entry = files.get(name)
        stored_payload = stored_payloads[name]
        if entry != {
            "sha256": sha256(stored_payload).hexdigest(),
            "size_bytes": len(stored_payload),
        }:
            raise RuntimeError("existing vector projection bundle failed integrity verification")
    return cast(dict[str, object], run_manifest)


def _publish(
    output: Path,
    payloads: dict[str, bytes],
    *,
    derivation: QuestionOccurrenceDerivation,
) -> dict[str, object]:
    if output.exists():
        return _resolve_existing_bundle(output, payloads, derivation=derivation)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        for name, payload in payloads.items():
            _atomic_write(stage / name, payload)
        artifact_manifest = {
            "artifact_schema_version": "slice3.vector-projection-artifacts.v1",
            "files": {
                name: {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
                for name, payload in payloads.items()
            },
            "published": False,
            "run_id": derivation.derivation_id,
        }
        _atomic_write(stage / "artifact_manifest.json", _json_bytes(artifact_manifest))
        if not _has_exact_bundle_entries(stage):
            raise RuntimeError("staged vector projection bundle contains unexpected files")
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(output, payloads, derivation=derivation)
        stage = Path()
        return cast(dict[str, object], json.loads(payloads["run_manifest.json"]))
    finally:
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def run(
    *,
    snapshot_path: Path,
    occurrence_path: Path,
    output: Path,
    scope: str | None = None,
) -> dict[str, object]:
    """Build an atomic ignored projection artifact without publication."""

    _ensure_output_is_safe(output)
    started = time.monotonic()
    snapshot = _load_snapshot(snapshot_path)
    derivation = _load_derivation(occurrence_path, snapshot)
    selected_scope = _parse_scope(scope)
    if derivation.occurrences and selected_scope is None:
        raise RuntimeError("non-empty vector projection requires an explicit Content Scope")
    if selected_scope is None:
        selected_scope = ProjectionScope(kind=ContentScopeKind.PUBLIC)
    inputs = tuple(
        generate_projection_input(occurrence, selected_scope)
        for occurrence in derivation.occurrences
    )
    projection = VectorProjection()
    context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="slice3-vector-projection-cli",
        trace_id=f"vector-projection:{derivation.derivation_id}",
        purpose="rebuild-disposable-vector-projection",
    )
    result = projection.rebuild(inputs, context=context)
    records = projection.list_records(context)
    payloads = _bundle_payloads(
        derivation,
        scope=selected_scope if derivation.occurrences else None,
        result=result,
        records=records,
        duration_seconds=time.monotonic() - started,
    )
    return _publish(output, payloads, derivation=derivation)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-vector-projection")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--occurrences", type=Path, default=DEFAULT_OCCURRENCE)
    parser.add_argument("--scope", help="public or institution:<id>; required for non-empty input")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    print(
        json.dumps(
            run(
                snapshot_path=args.snapshot,
                occurrence_path=args.occurrences,
                output=args.output,
                scope=args.scope,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
