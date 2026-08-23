from toeflex_cloud.application import health
from toeflex_contracts import CONTRACT_VERSION
from toeflex_processing_node.capability import capability_manifest


def test_cloud_and_processing_node_are_separate_deployables() -> None:
    cloud = health().model_dump(mode="json")
    node = capability_manifest()

    assert cloud["deployable"] == "cloud-control-plane"
    assert node["deployable"] == "processing-node"
    assert node["supported_contract_versions"] == [CONTRACT_VERSION]
    assert node["network_mode"] == "outbound-only"
    assert node["registered_task_handlers"] == []
