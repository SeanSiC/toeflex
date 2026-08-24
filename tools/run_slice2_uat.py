"""Run one real, read-only Reading package through the Slice 2 contract path."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import create_engine
from toeflex_cloud.content_library import (
    ContentLibrary,
    SourceAsset,
    SourcePackage,
    SQLiteContentRepository,
    convert_structuring_result,
)
from toeflex_cloud.identity_institution import (
    ActorContext,
    AuthorizationService,
    Institution,
    Membership,
    Role,
    User,
)
from toeflex_cloud.structuring_orchestration import (
    NodeAuthenticator,
    SQLiteStructuringOrchestrationRepository,
    StructuringJobRequest,
    StructuringOrchestrationService,
)
from toeflex_contracts import (
    ArtifactManifest,
    ErrorOutcome,
    ProcessingNodeCapability,
    Progress,
    RetentionPolicy,
    SourceAssetRef,
    StructuringJob,
    TaskAccessDescriptor,
    TraceContext,
)
from toeflex_processing_node import (
    ApplePDFVisionAdapter,
    AppleReadingStructuringHandler,
    AtomicDirectoryArtifactPublisher,
    FileCoordinatorStateStore,
    ProcessingNodeCoordinator,
    coordinator_capability,
)

if TYPE_CHECKING:
    from tools.migrations import apply
elif __package__ in (None, ""):
    from migrations import apply
else:
    from tools.migrations import apply

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = (REPOSITORY_ROOT / "sample_data").resolve()
LOCAL_ROOT = (REPOSITORY_ROOT / ".local").resolve()
NODE_ID = "slice2-apple-node"
NODE_TOKEN = "slice2-local-uat-token"
INSTITUTION_ID = "slice2-institution"
EDITOR_ID = "slice2-editor"


def _digest_bytes(value: bytes) -> str:
    return sha256(value).hexdigest()


def _digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fixture(path: Path) -> tuple[Path, str]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("fixture manifest must be a JSON object")
    source_value = document.get("source_path")
    expected_sha256 = document.get("expected_sha256")
    if not isinstance(source_value, str) or not isinstance(expected_sha256, str):
        raise ValueError("fixture manifest requires source_path and expected_sha256")
    source = (REPOSITORY_ROOT / source_value).resolve()
    if not source.is_relative_to(SAMPLE_ROOT) or not source.is_file():
        raise ValueError("fixture must resolve to an authorized sample_data file")
    return source, expected_sha256


def _bounded_local(path: Path, *, label: str) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(LOCAL_ROOT) or resolved == LOCAL_ROOT:
        raise ValueError(f"{label} must be a bounded .local path")
    return resolved


def _authorization() -> AuthorizationService:
    return AuthorizationService(
        institutions=(
            Institution(
                institution_id=INSTITUTION_ID,
                version=1,
                name="Slice 2 UAT Institution",
            ),
        ),
        users=(User(user_id=EDITOR_ID, version=1, display_name="Slice 2 UAT Editor"),),
        memberships=(
            Membership(
                membership_id="slice2-editor-membership",
                institution_id=INSTITUTION_ID,
                user_id=EDITOR_ID,
                version=1,
                roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
            ),
        ),
    )


def _capability() -> ProcessingNodeCapability:
    return coordinator_capability(
        node_id=NODE_ID,
        profile_id="apple-silicon-reading",
        profile_version="1.0.0",
        registered_task_handlers=("structuring",),
        capabilities=("document-parse", "layout-analysis", "ocr"),
    )


class _CloudClient:
    def __init__(self, service: StructuringOrchestrationService) -> None:
        self._service = service

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    def register(self, capability: ProcessingNodeCapability) -> None:
        self._service.register_node(capability, token=NODE_TOKEN, now=self._now())

    def pull(self) -> StructuringJob | None:
        return self._service.lease_next(
            NODE_ID,
            token=NODE_TOKEN,
            now=self._now(),
            lease_duration=timedelta(minutes=30),
        )

    def heartbeat(self, job: StructuringJob, progress: Progress) -> None:
        self._service.heartbeat(
            NODE_ID,
            token=NODE_TOKEN,
            institution_scope_id=job.institution_scope_id,
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            progress=progress,
            now=self._now(),
        )

    def submit_result(self, result: ArtifactManifest) -> None:
        self._service.submit_result(
            NODE_ID,
            token=NODE_TOKEN,
            result=result,
            now=self._now(),
        )

    def report_failure(self, job: StructuringJob, failure: ErrorOutcome) -> None:
        self._service.report_failure(
            NODE_ID,
            token=NODE_TOKEN,
            institution_scope_id=job.institution_scope_id,
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            failure=failure,
            now=self._now(),
        )


class _SourceReader:
    def __init__(self, source: Path, expected_sha256: str) -> None:
        self._source = source
        self._expected_sha256 = expected_sha256

    def fetch(self, access: TaskAccessDescriptor, asset: SourceAssetRef) -> bytes:
        if (
            access.access_type != "input"
            or access.operation != "read"
            or access.asset_ids != (asset.asset_id,)
            or asset.sha256 != self._expected_sha256
        ):
            raise PermissionError("source read is outside the exact task scope")
        payload = self._source.read_bytes()
        if _digest_bytes(payload) != asset.sha256:
            raise ValueError("source changed before task-scoped read")
        return payload


def _write_json(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def _artifact_inventory(root: Path) -> list[dict[str, object]]:
    files = sorted(path for path in root.rglob("*") if path.is_file())
    if any(path.name == ".DS_Store" for path in files):
        raise RuntimeError("unexpected .DS_Store in Slice 2 UAT output")
    return [
        {
            "path": path.relative_to(root).as_posix(),
            "sha256": _digest(path),
            "size_bytes": path.stat().st_size,
        }
        for path in files
        if path.name != "run_manifest.json"
    ]


def run(
    *,
    fixture_manifest: Path,
    helper: Path,
    database_url: str,
    output_root: Path,
    run_id: str,
) -> Path:
    source, expected_sha256 = _fixture(fixture_manifest)
    output_root = _bounded_local(output_root, label="UAT output root")
    final = output_root / run_id
    if final.exists():
        existing = json.loads((final / "run_manifest.json").read_text(encoding="utf-8"))
        if (
            not isinstance(existing, dict)
            or existing.get("status") != "complete"
            or existing.get("source_sha256") != expected_sha256
            or _digest(source) != expected_sha256
        ):
            raise RuntimeError("existing Slice 2 UAT output conflicts")
        return final

    before_stat = source.stat()
    before_sha256 = _digest(source)
    if before_sha256 != expected_sha256:
        raise ValueError("fixture digest does not match the authorized manifest")
    output_root.mkdir(parents=True, exist_ok=True)
    partial = output_root / f".{run_id}.partial-{uuid4().hex}"
    partial.mkdir()
    try:
        apply(database_url)
        engine = create_engine(database_url)
        orchestration = StructuringOrchestrationService(
            SQLiteStructuringOrchestrationRepository(engine),
            NodeAuthenticator.from_tokens({NODE_ID: NODE_TOKEN}),
        )
        now = datetime.now(UTC)
        source_package = SourcePackage(
            source_package_id="slice2-real-reading-package",
            version=1,
            institution_id=INSTITUTION_ID,
            asset_ids=frozenset({"slice2-real-reading-pdf"}),
        )
        source_asset = SourceAsset(
            source_asset_id="slice2-real-reading-pdf",
            version=1,
            source_package_id=source_package.source_package_id,
            filename=source.name,
            source_sha256=before_sha256,
        )
        request = StructuringJobRequest(
            job_id="slice2-real-reading-job",
            institution_scope_id=INSTITUTION_ID,
            source_package_id=source_package.source_package_id,
            requested_by_user_id=EDITOR_ID,
            trace=TraceContext(
                trace_id="slice2-real-reading-trace",
                span_id="slice2-real-reading-request",
            ),
            idempotency_key="slice2-real-reading-request",
            quality_profile="publication",
            required_capabilities=("document-parse", "layout-analysis", "ocr"),
            input_assets=(
                SourceAssetRef(asset_id=source_asset.source_asset_id, sha256=before_sha256),
            ),
            output_artifact_ids=("slice2-reading-draft", "slice2-reading-overlay"),
            requested_at=now,
            retention=RetentionPolicy(
                cleanup_required=True,
                temporary_data_ttl_seconds=3600,
            ),
            source_manifest_sha256=_digest_bytes(
                f"{source_package.source_package_id}:{source_asset.source_asset_id}:"
                f"{before_sha256}".encode()
            ),
        )
        orchestration.request_job(request)
        publisher = AtomicDirectoryArtifactPublisher(partial / "node-artifacts")
        coordinator = ProcessingNodeCoordinator(
            capability=_capability(),
            client=_CloudClient(orchestration),
            asset_reader=_SourceReader(source, before_sha256),
            artifact_publisher=publisher,
            handlers={
                "structuring": AppleReadingStructuringHandler(
                    ApplePDFVisionAdapter(helper, timeout_seconds=600),
                    clock=lambda: datetime.now(UTC),
                )
            },
            state_store=FileCoordinatorStateStore(partial / "node-state.json"),
            workspace_root=partial / "workspaces",
            clock=lambda: datetime.now(UTC),
        )
        outcome = coordinator.run_once()
        if outcome.status != "succeeded":
            raise RuntimeError(f"Processing Node UAT failed: {outcome.failure_code}")
        record = orchestration.job(request.job_id, INSTITUTION_ID)
        manifest = record.result
        if manifest is None or record.state != "succeeded":
            raise RuntimeError("orchestration did not retain the complete result")
        # Exact duplicate result submission must be a no-op.
        duplicate = orchestration.submit_result(
            NODE_ID,
            token=NODE_TOKEN,
            result=manifest,
            now=datetime.now(UTC),
        )
        if duplicate != record:
            raise RuntimeError("duplicate result resubmission was not idempotent")

        draft_payload = publisher.read_published(manifest, "slice2-reading-draft")
        overlay_payload = publisher.read_published(manifest, "slice2-reading-overlay")
        conversion = convert_structuring_result(
            manifest,
            draft_payload,
            source_package,
            (source_asset,),
        )
        content_repository = SQLiteContentRepository(engine)
        content_library = ContentLibrary(
            _authorization(),
            content_repository,
            clock=lambda: datetime.now(UTC),
        )
        receipt = content_library.accept_structuring_result(
            ActorContext(
                actor_user_id=EDITOR_ID,
                institution_id=INSTITUTION_ID,
                trace_id="slice2-real-reading-content-trace",
                idempotency_key="slice2-real-reading-content-accept",
            ),
            conversion,
        )
        if (
            content_library.accept_structuring_result(
                ActorContext(
                    actor_user_id=EDITOR_ID,
                    institution_id=INSTITUTION_ID,
                    trace_id="slice2-real-reading-content-trace",
                    idempotency_key="slice2-real-reading-content-accept",
                ),
                conversion,
            )
            != receipt
        ):
            raise RuntimeError("draft acceptance retry was not idempotent")

        review = partial / "review"
        review.mkdir()
        (review / "processing_draft.json").write_bytes(draft_payload)
        (review / "source_overlay.zip").write_bytes(overlay_payload)
        _write_json(
            review / "source_inventory.json",
            {
                "source_path": source.relative_to(REPOSITORY_ROOT).as_posix(),
                "source_sha256": before_sha256,
                "source_size_bytes": before_stat.st_size,
                "source_mtime_ns": before_stat.st_mtime_ns,
                "source_package": source_package.model_dump(mode="json"),
                "source_assets": [source_asset.model_dump(mode="json")],
            },
        )
        _write_json(review / "job_record.json", record.model_dump(mode="json"))
        _write_json(
            review / "job_events.json",
            [
                event.model_dump(mode="json")
                for event in orchestration.events(request.job_id, INSTITUTION_ID)
            ],
        )
        _write_json(review / "artifact_manifest.json", manifest.model_dump(mode="json"))
        _write_json(
            review / "structured_draft.json",
            receipt.conversion.structured_draft.model_dump(mode="json"),
        )
        _write_json(
            review / "quality_findings.json",
            [
                finding.model_dump(mode="json")
                for finding in receipt.conversion.structured_draft.quality_findings
            ],
        )
        processing_draft = json.loads(draft_payload)
        if not isinstance(processing_draft, Mapping):
            raise RuntimeError("structured artifact is not a JSON object")
        _write_json(review / "processing_metrics.json", processing_draft["benchmark"])

        after_stat = source.stat()
        after_sha256 = _digest(source)
        if (
            after_sha256 != before_sha256
            or after_stat.st_size != before_stat.st_size
            or after_stat.st_mtime_ns != before_stat.st_mtime_ns
        ):
            raise RuntimeError("real fixture changed during Slice 2 UAT")
        artifacts = _artifact_inventory(partial)
        _write_json(
            partial / "run_manifest.json",
            {
                "schema_version": "1.0.0",
                "run_id": run_id,
                "status": "complete",
                "source_sha256": before_sha256,
                "source_unchanged": True,
                "job_id": record.request.job_id,
                "attempt_id": record.attempts[-1].attempt_id,
                "result_id": manifest.result_id,
                "result_status": record.state,
                "cleanup_status": manifest.cleanup.status,
                "duplicate_result_idempotent": True,
                "draft_acceptance_idempotent": True,
                "publication_state": "unpublished",
                "review_required": True,
                "source_evidence_count": len(manifest.source_evidence),
                "quality_finding_count": len(receipt.conversion.structured_draft.quality_findings),
                "artifacts": artifacts,
            },
        )
        partial.replace(final)
        return final
    except Exception:
        # Preserve failed partial evidence for diagnosis without ever labelling it complete.
        raise


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixture-manifest",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "slice2-real-sample.json",
    )
    parser.add_argument(
        "--helper",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "bin" / "apple-pdf-vision",
    )
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    output = run(
        fixture_manifest=args.fixture_manifest.resolve(),
        helper=args.helper.resolve(),
        database_url=args.database_url,
        output_root=args.output_root.resolve(),
        run_id=args.run_id,
    )
    print(
        json.dumps(
            {
                "output": str(output),
                "run_manifest_sha256": _digest(output / "run_manifest.json"),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
