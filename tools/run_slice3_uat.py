"""Run the unpublished Slice 3 chain and publish reproducibility evidence."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

# Dynamic loading keeps this verification tool independent of the implementation
# typing surface while supporting both module import and ``python tools/...``.
_MODULE_PREFIX = "" if __package__ in (None, "") else "tools."
run_slice3_blueprint: Any = importlib.import_module(f"{_MODULE_PREFIX}run_slice3_blueprint")
run_slice3_clustering: Any = importlib.import_module(f"{_MODULE_PREFIX}run_slice3_clustering")
run_slice3_discovery: Any = importlib.import_module(f"{_MODULE_PREFIX}run_slice3_discovery")
run_slice3_inventory: Any = importlib.import_module(f"{_MODULE_PREFIX}run_slice3_inventory")
run_slice3_occurrences: Any = importlib.import_module(f"{_MODULE_PREFIX}run_slice3_occurrences")
run_slice3_question_occurrences: Any = importlib.import_module(
    f"{_MODULE_PREFIX}run_slice3_question_occurrences"
)
run_slice3_vector_projection: Any = importlib.import_module(
    f"{_MODULE_PREFIX}run_slice3_vector_projection"
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_ROOT = REPOSITORY_ROOT / "sample_data"
DEFAULT_OUTPUT_ROOT = REPOSITORY_ROOT / ".local" / "slice3" / "uat-review"
STAGE_NAMES: tuple[str, ...] = (
    "inventory",
    "occurrences",
    "discovery",
    "question-occurrences",
    "vector",
    "clustering",
    "blueprint",
)
_ROOT_FILES = {"artifact_manifest.json", "run_manifest.json"}
_VOLATILE_KEYS = {"duration_seconds", "started_at", "completed_at"}


def _as_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise RuntimeError("Slice 3 UAT artifact contains a non-object value")
    return cast(dict[str, object], value)


def _as_mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        return {}
    return cast(Mapping[str, object], value)


def _json_object(path: Path) -> dict[str, object]:
    try:
        return _as_dict(json.loads(path.read_bytes()))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid Slice 3 UAT JSON artifact: {path.name}") from exc


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _ensure_output_is_safe(source_root: Path, output_root: Path) -> None:
    source = source_root.resolve()
    output = output_root.resolve()
    if not source.is_dir():
        raise ValueError("Slice 3 UAT source root must be an existing directory")
    if _is_relative_to(output, source) or _is_relative_to(source, output):
        raise ValueError("Slice 3 UAT output must be separate from the read-only source root")
    if any(part.casefold() == "sample_data" for part in output.parts):
        raise ValueError("Slice 3 UAT output must not be written under sample_data")
    if _is_relative_to(output, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        output,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local Slice 3 UAT output must be under .local")


def _without_volatile(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): _without_volatile(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in _VOLATILE_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_without_volatile(item) for item in value]
    return value


def semantic_digest(value: Mapping[str, object]) -> str:
    """Return a digest for reproducible semantics, excluding runtime timings."""

    canonical = json.dumps(
        _without_volatile(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _stage_semantic_digests(root: Path) -> dict[str, str]:
    """Digest every replay-relevant child payload without runtime-only fields."""

    digests: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name == "artifact_manifest.json":
            continue
        relative = path.relative_to(root).as_posix()
        try:
            parsed = json.loads(path.read_bytes())
        except OSError, TypeError, ValueError, json.JSONDecodeError:
            digests[relative] = _sha256(path)
            continue
        canonical = json.dumps(
            _without_volatile(parsed),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        digests[relative] = hashlib.sha256(canonical).hexdigest()
    return digests


def coverage_is_monotonic(
    before: Mapping[str, float],
    after: Mapping[str, float],
) -> bool:
    """Check that adding unresolved evidence never raises planned coverage."""

    if set(before) != set(after):
        return False
    return all(float(after[section]) <= float(before[section]) for section in before)


def independent_occurrence_contribution_is_bounded(
    *,
    exam_occurrence_candidate_count: int,
    raw_duplicate_candidate_count: int,
    question_occurrence_count: int,
) -> bool:
    """Ensure raw duplicate candidates cannot inflate independent occurrence count."""

    return (
        exam_occurrence_candidate_count >= 0
        and raw_duplicate_candidate_count >= 0
        and 0 <= question_occurrence_count <= exam_occurrence_candidate_count
    )


def _number(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default


def _coverage(value: object) -> dict[str, float]:
    mapping = _as_mapping(value)
    result: dict[str, float] = {}
    for section in ("reading", "listening", "speaking", "writing"):
        candidate = mapping.get(section, 0.0)
        result[section] = float(candidate) if isinstance(candidate, (int, float)) else 0.0
    return result


def _check(passed: bool, evidence: object) -> dict[str, object]:
    return {"passed": passed, "evidence": evidence}


def evaluate_reproducibility(metrics: Mapping[str, object]) -> dict[str, object]:
    """Evaluate anti-gaming invariants from normalized chain metrics.

    This pure seam is intentionally independent of filesystem paths so synthetic
    tests can exercise denominator, duplicate, scope, and vector-state rules.
    """

    discovery_unassigned = _number(metrics.get("discovery_unassigned_count"))
    blueprint_unassigned = _number(metrics.get("blueprint_unassigned_occurrence_count"))
    unresolved = _number(metrics.get("unresolved_candidate_count"))
    question_count = _number(metrics.get("question_occurrence_count"))
    exam_count = _number(metrics.get("exam_occurrence_candidate_count"))
    raw_count = _number(metrics.get("raw_duplicate_candidate_count"))
    blocked = _number(metrics.get("question_occurrence_blocker_count"))
    clustering_blocked = _number(metrics.get("clustering_blocker_count"))
    blueprint_complete = metrics.get("blueprint_complete") is True
    coverage = _coverage(metrics.get("planned_coverage_by_section"))
    publication_coverage = _coverage(metrics.get("publication_ready_coverage_by_section"))
    checks: dict[str, dict[str, object]] = {
        "snapshot-bound": _check(
            metrics.get("snapshot_bound") is True,
            "all materialized stages bind one frozen snapshot",
        ),
        "source-verified": _check(
            metrics.get("source_verified") is True,
            "inventory verification completed against the read-only source",
        ),
        "unassigned-preserved": _check(
            discovery_unassigned == blueprint_unassigned,
            {
                "discovery_unassigned_count": discovery_unassigned,
                "blueprint_unassigned_occurrence_count": blueprint_unassigned,
            },
        ),
        "unresolved-blockers-honored": _check(
            not (unresolved or blocked or clustering_blocked or discovery_unassigned)
            or not blueprint_complete,
            {
                "unresolved_candidate_count": unresolved,
                "question_occurrence_blocker_count": blocked,
                "clustering_blocker_count": clustering_blocked,
                "discovery_unassigned_count": discovery_unassigned,
                "blueprint_complete": blueprint_complete,
            },
        ),
        "raw-duplicate-invariance": _check(
            independent_occurrence_contribution_is_bounded(
                exam_occurrence_candidate_count=exam_count,
                raw_duplicate_candidate_count=raw_count,
                question_occurrence_count=question_count,
            ),
            {
                "exam_occurrence_candidate_count": exam_count,
                "raw_duplicate_candidate_count": raw_count,
                "question_occurrence_count": question_count,
            },
        ),
        "vector-canonical-preserved": _check(
            metrics.get("vector_derivation_bound") is True
            and metrics.get("vector_published") is False,
            {
                "vector_derivation_bound": metrics.get("vector_derivation_bound") is True,
                "vector_published": metrics.get("vector_published"),
            },
        ),
        "scope-isolated": _check(
            metrics.get("scope_isolated") is True,
            "only the explicitly requested public scope is visible in this UAT",
        ),
        "coverage-target": _check(
            all(value >= 0.8 for value in coverage.values()) and blueprint_complete,
            {"planned_coverage_by_section": coverage, "blueprint_complete": blueprint_complete},
        ),
        "publication-separate": _check(
            metrics.get("publication_ready") is False
            and all(value == 0.0 for value in publication_coverage.values()),
            {
                "publication_ready": metrics.get("publication_ready"),
                "coverage": publication_coverage,
            },
        ),
    }
    result: dict[str, object] = dict(checks)
    result["checks"] = [{"name": name, **value} for name, value in checks.items()]
    result["gate_acceptance"] = blueprint_complete and all(
        value["passed"] is True for value in checks.values()
    )
    return result


def _stage_files(root: Path) -> dict[str, dict[str, object]]:
    files: dict[str, dict[str, object]] = {}
    for path in sorted(root.rglob("*")):
        if (
            path.is_file()
            and path.name not in {".DS_Store"}
            and not (path.parent == root and path.name in _ROOT_FILES)
        ):
            relative = path.relative_to(root).as_posix()
            files[relative] = {"sha256": _sha256(path), "size_bytes": path.stat().st_size}
    return files


def _validate_child_stage(stage: Path) -> dict[str, object] | None:
    if not stage.is_dir():
        raise RuntimeError("Slice 3 UAT stage is not a directory")
    entries = tuple(stage.iterdir())
    if not entries:
        return None
    artifact_path = stage / "artifact_manifest.json"
    if not artifact_path.is_file():
        raise RuntimeError("Slice 3 UAT stage is partial or contaminated")
    artifact = _json_object(artifact_path)
    declared = _as_mapping(artifact.get("files"))
    actual = {entry.name for entry in entries if entry.is_file()} - {"artifact_manifest.json"}
    if set(declared) != actual:
        raise RuntimeError("Slice 3 UAT stage artifact manifest is incomplete")
    for name, expected in declared.items():
        if not isinstance(expected, Mapping):
            raise RuntimeError("Slice 3 UAT stage artifact manifest is invalid")
        path = stage / name
        observed = {"sha256": _sha256(path), "size_bytes": path.stat().st_size}
        if dict(expected) != observed:
            raise RuntimeError("Slice 3 UAT stage failed integrity verification")
    if any(entry.is_dir() for entry in entries):
        raise RuntimeError("Slice 3 UAT stage contains unexpected directories")
    return artifact


def _stage_summary(stage: Path) -> dict[str, object]:
    run_path = stage / "run_manifest.json"
    if not run_path.is_file():
        return {"status": "not_run", "complete": False}
    run = _json_object(run_path)
    summary: dict[str, object] = {
        "status": run.get("status"),
        "complete": run.get("complete") is True,
        "snapshot_id": run.get("snapshot_id"),
        "derivation_id": run.get("derivation_id"),
        "run_id": run.get("run_id"),
        "metrics": run.get("metrics", {}),
    }
    return summary


def _read_stage_run(stage: Path) -> dict[str, object]:
    return _json_object(stage / "run_manifest.json")


def _candidate_metrics(staging: Path) -> dict[str, object]:
    runs = {name: _read_stage_run(staging / name) for name in STAGE_NAMES}
    inventory = runs["inventory"]
    occurrences = runs["occurrences"]
    discovery = runs["discovery"]
    question = runs["question-occurrences"]
    vector = runs["vector"]
    clustering = runs["clustering"]
    blueprint = runs["blueprint"]
    occurrence_metrics = _as_mapping(occurrences.get("metrics"))
    discovery_metrics = _as_mapping(discovery.get("metrics"))
    question_metrics = _as_mapping(question.get("metrics"))
    clustering_metrics = _as_mapping(clustering.get("metrics"))
    blueprint_metrics = _as_mapping(blueprint.get("metrics"))
    clustering_manifest = _json_object(staging / "clustering" / "candidate_manifest.json")
    candidate_set = _as_mapping(clustering_manifest.get("candidate_set"))
    snapshot_ids = {
        value.get("snapshot_id") for value in runs.values() if value.get("snapshot_id") is not None
    }
    qocc_derivation = question.get("derivation_id")
    visible_scopes = candidate_set.get("visible_scopes", [])
    visible_scope_values = visible_scopes if isinstance(visible_scopes, (list, tuple)) else []
    metrics: dict[str, object] = {
        "snapshot_id": inventory.get("snapshot_id"),
        "snapshot_bound": len(snapshot_ids) == 1 and inventory.get("snapshot_id") in snapshot_ids,
        "source_verified": inventory.get("source_verified") is True,
        "exam_occurrence_candidate_count": _number(
            occurrence_metrics.get("exam_occurrence_candidate_count")
        ),
        "raw_duplicate_candidate_count": _number(
            occurrence_metrics.get("raw_duplicate_candidate_count")
        ),
        "unresolved_candidate_count": _number(occurrence_metrics.get("unresolved_count")),
        "discovery_unassigned_count": _number(discovery_metrics.get("unassigned_count")),
        "blueprint_unassigned_occurrence_count": _number(
            blueprint_metrics.get("unassigned_occurrence_count")
        ),
        "question_occurrence_count": _number(question_metrics.get("question_occurrence_count")),
        "question_occurrence_blocker_count": _number(
            question_metrics.get("blocked_candidate_count")
        ),
        "clustering_blocker_count": _number(clustering_metrics.get("blocker_count")),
        "accepted_membership_count": _number(clustering_metrics.get("accepted_membership_count")),
        "ranked_cluster_count": _number(blueprint_metrics.get("ranked_cluster_count")),
        "planned_coverage_by_section": _coverage(
            blueprint_metrics.get("planned_coverage_by_section")
        ),
        "publication_ready_coverage_by_section": _coverage(
            blueprint_metrics.get("publication_ready_coverage_by_section")
        ),
        "publication_ready": blueprint.get("publication_ready") is True,
        "blueprint_complete": blueprint.get("complete") is True,
        "vector_derivation_bound": vector.get("derivation_id") == qocc_derivation,
        "vector_published": vector.get("published"),
        "scope_isolated": all(
            str(scope).casefold() in {"public", "content_scopekind.public"}
            for scope in visible_scope_values
        ),
    }
    return metrics


def _build_manifest(
    staging: Path,
    *,
    source_root: Path,
    run_id: str,
    started: float,
    error: dict[str, object] | None,
) -> tuple[dict[str, object], dict[str, object]]:
    stage_summaries = {name: _stage_summary(staging / name) for name in STAGE_NAMES}
    metrics: dict[str, object]
    evaluation: dict[str, object]
    if all((staging / name / "run_manifest.json").is_file() for name in STAGE_NAMES):
        metrics = _candidate_metrics(staging)
        evaluation = evaluate_reproducibility(metrics)
    else:
        metrics = {
            "snapshot_id": None,
            "exam_occurrence_candidate_count": 0,
            "raw_duplicate_candidate_count": 0,
            "unresolved_candidate_count": 0,
            "discovery_unassigned_count": 0,
            "blueprint_unassigned_occurrence_count": 0,
            "accepted_membership_count": 0,
            "ranked_cluster_count": 0,
            "planned_coverage_by_section": _coverage({}),
            "publication_ready_coverage_by_section": _coverage({}),
            "publication_ready": False,
            "blueprint_complete": False,
        }
        evaluation = evaluate_reproducibility(metrics)
        evaluation["gate_acceptance"] = False
    if error is not None:
        evaluation["gate_acceptance"] = False
    snapshot_id = metrics.get("snapshot_id")
    stage_semantics = {name: _without_volatile(stage_summaries[name]) for name in STAGE_NAMES}
    semantic_payload = {
        "snapshot_id": snapshot_id,
        "stages": stage_semantics,
        "stage_artifact_digests": _stage_semantic_digests(staging),
        "metrics": _without_volatile(metrics),
        "evaluation": _without_volatile(evaluation),
        "error_type": error.get("type") if error else None,
        "error_stage": error.get("stage") if error else None,
    }
    status = "passed" if evaluation.get("gate_acceptance") is True and error is None else "failed"
    run_manifest: dict[str, object] = {
        "artifact_schema_version": "slice3.slice3-uat-run.v1",
        "complete": status == "passed",
        "duration_seconds": round(time.monotonic() - started, 6),
        "error": error,
        "expected_gate_conclusion": "passed" if status == "passed" else "failed",
        "gate_acceptance": evaluation.get("gate_acceptance") is True and error is None,
        "metrics": metrics,
        "reproducibility": evaluation,
        "review_required": status != "passed",
        "run_id": run_id,
        "semantic_digest": semantic_digest(cast(Mapping[str, object], semantic_payload)),
        "snapshot_id": snapshot_id,
        "source_root_label": source_root.resolve().name,
        "stages": stage_summaries,
        "status": status,
    }
    artifact_manifest = {
        "artifact_schema_version": "slice3.slice3-uat-artifacts.v1",
        "complete": status == "passed",
        "files": _stage_files(staging),
        "published": False,
        "run_id": run_id,
        "snapshot_id": snapshot_id,
    }
    return run_manifest, artifact_manifest


def _write_manifest(
    staging: Path, run_manifest: dict[str, object], artifact: dict[str, object]
) -> None:
    _atomic_write(staging / "artifact_manifest.json", _json_bytes(artifact))
    artifact_hash = _sha256(staging / "artifact_manifest.json")
    run_manifest["artifact_manifest_sha256"] = artifact_hash
    _atomic_write(staging / "run_manifest.json", _json_bytes(run_manifest))


def _validate_existing(output: Path, run_id: str) -> dict[str, object]:
    expected = set(STAGE_NAMES) | _ROOT_FILES
    actual = {entry.name for entry in output.iterdir()}
    if actual != expected or not all((output / name).is_dir() for name in STAGE_NAMES):
        raise RuntimeError("existing Slice 3 UAT output is partial or contaminated")
    artifact = _json_object(output / "artifact_manifest.json")
    run = _json_object(output / "run_manifest.json")
    if run.get("run_id") != run_id:
        raise RuntimeError("existing Slice 3 UAT output conflicts with requested run id")
    if artifact.get("artifact_schema_version") != "slice3.slice3-uat-artifacts.v1":
        raise RuntimeError("existing Slice 3 UAT artifact manifest is invalid")
    if artifact.get("run_id") != run_id:
        raise RuntimeError("existing Slice 3 UAT artifact manifest conflicts")
    declared = _as_mapping(artifact.get("files"))
    actual_files = _stage_files(output)
    if dict(declared) != actual_files:
        raise RuntimeError("existing Slice 3 UAT output failed integrity verification")
    if run.get("artifact_manifest_sha256") != _sha256(output / "artifact_manifest.json"):
        raise RuntimeError("existing Slice 3 UAT run manifest failed integrity verification")
    for name in STAGE_NAMES:
        _validate_child_stage(output / name)
    return run


def _execute_chain(
    staging: Path,
    *,
    source_root: Path,
    database_url: str | None,
    inject_failure: str | None,
) -> dict[str, object] | None:
    current_stage = "inventory"

    def execute(name: str, callback: Callable[[], object]) -> None:
        nonlocal current_stage
        current_stage = name
        if inject_failure == name:
            raise RuntimeError(f"injected Slice 3 UAT failure at {name}")
        callback()

    try:
        execute(
            "inventory",
            lambda: run_slice3_inventory.run(
                root=source_root,
                output=staging / "inventory",
                verify=True,
            ),
        )
        snapshot_path = staging / "inventory" / "snapshot.json"
        execute(
            "occurrences",
            lambda: run_slice3_occurrences.run(
                snapshot_path=snapshot_path,
                output=staging / "occurrences",
                database_url=database_url,
            ),
        )
        execute(
            "discovery",
            lambda: run_slice3_discovery.run(
                snapshot_path=snapshot_path,
                root=source_root,
                output=staging / "discovery",
                database_url=database_url,
            ),
        )
        candidate_path = staging / "occurrences" / "candidate_manifest.json"
        discovery_bundle = staging / "discovery"
        discovery_path = discovery_bundle / "discovery_manifest.json"
        execute(
            "question-occurrences",
            lambda: run_slice3_question_occurrences.run(
                snapshot_path=snapshot_path,
                discovery_path=discovery_path,
                candidate_path=candidate_path,
                output=staging / "question-occurrences",
                database_url=database_url,
            ),
        )
        occurrence_path = staging / "question-occurrences" / "occurrence_manifest.json"
        execute(
            "vector",
            lambda: run_slice3_vector_projection.run(
                snapshot_path=snapshot_path,
                occurrence_path=occurrence_path,
                output=staging / "vector",
            ),
        )
        execute(
            "clustering",
            lambda: run_slice3_clustering.run(
                snapshot_path=snapshot_path,
                occurrences_path=occurrence_path,
                projection_path=staging / "vector",
                output=staging / "clustering",
                database_url=database_url,
            ),
        )
        execute(
            "blueprint",
            lambda: run_slice3_blueprint.run(
                snapshot_path=snapshot_path,
                discovery_path=discovery_bundle,
                occurrences_path=occurrence_path,
                clustering_path=staging / "clustering",
                output=staging / "blueprint",
                database_url=database_url,
            ),
        )
    except Exception as exc:  # noqa: BLE001 - UAT retains a diagnostic artifact.
        return {"stage": current_stage, "type": type(exc).__name__, "message": str(exc)}
    return None


def _publish(
    staging: Path, output: Path, run_manifest: dict[str, object], artifact: dict[str, object]
) -> None:
    _write_manifest(staging, run_manifest, artifact)
    expected = set(STAGE_NAMES) | _ROOT_FILES
    if {entry.name for entry in staging.iterdir()} != expected:
        raise RuntimeError("staged Slice 3 UAT bundle contains unexpected files")
    try:
        os.replace(staging, output)
    except FileExistsError as exc:
        raise RuntimeError("Slice 3 UAT output destination appeared during publication") from exc


def _ensure_stage_directories(staging: Path) -> None:
    for name in STAGE_NAMES:
        (staging / name).mkdir(exist_ok=True)


def run(
    *,
    source_root: Path,
    output_root: Path,
    run_id: str = "slice3-uat",
    database_url: str | None = None,
    inject_failure: str | None = None,
) -> dict[str, object]:
    """Execute the complete unpublished chain, returning a Gate-relevant manifest."""

    _ensure_output_is_safe(source_root, output_root)
    if output_root.exists():
        existing = _validate_existing(output_root, run_id)
        replay = Path(
            tempfile.mkdtemp(prefix=f".{output_root.name}.replay-", dir=output_root.parent)
        )
        try:
            started = time.monotonic()
            error = _execute_chain(
                replay,
                source_root=source_root,
                database_url=database_url,
                inject_failure=inject_failure,
            )
            _ensure_stage_directories(replay)
            candidate, artifact = _build_manifest(
                replay,
                source_root=source_root,
                run_id=run_id,
                started=started,
                error=error,
            )
            del artifact
            if candidate.get("semantic_digest") != existing.get("semantic_digest"):
                raise RuntimeError("existing Slice 3 UAT output conflicts with replayed sources")
            return existing
        finally:
            shutil.rmtree(replay, ignore_errors=True)
    output_root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_root.name}.staging-", dir=output_root.parent))
    try:
        started = time.monotonic()
        error = _execute_chain(
            staging,
            source_root=source_root,
            database_url=database_url,
            inject_failure=inject_failure,
        )
        _ensure_stage_directories(staging)
        run_manifest, artifact = _build_manifest(
            staging,
            source_root=source_root,
            run_id=run_id,
            started=started,
            error=error,
        )
        _publish(staging, output_root, run_manifest, artifact)
        staging = Path()
        return run_manifest
    finally:
        if staging != Path():
            shutil.rmtree(staging, ignore_errors=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-uat")
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default="slice3-uat")
    parser.add_argument(
        "--database-url",
        help="optional pre-migrated relational database containing audited review decisions",
    )
    parser.add_argument("--inject-failure", choices=STAGE_NAMES)
    parser.add_argument(
        "--allow-blocked",
        action="store_true",
        help="return success for an intact diagnostic run before the Gate acceptance check",
    )
    parser.add_argument(
        "--verify-existing",
        action="store_true",
        help="validate an existing bundle without executing the corpus chain again",
    )
    args = parser.parse_args(argv)
    if args.verify_existing:
        manifest = _validate_existing(args.output_root, args.run_id)
    else:
        manifest = run(
            source_root=args.source_root,
            output_root=args.output_root,
            run_id=args.run_id,
            database_url=args.database_url,
            inject_failure=args.inject_failure,
        )
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    if manifest.get("status") == "passed":
        return 0
    if args.allow_blocked and manifest.get("error") is None:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
