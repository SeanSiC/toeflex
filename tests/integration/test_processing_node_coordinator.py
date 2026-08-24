"""Contract tests for the pull-only Processing Node coordinator."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from toeflex_cloud.structuring_orchestration import (
    NodeAuthenticator,
    SQLiteStructuringOrchestrationRepository,
    StructuringJobRequest,
    StructuringOrchestrationService,
)
from toeflex_contracts import (
    ArtifactEntry,
    ArtifactManifest,
    ErrorOutcome,
    EvidenceLocator,
    ProcessingNodeCapability,
    Progress,
    RetentionPolicy,
    SourceAssetRef,
    SourceEvidence,
    StructuringJob,
    TaskAccessDescriptor,
    TraceContext,
    VersionRef,
    load_contract,
)
from toeflex_processing_node import (
    ArtifactPublicationError,
    ArtifactPublisher,
    AtomicDirectoryArtifactPublisher,
    CleanupBlockedError,
    FileCoordinatorStateStore,
    GeneratedArtifact,
    HandlerOutput,
    ProcessingNodeCoordinator,
    TaskHandler,
    WorkspaceCleaner,
    coordinator_capability,
)

from tools.migrations import apply

NOW = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
TOKEN = "processing-node-secret"
SOURCE_BYTES = b"synthetic reading source"
SOURCE_HASH = sha256(SOURCE_BYTES).hexdigest()
ARTIFACT_BYTES = b'{"kind":"structured-draft","status":"unpublished"}'


class Clock:
    def __init__(self, value: datetime = NOW) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


class InProcessCloudClient:
    """Outbound client adapter used to contract-test cloud/node interaction."""

    def __init__(
        self,
        service: StructuringOrchestrationService,
        clock: Clock,
        *,
        mutate_pulled: Callable[[StructuringJob], StructuringJob] | None = None,
        fail_submit_once: bool = False,
    ) -> None:
        self._service = service
        self._clock = clock
        self._mutate_pulled = mutate_pulled
        self._fail_submit_once = fail_submit_once
        self.submissions = 0
        self.failures: list[str] = []

    def register(self, capability: ProcessingNodeCapability) -> None:
        self._service.register_node(capability, token=TOKEN, now=self._clock())

    def pull(self) -> StructuringJob | None:
        job = self._service.lease_next(
            "node-a",
            token=TOKEN,
            now=self._clock(),
            lease_duration=timedelta(minutes=10),
        )
        if job is not None and self._mutate_pulled is not None:
            return self._mutate_pulled(job)
        return job

    def heartbeat(self, job: StructuringJob, progress: Progress) -> None:
        self._service.heartbeat(
            "node-a",
            token=TOKEN,
            institution_scope_id=job.institution_scope_id,
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            progress=progress,
            now=self._clock(),
        )

    def submit_result(self, result: ArtifactManifest) -> None:
        self.submissions += 1
        if self._fail_submit_once:
            self._fail_submit_once = False
            raise ConnectionError("synthetic result transport interruption")
        self._service.submit_result(
            "node-a",
            token=TOKEN,
            result=result,
            now=self._clock(),
        )

    def report_failure(self, job: StructuringJob, failure: ErrorOutcome) -> None:
        self.failures.append(failure.code)
        self._service.report_failure(
            "node-a",
            token=TOKEN,
            institution_scope_id=job.institution_scope_id,
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            failure=failure,
            now=self._clock(),
        )


class ScopedAssetReader:
    def __init__(self) -> None:
        self.requests: list[str] = []

    def fetch(self, access: TaskAccessDescriptor, asset: SourceAssetRef) -> bytes:
        assert access.access_type == "input"
        assert access.operation == "read"
        assert access.asset_ids == (asset.asset_id,)
        self.requests.append(asset.asset_id)
        return SOURCE_BYTES


class SyntheticHandler(TaskHandler):
    def handle(
        self,
        job: StructuringJob,
        assets: Mapping[str, bytes],
        workspace: Path,
    ) -> HandlerOutput:
        assert tuple(assets) == (job.input_assets[0].asset_id,)
        (workspace / "sensitive-source.tmp").write_bytes(next(iter(assets.values())))
        evidence = SourceEvidence(
            evidence_id=f"evidence-{job.attempt_id}",
            asset_id=job.input_assets[0].asset_id,
            source_sha256=job.input_assets[0].sha256,
            locator=EvidenceLocator(
                kind="page_region",
                page=1,
                x=10,
                y=20,
                width=100,
                height=40,
                page_width=960,
                page_height=540,
                coordinate_unit="points",
                coordinate_origin="top_left",
            ),
        )
        return HandlerOutput(
            artifacts=(
                GeneratedArtifact(
                    artifact_id=job.output_access.artifact_ids[0],
                    artifact_type="structured-draft",
                    payload=ARTIFACT_BYTES,
                    evidence_ids=(evidence.evidence_id,),
                ),
            ),
            source_evidence=(evidence,),
            runtime_versions=(VersionRef(name="synthetic-handler", version="1.0.0"),),
            progress=Progress(processed_units=1, total_units=1),
        )


class FailingCleaner:
    def cleanup(self, workspace: Path) -> None:
        raise OSError("synthetic cleanup failure")


class PartialPublisher(ArtifactPublisher):
    def __init__(self, marker: Path) -> None:
        self._marker = marker

    def stage(
        self,
        job: StructuringJob,
        artifacts: tuple[GeneratedArtifact, ...],
    ) -> tuple[ArtifactEntry, ...]:
        self._marker.parent.mkdir(parents=True, exist_ok=True)
        self._marker.write_bytes(artifacts[0].payload[:4])
        raise ArtifactPublicationError("synthetic partial upload")

    def commit(self, manifest: ArtifactManifest) -> None:
        raise AssertionError("a partial stage must never commit")

    def abort(self, job_id: str, attempt_id: str) -> None:
        self._marker.unlink(missing_ok=True)


def capability() -> ProcessingNodeCapability:
    return coordinator_capability(
        node_id="node-a",
        profile_id="apple-silicon-reading",
        profile_version="1.0.0",
        registered_task_handlers=("structuring",),
        capabilities=("document-parse", "layout-analysis"),
    )


def request(job_id: str = "job-node") -> StructuringJobRequest:
    return StructuringJobRequest(
        job_id=job_id,
        institution_scope_id="institution-a",
        source_package_id="package-node",
        requested_by_user_id="editor-a",
        trace=TraceContext(trace_id=f"trace-{job_id}", span_id=f"span-{job_id}"),
        idempotency_key=f"request-{job_id}",
        quality_profile="publication",
        required_capabilities=("document-parse", "layout-analysis"),
        input_assets=(SourceAssetRef(asset_id="asset-node", sha256=SOURCE_HASH),),
        output_artifact_ids=("artifact-node",),
        requested_at=NOW,
        retention=RetentionPolicy(
            cleanup_required=True,
            temporary_data_ttl_seconds=3600,
        ),
        source_manifest_sha256=SOURCE_HASH,
    )


def cloud_runtime(tmp_path: Path) -> StructuringOrchestrationService:
    url = f"sqlite:///{tmp_path / 'cloud.sqlite3'}"
    apply(url)
    return StructuringOrchestrationService(
        SQLiteStructuringOrchestrationRepository(create_engine(url)),
        NodeAuthenticator.from_tokens({"node-a": TOKEN}),
    )


def coordinator(
    tmp_path: Path,
    client: InProcessCloudClient,
    clock: Clock,
    *,
    handlers: Mapping[str, TaskHandler] | None = None,
    publisher: ArtifactPublisher | None = None,
    cleaner: WorkspaceCleaner | None = None,
) -> ProcessingNodeCoordinator:
    return ProcessingNodeCoordinator(
        capability=capability(),
        client=client,
        asset_reader=ScopedAssetReader(),
        artifact_publisher=publisher or AtomicDirectoryArtifactPublisher(tmp_path / "published"),
        handlers=handlers if handlers is not None else {"structuring": SyntheticHandler()},
        state_store=FileCoordinatorStateStore(tmp_path / "state" / "coordinator.json"),
        workspace_root=tmp_path / "workspaces",
        clock=clock,
        cleaner=cleaner,
    )


def test_pull_heartbeat_atomic_publication_cleanup_and_no_command_port(
    tmp_path: Path,
) -> None:
    cloud = cloud_runtime(tmp_path)
    cloud.request_job(request())
    clock = Clock(NOW + timedelta(minutes=1))
    client = InProcessCloudClient(cloud, clock)
    reader = ScopedAssetReader()
    publisher = AtomicDirectoryArtifactPublisher(tmp_path / "published")
    node = ProcessingNodeCoordinator(
        capability=capability(),
        client=client,
        asset_reader=reader,
        artifact_publisher=publisher,
        handlers={"structuring": SyntheticHandler()},
        state_store=FileCoordinatorStateStore(tmp_path / "state.json"),
        workspace_root=tmp_path / "workspaces",
        clock=clock,
    )

    outcome = node.run_once()
    assert outcome.status == "succeeded"
    stored = cloud.job("job-node", "institution-a")
    assert stored.state == "succeeded"
    assert stored.result is not None
    assert stored.result.cleanup.status == "completed"
    assert reader.requests == ["asset-node"]
    assert not (tmp_path / "state.json").exists()
    assert not any((tmp_path / "workspaces").iterdir())
    completed = tuple((tmp_path / "published" / "completed").iterdir())
    assert len(completed) == 1
    assert (completed[0] / "artifact_manifest.json").is_file()
    assert publisher.read_published(stored.result, "artifact-node") == ARTIFACT_BYTES
    assert not hasattr(node, "execute")

    leased_contract = stored.attempts[0].leased_job.model_dump(mode="json")
    leased_contract["command"] = "arbitrary remote command"
    with pytest.raises(ValueError):
        load_contract("structuring_job", leased_contract)


def test_invalid_handler_and_expired_access_are_reported_without_publication(
    tmp_path: Path,
) -> None:
    cloud = cloud_runtime(tmp_path)
    cloud.request_job(request("job-handler"))
    clock = Clock(NOW + timedelta(minutes=1))
    invalid_client = InProcessCloudClient(cloud, clock)
    invalid = coordinator(tmp_path, invalid_client, clock, handlers={})
    outcome = invalid.run_once()
    assert outcome.failure_code == "HANDLER_NOT_REGISTERED"
    assert cloud.job("job-handler", "institution-a").state == "failed"

    cloud.request_job(request("job-expired"))

    def expire_access(job: StructuringJob) -> StructuringJob:
        expired = job.input_access.model_copy(
            update={"expires_at": job.input_access.issued_at + timedelta(seconds=1)}
        )
        clock.value = job.input_access.issued_at + timedelta(seconds=2)
        return job.model_copy(update={"input_access": expired})

    expired_client = InProcessCloudClient(cloud, clock, mutate_pulled=expire_access)
    expired_node = coordinator(tmp_path / "expired", expired_client, clock)
    expired_outcome = expired_node.run_once()
    assert expired_outcome.failure_code == "TASK_ACCESS_EXPIRED"
    assert cloud.job("job-expired", "institution-a").state == "retry_wait"
    assert not (tmp_path / "expired" / "published" / "completed").exists()


def test_partial_stage_never_submits_a_complete_result(tmp_path: Path) -> None:
    cloud = cloud_runtime(tmp_path)
    cloud.request_job(request())
    clock = Clock(NOW + timedelta(minutes=1))
    client = InProcessCloudClient(cloud, clock)
    marker = tmp_path / "partial" / "visible.partial"
    node = coordinator(
        tmp_path,
        client,
        clock,
        publisher=PartialPublisher(marker),
    )

    outcome = node.run_once()
    assert outcome.failure_code == "ARTIFACT_STAGING_FAILED"
    assert client.submissions == 0
    assert not marker.exists()
    stored = cloud.job("job-node", "institution-a")
    assert stored.result is None
    assert stored.state == "retry_wait"


def test_cleanup_failure_blocks_work_until_restart_cleanup_succeeds(tmp_path: Path) -> None:
    cloud = cloud_runtime(tmp_path)
    cloud.request_job(request())
    clock = Clock(NOW + timedelta(minutes=1))
    client = InProcessCloudClient(cloud, clock)
    blocked = coordinator(
        tmp_path,
        client,
        clock,
        cleaner=FailingCleaner(),
    )

    outcome = blocked.run_once()
    assert outcome.status == "blocked"
    assert outcome.failure_code == "CLEANUP_FAILED"
    with pytest.raises(CleanupBlockedError):
        blocked.run_once()
    state_path = tmp_path / "state" / "coordinator.json"
    assert state_path.exists()
    assert any((tmp_path / "workspaces").iterdir())

    recovered = coordinator(tmp_path, InProcessCloudClient(cloud, clock), clock)
    recovered.start()
    assert not state_path.exists()
    assert not any((tmp_path / "workspaces").iterdir())


def test_published_result_is_resubmitted_after_transport_restart(tmp_path: Path) -> None:
    cloud = cloud_runtime(tmp_path)
    cloud.request_job(request())
    clock = Clock(NOW + timedelta(minutes=1))
    interrupted_client = InProcessCloudClient(cloud, clock, fail_submit_once=True)
    interrupted = coordinator(tmp_path, interrupted_client, clock)

    with pytest.raises(ConnectionError):
        interrupted.run_once()
    assert cloud.job("job-node", "institution-a").state == "running"
    state_path = tmp_path / "state" / "coordinator.json"
    assert state_path.exists()

    resumed_client = InProcessCloudClient(cloud, clock)
    resumed = coordinator(tmp_path, resumed_client, clock)
    resumed.start()
    assert resumed_client.submissions == 1
    assert cloud.job("job-node", "institution-a").state == "succeeded"
    assert not state_path.exists()
    assert len(tuple((tmp_path / "published" / "completed").iterdir())) == 1
