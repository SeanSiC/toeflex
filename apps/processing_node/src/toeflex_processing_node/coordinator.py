"""Pull-only Processing Node coordinator with registered task handlers."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Mapping
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict
from toeflex_contracts import (
    CONTRACT_VERSION,
    ArtifactManifest,
    CleanupOutcome,
    ErrorOutcome,
    ProcessingNodeCapability,
    Progress,
    QualityFinding,
    SourceAssetRef,
    SourceEvidence,
    StructuringJob,
    TaskAccessDescriptor,
    VersionRef,
    validate_capability_compatibility,
)

from .artifacts import ArtifactPublicationError, ArtifactPublisher, GeneratedArtifact
from .state import CoordinatorRecoveryState, CoordinatorStateStore

FailureClassification = Literal[
    "validation",
    "version_mismatch",
    "authorization",
    "not_found",
    "conflict",
    "review_required",
    "unsupported",
    "resource_exhaustion",
    "timeout",
    "dependency",
    "internal",
]


class CloudJobClient(Protocol):
    """Outbound-only client; credentials and transport stay inside its adapter."""

    def register(self, capability: ProcessingNodeCapability) -> None: ...

    def pull(self) -> StructuringJob | None: ...

    def heartbeat(self, job: StructuringJob, progress: Progress) -> None: ...

    def submit_result(self, result: ArtifactManifest) -> None: ...

    def report_failure(self, job: StructuringJob, failure: ErrorOutcome) -> None: ...


class TaskAssetReader(Protocol):
    """Read exactly one asset through the job's short-lived descriptor."""

    def fetch(
        self,
        access: TaskAccessDescriptor,
        asset: SourceAssetRef,
    ) -> bytes: ...


class HandlerOutput(BaseModel):
    """Vendor-neutral handler output used to build the atomic result manifest."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    artifacts: tuple[GeneratedArtifact, ...]
    source_evidence: tuple[SourceEvidence, ...]
    quality_findings: tuple[QualityFinding, ...] = ()
    model_versions: tuple[VersionRef, ...] = ()
    runtime_versions: tuple[VersionRef, ...]
    progress: Progress


class TaskHandler(Protocol):
    """Locally registered implementation for a versioned task type."""

    def handle(
        self,
        job: StructuringJob,
        assets: Mapping[str, bytes],
        workspace: Path,
    ) -> HandlerOutput: ...


class WorkspaceCleaner(Protocol):
    """Cleanup port used for normal completion and crash recovery."""

    def cleanup(self, workspace: Path) -> None: ...


class DirectoryWorkspaceCleaner:
    """Remove one coordinator-created task workspace."""

    def cleanup(self, workspace: Path) -> None:
        if workspace.exists():
            shutil.rmtree(workspace)


class CoordinatorRun(BaseModel):
    """Safe observable outcome for one pull iteration."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    status: Literal["idle", "succeeded", "failed", "blocked"]
    job_id: str | None = None
    attempt_id: str | None = None
    failure_code: str | None = None


class CleanupBlockedError(RuntimeError):
    """Sensitive work remains and the node must not accept another task."""


class ProcessingNodeCoordinator:
    """Pull, dispatch, stage, clean, atomically publish, and submit one task."""

    def __init__(
        self,
        *,
        capability: ProcessingNodeCapability,
        client: CloudJobClient,
        asset_reader: TaskAssetReader,
        artifact_publisher: ArtifactPublisher,
        handlers: Mapping[str, TaskHandler],
        state_store: CoordinatorStateStore,
        workspace_root: Path,
        clock: Callable[[], datetime],
        cleaner: WorkspaceCleaner | None = None,
    ) -> None:
        self._capability = capability
        self._client = client
        self._asset_reader = asset_reader
        self._artifact_publisher = artifact_publisher
        self._handlers = dict(handlers)
        self._state_store = state_store
        self._workspace_root = workspace_root
        self._clock = clock
        self._cleaner = cleaner or DirectoryWorkspaceCleaner()
        self._started = False
        self._blocked = False

    def _safe_workspace(self, value: str) -> Path:
        root = self._workspace_root.resolve()
        workspace = Path(value).resolve()
        if workspace == root or not workspace.is_relative_to(root):
            raise CleanupBlockedError("recovery workspace is outside the configured root")
        return workspace

    def start(self) -> None:
        if self._started:
            return
        self._client.register(self._capability)
        self._started = True
        self.recover()

    def recover(self) -> None:
        state = self._state_store.load()
        if state is None:
            self._blocked = False
            return
        if state.phase in {"active", "blocked"}:
            workspace = self._safe_workspace(state.workspace_path)
            try:
                self._artifact_publisher.abort(state.job_id, state.attempt_id)
                self._cleaner.cleanup(workspace)
            except Exception as exc:
                self._blocked = True
                blocked = state.model_copy(update={"phase": "blocked", "updated_at": self._clock()})
                self._state_store.save(blocked)
                raise CleanupBlockedError("interrupted task cleanup failed") from exc
            self._state_store.clear()
            self._blocked = False
            return
        manifest = state.manifest
        if manifest is None:
            self._blocked = True
            raise CleanupBlockedError("recovery manifest is missing")
        if state.phase == "prepared":
            self._artifact_publisher.commit(manifest)
            state = state.model_copy(update={"phase": "published", "updated_at": self._clock()})
            self._state_store.save(state)
        self._client.submit_result(manifest)
        self._state_store.clear()
        self._blocked = False

    @staticmethod
    def _ensure_active(access: TaskAccessDescriptor, now: datetime) -> None:
        if now < access.issued_at or now >= access.expires_at:
            raise PermissionError("task access is not active")

    @staticmethod
    def _failure(
        job: StructuringJob,
        *,
        now: datetime,
        classification: FailureClassification,
        code: str,
        message: str,
        retryable: bool,
    ) -> ErrorOutcome:
        return ErrorOutcome(
            contract_type="error_outcome",
            schema_version=CONTRACT_VERSION,
            error_id=f"error-{uuid4()}",
            trace=job.trace,
            classification=classification,
            code=code,
            message=message,
            retryable=retryable,
            details={"attempt_number": job.attempt.number},
            occurred_at=now,
        )

    def _cleanup_failure(
        self,
        job: StructuringJob,
        workspace: Path,
        now: datetime,
    ) -> CoordinatorRun:
        failure = self._failure(
            job,
            now=now,
            classification="internal",
            code="CLEANUP_FAILED",
            message="temporary task data cleanup failed",
            retryable=False,
        )
        self._blocked = True
        self._state_store.save(
            CoordinatorRecoveryState(
                phase="blocked",
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                workspace_path=str(workspace),
                updated_at=now,
            )
        )
        self._client.report_failure(job, failure)
        return CoordinatorRun(
            status="blocked",
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            failure_code=failure.code,
        )

    def _fail_task(
        self,
        job: StructuringJob,
        workspace: Path,
        *,
        code: str,
        classification: FailureClassification,
        message: str,
        retryable: bool,
    ) -> CoordinatorRun:
        now = self._clock()
        failure = self._failure(
            job,
            now=now,
            classification=classification,
            code=code,
            message=message,
            retryable=retryable,
        )
        self._artifact_publisher.abort(job.job_id, job.attempt_id)
        try:
            self._cleaner.cleanup(workspace)
        except Exception:
            return self._cleanup_failure(job, workspace, now)
        self._state_store.clear()
        self._client.report_failure(job, failure)
        return CoordinatorRun(
            status="failed",
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            failure_code=failure.code,
        )

    def _workspace(self, job: StructuringJob, now: datetime) -> Path:
        self._workspace_root.mkdir(parents=True, exist_ok=True)
        workspace = Path(tempfile.mkdtemp(prefix="toeflex-task-", dir=self._workspace_root))
        self._state_store.save(
            CoordinatorRecoveryState(
                phase="active",
                job_id=job.job_id,
                attempt_id=job.attempt_id,
                workspace_path=str(workspace),
                updated_at=now,
            )
        )
        return workspace

    def run_once(self) -> CoordinatorRun:
        self.start()
        if self._blocked:
            raise CleanupBlockedError("node is blocked by unresolved cleanup")
        job = self._client.pull()
        if job is None:
            return CoordinatorRun(status="idle")
        started_at = self._clock()
        workspace = self._workspace(job, started_at)
        try:
            validate_capability_compatibility(job, self._capability)
        except ValueError:
            return self._fail_task(
                job,
                workspace,
                code="INCOMPATIBLE_JOB",
                classification="version_mismatch",
                message="leased job is incompatible with node capability",
                retryable=True,
            )
        handler = self._handlers.get(job.task_type)
        if handler is None:
            return self._fail_task(
                job,
                workspace,
                code="HANDLER_NOT_REGISTERED",
                classification="unsupported",
                message="no local handler is registered for the leased task",
                retryable=False,
            )
        try:
            total_assets = len(job.input_assets)
            self._client.heartbeat(
                job,
                Progress(processed_units=0, total_units=total_assets),
            )
            assets: dict[str, bytes] = {}
            for index, asset in enumerate(job.input_assets, start=1):
                self._ensure_active(job.input_access, self._clock())
                payload = self._asset_reader.fetch(job.input_access, asset)
                if sha256(payload).hexdigest() != asset.sha256:
                    raise ValueError("source asset digest mismatch")
                assets[asset.asset_id] = payload
                self._client.heartbeat(
                    job,
                    Progress(processed_units=index, total_units=total_assets),
                )
            output = handler.handle(job, assets, workspace)
            self._client.heartbeat(job, output.progress)
            self._ensure_active(job.output_access, self._clock())
            artifact_entries = self._artifact_publisher.stage(job, output.artifacts)
        except PermissionError:
            return self._fail_task(
                job,
                workspace,
                code="TASK_ACCESS_EXPIRED",
                classification="authorization",
                message="task-scoped access expired",
                retryable=True,
            )
        except ArtifactPublicationError:
            return self._fail_task(
                job,
                workspace,
                code="ARTIFACT_STAGING_FAILED",
                classification="dependency",
                message="artifact staging failed before publication",
                retryable=True,
            )
        except Exception:
            return self._fail_task(
                job,
                workspace,
                code="TASK_EXECUTION_FAILED",
                classification="internal",
                message="registered task handler or artifact staging failed",
                retryable=True,
            )

        try:
            self._cleaner.cleanup(workspace)
        except Exception:
            return self._cleanup_failure(job, workspace, self._clock())
        completed_at = self._clock()
        manifest = ArtifactManifest(
            contract_type="artifact_manifest",
            schema_version=CONTRACT_VERSION,
            result_id=f"result-{job.attempt_id}",
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            trace=job.trace,
            idempotency=job.idempotency,
            status="complete",
            institution_scope_id=job.institution_scope_id,
            source_package_id=job.source_package_id,
            source_assets=job.input_assets,
            input_schema_version=job.input_schema_version,
            artifact_schema_version=job.artifact_schema_version,
            quality_profile=job.quality_profile,
            quality_profile_version=job.quality_profile_version,
            source_manifest_sha256=job.source_manifest_sha256,
            artifacts=artifact_entries,
            source_evidence=output.source_evidence,
            quality_findings=output.quality_findings,
            progress=output.progress,
            model_versions=output.model_versions,
            runtime_versions=output.runtime_versions,
            cleanup=CleanupOutcome(status="completed", completed_at=completed_at),
            started_at=started_at,
            completed_at=completed_at,
        )
        prepared = CoordinatorRecoveryState(
            phase="prepared",
            job_id=job.job_id,
            attempt_id=job.attempt_id,
            workspace_path=str(workspace),
            updated_at=completed_at,
            manifest=manifest,
        )
        self._state_store.save(prepared)
        try:
            self._artifact_publisher.commit(manifest)
        except Exception:
            return self._fail_task(
                job,
                workspace,
                code="ARTIFACT_PUBLICATION_FAILED",
                classification="dependency",
                message="atomic artifact publication failed",
                retryable=True,
            )
        published = prepared.model_copy(update={"phase": "published", "updated_at": self._clock()})
        self._state_store.save(published)
        self._client.submit_result(manifest)
        self._state_store.clear()
        return CoordinatorRun(
            status="succeeded",
            job_id=job.job_id,
            attempt_id=job.attempt_id,
        )


__all__ = [
    "CleanupBlockedError",
    "CloudJobClient",
    "CoordinatorRun",
    "DirectoryWorkspaceCleaner",
    "HandlerOutput",
    "ProcessingNodeCoordinator",
    "TaskAssetReader",
    "TaskHandler",
    "WorkspaceCleaner",
]
