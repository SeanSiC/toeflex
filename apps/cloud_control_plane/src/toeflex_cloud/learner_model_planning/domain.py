"""Immutable learner-state derivations and exact-version planning contracts."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints, model_validator
from toeflex_contracts import ContractModel

from toeflex_cloud.content_library.domain import ContentVersionRef

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    ),
]
PositiveVersion = Annotated[int, Field(gt=0, strict=True)]
EstimateValue = Annotated[float, Field(ge=0, le=1, strict=True)]


class MasteryEstimate(ContractModel):
    """A versioned learner-objective estimate backed by one exact Evaluation."""

    mastery_estimate_id: Identifier
    version: PositiveVersion
    learner_id: Identifier
    institution_id: Identifier
    learning_objective_id: Identifier
    learning_objective_version: PositiveVersion
    attempt_id: Identifier
    attempt_version: PositiveVersion
    evaluation_id: Identifier
    evaluation_version: PositiveVersion
    estimate: EstimateValue


class ReviewPlan(ContractModel):
    """A learner-specific projection of exact content versions to revisit."""

    review_plan_id: Identifier
    version: PositiveVersion
    learner_id: Identifier
    institution_id: Identifier
    mastery_estimate_id: Identifier
    mastery_estimate_version: PositiveVersion
    content_versions: tuple[ContentVersionRef, ...]

    @model_validator(mode="after")
    def validate_content(self) -> ReviewPlan:
        if not self.content_versions:
            raise ValueError("review plan requires content versions")
        return self


class LearningSessionPlan(ContractModel):
    """A versioned selection of exact content for one learner session."""

    plan_id: Identifier
    version: PositiveVersion
    learner_id: Identifier
    institution_id: Identifier
    mastery_estimate_id: Identifier | None = None
    mastery_estimate_version: PositiveVersion | None = None
    review_plan_id: Identifier | None = None
    review_plan_version: PositiveVersion | None = None
    content_versions: tuple[ContentVersionRef, ...]

    @model_validator(mode="after")
    def validate_evidence_bindings(self) -> LearningSessionPlan:
        if not self.content_versions:
            raise ValueError("learning session plan requires content versions")
        if (self.mastery_estimate_id is None) != (self.mastery_estimate_version is None):
            raise ValueError("mastery estimate identity and version must be supplied together")
        if (self.review_plan_id is None) != (self.review_plan_version is None):
            raise ValueError("review plan identity and version must be supplied together")
        return self


__all__ = [
    "Identifier",
    "LearningSessionPlan",
    "MasteryEstimate",
    "ReviewPlan",
]
