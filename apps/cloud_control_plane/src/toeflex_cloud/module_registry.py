"""Logical ownership boundaries inside the cloud modular monolith."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModuleBoundary:
    """A logical owner and the business outcomes it will protect."""

    key: str
    name: str
    owned_outcomes: tuple[str, ...]


CLOUD_MODULES: tuple[ModuleBoundary, ...] = (
    ModuleBoundary(
        "identity-institution",
        "Identity and Institution",
        ("membership", "role-assignment", "authorization"),
    ),
    ModuleBoundary(
        "content-library",
        "Content Library",
        ("source-package", "review", "publication", "exact-version-read"),
    ),
    ModuleBoundary(
        "corpus-intelligence",
        "Corpus Intelligence",
        ("corpus-snapshot", "question-cluster", "coverage-report"),
    ),
    ModuleBoundary(
        "structuring-orchestration",
        "Structuring Orchestration",
        ("job-lifecycle", "lease", "idempotent-result"),
    ),
    ModuleBoundary(
        "learning-content",
        "Learning Content",
        ("explanation", "hint-sequence", "teaching-activity"),
    ),
    ModuleBoundary(
        "practice-evaluation",
        "Practice and Evaluation",
        ("learning-session", "attempt", "evaluation"),
    ),
    ModuleBoundary(
        "learner-model-planning",
        "Learner Model and Planning",
        ("mastery-estimate", "review-plan", "learning-session-plan"),
    ),
)


def module_health() -> tuple[dict[str, object], ...]:
    """Return a safe health projection with no persistence or private content detail."""

    return tuple(
        {"key": module.key, "name": module.name, "status": "available"} for module in CLOUD_MODULES
    )
