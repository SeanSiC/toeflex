"""Contract-driven Phase F Processing Node capability."""

from toeflex_contracts import CONTRACT_VERSION, ProcessingNodeCapability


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


def coordinator_capability(
    *,
    node_id: str,
    profile_id: str,
    profile_version: str,
    registered_task_handlers: tuple[str, ...],
    capabilities: tuple[str, ...],
) -> ProcessingNodeCapability:
    """Build the vendor-neutral capability registered by an outbound coordinator."""

    return ProcessingNodeCapability(
        contract_type="processing_node_capability",
        schema_version=CONTRACT_VERSION,
        node_id=node_id,
        profile_id=profile_id,
        profile_version=profile_version,
        supported_task_types=registered_task_handlers,
        capabilities=capabilities,
        input_schema_versions=(CONTRACT_VERSION,),
        artifact_schema_versions=(CONTRACT_VERSION,),
        quality_profiles=("discovery", "publication"),
    )


__all__ = ["capability_manifest", "coordinator_capability"]
