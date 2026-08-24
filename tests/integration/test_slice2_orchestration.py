"""Persistent lifecycle and isolation tests for Slice 2 orchestration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.structuring_orchestration import (
    InvalidJobTransition,
    NodeAuthenticationError,
    NodeAuthenticator,
    OrchestrationConflict,
    OrchestrationNotFound,
    SQLiteStructuringOrchestrationRepository,
    StructuringJobRequest,
    StructuringOrchestrationService,
)
from toeflex_contracts import (
    CONTRACT_VERSION,
    ArtifactEntry,
    ArtifactManifest,
    CleanupOutcome,
    ErrorOutcome,
    EvidenceLocator,
    ProcessingNodeCapability,
    Progress,
    RetentionPolicy,
    SourceAssetRef,
    SourceEvidence,
    TraceContext,
)

from tools.migrations import apply

NOW = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
HASH = "a" * 64
OTHER_HASH = "b" * 64
TOKEN = "node-a-secret"


def capability(
    node_id: str = "node-a",
    *,
    capabilities: tuple[str, ...] = ("document-parse", "layout-analysis"),
) -> ProcessingNodeCapability:
    return ProcessingNodeCapability(
        contract_type="processing_node_capability",
        schema_version=CONTRACT_VERSION,
        node_id=node_id,
        profile_id=f"profile-{node_id}",
        profile_version="1.0.0",
        supported_task_types=("structuring",),
        capabilities=capabilities,
        input_schema_versions=(CONTRACT_VERSION,),
        artifact_schema_versions=(CONTRACT_VERSION,),
        quality_profiles=("discovery", "publication"),
    )


def request(
    job_id: str = "job-a",
    *,
    institution_scope_id: str = "institution-a",
    idempotency_key: str = "request-1",
) -> StructuringJobRequest:
    return StructuringJobRequest(
        job_id=job_id,
        institution_scope_id=institution_scope_id,
        source_package_id=f"package-{job_id}",
        requested_by_user_id="editor-a",
        trace=TraceContext(trace_id=f"trace-{job_id}", span_id=f"span-{job_id}"),
        idempotency_key=idempotency_key,
        quality_profile="publication",
        required_capabilities=("document-parse", "layout-analysis"),
        input_assets=(SourceAssetRef(asset_id=f"asset-{job_id}", sha256=HASH),),
        output_artifact_ids=(f"artifact-{job_id}",),
        requested_at=NOW,
        retention=RetentionPolicy(
            cleanup_required=True,
            temporary_data_ttl_seconds=3600,
        ),
        source_manifest_sha256=OTHER_HASH,
    )


def runtime(
    tmp_path: Path,
    *,
    tokens: dict[str, str] | None = None,
) -> tuple[
    StructuringOrchestrationService,
    SQLiteStructuringOrchestrationRepository,
    str,
]:
    path = tmp_path / "orchestration.sqlite3"
    url = f"sqlite:///{path}"
    apply(url)
    repository = SQLiteStructuringOrchestrationRepository(create_engine(url))
    authenticator = NodeAuthenticator.from_tokens(tokens or {"node-a": TOKEN})
    return StructuringOrchestrationService(repository, authenticator), repository, url


def complete_result(
    leased_job: object,
    *,
    now: datetime,
) -> ArtifactManifest:
    from toeflex_contracts import StructuringJob

    assert isinstance(leased_job, StructuringJob)
    source = leased_job.input_assets[0]
    artifact_id = leased_job.output_access.artifact_ids[0]
    evidence = SourceEvidence(
        evidence_id="evidence-1",
        asset_id=source.asset_id,
        source_sha256=source.sha256,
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
    return ArtifactManifest(
        contract_type="artifact_manifest",
        schema_version=CONTRACT_VERSION,
        result_id=f"result-{leased_job.job_id}",
        job_id=leased_job.job_id,
        attempt_id=leased_job.attempt_id,
        trace=leased_job.trace,
        idempotency=leased_job.idempotency,
        status="complete",
        institution_scope_id=leased_job.institution_scope_id,
        source_package_id=leased_job.source_package_id,
        source_assets=leased_job.input_assets,
        input_schema_version=leased_job.input_schema_version,
        artifact_schema_version=leased_job.artifact_schema_version,
        quality_profile=leased_job.quality_profile,
        quality_profile_version=leased_job.quality_profile_version,
        source_manifest_sha256=leased_job.source_manifest_sha256,
        artifacts=(
            ArtifactEntry(
                artifact_id=artifact_id,
                artifact_type="structured-draft",
                sha256=HASH,
                size_bytes=2048,
                evidence_ids=(evidence.evidence_id,),
            ),
        ),
        source_evidence=(evidence,),
        progress=Progress(processed_units=1, total_units=1),
        cleanup=CleanupOutcome(status="completed", completed_at=now),
        started_at=leased_job.lease.issued_at,
        completed_at=now,
    )


def failure(leased_job: object, *, retryable: bool, now: datetime) -> ErrorOutcome:
    from toeflex_contracts import StructuringJob

    assert isinstance(leased_job, StructuringJob)
    return ErrorOutcome(
        contract_type="error_outcome",
        schema_version=CONTRACT_VERSION,
        error_id=f"error-{leased_job.attempt_id}",
        trace=leased_job.trace,
        classification="dependency",
        code="ADAPTER_FAILED",
        message="document adapter failed",
        retryable=retryable,
        details={"attempt_number": leased_job.attempt.number},
        occurred_at=now,
    )


def test_authenticated_registration_capability_match_and_idempotent_request(
    tmp_path: Path,
) -> None:
    service, _, _ = runtime(
        tmp_path,
        tokens={"node-a": TOKEN, "node-limited": "limited-secret"},
    )
    with pytest.raises(NodeAuthenticationError):
        service.register_node(capability(), token="wrong", now=NOW)

    registered = service.register_node(capability(), token=TOKEN, now=NOW)
    repeated = service.register_node(capability(), token=TOKEN, now=NOW + timedelta(seconds=1))
    assert repeated.registered_at == registered.registered_at
    assert repeated.last_seen_at > registered.last_seen_at

    first = service.request_job(request())
    assert service.request_job(request()) == first
    changed = request(job_id="job-other")
    with pytest.raises(OrchestrationConflict):
        service.request_job(changed)

    service.register_node(
        capability("node-limited", capabilities=("document-parse",)),
        token="limited-secret",
        now=NOW,
    )
    assert (
        service.lease_next(
            "node-limited",
            token="limited-secret",
            now=NOW + timedelta(minutes=1),
        )
        is None
    )
    leased = service.lease_next("node-a", token=TOKEN, now=NOW + timedelta(minutes=1))
    assert leased is not None
    assert leased.institution_scope_id == "institution-a"
    assert leased.input_access.asset_ids == ("asset-job-a",)
    assert leased.output_access.artifact_ids == ("artifact-job-a",)


def test_heartbeat_result_acceptance_reopen_and_duplicate_result(tmp_path: Path) -> None:
    service, _, url = runtime(tmp_path)
    service.register_node(capability(), token=TOKEN, now=NOW)
    service.request_job(request())
    leased = service.lease_next("node-a", token=TOKEN, now=NOW + timedelta(minutes=1))
    assert leased is not None

    heartbeat = service.heartbeat(
        "node-a",
        token=TOKEN,
        institution_scope_id="institution-a",
        job_id=leased.job_id,
        attempt_id=leased.attempt_id,
        progress=Progress(processed_units=1, total_units=2),
        now=NOW + timedelta(minutes=2),
    )
    assert heartbeat.state == "running"
    result = complete_result(leased, now=NOW + timedelta(minutes=3))
    completed = service.submit_result(
        "node-a", token=TOKEN, result=result, now=NOW + timedelta(minutes=3)
    )
    assert completed.state == "succeeded"
    assert (
        service.submit_result("node-a", token=TOKEN, result=result, now=NOW + timedelta(minutes=4))
        == completed
    )

    changed_result = result.model_copy(update={"result_id": "result-changed"})
    with pytest.raises(OrchestrationConflict):
        service.submit_result(
            "node-a",
            token=TOKEN,
            result=changed_result,
            now=NOW + timedelta(minutes=4),
        )

    reopened_repository = SQLiteStructuringOrchestrationRepository(create_engine(url))
    reopened = StructuringOrchestrationService(
        reopened_repository,
        NodeAuthenticator.from_tokens({"node-a": TOKEN}),
    )
    assert reopened.job("job-a", "institution-a").state == "succeeded"
    assert [event.event_type for event in reopened.events("job-a", "institution-a")] == [
        "job_queued",
        "job_leased",
        "job_started",
        "job_succeeded",
    ]


def test_expiry_retry_stale_attempt_failure_and_cancel(tmp_path: Path) -> None:
    service, _, _ = runtime(tmp_path)
    service.register_node(capability(), token=TOKEN, now=NOW)
    service.request_job(request())
    first = service.lease_next(
        "node-a",
        token=TOKEN,
        now=NOW + timedelta(minutes=1),
        lease_duration=timedelta(minutes=2),
    )
    assert first is not None
    expired = service.expire_leases(now=NOW + timedelta(minutes=3))
    assert len(expired) == 1
    assert expired[0].state == "retry_wait"

    service.retry_job("job-a", "institution-a", now=NOW + timedelta(minutes=4))
    second = service.lease_next("node-a", token=TOKEN, now=NOW + timedelta(minutes=5))
    assert second is not None
    assert second.attempt.number == 2
    with pytest.raises(InvalidJobTransition):
        service.heartbeat(
            "node-a",
            token=TOKEN,
            institution_scope_id="institution-a",
            job_id=first.job_id,
            attempt_id=first.attempt_id,
            progress=Progress(processed_units=1, total_units=1),
            now=NOW + timedelta(minutes=6),
        )

    failed = service.report_failure(
        "node-a",
        token=TOKEN,
        institution_scope_id="institution-a",
        job_id=second.job_id,
        attempt_id=second.attempt_id,
        failure=failure(second, retryable=True, now=NOW + timedelta(minutes=6)),
        now=NOW + timedelta(minutes=6),
    )
    assert failed.state == "retry_wait"
    service.retry_job("job-a", "institution-a", now=NOW + timedelta(minutes=7))
    cancelled = service.cancel_job("job-a", "institution-a", now=NOW + timedelta(minutes=8))
    assert cancelled.state == "cancelled"


def test_two_institution_isolation_and_atomic_single_lease(tmp_path: Path) -> None:
    service, repository, _ = runtime(tmp_path)
    service.register_node(capability(), token=TOKEN, now=NOW)
    service.request_job(request())
    service.request_job(
        request(
            job_id="job-b",
            institution_scope_id="institution-b",
            idempotency_key="request-1",
        )
    )

    with pytest.raises(OrchestrationNotFound):
        service.job("job-a", "institution-b")
    with pytest.raises(OrchestrationNotFound):
        service.events("job-a", "institution-b")

    leased_a = service.lease_next("node-a", token=TOKEN, now=NOW + timedelta(minutes=1))
    leased_b = service.lease_next("node-a", token=TOKEN, now=NOW + timedelta(minutes=1))
    assert leased_a is not None and leased_b is not None
    assert {leased_a.institution_scope_id, leased_b.institution_scope_id} == {
        "institution-a",
        "institution-b",
    }
    assert service.lease_next("node-a", token=TOKEN, now=NOW + timedelta(minutes=1)) is None

    with repository.engine.connect() as connection:
        counts = connection.execute(
            text(
                "SELECT "
                "(SELECT COUNT(*) FROM processing_nodes), "
                "(SELECT COUNT(*) FROM structuring_jobs), "
                "(SELECT COUNT(*) FROM structuring_attempts), "
                "(SELECT COUNT(*) FROM structuring_job_events)"
            )
        ).one()
    assert tuple(counts) == (1, 2, 2, 4)
