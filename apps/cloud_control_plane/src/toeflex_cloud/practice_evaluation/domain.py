"""Immutable delivered-session, attempt, and evaluation contracts."""

from __future__ import annotations

from typing import Annotated, Literal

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
NonBlankText = Annotated[
    str,
    StringConstraints(min_length=1, max_length=4096, pattern=r"(?s).*\S.*"),
]
PositiveVersion = Annotated[int, Field(gt=0, strict=True)]


class LearningSession(ContractModel):
    """One delivered encounter bound to one exact session-plan version."""

    session_id: Identifier
    version: PositiveVersion
    learner_id: Identifier
    institution_id: Identifier
    plan_id: Identifier
    plan_version: PositiveVersion
    content_versions: tuple[ContentVersionRef, ...]

    @model_validator(mode="after")
    def validate_content(self) -> LearningSession:
        if not self.content_versions:
            raise ValueError("learning session requires content versions")
        return self


class Attempt(ContractModel):
    """An immutable response to one exact assessment-item content version."""

    attempt_id: Identifier
    version: PositiveVersion
    learner_id: Identifier
    institution_id: Identifier
    session_id: Identifier
    session_version: PositiveVersion
    assessment_item_id: Identifier
    assessment_item_version: PositiveVersion
    response_spec_id: Identifier
    response_spec_version: PositiveVersion
    scoring_spec_id: Identifier
    scoring_spec_version: PositiveVersion
    content_version_id: Identifier
    content_version_version: PositiveVersion
    response: NonBlankText


EvaluationKind = Literal["deterministic"]


class Evaluation(ContractModel):
    """A versioned judgment bound to exact Attempt, item, and Scoring Spec versions."""

    evaluation_id: Identifier
    version: PositiveVersion
    attempt_id: Identifier
    attempt_version: PositiveVersion
    assessment_item_id: Identifier
    assessment_item_version: PositiveVersion
    response_spec_id: Identifier
    response_spec_version: PositiveVersion
    content_version_id: Identifier
    content_version_version: PositiveVersion
    scoring_spec_id: Identifier
    scoring_spec_version: PositiveVersion
    kind: EvaluationKind
    is_correct: bool


__all__ = ["Attempt", "Evaluation", "Identifier", "LearningSession", "NonBlankText"]
