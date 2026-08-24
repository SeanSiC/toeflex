"""Schema lookup and strict JSON loading for shared TOEFLex contracts."""

from __future__ import annotations

import json
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from .models import (
    ArtifactManifest,
    ContractModel,
    ErrorOutcome,
    ProcessingNodeCapability,
    QualityFinding,
    RunManifest,
    StructuringJob,
)

ContractName = Literal[
    "structuring_job",
    "artifact_manifest",
    "run_manifest",
    "quality_finding",
    "error_outcome",
    "processing_node_capability",
]
_CONTRACT_MODELS: dict[str, type[ContractModel]] = {
    "structuring_job": StructuringJob,
    "artifact_manifest": ArtifactManifest,
    "run_manifest": RunManifest,
    "quality_finding": QualityFinding,
    "error_outcome": ErrorOutcome,
    "processing_node_capability": ProcessingNodeCapability,
}


class ContractValidationError(ValueError):
    """Stable public error for malformed, mismatched, or unknown contracts."""

    def __init__(self, contract_name: str, message: str, *, errors: Any = None) -> None:
        self.contract_name = contract_name
        self.errors = _safe_errors(errors)
        super().__init__(f"{contract_name}: {message}")


class ContractCompatibilityError(ContractValidationError):
    """Stable public error for mismatched job, capability, or result context."""


def _compatibility_error(message: str) -> ContractCompatibilityError:
    """Construct a safe compatibility error without echoing contract payloads."""

    return ContractCompatibilityError("structuring_compatibility", message)


def _safe_errors(errors: Any) -> Any:
    """Keep locations and error kinds, never pydantic's untrusted input echo."""

    if not isinstance(errors, list):
        return errors
    safe: list[dict[str, Any]] = []
    for error in errors[:8]:
        if not isinstance(error, Mapping):
            continue
        item: dict[str, Any] = {
            "loc": error.get("loc", ()),
            "type": error.get("type", "validation_error"),
        }
        message = error.get("msg")
        if isinstance(message, str) and "input_value" not in message:
            item["message"] = message.replace("\n", " ")[:240]
        safe.append(item)
    return safe


def _validation_message(errors: Any, default: str = "contract validation failed") -> str:
    """Return a bounded reason without echoing untrusted input values."""

    if not isinstance(errors, list):
        return default
    messages: list[str] = []
    for error in errors[:3]:
        if not isinstance(error, Mapping):
            continue
        error_type = error.get("type")
        if error_type == "json_invalid":
            return "invalid JSON"
        message = error.get("msg")
        if isinstance(message, str) and message and "input_value" not in message:
            messages.append(message.replace("\n", " ")[:240])
    return "; ".join(messages) if messages else default


def contract_model(name: ContractName | str) -> type[ContractModel]:
    """Return the typed model for a contract name, rejecting unknown names."""

    try:
        return _CONTRACT_MODELS[name]
    except KeyError as exc:
        raise ContractValidationError(str(name), "unknown contract name") from exc


def validate_contract(name: ContractName | str, value: Mapping[str, Any]) -> ContractModel:
    """Validate a mapping against the named contract and return an immutable model."""

    if not isinstance(value, Mapping):
        raise ContractValidationError(str(name), "contract input must be a JSON object")
    model = contract_model(name)
    try:
        return model.model_validate(value)
    except ValidationError as python_error:
        # JSON arrays naturally become immutable tuples and ISO timestamps are
        # parsed by pydantic's JSON path, while arbitrary Python callers can
        # still pass already-typed datetime/tuple values through model_validate.
        try:
            return model.model_validate_json(json.dumps(value))
        except (TypeError, ValueError, ValidationError) as json_error:
            errors = (
                json_error.errors()
                if isinstance(json_error, ValidationError)
                else python_error.errors()
            )
            raise ContractValidationError(
                str(name), _validation_message(errors), errors=errors
            ) from json_error


def load_contract(
    name: ContractName | str, value: Mapping[str, Any] | str | bytes
) -> ContractModel:
    """Load a mapping or JSON document using the same strict typed validator."""

    if isinstance(value, (str, bytes)):
        model = contract_model(name)
        try:
            return model.model_validate_json(value)
        except ValidationError as exc:
            errors = exc.errors()
            raise ContractValidationError(
                str(name), _validation_message(errors), errors=errors
            ) from exc
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ContractValidationError(str(name), "invalid JSON", errors=str(exc)) from exc
    else:
        return validate_contract(name, value)


def load_contract_json(name: ContractName | str, path: str | Path) -> ContractModel:
    """Read one UTF-8 JSON file and validate it as a named contract."""

    document_path = Path(path)
    try:
        payload = document_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContractValidationError(str(name), f"unable to read {document_path}") from exc
    return load_contract(name, payload)


def _coerce_job(value: StructuringJob | Mapping[str, Any]) -> StructuringJob:
    if isinstance(value, StructuringJob):
        return value
    model = validate_contract("structuring_job", value)
    assert isinstance(model, StructuringJob)
    return model


def _coerce_capability(
    value: ProcessingNodeCapability | Mapping[str, Any],
) -> ProcessingNodeCapability:
    if isinstance(value, ProcessingNodeCapability):
        return value
    try:
        model = load_contract("processing_node_capability", value)
    except ContractValidationError as exc:
        raise ContractCompatibilityError(
            "processing_node_capability",
            str(exc).split(": ", 1)[-1],
            errors=exc.errors,
        ) from exc
    assert isinstance(model, ProcessingNodeCapability)
    return model


def _coerce_result(value: ArtifactManifest | Mapping[str, Any]) -> ArtifactManifest:
    if isinstance(value, ArtifactManifest):
        return value
    model = validate_contract("artifact_manifest", value)
    assert isinstance(model, ArtifactManifest)
    return model


def validate_capability_compatibility(
    job: StructuringJob | Mapping[str, Any],
    capability: ProcessingNodeCapability | Mapping[str, Any],
) -> ProcessingNodeCapability:
    """Validate that one node profile can execute the supplied structuring job.

    Matching is deliberately based only on opaque capability identifiers and
    version strings.  The contract never imports an accelerator, framework,
    operating-system adapter, or model SDK type.
    """

    typed_job = _coerce_job(job)
    typed_capability = _coerce_capability(capability)
    if typed_job.task_type not in typed_capability.supported_task_types:
        raise _compatibility_error("capability profile does not support the job task type")
    missing_capabilities = set(typed_job.required_capabilities) - set(typed_capability.capabilities)
    if missing_capabilities:
        raise _compatibility_error("capability profile is missing a required capability")
    if typed_job.input_schema_version not in typed_capability.input_schema_versions:
        raise _compatibility_error("capability profile does not support the job input schema")
    if typed_job.artifact_schema_version not in typed_capability.artifact_schema_versions:
        raise _compatibility_error("capability profile does not support the job output schema")
    if typed_job.quality_profile not in typed_capability.quality_profiles:
        raise _compatibility_error("capability profile does not support the quality profile")
    return typed_capability


def validate_result_compatibility(
    job: StructuringJob | Mapping[str, Any],
    result: ArtifactManifest | Mapping[str, Any],
) -> ArtifactManifest:
    """Validate identity, tenant, source, evidence, and schema bindings."""

    typed_job = _coerce_job(job)
    typed_result = _coerce_result(result)
    if typed_result.job_id != typed_job.job_id or typed_result.attempt_id != typed_job.attempt_id:
        raise _compatibility_error("result job and attempt identities do not match")
    if typed_result.trace.trace_id != typed_job.trace.trace_id:
        raise _compatibility_error("result trace does not match the job trace")
    if typed_result.idempotency != typed_job.idempotency:
        raise _compatibility_error("result idempotency context does not match the job")
    if typed_result.institution_scope_id != typed_job.institution_scope_id:
        raise _compatibility_error("result institution scope does not match the job")
    if typed_result.source_package_id != typed_job.source_package_id:
        raise _compatibility_error("result source package does not match the job")
    if (
        typed_job.source_manifest_sha256 is not None
        and typed_result.source_manifest_sha256 != typed_job.source_manifest_sha256
    ):
        raise _compatibility_error("result source manifest hash does not match the job")
    if typed_result.input_schema_version != typed_job.input_schema_version:
        raise _compatibility_error("result input schema does not match the job")
    if typed_result.artifact_schema_version != typed_job.artifact_schema_version:
        raise _compatibility_error("result output schema does not match the job")
    if typed_result.quality_profile != typed_job.quality_profile:
        raise _compatibility_error("result quality profile does not match the job")
    if typed_result.quality_profile_version != typed_job.quality_profile_version:
        raise _compatibility_error("result quality profile version does not match the job")
    job_assets = {asset.asset_id: asset.sha256 for asset in typed_job.input_assets}
    result_assets = {asset.asset_id: asset.sha256 for asset in typed_result.source_assets}
    if result_assets != job_assets:
        raise _compatibility_error("result source assets do not match the job assets")
    if typed_result.status == "complete":
        result_artifacts = {artifact.artifact_id for artifact in typed_result.artifacts}
        if result_artifacts != set(typed_job.output_access.artifact_ids):
            raise _compatibility_error("result artifacts exceed the job output access scope")
    if typed_job.retention.cleanup_required and typed_result.cleanup.status != "completed":
        raise _compatibility_error("result does not prove required temporary-data cleanup")
    for evidence in typed_result.source_evidence:
        expected_hash = job_assets.get(evidence.asset_id)
        if expected_hash is None:
            raise _compatibility_error("result evidence references an unknown job asset")
        if evidence.source_sha256 != expected_hash:
            raise _compatibility_error("result evidence hash does not match the job asset")
    return typed_result


def is_capability_compatible(
    job: StructuringJob | Mapping[str, Any],
    capability: ProcessingNodeCapability | Mapping[str, Any],
) -> bool:
    """Return a boolean compatibility result for selection code."""

    try:
        validate_capability_compatibility(job, capability)
    except ContractValidationError, TypeError, ValueError:
        return False
    return True


def is_result_compatible(
    job: StructuringJob | Mapping[str, Any],
    result: ArtifactManifest | Mapping[str, Any],
) -> bool:
    """Return a boolean result-binding outcome for acceptance code."""

    try:
        validate_result_compatibility(job, result)
    except ContractValidationError, TypeError, ValueError:
        return False
    return True


def schema_path(name: ContractName | str) -> Path:
    """Locate the committed v1 schema in a checkout or an installed package."""

    contract_model(name)  # Validate the name before constructing a path.
    filename = f"{name}.schema.json"
    repository_path = Path(__file__).resolve().parents[4] / "contracts" / "v1" / filename
    if repository_path.is_file():
        return repository_path
    package_path = Path(str(files("toeflex_contracts").joinpath("schemas", "v1", filename)))
    if package_path.is_file():
        return package_path
    raise ContractValidationError(str(name), f"schema file is unavailable: {filename}")


def schema_document(name: ContractName | str) -> dict[str, Any]:
    """Load a committed JSON Schema document without weakening typed validation."""

    try:
        path = schema_path(name)
    except ContractValidationError:
        # Wheels retain the typed model as the source of truth even when a
        # checkout-only ``contracts/v1`` directory is not present.  The
        # committed files are still preferred whenever running from a repo.
        document = contract_model(name).model_json_schema()
        document["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        document["$id"] = f"https://toeflex.dev/contracts/v1/{name}.schema.json"
        return document
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractValidationError(str(name), f"invalid schema file: {path}") from exc
    if not isinstance(document, dict):
        raise ContractValidationError(str(name), "schema root must be a JSON object")
    return document


__all__ = [
    "ContractName",
    "ContractCompatibilityError",
    "ContractValidationError",
    "contract_model",
    "is_capability_compatible",
    "is_result_compatible",
    "load_contract",
    "load_contract_json",
    "schema_document",
    "schema_path",
    "validate_capability_compatibility",
    "validate_contract",
    "validate_result_compatibility",
]
