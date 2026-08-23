from toeflex_cloud.application import app, health
from toeflex_cloud.module_registry import CLOUD_MODULES


def test_cloud_registers_exactly_seven_logical_modules_in_process() -> None:
    assert len(CLOUD_MODULES) == 7
    assert {module.key for module in CLOUD_MODULES} == {
        "identity-institution",
        "content-library",
        "corpus-intelligence",
        "structuring-orchestration",
        "learning-content",
        "practice-evaluation",
        "learner-model-planning",
    }


def test_health_shell_exposes_no_owned_content() -> None:
    assert "/health" in {getattr(route, "path", None) for route in app.routes}
    payload = health().model_dump(mode="json")
    assert payload["deployable"] == "cloud-control-plane"
    assert len(payload["modules"]) == 7
    assert all(set(module) == {"key", "name", "status"} for module in payload["modules"])
