"""Deterministic contract tests for the cloud/Processing Node seam."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from toeflex_contracts import (
    CONTRACT_VERSION,
    ContractValidationError,
    load_contract,
    load_contract_json,
    schema_document,
    schema_path,
)

HASH = "a" * 64
OTHER_HASH = "b" * 64
WHEN = "2026-08-24T00:00:00Z"
LATER = "2026-08-24T00:01:00Z"
TRACE = {"trace_id": "trace-001", "span_id": "span-001"}


def error_payload() -> dict[str, object]:
    return {
        "contract_type": "error_outcome",
        "schema_version": CONTRACT_VERSION,
        "error_id": "error-001",
        "trace": TRACE,
        "classification": "timeout",
        "code": "LEASE_EXPIRED",
        "message": "processing lease expired",
        "retryable": True,
        "details": {"elapsed_ms": 120, "attempt": 1},
        "occurred_at": WHEN,
    }


def quality_payload(*, state: str = "open") -> dict[str, object]:
    payload: dict[str, object] = {
        "contract_type": "quality_finding",
        "schema_version": CONTRACT_VERSION,
        "finding_id": "finding-001",
        "trace": TRACE,
        "category": "ambiguous",
        "severity": "blocking",
        "state": state,
        "summary": "item boundary is ambiguous",
        "confidence": 0.25,
        "evidence_ids": ["evidence-001"],
        "asset_ids": ["asset-001"],
        "details": {"stage": "layout", "candidate_count": 2},
        "created_at": WHEN,
    }
    if state in {"resolved", "accepted"}:
        payload["resolved_at"] = LATER
        payload["resolution_note"] = "reviewer selected the bounded item region"
    return payload


def job_payload() -> dict[str, object]:
    return {
        "contract_type": "structuring_job",
        "schema_version": CONTRACT_VERSION,
        "job_id": "job-001",
        "attempt_id": "attempt-001",
        "trace": TRACE,
        "idempotency": {"key": "job-001:attempt-001", "scope": "structuring_job"},
        "institution_scope_id": "institution-001",
        "source_package_id": "package-001",
        "task_type": "structuring",
        "quality_profile": "publication",
        "quality_profile_version": CONTRACT_VERSION,
        "required_capabilities": ["document-parse", "layout-analysis"],
        "input_schema_version": CONTRACT_VERSION,
        "artifact_schema_version": CONTRACT_VERSION,
        "input_assets": [{"asset_id": "asset-001", "sha256": HASH}],
        "requested_at": WHEN,
        "lease_deadline": "2026-08-24T00:30:00Z",
        "retention": {"cleanup_required": True, "temporary_data_ttl_seconds": 3600},
        "source_manifest_sha256": OTHER_HASH,
        "lease": {
            "lease_id": "lease-001",
            "issued_at": WHEN,
            "deadline": "2026-08-24T00:30:00Z",
        },
        "attempt": {"attempt_id": "attempt-001", "number": 1},
        "input_access": {
            "access_id": "input-access-001",
            "access_type": "input",
            "operation": "read",
            "institution_scope_id": "institution-001",
            "source_package_id": "package-001",
            "issued_at": WHEN,
            "expires_at": "2026-08-24T00:20:00Z",
            "asset_ids": ["asset-001"],
        },
        "output_access": {
            "access_id": "output-access-001",
            "access_type": "output",
            "operation": "write",
            "institution_scope_id": "institution-001",
            "source_package_id": "package-001",
            "issued_at": WHEN,
            "expires_at": "2026-08-24T00:20:00Z",
            "artifact_ids": ["artifact-001"],
        },
    }


def artifact_payload(*, status: str = "complete") -> dict[str, object]:
    payload: dict[str, object] = {
        "contract_type": "artifact_manifest",
        "schema_version": CONTRACT_VERSION,
        "result_id": "result-001",
        "job_id": "job-001",
        "attempt_id": "attempt-001",
        "trace": TRACE,
        "idempotency": {"key": "job-001:attempt-001", "scope": "structuring_job"},
        "status": status,
        "institution_scope_id": "institution-001",
        "source_package_id": "package-001",
        "source_assets": [{"asset_id": "asset-001", "sha256": HASH}],
        "input_schema_version": CONTRACT_VERSION,
        "artifact_schema_version": CONTRACT_VERSION,
        "quality_profile": "publication",
        "quality_profile_version": CONTRACT_VERSION,
        "artifacts": [
            {
                "artifact_id": "artifact-001",
                "artifact_type": "structured-draft",
                "sha256": HASH,
                "size_bytes": 2048,
                "evidence_ids": ["evidence-001"],
            }
        ],
        "source_evidence": [
            {
                "evidence_id": "evidence-001",
                "asset_id": "asset-001",
                "source_sha256": HASH,
                "locator": {
                    "kind": "page_region",
                    "page": 2,
                    "x": 10,
                    "y": 20,
                    "width": 100,
                    "height": 40,
                    "page_width": 960,
                    "page_height": 540,
                    "coordinate_unit": "points",
                    "coordinate_origin": "top_left",
                },
            }
        ],
        "quality_findings": [quality_payload()],
        "progress": {"processed_units": 1, "total_units": 1},
        "model_versions": [{"name": "structuring-model", "version": "candidate-1"}],
        "runtime_versions": [{"name": "runtime", "version": "2026.08"}],
        "cleanup": {"status": "completed", "completed_at": LATER},
        "started_at": WHEN,
        "completed_at": LATER,
        "manifest_sha256": OTHER_HASH,
    }
    if status == "failed":
        payload["failure"] = error_payload()
    return payload


def run_payload(*, status: str = "complete") -> dict[str, object]:
    payload: dict[str, object] = {
        "contract_type": "run_manifest",
        "schema_version": CONTRACT_VERSION,
        "run_id": "run-001",
        "run_kind": "contract_test",
        "trace": TRACE,
        "idempotency": {"key": "run-001", "scope": "run"},
        "status": status,
        "source_digests": [{"subject_id": "asset-001", "sha256": HASH}],
        "content_versions": [{"name": "structured-draft", "version": "content-1"}],
        "model_versions": [{"name": "structuring-model", "version": "candidate-1"}],
        "prompt_versions": [{"name": "structuring-prompt", "version": "prompt-1"}],
        "artifact_hashes": [{"subject_id": "artifact-001", "sha256": HASH}],
        "started_at": WHEN,
        "completed_at": LATER,
    }
    if status == "failed":
        payload["error"] = error_payload()
    return payload


def set_incomplete_progress(payload: dict[str, object]) -> None:
    payload.update({"status": "complete", "progress": {"processed_units": 0, "total_units": 1}})


def set_complete_failure(payload: dict[str, object]) -> None:
    payload.update({"status": "complete", "failure": error_payload()})


def set_failed_without_failure(payload: dict[str, object]) -> None:
    payload.update({"status": "failed", "failure": None})


def set_complete_without_artifacts(payload: dict[str, object]) -> None:
    payload.update({"status": "complete", "artifact_hashes": []})


def set_failed_without_error(payload: dict[str, object]) -> None:
    payload.update({"status": "failed", "error": None})


def capability_payload() -> dict[str, object]:
    return {
        "contract_type": "processing_node_capability",
        "schema_version": CONTRACT_VERSION,
        "node_id": "node-001",
        "profile_id": "apple-silicon",
        "profile_version": "1.0.0",
        "supported_task_types": ["structuring"],
        "capabilities": ["document-parse", "layout-analysis"],
        "input_schema_versions": [CONTRACT_VERSION],
        "artifact_schema_versions": [CONTRACT_VERSION],
        "quality_profiles": ["discovery", "publication"],
    }


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("structuring_job", job_payload()),
        ("artifact_manifest", artifact_payload()),
        ("run_manifest", run_payload()),
        ("quality_finding", quality_payload()),
        ("error_outcome", error_payload()),
        ("processing_node_capability", capability_payload()),
    ],
)
def test_valid_contracts_load_from_json_objects(name: str, payload: dict[str, object]) -> None:
    model = load_contract(name, payload)

    model_payload = model.model_dump(mode="json")
    assert model_payload["schema_version"] == CONTRACT_VERSION
    assert model_payload["contract_type"] == name
    # A JSON round-trip exercises arrays, timestamps, nested findings, and hashes.
    assert load_contract(name, model.model_dump_json()).model_dump(mode="json") == model.model_dump(
        mode="json"
    )


@pytest.mark.parametrize(
    "name",
    [
        "structuring_job",
        "artifact_manifest",
        "run_manifest",
        "quality_finding",
        "error_outcome",
        "processing_node_capability",
    ],
)
def test_committed_v1_schemas_parse_and_pin_version(name: str) -> None:
    schema = schema_document(name)

    assert json.loads(schema_path(name).read_text(encoding="utf-8")) == schema
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["properties"]["schema_version"]["const"] == CONTRACT_VERSION
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize(
    "name",
    [
        "structuring_job",
        "artifact_manifest",
        "run_manifest",
        "quality_finding",
        "error_outcome",
        "processing_node_capability",
    ],
)
def test_schema_version_mismatch_is_rejected(name: str) -> None:
    payload = {
        "structuring_job": job_payload,
        "artifact_manifest": artifact_payload,
        "run_manifest": run_payload,
        "quality_finding": quality_payload,
        "error_outcome": error_payload,
        "processing_node_capability": capability_payload,
    }[name]()
    payload["schema_version"] = "2.0.0"

    with pytest.raises(ContractValidationError, match="1\\.0\\.0"):
        load_contract(name, payload)


def test_job_rejects_unknown_fields_and_empty_asset_list() -> None:
    unknown = job_payload()
    unknown["runtime_vendor_payload"] = {"vendor": "forbidden"}
    with pytest.raises(ContractValidationError):
        load_contract("structuring_job", unknown)

    empty_assets = job_payload()
    empty_assets["input_assets"] = []
    with pytest.raises(ContractValidationError):
        load_contract("structuring_job", empty_assets)


def test_job_rejects_unstable_context_and_expired_lease() -> None:
    bad_scope = job_payload()
    bad_scope["idempotency"] = {"key": "job-001:attempt-001", "scope": "other-operation"}
    with pytest.raises(ContractValidationError):
        load_contract("structuring_job", bad_scope)

    expired = job_payload()
    expired["lease_deadline"] = WHEN
    with pytest.raises(ContractValidationError):
        load_contract("structuring_job", expired)


@pytest.mark.parametrize(
    ("name", "mutator"),
    [
        ("artifact_manifest", set_incomplete_progress),
        ("artifact_manifest", set_complete_failure),
        ("artifact_manifest", set_failed_without_failure),
        ("run_manifest", set_complete_without_artifacts),
        ("run_manifest", set_failed_without_error),
    ],
)
def test_incomplete_or_failed_bundles_never_validate_as_complete(
    name: str, mutator: Callable[[dict[str, object]], None]
) -> None:
    payload = artifact_payload() if name == "artifact_manifest" else run_payload()
    mutator(payload)

    with pytest.raises(ContractValidationError):
        load_contract(name, payload)


@pytest.mark.parametrize("name", ["error_outcome", "quality_finding"])
def test_private_raw_content_shaped_diagnostics_are_rejected(name: str) -> None:
    payload = error_payload() if name == "error_outcome" else quality_payload()
    payload["details"] = {"private_raw_text": "do not put source content in diagnostics"}

    with pytest.raises(ContractValidationError, match="safe for diagnostics") as caught:
        load_contract(name, payload)
    assert "do not put source content" not in repr(caught.value.errors)


def test_artifact_evidence_references_must_resolve() -> None:
    payload = artifact_payload()
    artifacts = cast(list[dict[str, object]], copy.deepcopy(payload["artifacts"]))
    artifacts[0]["evidence_ids"] = ["missing-evidence"]
    payload["artifacts"] = artifacts

    with pytest.raises(ContractValidationError, match="evidence references"):
        load_contract("artifact_manifest", payload)


def test_resolved_finding_requires_resolution_audit() -> None:
    payload = quality_payload(state="resolved")
    payload.pop("resolution_note")

    with pytest.raises(ContractValidationError):
        load_contract("quality_finding", payload)


def test_json_file_loader_reads_utf8_and_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "error.json"
    path.write_text(json.dumps(error_payload()), encoding="utf-8")
    assert (
        load_contract_json("error_outcome", path).model_dump(mode="json")["error_id"] == "error-001"
    )

    path.write_text("{not-json}", encoding="utf-8")
    with pytest.raises(ContractValidationError, match="invalid JSON"):
        load_contract_json("error_outcome", path)
