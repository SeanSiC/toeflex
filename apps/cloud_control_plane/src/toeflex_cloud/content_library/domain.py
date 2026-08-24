"""Immutable source and canonical-content contracts for the private Reading loop."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator
from toeflex_contracts import ContractModel, QualityFinding, SourceEvidence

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
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
EventIdempotencyKey = Annotated[
    str,
    StringConstraints(min_length=1, max_length=160, pattern=r"^\S+$"),
]


class RawValue(ContractModel):
    """A source-shaped fixture value retained without canonical interpretation."""

    key: Identifier
    value: NonBlankText
    evidence_ids: tuple[Identifier, ...] = ()


class ModelValue(ContractModel):
    """A structuring/model output kept separate from reviewed canonical values."""

    key: Identifier
    value: NonBlankText
    confidence: Annotated[float, Field(ge=0, le=1)] | None = None
    evidence_ids: tuple[Identifier, ...] = ()


class SourceAsset(ContractModel):
    """An immutable original asset belonging to one Source Package."""

    source_asset_id: Identifier
    version: PositiveVersion
    source_package_id: Identifier
    filename: NonBlankText
    source_sha256: Sha256


class SourcePackage(ContractModel):
    """A submitted, institution-owned collection of immutable source assets."""

    source_package_id: Identifier
    version: PositiveVersion
    institution_id: Identifier
    asset_ids: frozenset[Identifier]

    @field_validator("asset_ids")
    @classmethod
    def validate_assets(cls, value: frozenset[Identifier]) -> frozenset[Identifier]:
        if not value:
            raise ValueError("source package must contain at least one asset")
        return value


class StructuredDraft(ContractModel):
    """An unpublished interpretation with raw/model values and provenance."""

    structured_draft_id: Identifier
    version: PositiveVersion
    source_package_id: Identifier
    raw_values: tuple[RawValue, ...]
    model_values: tuple[ModelValue, ...]
    source_evidence: tuple[SourceEvidence, ...]
    quality_findings: tuple[QualityFinding, ...] = ()

    @model_validator(mode="after")
    def validate_collections(self) -> StructuredDraft:
        if not self.raw_values:
            raise ValueError("structured draft requires raw values")
        if not self.model_values:
            raise ValueError("structured draft requires model values")
        if not self.source_evidence:
            raise ValueError("structured draft requires source evidence")
        if len({evidence.evidence_id for evidence in self.source_evidence}) != len(
            self.source_evidence
        ):
            raise ValueError("source evidence identities must be unique")
        if len({finding.finding_id for finding in self.quality_findings}) != len(
            self.quality_findings
        ):
            raise ValueError("quality finding identities must be unique")
        return self


StimulusKind = Literal["text"]


class Stimulus(ContractModel):
    """Canonical stimulus presented by an Assessment Item."""

    stimulus_id: Identifier
    version: PositiveVersion
    kind: StimulusKind
    value: NonBlankText
    source_evidence: tuple[SourceEvidence, ...]

    @field_validator("source_evidence")
    @classmethod
    def validate_evidence(cls, value: tuple[SourceEvidence, ...]) -> tuple[SourceEvidence, ...]:
        if not value:
            raise ValueError("stimulus requires source evidence")
        return value


ResponseKind = Literal["selected"]


class ResponseSpec(ContractModel):
    """Canonical response form and constraints for an Assessment Item."""

    response_spec_id: Identifier
    version: PositiveVersion
    kind: ResponseKind
    options: tuple[NonBlankText, ...] = ()
    required: bool = True

    @model_validator(mode="after")
    def validate_options(self) -> ResponseSpec:
        if not self.options:
            raise ValueError("selected responses require options")
        return self


ScoringKind = Literal["deterministic"]


class ScoringSpec(ContractModel):
    """Canonical answer key or formative rubric declaration."""

    scoring_spec_id: Identifier
    version: PositiveVersion
    kind: ScoringKind
    answer_key: tuple[NonBlankText, ...] = ()

    @field_validator("answer_key")
    @classmethod
    def validate_answer_key(cls, value: tuple[NonBlankText, ...]) -> tuple[NonBlankText, ...]:
        if not value:
            raise ValueError("deterministic scoring requires an answer key")
        return value


class LearningObjective(ContractModel):
    """Canonical capability that an Assessment Item develops or assesses."""

    learning_objective_id: Identifier
    version: PositiveVersion
    name: NonBlankText


class AssessmentItem(ContractModel):
    """Canonical assessment unit used by the controlled Reading loop."""

    assessment_item_id: Identifier
    version: PositiveVersion
    section: Literal["reading"]
    item_form: NonBlankText
    stimuli: tuple[Stimulus, ...]
    response_spec: ResponseSpec
    scoring_spec: ScoringSpec
    learning_objectives: tuple[LearningObjective, ...]
    source_evidence: tuple[SourceEvidence, ...]

    @model_validator(mode="after")
    def validate_item(self) -> AssessmentItem:
        if not self.stimuli:
            raise ValueError("assessment item requires at least one stimulus")
        if len(self.learning_objectives) != 1:
            raise ValueError("Slice 1 assessment items require exactly one learning objective")
        if not self.source_evidence:
            raise ValueError("assessment item requires source evidence")
        if len({stimulus.stimulus_id for stimulus in self.stimuli}) != len(self.stimuli):
            raise ValueError("stimulus identities must be unique")
        if len({objective.learning_objective_id for objective in self.learning_objectives}) != len(
            self.learning_objectives
        ):
            raise ValueError("learning objective identities must be unique")
        return self


class ContentState(StrEnum):
    """Review/publication states permitted by Slice 1."""

    DRAFT = "draft"
    READY_FOR_REVIEW = "ready_for_review"
    RETURNED = "returned"
    PUBLISHED = "published"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"


class ContentVersionRef(ContractModel):
    """Exact canonical content identity carried into learning records."""

    content_version_id: Identifier
    version: PositiveVersion
    assessment_item_id: Identifier
    assessment_item_version: PositiveVersion


class ContentVersion(ContractModel):
    """Immutable canonical version with a constrained review lifecycle."""

    content_version_id: Identifier
    assessment_item_id: Identifier
    assessment_item_version: PositiveVersion
    version: PositiveVersion
    institution_id: Identifier
    state: ContentState
    source_evidence: tuple[SourceEvidence, ...] = ()
    quality_findings: tuple[QualityFinding, ...] = ()

    def transition(self, target: ContentState) -> ContentVersion:
        """Return a new version after a valid state transition."""

        transitions: dict[ContentState, frozenset[ContentState]] = {
            ContentState.DRAFT: frozenset({ContentState.READY_FOR_REVIEW}),
            ContentState.RETURNED: frozenset({ContentState.READY_FOR_REVIEW}),
            ContentState.READY_FOR_REVIEW: frozenset(
                {ContentState.RETURNED, ContentState.PUBLISHED}
            ),
            ContentState.PUBLISHED: frozenset({ContentState.SUPERSEDED, ContentState.WITHDRAWN}),
            ContentState.SUPERSEDED: frozenset(),
            ContentState.WITHDRAWN: frozenset(),
        }
        if target not in transitions[self.state]:
            raise ValueError(f"invalid content transition: {self.state} -> {target}")
        if target is ContentState.PUBLISHED:
            if not self.source_evidence:
                raise ValueError("published content requires source evidence")
            if any(
                finding.severity == "blocking" and finding.state == "open"
                for finding in self.quality_findings
            ):
                raise ValueError("blocking quality findings prevent publication")
        return self.model_copy(update={"state": target})


class ContentLifecycleEvent(ContractModel):
    """Immutable append-only evidence for one exact content-state operation."""

    event_id: Identifier
    action: Literal["accept", "submit", "return", "approve", "publish", "supersede", "withdraw"]
    actor_user_id: Identifier
    institution_id: Identifier
    content_version_id: Identifier
    content_version_version: PositiveVersion
    before_state: ContentState
    after_state: ContentState
    trace_id: Identifier
    idempotency_key: EventIdempotencyKey
    occurred_at: datetime
    reason: NonBlankText | None = None

    @field_validator("occurred_at")
    @classmethod
    def validate_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("lifecycle event timestamps require an explicit UTC offset")
        return value.astimezone(UTC)


__all__ = [
    "AssessmentItem",
    "ContentState",
    "ContentLifecycleEvent",
    "ContentVersion",
    "ContentVersionRef",
    "Identifier",
    "LearningObjective",
    "ModelValue",
    "NonBlankText",
    "PositiveVersion",
    "QualityFinding",
    "RawValue",
    "ResponseSpec",
    "ScoringSpec",
    "Sha256",
    "SourceAsset",
    "SourceEvidence",
    "SourcePackage",
    "Stimulus",
    "StructuredDraft",
]
