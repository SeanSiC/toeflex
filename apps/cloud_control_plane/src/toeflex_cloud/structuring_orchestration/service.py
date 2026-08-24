"""Cloud-side Slice 2 job and Processing Node lifecycle service."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from types import MappingProxyType
from uuid import uuid4

from toeflex_contracts import (
    CONTRACT_VERSION,
    ArtifactManifest,
    AttemptContext,
    ContractCompatibilityError,
    ErrorOutcome,
    IdempotencyContext,
    LeaseContext,
    ProcessingNodeCapability,
    Progress,
    StructuringJob,
    TaskAccessDescriptor,
    validate_capability_compatibility,
    validate_result_compatibility,
)

from .domain import (
    EventType,
    InvalidJobTransition,
    JobState,
    NodeAuthenticationError,
    OrchestrationConflict,
    ProcessingNodeRegistration,
    StructuringAttempt,
    StructuringJobEvent,
    StructuringJobRecord,
    StructuringJobRequest,
)
from .repository import StructuringOrchestrationRepository


class NodeAuthenticator:
    """Constant-time node authentication against configured token digests."""

    def __init__(self, token_digests: Mapping[str, str]) -> None:
        self._token_digests = MappingProxyType(dict(token_digests))

    @classmethod
    def from_tokens(cls, tokens: Mapping[str, str]) -> NodeAuthenticator:
        return cls(
            {
                node_id: sha256(token.encode("utf-8")).hexdigest()
                for node_id, token in tokens.items()
            }
        )

    def authenticate(self, node_id: str, token: str) -> None:
        expected = self._token_digests.get(node_id)
        presented = sha256(token.encode("utf-8")).hexdigest()
        if expected is None or not compare_digest(expected, presented):
            raise NodeAuthenticationError


class StructuringOrchestrationService:
    """Own lifecycle transitions; adapters own transport, storage, and processing."""

    def __init__(
        self,
        repository: StructuringOrchestrationRepository,
        authenticator: NodeAuthenticator,
    ) -> None:
        self._repository = repository
        self._authenticator = authenticator

    @staticmethod
    def _event(
        record: StructuringJobRecord,
        event_type: EventType,
        now: datetime,
        *,
        attempt: StructuringAttempt | None = None,
        failure: ErrorOutcome | None = None,
    ) -> StructuringJobEvent:
        progress = attempt.progress if attempt is not None else None
        return StructuringJobEvent(
            event_id=f"event-{uuid4()}",
            event_type=event_type,
            job_id=record.request.job_id,
            institution_scope_id=record.request.institution_scope_id,
            state=record.state,
            trace_id=record.request.trace.trace_id,
            occurred_at=now,
            attempt_id=attempt.attempt_id if attempt is not None else None,
            node_id=attempt.node_id if attempt is not None else None,
            processed_units=progress.processed_units if progress is not None else None,
            total_units=progress.total_units if progress is not None else None,
            failure_code=failure.code if failure is not None else None,
        )

    def register_node(
        self,
        capability: ProcessingNodeCapability,
        *,
        token: str,
        now: datetime,
    ) -> ProcessingNodeRegistration:
        self._authenticator.authenticate(capability.node_id, token)
        registration = ProcessingNodeRegistration(
            node_id=capability.node_id,
            capability=capability,
            state="active",
            registered_at=now,
            last_seen_at=now,
        )
        return self._repository.register_node(registration)

    def _authenticated_node(
        self,
        node_id: str,
        token: str,
        now: datetime,
    ) -> ProcessingNodeRegistration:
        self._authenticator.authenticate(node_id, token)
        node = self._repository.node(node_id)
        if node.state != "active":
            raise NodeAuthenticationError
        touched = node.model_copy(update={"last_seen_at": now})
        return self._repository.register_node(touched)

    def request_job(self, request: StructuringJobRequest) -> StructuringJobRecord:
        record = StructuringJobRecord(
            request=request,
            state="queued",
            created_at=request.requested_at,
            updated_at=request.requested_at,
        )
        return self._repository.create_job(
            record,
            self._event(record, "job_queued", request.requested_at),
        )

    @staticmethod
    def _leased_contract(
        request: StructuringJobRequest,
        attempt_number: int,
        now: datetime,
        lease_duration: timedelta,
    ) -> StructuringJob:
        attempt_id = f"attempt-{uuid4()}"
        lease_deadline = now + lease_duration
        return StructuringJob(
            contract_type="structuring_job",
            schema_version=CONTRACT_VERSION,
            job_id=request.job_id,
            attempt_id=attempt_id,
            trace=request.trace,
            idempotency=IdempotencyContext(
                key=f"{request.job_id}:{attempt_id}",
                scope="structuring_job",
            ),
            institution_scope_id=request.institution_scope_id,
            source_package_id=request.source_package_id,
            task_type="structuring",
            quality_profile=request.quality_profile,
            quality_profile_version=request.quality_profile_version,
            required_capabilities=request.required_capabilities,
            input_schema_version=request.input_schema_version,
            artifact_schema_version=request.artifact_schema_version,
            input_assets=request.input_assets,
            requested_at=request.requested_at,
            lease_deadline=lease_deadline,
            retention=request.retention,
            source_manifest_sha256=request.source_manifest_sha256,
            lease=LeaseContext(
                lease_id=f"lease-{uuid4()}",
                issued_at=now,
                deadline=lease_deadline,
                heartbeat_interval_seconds=30,
            ),
            attempt=AttemptContext(
                attempt_id=attempt_id,
                number=attempt_number,
            ),
            input_access=TaskAccessDescriptor(
                access_id=f"input-{uuid4()}",
                access_type="input",
                operation="read",
                institution_scope_id=request.institution_scope_id,
                source_package_id=request.source_package_id,
                issued_at=now,
                expires_at=lease_deadline,
                asset_ids=tuple(asset.asset_id for asset in request.input_assets),
            ),
            output_access=TaskAccessDescriptor(
                access_id=f"output-{uuid4()}",
                access_type="output",
                operation="write",
                institution_scope_id=request.institution_scope_id,
                source_package_id=request.source_package_id,
                issued_at=now,
                expires_at=lease_deadline,
                artifact_ids=request.output_artifact_ids,
            ),
        )

    def lease_next(
        self,
        node_id: str,
        *,
        token: str,
        now: datetime,
        lease_duration: timedelta = timedelta(minutes=10),
    ) -> StructuringJob | None:
        if lease_duration <= timedelta(0):
            raise ValueError("lease duration must be positive")
        node = self._authenticated_node(node_id, token, now)
        for queued in self._repository.queued_jobs():
            try:
                validate_capability_compatibility(
                    self._leased_contract(queued.request, 1, now, lease_duration),
                    node.capability,
                )
            except ContractCompatibilityError:
                continue
            attempt_number = len(queued.attempts) + 1
            leased_job = self._leased_contract(
                queued.request,
                attempt_number,
                now,
                lease_duration,
            )
            attempt = StructuringAttempt(
                attempt_id=leased_job.attempt_id,
                attempt_number=attempt_number,
                node_id=node_id,
                state="leased",
                leased_job=leased_job,
                leased_at=now,
            )
            leased = queued.model_copy(
                update={
                    "state": "leased",
                    "attempts": (*queued.attempts, attempt),
                    "updated_at": now,
                    "failure": None,
                }
            )
            try:
                self._repository.save_job(
                    leased,
                    expected_state="queued",
                    event=self._event(leased, "job_leased", now, attempt=attempt),
                )
            except OrchestrationConflict:
                continue
            return leased_job
        return None

    @staticmethod
    def _active_attempt(
        record: StructuringJobRecord,
        node_id: str,
        attempt_id: str,
        now: datetime,
    ) -> StructuringAttempt:
        attempt = record.active_attempt
        if attempt is None or attempt.node_id != node_id or attempt.attempt_id != attempt_id:
            raise InvalidJobTransition
        if now >= attempt.leased_job.lease.deadline:
            raise InvalidJobTransition
        return attempt

    def heartbeat(
        self,
        node_id: str,
        *,
        token: str,
        institution_scope_id: str,
        job_id: str,
        attempt_id: str,
        progress: Progress,
        now: datetime,
    ) -> StructuringJobRecord:
        self._authenticated_node(node_id, token, now)
        current = self._repository.job(job_id, institution_scope_id)
        attempt = self._active_attempt(current, node_id, attempt_id, now)
        updated_attempt = attempt.model_copy(
            update={
                "state": "running",
                "progress": progress,
                "last_heartbeat_at": now,
            }
        )
        updated = current.model_copy(
            update={
                "state": "running",
                "attempts": (*current.attempts[:-1], updated_attempt),
                "updated_at": now,
            }
        )
        event_type: EventType = "job_started" if current.state == "leased" else "job_progressed"
        return self._repository.save_job(
            updated,
            expected_state=current.state,
            event=self._event(updated, event_type, now, attempt=updated_attempt),
        )

    def submit_result(
        self,
        node_id: str,
        *,
        token: str,
        result: ArtifactManifest,
        now: datetime,
    ) -> StructuringJobRecord:
        self._authenticated_node(node_id, token, now)
        current = self._repository.job(result.job_id, result.institution_scope_id)
        if current.state == "succeeded" and current.result == result:
            return current
        if current.state in {"succeeded", "failed", "cancelled"}:
            raise OrchestrationConflict
        attempt = self._active_attempt(current, node_id, result.attempt_id, now)
        validate_result_compatibility(attempt.leased_job, result)
        failure = result.failure
        if result.status == "complete":
            state: JobState = "succeeded"
            attempt_state = "succeeded"
            event_type: EventType = "job_succeeded"
        else:
            if failure is None:
                raise OrchestrationConflict
            state = "retry_wait" if failure.retryable else "failed"
            attempt_state = "failed"
            event_type = "job_failed"
        updated_attempt = attempt.model_copy(
            update={
                "state": attempt_state,
                "failure": failure,
                "completed_at": now,
            }
        )
        updated = current.model_copy(
            update={
                "state": state,
                "attempts": (*current.attempts[:-1], updated_attempt),
                "result": result,
                "failure": failure,
                "updated_at": now,
            }
        )
        return self._repository.save_job(
            updated,
            expected_state=current.state,
            event=self._event(
                updated,
                event_type,
                now,
                attempt=updated_attempt,
                failure=failure,
            ),
        )

    def report_failure(
        self,
        node_id: str,
        *,
        token: str,
        institution_scope_id: str,
        job_id: str,
        attempt_id: str,
        failure: ErrorOutcome,
        now: datetime,
    ) -> StructuringJobRecord:
        self._authenticated_node(node_id, token, now)
        current = self._repository.job(job_id, institution_scope_id)
        attempt = self._active_attempt(current, node_id, attempt_id, now)
        if failure.trace.trace_id != current.request.trace.trace_id:
            raise OrchestrationConflict
        state: JobState = "retry_wait" if failure.retryable else "failed"
        updated_attempt = attempt.model_copy(
            update={"state": "failed", "failure": failure, "completed_at": now}
        )
        updated = current.model_copy(
            update={
                "state": state,
                "attempts": (*current.attempts[:-1], updated_attempt),
                "failure": failure,
                "updated_at": now,
            }
        )
        return self._repository.save_job(
            updated,
            expected_state=current.state,
            event=self._event(
                updated,
                "job_failed",
                now,
                attempt=updated_attempt,
                failure=failure,
            ),
        )

    def expire_leases(self, *, now: datetime) -> tuple[StructuringJobRecord, ...]:
        expired: list[StructuringJobRecord] = []
        for current in self._repository.active_jobs():
            attempt = current.active_attempt
            if attempt is None or now < attempt.leased_job.lease.deadline:
                continue
            failure = ErrorOutcome(
                contract_type="error_outcome",
                schema_version=CONTRACT_VERSION,
                error_id=f"error-{uuid4()}",
                trace=current.request.trace,
                classification="timeout",
                code="LEASE_EXPIRED",
                message="processing lease expired",
                retryable=True,
                details={"attempt_number": attempt.attempt_number},
                occurred_at=now,
            )
            updated_attempt = attempt.model_copy(
                update={"state": "expired", "failure": failure, "completed_at": now}
            )
            updated = current.model_copy(
                update={
                    "state": "retry_wait",
                    "attempts": (*current.attempts[:-1], updated_attempt),
                    "failure": failure,
                    "updated_at": now,
                }
            )
            try:
                stored = self._repository.save_job(
                    updated,
                    expected_state=current.state,
                    event=self._event(
                        updated,
                        "job_expired",
                        now,
                        attempt=updated_attempt,
                        failure=failure,
                    ),
                )
            except OrchestrationConflict:
                continue
            expired.append(stored)
        return tuple(expired)

    def retry_job(
        self,
        job_id: str,
        institution_scope_id: str,
        *,
        now: datetime,
    ) -> StructuringJobRecord:
        current = self._repository.job(job_id, institution_scope_id)
        if current.state != "retry_wait":
            raise InvalidJobTransition
        updated = current.model_copy(update={"state": "queued", "failure": None, "updated_at": now})
        return self._repository.save_job(
            updated,
            expected_state="retry_wait",
            event=self._event(updated, "job_retried", now),
        )

    def cancel_job(
        self,
        job_id: str,
        institution_scope_id: str,
        *,
        now: datetime,
    ) -> StructuringJobRecord:
        current = self._repository.job(job_id, institution_scope_id)
        if current.state in {"succeeded", "failed", "cancelled"}:
            raise InvalidJobTransition
        attempts = current.attempts
        attempt = current.active_attempt
        if attempt is not None:
            cancelled = attempt.model_copy(update={"state": "cancelled", "completed_at": now})
            attempts = (*attempts[:-1], cancelled)
        updated = current.model_copy(
            update={"state": "cancelled", "attempts": attempts, "updated_at": now}
        )
        return self._repository.save_job(
            updated,
            expected_state=current.state,
            event=self._event(updated, "job_cancelled", now, attempt=attempt),
        )

    def job(self, job_id: str, institution_scope_id: str) -> StructuringJobRecord:
        return self._repository.job(job_id, institution_scope_id)

    def events(
        self,
        job_id: str,
        institution_scope_id: str,
    ) -> tuple[StructuringJobEvent, ...]:
        return self._repository.events(job_id, institution_scope_id)


__all__ = ["NodeAuthenticator", "StructuringOrchestrationService"]
