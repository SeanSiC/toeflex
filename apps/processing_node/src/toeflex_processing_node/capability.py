"""Contract-driven Phase F Processing Node capability."""

from toeflex_contracts import CONTRACT_VERSION


def capability_manifest() -> dict[str, object]:
    """Return safe coordinator capability without claiming a model handler exists."""

    return {
        "schema_version": CONTRACT_VERSION,
        "deployable": "processing-node",
        "status": "ok",
        "network_mode": "outbound-only",
        "registered_task_handlers": [],
        "supported_contract_versions": [CONTRACT_VERSION],
    }
