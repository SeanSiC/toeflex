"""Generate unpublished, deterministic Question Cluster review candidates."""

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
    CorpusSnapshot,
    ProjectionAccessMode,
    QuestionCluster,
    QuestionClusterCandidateSet,
    QuestionClusterMembership,
    QuestionClusterReviewDecision,
    QuestionOccurrenceDerivation,
    ReviewDecisionValue,
    SQLAlchemyCorpusQuestionClusterRepository,
    SQLAlchemyCorpusSnapshotRepository,
    VectorProjectionAccessContext,
    VectorProjectionRecord,
    generate_question_cluster_candidates,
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
DEFAULT_PROJECTION = REPOSITORY_ROOT / ".local" / "slice3" / "vector-projection-real-main-review"
DEFAULT_OUTPUT = REPOSITORY_ROOT / ".local" / "slice3" / "clustering-real-review"
_BUNDLE_FILES = {
    "artifact_manifest.json",
    "candidate_manifest.json",
    "cluster_manifest.json",
    "review_template.json",
    "run_manifest.json",
}
_PROJECTION_FILES = {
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
        raise ValueError("Question Cluster output must not be written under sample_data")
    if _is_relative_to(resolved, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        resolved,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local Question Cluster output must be under .local")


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


def _has_exact_projection_entries(path: Path) -> bool:
    if not path.is_dir():
        return False
    entries = tuple(path.iterdir())
    return {entry.name for entry in entries} == _PROJECTION_FILES and all(
        entry.is_file() for entry in entries
    )


def _load_projection(
    path: Path,
    snapshot: CorpusSnapshot,
    derivation: QuestionOccurrenceDerivation,
) -> tuple[tuple[VectorProjectionRecord, ...], int]:
    if not _has_exact_projection_entries(path):
        raise RuntimeError("vector projection input is partial or contaminated")
    try:
        projection_files = {name: (path / name).read_bytes() for name in _PROJECTION_FILES}
        artifact_manifest = json.loads(projection_files["artifact_manifest.json"])
        projection_manifest = json.loads(projection_files["projection_manifest.json"])
        records_payload = json.loads(projection_files["records.json"])
        run_manifest = json.loads(projection_files["run_manifest.json"])
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("vector projection input is invalid") from exc
    if (
        not isinstance(artifact_manifest, dict)
        or set(artifact_manifest) != {"artifact_schema_version", "files", "published", "run_id"}
        or artifact_manifest.get("artifact_schema_version")
        != "slice3.vector-projection-artifacts.v1"
        or artifact_manifest.get("published") is not False
        or artifact_manifest.get("run_id") != derivation.derivation_id
        or not isinstance(artifact_manifest.get("files"), dict)
        or set(artifact_manifest["files"])
        != {"projection_manifest.json", "records.json", "run_manifest.json"}
        or any(
            artifact_manifest["files"].get(name)
            != {
                "sha256": sha256(projection_files[name]).hexdigest(),
                "size_bytes": len(projection_files[name]),
            }
            for name in ("projection_manifest.json", "records.json", "run_manifest.json")
        )
        or not isinstance(projection_manifest, dict)
        or projection_manifest.get("artifact_schema_version") != "slice3.vector-projection.v1"
        or projection_manifest.get("snapshot_id") != snapshot.snapshot_id
        or projection_manifest.get("derivation_id") != derivation.derivation_id
        or not isinstance(records_payload, dict)
        or records_payload.get("artifact_schema_version") != "slice3.vector-projection-records.v1"
        or records_payload.get("snapshot_id") != snapshot.snapshot_id
        or records_payload.get("derivation_id") != derivation.derivation_id
        or not isinstance(records_payload.get("records"), list)
        or not isinstance(run_manifest, dict)
        or run_manifest.get("derivation_id") != derivation.derivation_id
        or run_manifest.get("snapshot_id") != snapshot.snapshot_id
    ):
        raise RuntimeError("vector projection input does not bind its frozen sources")
    try:
        records = tuple(
            VectorProjectionRecord.model_validate(item) for item in records_payload["records"]
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError("vector projection records are invalid") from exc
    occurrences = {occurrence.occurrence_id: occurrence for occurrence in derivation.occurrences}
    for record in records:
        occurrence = occurrences.get(record.occurrence_id)
        if occurrence is None:
            raise RuntimeError("vector projection record references an unknown occurrence")
        if (
            record.snapshot_id != snapshot.snapshot_id
            or record.discovery_run_id != derivation.discovery_run_id
            or record.derivation_version != derivation.derivation_version
            or record.source_relative_path != occurrence.source_location.relative_path
            or record.source_sha256 != occurrence.source_sha256
        ):
            raise RuntimeError("vector projection record does not bind its source occurrence")
    blockers = projection_manifest.get("blockers", [])
    if not isinstance(blockers, list):
        raise RuntimeError("vector projection blocker evidence is invalid")
    return records, len(blockers)


def _metrics(
    candidate_set: QuestionClusterCandidateSet,
    *,
    blocker_count: int,
    decisions: tuple[QuestionClusterReviewDecision, ...] = (),
    accepted_cluster_count: int = 0,
    accepted_membership_count: int = 0,
) -> dict[str, int]:
    resolved_count = sum(
        decision.decision in {ReviewDecisionValue.ACCEPT, ReviewDecisionValue.REJECT}
        for decision in decisions
    )
    return {
        "candidate_count": candidate_set.candidate_count,
        "visible_occurrence_count": len(candidate_set.visible_occurrence_ids),
        "upstream_blocker_count": candidate_set.upstream_blocker_count,
        "unresolved_candidate_count": max(0, candidate_set.candidate_count - resolved_count),
        "accepted_cluster_count": accepted_cluster_count,
        "accepted_membership_count": accepted_membership_count,
        "blocker_count": blocker_count,
    }


def _payloads(
    snapshot: CorpusSnapshot,
    derivation: QuestionOccurrenceDerivation,
    candidate_set: QuestionClusterCandidateSet,
    *,
    clusters: tuple[QuestionCluster, ...] = (),
    memberships: tuple[QuestionClusterMembership, ...] = (),
    decisions: tuple[QuestionClusterReviewDecision, ...] = (),
    projection_blocker_count: int,
    duration_seconds: float,
) -> dict[str, bytes]:
    blocker_count = max(candidate_set.upstream_blocker_count, projection_blocker_count)
    metrics = _metrics(
        candidate_set,
        blocker_count=blocker_count,
        decisions=decisions,
        accepted_cluster_count=len(clusters),
        accepted_membership_count=len(memberships),
    )
    candidate_manifest = {
        "artifact_schema_version": "slice3.question-cluster-candidates.v1",
        "candidate_set": candidate_set.model_dump(mode="json"),
        "snapshot_id": snapshot.snapshot_id,
        "source_derivation_id": derivation.derivation_id,
    }
    cluster_manifest = {
        "artifact_schema_version": "slice3.question-clusters.v1",
        "accepted_decisions": [decision.model_dump(mode="json") for decision in decisions],
        "clusters": [cluster.model_dump(mode="json") for cluster in clusters],
        "memberships": [membership.model_dump(mode="json") for membership in memberships],
        "auto_accept": False,
        "published": False,
        "snapshot_id": snapshot.snapshot_id,
    }
    review_template = {
        "artifact_schema_version": "slice3.question-cluster-review-template.v1",
        "decisions": [],
        "human_review_required": True,
        "message": (
            "Question Cluster candidates are proposals only. Review both source locations "
            "and every feature reason before recording an audited decision."
        ),
        "published": False,
        "review_fields": [
            "candidate_id",
            "left_source_evidence",
            "right_source_evidence",
            "similarity_score",
            "similarity_reasons",
            "decision",
            "reviewer_user_id",
            "trace_id",
            "idempotency_key",
            "reason",
        ],
        "snapshot_id": snapshot.snapshot_id,
    }
    run_manifest = {
        "artifact_schema_version": "slice3.question-cluster-run.v1",
        "auto_accept": False,
        "candidate_set_id": candidate_set.candidate_set_id,
        "clustering_version": candidate_set.clustering_version,
        "complete": blocker_count == 0 and metrics["unresolved_candidate_count"] == 0,
        "derivation_id": derivation.derivation_id,
        "duration_seconds": round(duration_seconds, 6),
        "metrics": metrics,
        "published": False,
        "review_required": bool(blocker_count or metrics["unresolved_candidate_count"]),
        "snapshot_id": snapshot.snapshot_id,
        "status": (
            "blocked"
            if blocker_count
            else "review_required"
            if metrics["unresolved_candidate_count"]
            else "complete"
        ),
    }
    return {
        "candidate_manifest.json": _json_bytes(candidate_manifest),
        "cluster_manifest.json": _json_bytes(cluster_manifest),
        "review_template.json": _json_bytes(review_template),
        "run_manifest.json": _json_bytes(run_manifest),
    }


def _resolve_existing_bundle(
    output: Path,
    payloads: dict[str, bytes],
    *,
    snapshot: CorpusSnapshot,
    candidate_set: QuestionClusterCandidateSet,
) -> dict[str, object]:
    if (
        not output.is_dir()
        or {entry.name for entry in output.iterdir()} != _BUNDLE_FILES
        or not all(entry.is_file() for entry in output.iterdir())
    ):
        raise RuntimeError("existing Question Cluster output is partial or contaminated")
    try:
        stored = {name: (output / name).read_bytes() for name in _BUNDLE_FILES}
        artifact_manifest = json.loads(stored["artifact_manifest.json"])
        run_manifest = json.loads(stored["run_manifest.json"])
    except (OSError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("existing Question Cluster output is invalid") from exc
    expected_run = json.loads(payloads["run_manifest.json"])
    stored_run = dict(run_manifest) if isinstance(run_manifest, dict) else {}
    stored_run.pop("duration_seconds", None)
    expected_run.pop("duration_seconds", None)
    if (
        stored_run != expected_run
        or not isinstance(artifact_manifest, dict)
        or artifact_manifest.get("artifact_schema_version")
        != "slice3.question-cluster-artifacts.v1"
        or artifact_manifest.get("published") is not False
        or artifact_manifest.get("run_id") != candidate_set.candidate_set_id
        or artifact_manifest.get("snapshot_id") != snapshot.snapshot_id
    ):
        raise RuntimeError("existing Question Cluster output conflicts")
    files = artifact_manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(payloads):
        raise RuntimeError("existing Question Cluster artifact manifest is invalid")
    for name, payload in payloads.items():
        stored_payload = stored[name]
        if name == "run_manifest.json":
            try:
                stored_run_for_compare = json.loads(stored_payload)
                expected_run_for_compare = json.loads(payload)
            except (TypeError, json.JSONDecodeError) as exc:
                raise RuntimeError("existing Question Cluster run manifest is invalid") from exc
            if not isinstance(stored_run_for_compare, dict) or not isinstance(
                expected_run_for_compare,
                dict,
            ):
                raise RuntimeError("existing Question Cluster run manifest is invalid")
            stored_run_for_compare.pop("duration_seconds", None)
            expected_run_for_compare.pop("duration_seconds", None)
            same_content = stored_run_for_compare == expected_run_for_compare
        else:
            same_content = stored_payload == payload
        if (
            files.get(name)
            != {
                "sha256": sha256(stored_payload).hexdigest(),
                "size_bytes": len(stored_payload),
            }
            or not same_content
        ):
            raise RuntimeError("existing Question Cluster bundle failed integrity verification")
    return cast(dict[str, object], json.loads(stored["run_manifest.json"]))


def _publish(
    output: Path,
    payloads: dict[str, bytes],
    *,
    snapshot: CorpusSnapshot,
    candidate_set: QuestionClusterCandidateSet,
) -> dict[str, object]:
    if output.exists():
        return _resolve_existing_bundle(
            output,
            payloads,
            snapshot=snapshot,
            candidate_set=candidate_set,
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        for name, payload in payloads.items():
            _atomic_write(stage / name, payload)
        artifact_manifest = {
            "artifact_schema_version": "slice3.question-cluster-artifacts.v1",
            "files": {
                name: {"sha256": sha256(payload).hexdigest(), "size_bytes": len(payload)}
                for name, payload in payloads.items()
            },
            "published": False,
            "run_id": candidate_set.candidate_set_id,
            "snapshot_id": snapshot.snapshot_id,
        }
        _atomic_write(stage / "artifact_manifest.json", _json_bytes(artifact_manifest))
        if {entry.name for entry in stage.iterdir()} != _BUNDLE_FILES:
            raise RuntimeError("staged Question Cluster bundle contains unexpected files")
        try:
            os.rename(stage, output)
        except FileExistsError:
            return _resolve_existing_bundle(
                output,
                payloads,
                snapshot=snapshot,
                candidate_set=candidate_set,
            )
        stage = Path()
        return cast(dict[str, object], json.loads(payloads["run_manifest.json"]))
    finally:
        if stage != Path():
            shutil.rmtree(stage, ignore_errors=True)


def run(
    *,
    snapshot_path: Path,
    occurrences_path: Path,
    projection_path: Path,
    output: Path,
    database_url: str | None = None,
) -> dict[str, object]:
    """Read frozen upstream artifacts and publish an unpublished review bundle."""

    _ensure_output_is_safe(output)
    started = time.monotonic()
    snapshot = _load_snapshot(snapshot_path)
    derivation = _load_occurrences(occurrences_path, snapshot)
    records, projection_blocker_count = _load_projection(
        projection_path,
        snapshot,
        derivation,
    )
    context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="slice3-clustering-cli",
        trace_id=f"question-clustering:{derivation.derivation_id}",
        purpose="generate-review-only-question-cluster-candidates",
    )
    candidate_set = generate_question_cluster_candidates(
        records,
        derivation.occurrences,
        context=context,
        snapshot_id=snapshot.snapshot_id,
        upstream_blocker_count=max(derivation.blocked_count, projection_blocker_count),
    )
    clusters: tuple[QuestionCluster, ...] = ()
    memberships: tuple[QuestionClusterMembership, ...] = ()
    decisions: tuple[QuestionClusterReviewDecision, ...] = ()
    if database_url is not None:
        SQLAlchemyCorpusSnapshotRepository(database_url).store_snapshot(snapshot)
        repository = SQLAlchemyCorpusQuestionClusterRepository(database_url)
        repository.store_candidate_set(snapshot, candidate_set)
        current_candidate_ids = {item.candidate_id for item in candidate_set.candidates}
        decisions = tuple(
            item
            for item in repository.list_decisions(snapshot.snapshot_id)
            if item.clustering_version == candidate_set.clustering_version
            and item.candidate_id in current_candidate_ids
        )
        clusters = tuple(
            item
            for item in repository.list_clusters(snapshot.snapshot_id)
            if item.clustering_version == candidate_set.clustering_version
            and item.origin_candidate_id in current_candidate_ids
        )
        current_cluster_ids = {item.cluster_id for item in clusters}
        memberships = tuple(
            item
            for item in repository.list_memberships(
                snapshot.snapshot_id,
                candidate_set.clustering_version,
            )
            if item.cluster_id in current_cluster_ids
        )
    payloads = _payloads(
        snapshot,
        derivation,
        candidate_set,
        clusters=clusters,
        memberships=memberships,
        decisions=decisions,
        projection_blocker_count=projection_blocker_count,
        duration_seconds=time.monotonic() - started,
    )
    return _publish(
        output,
        payloads,
        snapshot=snapshot,
        candidate_set=candidate_set,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-clustering")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--occurrences", type=Path, default=DEFAULT_OCCURRENCES)
    parser.add_argument("--projection", type=Path, default=DEFAULT_PROJECTION)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--database-url", help="optional pre-migrated review database URL")
    args = parser.parse_args(argv)
    print(
        json.dumps(
            run(
                snapshot_path=args.snapshot,
                occurrences_path=args.occurrences,
                projection_path=args.projection,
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
