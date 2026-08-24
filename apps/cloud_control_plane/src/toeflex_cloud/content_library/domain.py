"""Immutable source and canonical-content contracts for the private Reading loop."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator
from toeflex_contracts import ArtifactManifest, ContractModel, QualityFinding, SourceEvidence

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


def _canonical_manifest_sha256(manifest: ArtifactManifest) -> str:
    payload = manifest.model_dump(mode="json", exclude={"manifest_sha256"})
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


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
        if not self.model_values and not any(
            finding.state == "open"
            and finding.severity == "blocking"
            and finding.category in {"missing", "unsupported"}
            for finding in self.quality_findings
        ):
            raise ValueError(
                "a draft without model values requires an open blocking missing/unsupported finding"
            )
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


class StructuringDraftConversion(ContractModel):
    """Exact Processing Node result converted without creating canonical content."""

    result_manifest: ArtifactManifest
    manifest_sha256: Sha256
    structured_artifact_id: Identifier
    structured_artifact_sha256: Sha256
    source_package: SourcePackage
    source_assets: tuple[SourceAsset, ...]
    structured_draft: StructuredDraft

    @model_validator(mode="after")
    def validate_links(self) -> StructuringDraftConversion:
        manifest = self.result_manifest
        if manifest.status != "complete":
            raise ValueError("only complete structuring results can become drafts")
        expected_manifest_sha256 = _canonical_manifest_sha256(manifest)
        if self.manifest_sha256 != expected_manifest_sha256 or (
            manifest.manifest_sha256 is not None
            and manifest.manifest_sha256 != expected_manifest_sha256
        ):
            raise ValueError("conversion manifest digest does not match the exact result")
        if manifest.institution_scope_id != self.source_package.institution_id:
            raise ValueError("result Institution does not match source package")
        if manifest.source_package_id != self.source_package.source_package_id:
            raise ValueError("result source package identity does not match")
        if self.structured_draft.source_package_id != self.source_package.source_package_id:
            raise ValueError("structured draft source package identity does not match")
        asset_index = {asset.source_asset_id: asset for asset in self.source_assets}
        if len(asset_index) != len(self.source_assets):
            raise ValueError("converted source asset identities must be unique")
        if set(asset_index) != set(self.source_package.asset_ids):
            raise ValueError("converted source inventory does not match source package")
        if any(
            asset.source_package_id != self.source_package.source_package_id
            for asset in self.source_assets
        ):
            raise ValueError("converted source asset package identity does not match")
        manifest_assets = {asset.asset_id: asset.sha256 for asset in manifest.source_assets}
        if manifest_assets != {
            asset.source_asset_id: asset.source_sha256 for asset in self.source_assets
        }:
            raise ValueError("result source assets do not match controlled source inventory")
        entries = {
            artifact.artifact_id: artifact
            for artifact in manifest.artifacts
            if artifact.artifact_type == "structured-draft"
        }
        entry = entries.get(self.structured_artifact_id)
        if entry is None or entry.sha256 != self.structured_artifact_sha256:
            raise ValueError("structured artifact is not bound to the result manifest")
        if self.structured_draft.source_evidence != manifest.source_evidence:
            raise ValueError("structured draft Source Evidence must match the result manifest")
        draft_findings = {
            finding.finding_id: finding for finding in self.structured_draft.quality_findings
        }
        if any(
            draft_findings.get(finding.finding_id) != finding
            for finding in manifest.quality_findings
        ):
            raise ValueError("structured draft must preserve Processing Node quality findings")
        return self


class StructuringDraftReceipt(ContractModel):
    """Audited, Institution-private receipt for one reviewable structuring result."""

    conversion: StructuringDraftConversion
    accepted_by_user_id: Identifier
    trace_id: Identifier
    idempotency_key: EventIdempotencyKey
    accepted_at: datetime

    @field_validator("accepted_at")
    @classmethod
    def validate_accepted_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("structuring receipt timestamps require an explicit UTC offset")
        return value.astimezone(UTC)

    @property
    def institution_id(self) -> str:
        return self.conversion.source_package.institution_id

    @property
    def result_id(self) -> str:
        return self.conversion.result_manifest.result_id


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
    "StructuringDraftConversion",
    "StructuringDraftReceipt",
]
