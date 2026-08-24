"""Slice 2-01 contract coverage for jobs, capabilities, and result bindings."""

from __future__ import annotations

import copy

import pytest
from toeflex_contracts import (
    CONTRACT_VERSION,
    ArtifactManifest,
    ContractCompatibilityError,
    ContractValidationError,
    ProcessingNodeCapability,
    StructuringJob,
    load_contract,
    schema_document,
    validate_capability_compatibility,
    validate_result_compatibility,
)

HASH = "a" * 64
OTHER_HASH = "b" * 64
WHEN = "2026-08-24T00:00:00Z"
LEASE_DEADLINE = "2026-08-24T00:30:00Z"
TRACE = {"trace_id": "trace-001", "span_id": "span-001"}


def job_payload(*, quality_profile: str = "publication") -> dict[str, object]:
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
        "quality_profile": quality_profile,
        "quality_profile_version": CONTRACT_VERSION,
        "required_capabilities": ["document-parse", "layout-analysis"],
        "input_schema_version": CONTRACT_VERSION,
        "artifact_schema_version": CONTRACT_VERSION,
        "input_assets": [{"asset_id": "asset-001", "sha256": HASH}],
        "requested_at": WHEN,
        "lease_deadline": LEASE_DEADLINE,
        "retention": {"cleanup_required": True, "temporary_data_ttl_seconds": 3600},
        "source_manifest_sha256": OTHER_HASH,
        "lease": {
            "lease_id": "lease-001",
            "issued_at": WHEN,
            "deadline": LEASE_DEADLINE,
            "heartbeat_interval_seconds": 30,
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


def result_payload(*, quality_profile: str = "publication") -> dict[str, object]:
    return {
        "contract_type": "artifact_manifest",
        "schema_version": CONTRACT_VERSION,
        "result_id": "result-001",
        "job_id": "job-001",
        "attempt_id": "attempt-001",
        "trace": TRACE,
        "idempotency": {"key": "job-001:attempt-001", "scope": "structuring_job"},
        "status": "complete",
        "institution_scope_id": "institution-001",
        "source_package_id": "package-001",
        "source_assets": [{"asset_id": "asset-001", "sha256": HASH}],
        "input_schema_version": CONTRACT_VERSION,
        "artifact_schema_version": CONTRACT_VERSION,
        "quality_profile": quality_profile,
        "quality_profile_version": CONTRACT_VERSION,
        "source_manifest_sha256": OTHER_HASH,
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
        "progress": {"processed_units": 1, "total_units": 1},
        "model_versions": [{"name": "structuring-model", "version": "candidate-1"}],
        "runtime_versions": [{"name": "runtime", "version": "2026.08"}],
        "cleanup": {"status": "completed", "completed_at": "2026-08-24T00:01:00Z"},
        "started_at": WHEN,
        "completed_at": "2026-08-24T00:01:00Z",
    }


def capability_payload(profile_id: str) -> dict[str, object]:
    return {
        "contract_type": "processing_node_capability",
        "schema_version": CONTRACT_VERSION,
        "node_id": f"node-{profile_id}",
        "profile_id": profile_id,
        "profile_version": "1.0.0",
        "supported_task_types": ["structuring"],
        "capabilities": ["document-parse", "layout-analysis"],
        "input_schema_versions": [CONTRACT_VERSION],
        "artifact_schema_versions": [CONTRACT_VERSION],
        "quality_profiles": ["discovery", "publication"],
    }


@pytest.mark.parametrize("quality_profile", ["discovery", "publication"])
def test_versioned_jobs_and_results_round_trip(quality_profile: str) -> None:
    job = load_contract("structuring_job", job_payload(quality_profile=quality_profile))
    result = load_contract("artifact_manifest", result_payload(quality_profile=quality_profile))
    assert isinstance(job, StructuringJob)
    assert isinstance(result, ArtifactManifest)
    assert validate_result_compatibility(job, result) == result


@pytest.mark.parametrize("profile_id", ["apple-silicon", "nvidia-neutral"])
def test_opaque_node_profiles_match_the_same_job(profile_id: str) -> None:
    job = load_contract("structuring_job", job_payload())
    capability = load_contract("processing_node_capability", capability_payload(profile_id))
    assert isinstance(job, StructuringJob)
    assert isinstance(capability, ProcessingNodeCapability)
    assert validate_capability_compatibility(job, capability) == capability
    assert schema_document("processing_node_capability")["additionalProperties"] is False


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("supported_task_types", ["transcription"], "task type"),
        ("capabilities", ["document-parse"], "missing"),
        ("input_schema_versions", ["2.0.0"], "input schema"),
        ("artifact_schema_versions", ["2.0.0"], "output schema"),
        ("quality_profiles", ["discovery"], "quality profile"),
    ],
)
def test_incompatible_capabilities_are_rejected(field: str, value: object, message: str) -> None:
    capability = capability_payload("apple-silicon")
    capability[field] = value
    with pytest.raises(ContractCompatibilityError, match=message):
        validate_capability_compatibility(job_payload(), capability)


@pytest.mark.parametrize(
    ("descriptor_name", "field", "value"),
    [
        ("input_access", "expires_at", "2026-08-24T00:31:00Z"),
        ("input_access", "institution_scope_id", "institution-other"),
        ("input_access", "source_package_id", "package-other"),
        ("input_access", "asset_ids", ["asset-other"]),
        ("output_access", "artifact_ids", []),
    ],
)
def test_broad_expired_or_cross_scope_access_is_rejected(
    descriptor_name: str, field: str, value: object
) -> None:
    payload = job_payload()
    descriptor = copy.deepcopy(payload[descriptor_name])
    assert isinstance(descriptor, dict)
    descriptor[field] = value
    payload[descriptor_name] = descriptor
    with pytest.raises(ContractValidationError):
        load_contract("structuring_job", payload)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("attempt_id", "attempt-other", "identities"),
        ("institution_scope_id", "institution-other", "institution"),
        ("source_package_id", "package-other", "package"),
        ("quality_profile", "discovery", "quality profile"),
        ("source_manifest_sha256", HASH, "manifest hash"),
    ],
)
def test_cross_binding_results_are_rejected(field: str, value: object, message: str) -> None:
    payload = result_payload()
    payload[field] = value
    with pytest.raises(ContractCompatibilityError, match=message):
        validate_result_compatibility(job_payload(), payload)


def test_output_artifacts_cannot_exceed_task_access_scope() -> None:
    payload = result_payload()
    artifacts = copy.deepcopy(payload["artifacts"])
    assert isinstance(artifacts, list) and isinstance(artifacts[0], dict)
    artifacts[0]["artifact_id"] = "artifact-other"
    payload["artifacts"] = artifacts
    with pytest.raises(ContractCompatibilityError, match="output access"):
        validate_result_compatibility(job_payload(), payload)


def test_result_source_asset_hash_must_match_the_job() -> None:
    payload = result_payload()
    payload["source_assets"] = [{"asset_id": "asset-001", "sha256": OTHER_HASH}]
    evidence = copy.deepcopy(payload["source_evidence"])
    assert isinstance(evidence, list) and isinstance(evidence[0], dict)
    evidence[0]["source_sha256"] = OTHER_HASH
    payload["source_evidence"] = evidence
    with pytest.raises(ContractCompatibilityError, match="assets"):
        validate_result_compatibility(job_payload(), payload)


def test_result_cannot_omit_the_job_source_manifest_hash() -> None:
    payload = result_payload()
    payload["source_manifest_sha256"] = None
    with pytest.raises(ContractCompatibilityError, match="manifest hash"):
        validate_result_compatibility(job_payload(), payload)


@pytest.mark.parametrize(
    "locator",
    [
        {
            "kind": "page_region",
            "page": 2,
            "x": 10,
            "y": 20,
            "width": 100,
            "height": 40,
        },
        {
            "kind": "page_region",
            "page": 2,
            "x": 900,
            "y": 20,
            "width": 100,
            "height": 40,
            "page_width": 960,
            "page_height": 540,
            "coordinate_unit": "points",
            "coordinate_origin": "top_left",
        },
        {"kind": "time_range", "start_ms": 20, "end_ms": 20},
    ],
)
def test_unbounded_or_invalid_evidence_is_rejected(locator: dict[str, object]) -> None:
    payload = result_payload()
    evidence = copy.deepcopy(payload["source_evidence"])
    assert isinstance(evidence, list) and isinstance(evidence[0], dict)
    evidence[0]["locator"] = locator
    payload["source_evidence"] = evidence
    with pytest.raises(ContractValidationError):
        load_contract("artifact_manifest", payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_evidence", []),
        ("progress", {"processed_units": 0, "total_units": 1}),
        ("cleanup", {"status": "failed", "failure": None}),
    ],
)
def test_partial_or_unclean_results_never_validate_complete(field: str, value: object) -> None:
    payload = result_payload()
    payload[field] = value
    with pytest.raises(ContractValidationError):
        load_contract("artifact_manifest", payload)


def test_required_cleanup_cannot_be_reported_not_required() -> None:
    payload = result_payload()
    payload["cleanup"] = {"status": "not_required"}
    with pytest.raises(ContractCompatibilityError, match="cleanup"):
        validate_result_compatibility(job_payload(), payload)


@pytest.mark.parametrize("name", ["structuring_job", "processing_node_capability"])
def test_contracts_reject_vendor_specific_fields(name: str) -> None:
    payload = job_payload() if name == "structuring_job" else capability_payload("node")
    payload["accelerator_vendor"] = "forbidden"
    with pytest.raises(ContractValidationError):
        load_contract(name, payload)
