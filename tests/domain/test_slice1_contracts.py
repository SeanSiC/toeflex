"""Public-interface tests for the immutable Slice-1 domain contracts."""

import pytest
from pydantic import ValidationError
from toeflex_cloud.content_library import (
    AssessmentItem,
    ContentState,
    ContentVersion,
    ContentVersionRef,
    LearningObjective,
    ModelValue,
    RawValue,
    ResponseSpec,
    ScoringSpec,
    SourceAsset,
    SourcePackage,
    Stimulus,
    StructuredDraft,
)
from toeflex_cloud.identity_institution import Institution, Membership, Role, User
from toeflex_cloud.learner_model_planning import (
    LearningSessionPlan,
    MasteryEstimate,
    ReviewPlan,
)
from toeflex_cloud.practice_evaluation import Attempt, Evaluation, LearningSession
from toeflex_contracts import EvidenceLocator, SourceEvidence

SHA256 = "a" * 64


def evidence() -> SourceEvidence:
    return SourceEvidence(
        evidence_id="evidence-1",
        asset_id="asset-1",
        source_sha256=SHA256,
        locator=EvidenceLocator(kind="page", page=1),
    )


def item() -> AssessmentItem:
    source_evidence = evidence()
    return AssessmentItem(
        assessment_item_id="item-1",
        version=1,
        section="reading",
        item_form="multiple_choice",
        stimuli=(
            Stimulus(
                stimulus_id="stimulus-1",
                version=1,
                kind="text",
                value="A short passage.",
                source_evidence=(source_evidence,),
            ),
        ),
        response_spec=ResponseSpec(
            response_spec_id="response-1",
            version=1,
            kind="selected",
            options=("A", "B"),
        ),
        scoring_spec=ScoringSpec(
            scoring_spec_id="scoring-1",
            version=1,
            kind="deterministic",
            answer_key=("A",),
        ),
        learning_objectives=(
            LearningObjective(
                learning_objective_id="objective-1",
                version=1,
                name="Reading inference",
            ),
        ),
        source_evidence=(source_evidence,),
    )


def content_version(state: ContentState = ContentState.DRAFT) -> ContentVersion:
    return ContentVersion(
        content_version_id="content-1",
        assessment_item_id="item-1",
        assessment_item_version=1,
        version=1,
        institution_id="institution-1",
        state=state,
        source_evidence=(evidence(),),
    )


def content_ref() -> ContentVersionRef:
    return ContentVersionRef(
        content_version_id="content-1",
        version=1,
        assessment_item_id="item-1",
        assessment_item_version=1,
    )


def test_public_models_are_frozen_and_nested_collections_are_immutable() -> None:
    institution = Institution(institution_id="institution-1", version=1, name="Institution A")
    membership = Membership(
        membership_id="membership-1",
        version=1,
        institution_id=institution.institution_id,
        user_id="user-1",
        roles=frozenset({Role.INSTITUTION_REVIEWER}),
    )
    assert membership.roles == frozenset({"institution_reviewer"})
    assert isinstance(hash(membership.roles), int)
    with pytest.raises(ValidationError):
        institution.name = "changed"

    source_package = SourcePackage(
        source_package_id="package-1",
        version=1,
        institution_id=institution.institution_id,
        asset_ids=frozenset({"asset-1"}),
    )
    source_asset = SourceAsset(
        source_asset_id="asset-1",
        version=1,
        source_package_id=source_package.source_package_id,
        filename="reading.txt",
        source_sha256=SHA256,
    )
    assert source_asset.source_package_id == source_package.source_package_id


def test_blank_identifiers_and_non_positive_versions_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Institution(institution_id=" ", version=1, name="Institution A")
    with pytest.raises(ValidationError):
        User(user_id="user-1", version=1, display_name=" ")
    with pytest.raises(ValidationError):
        User(user_id="user-1", version=0, display_name="Learner")
    with pytest.raises(ValidationError):
        LearningObjective(learning_objective_id="objective-1", version=0, name="Reading")


def test_raw_and_model_values_cannot_be_used_as_canonical_content() -> None:
    source_evidence = evidence()
    with pytest.raises(ValidationError):
        StructuredDraft.model_validate(
            {
                "structured_draft_id": "draft-1",
                "version": 1,
                "source_package_id": "package-1",
                "raw_values": (ModelValue(key="question", value="model output"),),
                "model_values": (ModelValue(key="question", value="model output"),),
                "source_evidence": (source_evidence,),
            }
        )

    draft = StructuredDraft(
        structured_draft_id="draft-1",
        version=1,
        source_package_id="package-1",
        raw_values=(RawValue(key="question", value="raw fixture"),),
        model_values=(ModelValue(key="question", value="model output"),),
        source_evidence=(source_evidence,),
    )
    assert draft.raw_values[0].value == "raw fixture"
    assert draft.model_values[0].value == "model output"
    assert "canonical_values" not in StructuredDraft.model_fields
    assert item().assessment_item_id == "item-1"


def test_content_version_transition_is_new_and_rejects_invalid_edges() -> None:
    draft = content_version()
    ready = draft.transition(ContentState.READY_FOR_REVIEW)
    assert draft.state == ContentState.DRAFT
    assert ready.state == ContentState.READY_FOR_REVIEW
    published = ready.transition(ContentState.PUBLISHED)
    assert published.state == ContentState.PUBLISHED
    assert published is not ready
    with pytest.raises(ValueError):
        draft.transition(ContentState.PUBLISHED)
    with pytest.raises(ValueError):
        published.transition(ContentState.DRAFT)
    with pytest.raises(ValueError):
        published.transition(ContentState.PUBLISHED)


def test_slice1_assessment_item_requires_exactly_one_learning_objective() -> None:
    existing = item()
    payload = existing.model_dump(mode="python")
    payload["learning_objectives"] = existing.learning_objectives + (
        LearningObjective(
            learning_objective_id="objective-2",
            version=1,
            name="Reading detail",
        ),
    )
    with pytest.raises(ValidationError, match="exactly one learning objective"):
        AssessmentItem.model_validate(payload)


def test_attempt_evaluation_and_learner_derivations_bind_exact_versions() -> None:
    reference = content_ref()
    initial_plan = LearningSessionPlan(
        plan_id="initial-plan-1",
        version=1,
        learner_id="learner-1",
        institution_id="institution-1",
        content_versions=(reference,),
    )
    assert initial_plan.mastery_estimate_id is None
    session = LearningSession(
        session_id="session-1",
        version=1,
        learner_id="learner-1",
        institution_id="institution-1",
        plan_id="plan-1",
        plan_version=1,
        content_versions=(reference,),
    )
    attempt = Attempt(
        attempt_id="attempt-1",
        version=1,
        learner_id="learner-1",
        institution_id="institution-1",
        session_id=session.session_id,
        session_version=session.version,
        assessment_item_id=reference.assessment_item_id,
        assessment_item_version=reference.assessment_item_version,
        response_spec_id="response-1",
        response_spec_version=1,
        scoring_spec_id="scoring-1",
        scoring_spec_version=1,
        content_version_id=reference.content_version_id,
        content_version_version=reference.version,
        response="A",
    )
    evaluation = Evaluation(
        evaluation_id="evaluation-1",
        version=1,
        attempt_id=attempt.attempt_id,
        attempt_version=attempt.version,
        assessment_item_id=attempt.assessment_item_id,
        assessment_item_version=attempt.assessment_item_version,
        response_spec_id=attempt.response_spec_id,
        response_spec_version=attempt.response_spec_version,
        content_version_id=attempt.content_version_id,
        content_version_version=attempt.content_version_version,
        scoring_spec_id="scoring-1",
        scoring_spec_version=1,
        kind="deterministic",
        is_correct=True,
    )
    mastery = MasteryEstimate(
        mastery_estimate_id="mastery-1",
        version=1,
        learner_id=attempt.learner_id,
        institution_id=attempt.institution_id,
        learning_objective_id="objective-1",
        learning_objective_version=1,
        attempt_id=attempt.attempt_id,
        attempt_version=attempt.version,
        evaluation_id=evaluation.evaluation_id,
        evaluation_version=evaluation.version,
        estimate=1.0,
    )
    review = ReviewPlan(
        review_plan_id="review-1",
        version=1,
        learner_id=mastery.learner_id,
        institution_id=mastery.institution_id,
        mastery_estimate_id=mastery.mastery_estimate_id,
        mastery_estimate_version=mastery.version,
        content_versions=(reference,),
    )
    plan = LearningSessionPlan(
        plan_id="plan-1",
        version=1,
        learner_id=review.learner_id,
        institution_id=review.institution_id,
        mastery_estimate_id=mastery.mastery_estimate_id,
        mastery_estimate_version=mastery.version,
        review_plan_id=review.review_plan_id,
        review_plan_version=review.version,
        content_versions=(reference,),
    )
    assert plan.content_versions[0].version == reference.version
    with pytest.raises(ValidationError):
        Attempt(
            attempt_id="attempt-2",
            version=0,
            learner_id="learner-1",
            institution_id="institution-1",
            session_id=session.session_id,
            session_version=session.version,
            assessment_item_id=reference.assessment_item_id,
            assessment_item_version=reference.assessment_item_version,
            response_spec_id="response-1",
            response_spec_version=1,
            scoring_spec_id="scoring-1",
            scoring_spec_version=1,
            content_version_id=reference.content_version_id,
            content_version_version=reference.version,
            response="A",
        )
