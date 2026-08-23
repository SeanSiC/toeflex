"""Validate committed Phase F JSON Schemas and their local references."""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from toeflex_contracts import CONTRACT_VERSION, contract_model, schema_document, schema_path

CONTRACT_NAMES = (
    "structuring_job",
    "artifact_manifest",
    "run_manifest",
    "quality_finding",
    "error_outcome",
)


def _walk(value: Any) -> Sequence[Mapping[str, Any]]:
    objects: list[Mapping[str, Any]] = []
    if isinstance(value, Mapping):
        objects.append(value)
        for nested in value.values():
            objects.extend(_walk(nested))
    elif isinstance(value, list):
        for nested in value:
            objects.extend(_walk(nested))
    return objects


def validate_schema(name: str) -> None:
    contract_model(name)
    document = schema_document(name)
    parsed = json.loads(schema_path(name).read_text(encoding="utf-8"))
    if parsed != document:
        raise ValueError(f"{name}: committed schema loader returned divergent content")
    if document.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ValueError(f"{name}: unsupported JSON Schema dialect")
    if document.get("additionalProperties") is not False:
        raise ValueError(f"{name}: root must reject additional properties")
    properties = document.get("properties")
    if not isinstance(properties, Mapping):
        raise ValueError(f"{name}: root properties are missing")
    schema_version = properties.get("schema_version")
    contract_type = properties.get("contract_type")
    if not isinstance(schema_version, Mapping) or schema_version.get("const") != CONTRACT_VERSION:
        raise ValueError(f"{name}: schema version is not pinned")
    if not isinstance(contract_type, Mapping) or contract_type.get("const") != name:
        raise ValueError(f"{name}: contract_type is not pinned")
    definitions = document.get("$defs")
    if not isinstance(definitions, Mapping):
        raise ValueError(f"{name}: local definitions are missing")
    for value in _walk(document):
        reference = value.get("$ref")
        if reference is None:
            continue
        if not isinstance(reference, str) or not reference.startswith("#/$defs/"):
            raise ValueError(f"{name}: unsupported schema reference")
        if reference.removeprefix("#/$defs/") not in definitions:
            raise ValueError(f"{name}: unresolved schema reference {reference}")


def main() -> int:
    for name in CONTRACT_NAMES:
        validate_schema(name)
    print(f"contract validation: passed ({len(CONTRACT_NAMES)} schemas, v{CONTRACT_VERSION})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
