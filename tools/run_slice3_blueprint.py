"""Derive an unpublished, deterministic Corpus-Derived Blueprint."""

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
    BLUEPRINT_POLICY_VERSION,
    BlueprintSectionInput,
    ContentScopeKind,
    CorpusDerivedBlueprint,
    CorpusSnapshot,
    CoverageReport,
    DiscoveryRun,
    DiscoverySection,
    DiscoverySectionReviewDecision,
    ProjectionScope,
    QuestionCluster,
    QuestionClusterCandidateSet,
    QuestionClusterMembership,
    QuestionClusterReviewDecision,
    QuestionOccurrenceDerivation,
    SQLAlchemyCorpusBlueprintRepository,
    SQLAlchemyCorpusReviewRepository,
    SQLAlchemyCorpusSnapshotRepository,
    derive_corpus_blueprint,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    REPOSITORY_ROOT / ".local" / "slice3" / "inventory-real-main-review" / "snapshot.json"
)
DEFAULT_OCCURRENCES = (
    REPOSITORY_ROOT
    / ".local"
    / "slice3"
    / "question-occurrences-real-main-review"
    / "occurrence_manifest.json"
)
DEFAULT_DISCOVERY = REPOSITORY_ROOT / ".local" / "slice3" / "discovery-real-main-review"
DEFAULT_CLUSTERING = REPOSITORY_ROOT / ".local" / "slice3" / "clustering-real-main-review"
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "blueprint-real-review"
_BUNDLE_FILES = {
    "artifact_manifest.json",
    "blueprint.json",
    "coverage_report.json",
    "ranking.json",
    "review_template.json",
    "run_manifest.json",
}
_CLUSTERING_FILES = {
    "artifact_manifest.json",
    "candidate_manifest.json",
    "cluster_manifest.json",
    "review_template.json",
    "run_manifest.json",
}
_DISCOVERY_FILES = {
    "artifact_manifest.json",
    "discovery_manifest.json",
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
    resolved = output.resolve()
    if any(part.casefold() == "sample_data" for part in resolved.parts):
        raise ValueError("Blueprint output must not be written under sample_data")
    if _is_relative_to(resolved, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local Blueprint output must be under .local")


def _json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"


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


def _load_snapshot(path: Path) -> CorpusSnapshot:
    try:
        return CorpusSnapshot.model_validate_json(path.read_bytes())
    except (OSError, TypeError, ValueError) as exc:
        raise RuntimeError(f"invalid frozen Corpus Snapshot artifact: {path}") from exc


def _load_occurrences(path: Path, snapshot: CorpusSnapshot) -> QuestionOccurrenceDerivation:
    try:
        payload = json.loads(path.read_bytes())
        derivation = QuestionOccurrenceDerivation.model_validate_json(
            json.dumps(payload["derivation"], ensure_ascii=False)
        )
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid Question Occurrence artifact: {path}") from exc
    if derivation.snapshot_id != snapshot.snapshot_id:
        raise RuntimeError("Question Occurrence artifact does not bind the supplied snapshot")
    return derivation


def _read_discovery_bundle(
    path: Path,
    snapshot: CorpusSnapshot,
    derivation: QuestionOccurrenceDerivation,
) -> DiscoveryRun:
    if not path.is_dir():
        raise RuntimeError("discovery input is not a bundle directory")
    entries = tuple(path.iterdir())
    if {entry.name for entry in entries} != _DISCOVERY_FILES or not all(
        entry.is_file() for entry in entries
    ):
        raise RuntimeError("discovery input is partial or contaminated")
    try:
        stored = {name: (path / name).read_bytes() for name in _DISCOVERY_FILES}
        artifact_manifest = json.loads(stored["artifact_manifest.json"])
        discovery_manifest = json.loads(stored["discovery_manifest.json"])
        run_manifest = json.loads(stored["run_manifest.json"])
        discovery = DiscoveryRun.model_validate_json(
            json.dumps(discovery_manifest["discovery_run"], ensure_ascii=False)
        )
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("discovery input is invalid") from exc
    payload_files = _DISCOVERY_FILES.difference({"artifact_manifest.json"})
    if (
        not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("artifact_schema_version") != "slice3.discovery-artifacts.v1"
        or artifact_manifest.get("published") is not False
        or artifact_manifest.get("snapshot_id") != snapshot.snapshot_id
        or artifact_manifest.get("run_id") != discovery.run_id
        or not isinstance(artifact_manifest.get("files"), dict)
        or set(artifact_manifest["files"]) != payload_files
        or any(
            artifact_manifest["files"].get(name)
            != {"sha256": sha256(stored[name]).hexdigest(), "size_bytes": len(stored[name])}
            for name in payload_files
        )
        or not isinstance(discovery_manifest, dict)
        or discovery_manifest.get("artifact_schema_version") != "slice3.discovery-results.v1"
        or discovery_manifest.get("snapshot_id") != snapshot.snapshot_id
        or not isinstance(run_manifest, dict)
        or run_manifest.get("artifact_schema_version") != "slice3.discovery-run.v1"
        or run_manifest.get("snapshot_id") != snapshot.snapshot_id
        or run_manifest.get("run_id") != discovery.run_id
        or run_manifest.get("published") is not False
        or discovery.snapshot_id != snapshot.snapshot_id
        or discovery.run_id != derivation.discovery_run_id
    ):
        raise RuntimeError("discovery input does not bind its frozen sources")
    return discovery


def _read_clustering_bundle(
    path: Path,
    snapshot: CorpusSnapshot,
    derivation: QuestionOccurrenceDerivation,
) -> tuple[
    QuestionClusterCandidateSet,
    tuple[QuestionCluster, ...],
    tuple[QuestionClusterMembership, ...],
    tuple[QuestionClusterReviewDecision, ...],
]:
    if not path.is_dir():
        raise RuntimeError("Question Cluster input is not a bundle directory")
    entries = tuple(path.iterdir())
    if {entry.name for entry in entries} != _CLUSTERING_FILES or not all(
        entry.is_file() for entry in entries
    ):
        raise RuntimeError("Question Cluster input is partial or contaminated")
    try:
        stored = {name: (path / name).read_bytes() for name in _CLUSTERING_FILES}
        artifact_manifest = json.loads(stored["artifact_manifest.json"])
        candidate_manifest = json.loads(stored["candidate_manifest.json"])
        cluster_manifest = json.loads(stored["cluster_manifest.json"])
        run_manifest = json.loads(stored["run_manifest.json"])
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("Question Cluster input is invalid") from exc
    if (
        not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("artifact_schema_version")
        != "slice3.question-cluster-artifacts.v1"
        or artifact_manifest.get("published") is not False
        or artifact_manifest.get("snapshot_id") != snapshot.snapshot_id
        or not isinstance(artifact_manifest.get("files"), dict)
        or set(artifact_manifest["files"])
        != _CLUSTERING_FILES.difference({"artifact_manifest.json"})
        or any(
            artifact_manifest["files"].get(name)
            != {"sha256": sha256(stored[name]).hexdigest(), "size_bytes": len(stored[name])}
            for name in _CLUSTERING_FILES.difference({"artifact_manifest.json"})
        )
        or not isinstance(candidate_manifest, dict)
        or candidate_manifest.get("artifact_schema_version")
        != "slice3.question-cluster-candidates.v1"
        or candidate_manifest.get("snapshot_id") != snapshot.snapshot_id
        or candidate_manifest.get("source_derivation_id") != derivation.derivation_id
        or not isinstance(cluster_manifest, dict)
        or cluster_manifest.get("artifact_schema_version") != "slice3.question-clusters.v1"
        or cluster_manifest.get("snapshot_id") != snapshot.snapshot_id
        or cluster_manifest.get("published") is not False
        or cluster_manifest.get("auto_accept") is not False
        or not isinstance(run_manifest, dict)
        or run_manifest.get("snapshot_id") != snapshot.snapshot_id
        or run_manifest.get("derivation_id") != derivation.derivation_id
        or run_manifest.get("published") is not False
    ):
        raise RuntimeError("Question Cluster input does not bind its frozen sources")
    try:
        candidate_set = QuestionClusterCandidateSet.model_validate_json(
            json.dumps(candidate_manifest["candidate_set"], ensure_ascii=False)
        )
        clusters = tuple(
            QuestionCluster.model_validate_json(json.dumps(item, ensure_ascii=False))
            for item in cluster_manifest.get("clusters", [])
        )
        memberships = tuple(
            QuestionClusterMembership.model_validate_json(json.dumps(item, ensure_ascii=False))
            for item in cluster_manifest.get("memberships", [])
        )
        decisions = tuple(
            QuestionClusterReviewDecision.model_validate_json(json.dumps(item, ensure_ascii=False))
            for item in cluster_manifest.get("accepted_decisions", [])
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("Question Cluster review facts are invalid") from exc
    if (
        candidate_set.snapshot_id != snapshot.snapshot_id
        or candidate_set.visible_occurrence_ids
        and not set(candidate_set.visible_occurrence_ids).issubset(
            {occurrence.occurrence_id for occurrence in derivation.occurrences}
        )
    ):
        raise RuntimeError("Question Cluster candidates do not bind Question Occurrences")
    for cluster in clusters:
        if cluster.snapshot_id != snapshot.snapshot_id:
            raise RuntimeError("accepted Question Cluster does not bind the snapshot")
    for membership in memberships:
        if membership.snapshot_id != snapshot.snapshot_id:
            raise RuntimeError("accepted Question Cluster membership does not bind the snapshot")
    return candidate_set, clusters, memberships, decisions


def _unassigned_count(
    discovery: DiscoveryRun,
    decisions: tuple[DiscoverySectionReviewDecision, ...] = (),
) -> int:
    reviewed = {item.relative_path: item for item in decisions}
    return sum(
        result.assigned_section is None
        and (result.relative_path not in reviewed or reviewed[result.relative_path].is_ambiguous)
        for result in discovery.results
    )


def _payloads(
    blueprint: CorpusDerivedBlueprint,
    *,
    candidate_set: QuestionClusterCandidateSet,
    derivation_id: str,
    duration_seconds: float,
) -> dict[str, bytes]:
    report: CoverageReport = blueprint.coverage_report
    metrics = {
        "ranked_cluster_count": len(blueprint.ranked_clusters),
        "selected_cluster_count": sum(
            len(section.selected_cluster_ids) for section in report.sections
        ),
        "unassigned_occurrence_count": report.unassigned_occurrence_count,
        "upstream_blocker_count": report.upstream_blocker_count,
        "blocker_count": (report.upstream_blocker_count + report.unassigned_occurrence_count),
        "planned_coverage_by_section": {
            section.section.value: section.planned_coverage for section in report.sections
        },
        "publication_ready_coverage_by_section": {
            section.section.value: section.publication_ready_coverage for section in report.sections
        },
    }
    run_manifest = {
        "artifact_schema_version": "slice3.blueprint-run.v1",
        "auto_accept": False,
        "blueprint_id": blueprint.blueprint_id,
        "candidate_set_id": candidate_set.candidate_set_id,
        "clustering_version": blueprint.clustering_version,
        "complete": blueprint.complete,
        "derivation_id": derivation_id,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": metrics,
        "policy_version": blueprint.policy_version,
        "published": False,
        "publication_ready": False,
        "review_required": True,
        "snapshot_id": blueprint.snapshot_id,
        "status": "complete" if blueprint.complete else "blocked",
    }
    review_template = {
        "artifact_schema_version": "slice3.blueprint-review-template.v1",
        "auto_accept": False,
        "blueprint_id": blueprint.blueprint_id,
        "human_review_required": True,
        "message": (
            "Blueprint ranking and planned coverage are review evidence only; "
            "publication-ready coverage requires later canonical review and publication."
        ),
        "published": False,
        "review_fields": [
            "blueprint_id",
            "snapshot_id",
            "clustering_version",
            "policy_version",
            "source_digest",
            "blocker_codes",
            "selected_cluster_ids",
            "planned_coverage_by_section",
        ],
        "snapshot_id": blueprint.snapshot_id,
    }
    return {
        "blueprint.json": _json_bytes(
            {
                "artifact_schema_version": "slice3.corpus-blueprint.v1",
                "blueprint": blueprint.model_dump(mode="json"),
                "published": False,
            }
        ),
        "coverage_report.json": _json_bytes(
            {
                "artifact_schema_version": "slice3.coverage-report.v1",
                "coverage_report": report.model_dump(mode="json"),
                "published": False,
            }
        ),
        "ranking.json": _json_bytes(
            {
                "artifact_schema_version": "slice3.blueprint-ranking.v1",
                "ranked_clusters": [
                    item.model_dump(mode="json") for item in blueprint.ranked_clusters
                ],
                "published": False,
                "snapshot_id": blueprint.snapshot_id,
            }
        ),
        "review_template.json": _json_bytes(review_template),
        "run_manifest.json": _json_bytes(run_manifest),
    }


def _resolve_existing_bundle(
    output: Path,
    payloads: dict[str, bytes],
    *,
    blueprint: CorpusDerivedBlueprint,
) -> dict[str, object]:
    if (
        not output.is_dir()
        or {entry.name for entry in output.iterdir()} != _BUNDLE_FILES
        or not all(entry.is_file() for entry in output.iterdir())
    ):
        raise RuntimeError("existing Blueprint output is partial or contaminated")
    try:
        stored = {name: (output / name).read_bytes() for name in _BUNDLE_FILES}
        artifact_manifest = json.loads(stored["artifact_manifest.json"])
        run_manifest = json.loads(stored["run_manifest.json"])
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing Blueprint output is invalid") from exc
    expected_run = json.loads(payloads["run_manifest.json"])
    if isinstance(run_manifest, dict):
        run_manifest.pop("duration_seconds", None)
    if isinstance(expected_run, dict):
        expected_run.pop("duration_seconds", None)
    if (
        run_manifest != expected_run
        or not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("artifact_schema_version") != "slice3.blueprint-artifacts.v1"
        or artifact_manifest.get("published") is not False
        or artifact_manifest.get("run_id") != blueprint.blueprint_id
        or artifact_manifest.get("snapshot_id") != blueprint.snapshot_id
    ):
        raise RuntimeError("existing Blueprint output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(payloads):
        raise RuntimeError("existing Blueprint artifact manifest is invalid")
    for name, payload in payloads.items():
        if name == "run_manifest.json":
            try:
                stored_run = json.loads(stored[name])
                expected_run_payload = json.loads(payload)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError("existing Blueprint run manifest is invalid") from exc
            if isinstance(stored_run, dict):
                stored_run.pop("duration_seconds", None)
            if isinstance(expected_run_payload, dict):
                expected_run_payload.pop("duration_seconds", None)
            same_content = stored_run == expected_run_payload
        else:
            same_content = stored[name] == payload
        if (
            files.get(name)
            != {
                "sha256": sha256(stored[name]).hexdigest(),
                "size_bytes": len(stored[name]),
            }
            or not same_content
        ):
            raise RuntimeError("existing Blueprint bundle failed integrity verification")
    return cast(dict[str, object], json.loads(stored["run_manifest.json"]))


def _publish(
    output: Path,
    payloads: dict[str, bytes],
    *,
    blueprint: CorpusDerivedBlueprint,
) -> dict[str, object]:
    if output.exists():
        return _resolve_existing_bundle(output, payloads, blueprint=blueprint)
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        for name, payload in payloads.items():
            _atomic_write(stage / name, payload)
        artifact_manifest = {
            "artifact_schema_version": "slice3.blueprint-artifacts.v1",
            "files": {
                name: {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
                for name, payload in payloads.items()
            },
            "published": False,
            "run_id": blueprint.blueprint_id,
            "snapshot_id": blueprint.snapshot_id,
        }
        _atomic_write(stage / "artifact_manifest.json", _json_bytes(artifact_manifest))
        if {entry.name for entry in stage.iterdir()} != _BUNDLE_FILES:
            raise RuntimeError("staged Blueprint bundle contains unexpected files")
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(output, payloads, blueprint=blueprint)
        stage = Path()
        return cast(dict[str, object], json.loads(payloads["run_manifest.json"]))
    finally:
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def run(
    *,
    snapshot_path: Path,
    discovery_path: Path,
    occurrences_path: Path,
    clustering_path: Path,
    output: Path,
    database_url: str | None = None,
) -> dict[str, object]:
    """Read frozen upstream artifacts and publish one review-only Blueprint bundle."""

    _ensure_output_is_safe(output)
    started = time.monotonic()
    snapshot = _load_snapshot(snapshot_path)
    derivation = _load_occurrences(occurrences_path, snapshot)
    discovery = _read_discovery_bundle(discovery_path, snapshot, derivation)
    candidate_set, clusters, memberships, decisions = _read_clustering_bundle(
        clustering_path,
        snapshot,
        derivation,
    )
    section_decisions: tuple[DiscoverySectionReviewDecision, ...] = ()
    if database_url is not None:
        section_decisions = SQLAlchemyCorpusReviewRepository(database_url).list_section_decisions(
            snapshot.snapshot_id,
            discovery.run_id,
        )
    blueprint = derive_corpus_blueprint(
        snapshot_id=snapshot.snapshot_id,
        derivation=derivation,
        candidate_set_id=candidate_set.candidate_set_id,
        clusters=clusters,
        memberships=memberships,
        decisions=decisions,
        section_inputs=tuple(
            BlueprintSectionInput(section=section) for section in DiscoverySection
        ),
        scope=ProjectionScope(kind=ContentScopeKind.PUBLIC),
        clustering_version=candidate_set.clustering_version,
        policy_version=BLUEPRINT_POLICY_VERSION,
        unassigned_occurrence_count=_unassigned_count(discovery, section_decisions),
        upstream_blocker_count=max(candidate_set.upstream_blocker_count, derivation.blocked_count),
    )
    if database_url is not None:
        SQLAlchemyCorpusSnapshotRepository(database_url).store_snapshot(snapshot)
        SQLAlchemyCorpusBlueprintRepository(database_url).store_blueprint(snapshot, blueprint)
    payloads = _payloads(
        blueprint,
        candidate_set=candidate_set,
        derivation_id=derivation.derivation_id,
        duration_seconds=time.monotonic() - started,
    )
    return _publish(output, payloads, blueprint=blueprint)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-blueprint")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--discovery", type=Path, default=DEFAULT_DISCOVERY)
    parser.add_argument("--occurrences", type=Path, default=DEFAULT_OCCURRENCES)
    parser.add_argument("--clustering", type=Path, default=DEFAULT_CLUSTERING)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--database-url", help="optional pre-migrated review database URL")
    args = parser.parse_args(argv)
    print(
        json.dumps(
            run(
                snapshot_path=args.snapshot,
                discovery_path=args.discovery,
                occurrences_path=args.occurrences,
                clustering_path=args.clustering,
                output=args.output,
                database_url=args.database_url,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
