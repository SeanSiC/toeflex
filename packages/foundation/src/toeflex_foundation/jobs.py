"""Deterministic idempotent in-memory job transport for Phase F."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from .diagnostics import DiagnosticCode, FoundationJobError


class JobState(StrEnum):
    QUEUED = "queued"
    LEASED = "leased"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


def _fingerprint(value: object) -> str:
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise FoundationJobError(
            "job payload/result must be JSON serializable",
            code=DiagnosticCode.JOB_CONFLICT,
            details={"field": "payload"},
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def _copy_mapping(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    # JSON round-tripping gives callers a detached value and keeps the local
    # adapter honest about the machine-readable job contract.
    try:
        decoded = json.loads(json.dumps(value, sort_keys=True, ensure_ascii=False))
    except (TypeError, ValueError) as exc:
        raise FoundationJobError(
            "job payload/result must be JSON serializable",
            code=DiagnosticCode.JOB_CONFLICT,
            details={"field": "payload"},
        ) from exc
    if not isinstance(decoded, dict):
        raise FoundationJobError(
            "job payload/result must be a JSON object",
            code=DiagnosticCode.JOB_CONFLICT,
            details={"field": "payload"},
        )
    return decoded


@dataclass(frozen=True, slots=True)
class JobRequest:
    job_id: str
    idempotency_key: str
    payload: Mapping[str, Any]
    trace_id: str

    def __post_init__(self) -> None:
        if not self.job_id or not self.idempotency_key or not self.trace_id:
            raise FoundationJobError(
                "job_id, idempotency_key, and trace_id are required",
                code=DiagnosticCode.JOB_CONFLICT,
                details={"field": "job_id"},
            )
        copied = _copy_mapping(self.payload)
        assert copied is not None
        object.__setattr__(self, "payload", copied)

    @property
    def fingerprint(self) -> str:
        return _fingerprint(self.payload)


@dataclass(frozen=True, slots=True)
class JobRecord:
    request: JobRequest
    state: JobState = JobState.QUEUED
    attempt: int = 0
    worker_id: str | None = None
    result: Mapping[str, Any] | None = None
    failure_code: str | None = None
    failure_fingerprint: str | None = None

    @property
    def job_id(self) -> str:
        return self.request.job_id

    @property
    def idempotency_key(self) -> str:
        return self.request.idempotency_key


class InMemoryJobTransport:
    """A small queue port with stable duplicate-submission semantics."""

    def __init__(self) -> None:
        self._records: dict[str, JobRecord] = {}
        self._by_idempotency: dict[str, str] = {}

    def enqueue(self, request: JobRequest) -> JobRecord:
        existing_job_id = self._by_idempotency.get(request.idempotency_key)
        if existing_job_id is not None:
            existing = self._records[existing_job_id]
            if (
                existing.request.fingerprint != request.fingerprint
                or existing.job_id != request.job_id
            ):
                raise FoundationJobError(
                    "idempotency key was reused for a different job request",
                    code=DiagnosticCode.JOB_CONFLICT,
                    details={"idempotency_key": request.idempotency_key},
                )
            return existing
        existing_by_id = self._records.get(request.job_id)
        if existing_by_id is not None:
            if (
                existing_by_id.idempotency_key == request.idempotency_key
                and existing_by_id.request.fingerprint == request.fingerprint
            ):
                return existing_by_id
            raise FoundationJobError(
                "job identifier was reused for a different request",
                code=DiagnosticCode.JOB_CONFLICT,
                details={"job_id": request.job_id},
            )
        record = JobRecord(request)
        self._records[request.job_id] = record
        self._by_idempotency[request.idempotency_key] = request.job_id
        return record

    submit = enqueue

    def get(self, job_id: str) -> JobRecord:
        try:
            return self._records[job_id]
        except KeyError as exc:
            raise FoundationJobError(
                "job was not found",
                code=DiagnosticCode.JOB_NOT_FOUND,
                details={"job_id": job_id},
            ) from exc

    def claim(self, worker_id: str) -> JobRecord | None:
        if not worker_id:
            raise FoundationJobError(
                "worker_id is required to claim a job",
                code=DiagnosticCode.JOB_CONFLICT,
                details={"field": "worker_id"},
            )
        queued = sorted(
            (record for record in self._records.values() if record.state == JobState.QUEUED),
            key=lambda record: record.job_id,
        )
        if not queued:
            return None
        record = queued[0]
        leased = replace(
            record,
            state=JobState.LEASED,
            attempt=record.attempt + 1,
            worker_id=worker_id,
        )
        self._records[record.job_id] = leased
        return leased

    lease = claim

    def complete(self, job_id: str, result: Mapping[str, Any]) -> JobRecord:
        record = self.get(job_id)
        copied = _copy_mapping(result)
        assert copied is not None
        result_fingerprint = _fingerprint(copied)
        if record.state == JobState.SUCCEEDED:
            if record.result is not None and _fingerprint(record.result) == result_fingerprint:
                return record
            raise FoundationJobError(
                "job result was already accepted with different bytes",
                code=DiagnosticCode.JOB_CONFLICT,
                details={"job_id": job_id},
            )
        if record.state == JobState.FAILED:
            raise FoundationJobError(
                "a failed job must be retried before completion",
                code=DiagnosticCode.JOB_INVALID_STATE,
                details={"job_id": job_id, "state": record.state.value},
            )
        succeeded = replace(
            record,
            state=JobState.SUCCEEDED,
            result=copied,
            failure_code=None,
            failure_fingerprint=None,
        )
        self._records[job_id] = succeeded
        return succeeded

    accept_result = complete

    def fail(self, job_id: str, failure_code: str) -> JobRecord:
        if not failure_code:
            raise FoundationJobError(
                "failure_code is required",
                code=DiagnosticCode.JOB_CONFLICT,
                details={"field": "failure_code"},
            )
        record = self.get(job_id)
        fingerprint = _fingerprint(failure_code)
        if record.state == JobState.FAILED:
            if record.failure_fingerprint == fingerprint:
                return record
            raise FoundationJobError(
                "job failure was already recorded with a different code",
                code=DiagnosticCode.JOB_CONFLICT,
                details={"job_id": job_id},
            )
        if record.state == JobState.SUCCEEDED:
            raise FoundationJobError(
                "a completed job cannot be failed",
                code=DiagnosticCode.JOB_INVALID_STATE,
                details={"job_id": job_id, "state": record.state.value},
            )
        failed = replace(
            record,
            state=JobState.FAILED,
            failure_code=failure_code,
            failure_fingerprint=fingerprint,
        )
        self._records[job_id] = failed
        return failed

    def retry(self, job_id: str) -> JobRecord:
        record = self.get(job_id)
        if record.state != JobState.FAILED:
            raise FoundationJobError(
                "only failed jobs can be retried",
                code=DiagnosticCode.JOB_INVALID_STATE,
                details={"job_id": job_id, "state": record.state.value},
            )
        queued = replace(
            record,
            state=JobState.QUEUED,
            worker_id=None,
            failure_code=None,
            failure_fingerprint=None,
        )
        self._records[job_id] = queued
        return queued

    def records(self) -> tuple[JobRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records))


IdempotentInMemoryJobAdapter = InMemoryJobTransport
LocalJobTransport = InMemoryJobTransport


__all__ = [
    "JobState",
    "JobRequest",
    "JobRecord",
    "InMemoryJobTransport",
    "IdempotentInMemoryJobAdapter",
    "LocalJobTransport",
]
