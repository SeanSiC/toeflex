"""Schema lookup and strict JSON loading for shared TOEFLex contracts."""

from __future__ import annotations

import json
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import ValidationError

from .models import (
    ArtifactManifest,
    ContractModel,
    ErrorOutcome,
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
]
_CONTRACT_MODELS: dict[str, type[ContractModel]] = {
    "structuring_job": StructuringJob,
    "artifact_manifest": ArtifactManifest,
    "run_manifest": RunManifest,
    "quality_finding": QualityFinding,
    "error_outcome": ErrorOutcome,
}


class ContractValidationError(ValueError):
    """Stable public error for malformed, mismatched, or unknown contracts."""

    def __init__(self, contract_name: str, message: str, *, errors: Any = None) -> None:
        self.contract_name = contract_name
        self.errors = _safe_errors(errors)
        super().__init__(f"{contract_name}: {message}")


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
        return contract_model(name).model_json_schema()
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractValidationError(str(name), f"invalid schema file: {path}") from exc
    if not isinstance(document, dict):
        raise ContractValidationError(str(name), "schema root must be a JSON object")
    return cast(dict[str, Any], document)


__all__ = [
    "ContractName",
    "ContractValidationError",
    "contract_model",
    "load_contract",
    "load_contract_json",
    "schema_document",
    "schema_path",
    "validate_contract",
]
