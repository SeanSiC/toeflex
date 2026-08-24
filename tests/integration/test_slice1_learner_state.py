"""Relational tests for deterministic learner-state derivation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.content_library import (
    AssessmentItem,
    ContentBundle,
    ContentLibrary,
    ContentState,
    ContentVersion,
    ContentVersionRef,
    LearningObjective,
    ModelValue,
    RawValue,
    ResponseSpec,
    ScoringSpec,
    SourceAsset,
    SourceEvidence,
    SourcePackage,
    SQLAlchemyContentRepository,
    Stimulus,
    StructuredDraft,
)
from toeflex_cloud.identity_institution import (
    ActorContext,
    AuthorizationDenied,
    AuthorizationService,
    Institution,
    Membership,
    PrivateResourceNotFound,
    Role,
    User,
)
from toeflex_cloud.learner_model_planning import (
    LearnerStateConflict,
    LearnerStateService,
    LearningSessionPlan,
    SQLAlchemyLearnerStateRepository,
)
from toeflex_cloud.practice_evaluation import (
    Attempt,
    Evaluation,
    LearningSession,
    PracticeEvaluationService,
    SQLAlchemyPracticeRepository,
)
from toeflex_contracts import EvidenceLocator

from tools.migrations import apply

SHA256 = "d" * 64


@dataclass(frozen=True)
class Runtime:
    authorization: AuthorizationService
    content_library: ContentLibrary
    content_repository: SQLAlchemyContentRepository
    practice: PracticeEvaluationService
    practice_repository: SQLAlchemyPracticeRepository
    learner_state: LearnerStateService
    learner_state_repository: SQLAlchemyLearnerStateRepository


def context(user_id: str, institution_id: str, key: str) -> ActorContext:
    return ActorContext(
        actor_user_id=user_id,
        institution_id=institution_id,
        trace_id=f"trace-{key}",
        idempotency_key=key,
    )


def authorization_fixture() -> AuthorizationService:
    institutions = (
        Institution(institution_id="institution-a", version=1, name="Institution A"),
        Institution(institution_id="institution-b", version=1, name="Institution B"),
    )
    users = (
        User(user_id="editor-a", version=1, display_name="Editor A"),
        User(user_id="reviewer-a", version=1, display_name="Reviewer A"),
        User(user_id="learner-a", version=1, display_name="Learner A"),
        User(user_id="learner-a2", version=1, display_name="Learner A2"),
        User(user_id="editor-b", version=1, display_name="Editor B"),
        User(user_id="reviewer-b", version=1, display_name="Reviewer B"),
        User(user_id="learner-b", version=1, display_name="Learner B"),
    )
    memberships = (
        Membership(
            membership_id="membership-editor-a",
            version=1,
            institution_id="institution-a",
            user_id="editor-a",
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        ),
        Membership(
            membership_id="membership-reviewer-a",
            version=1,
            institution_id="institution-a",
            user_id="reviewer-a",
            roles=frozenset({Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-learner-a",
            version=1,
            institution_id="institution-a",
            user_id="learner-a",
            roles=frozenset({Role.LEARNER}),
        ),
        Membership(
            membership_id="membership-learner-a2",
            version=1,
            institution_id="institution-a",
            user_id="learner-a2",
            roles=frozenset({Role.LEARNER}),
        ),
        Membership(
            membership_id="membership-editor-b",
            version=1,
            institution_id="institution-b",
            user_id="editor-b",
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        ),
        Membership(
            membership_id="membership-reviewer-b",
            version=1,
            institution_id="institution-b",
            user_id="reviewer-b",
            roles=frozenset({Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-learner-b",
            version=1,
            institution_id="institution-b",
            user_id="learner-b",
            roles=frozenset({Role.LEARNER}),
        ),
    )
    return AuthorizationService(
        institutions=institutions,
        users=users,
        memberships=memberships,
    )


def runtime_fixture(tmp_path: Path) -> Runtime:
    database = tmp_path / "learner-state.sqlite3"
    url = f"sqlite:///{database}"
    apply(url)
    engine = create_engine(url)
    authorization = authorization_fixture()
    content_repository = SQLAlchemyContentRepository(engine)
    content_library = ContentLibrary(authorization, content_repository)
    practice_repository = SQLAlchemyPracticeRepository(engine)
    practice = PracticeEvaluationService(
        authorization,
        content_library,
        content_repository,
        practice_repository,
    )
    learner_state_repository = SQLAlchemyLearnerStateRepository(engine)
    return Runtime(
        authorization=authorization,
        content_library=content_library,
        content_repository=content_repository,
        practice=practice,
        practice_repository=practice_repository,
        learner_state=LearnerStateService(
            authorization,
            practice_repository,
            content_repository,
            learner_state_repository,
        ),
        learner_state_repository=learner_state_repository,
    )


def bundle_fixture(institution_id: str, content_id: str) -> ContentBundle:
    package_id = f"{content_id}-package"
    asset_id = f"{content_id}-asset"
    evidence_id = f"{content_id}-evidence"
    item_id = f"{content_id}-item"
    evidence = SourceEvidence(
        evidence_id=evidence_id,
        asset_id=asset_id,
        source_sha256=SHA256,
        locator=EvidenceLocator(kind="page", page=1),
    )
    package = SourcePackage(
        source_package_id=package_id,
        version=1,
        institution_id=institution_id,
        asset_ids=frozenset({asset_id}),
    )
    asset = SourceAsset(
        source_asset_id=asset_id,
        version=1,
        source_package_id=package_id,
        filename="reading.pdf",
        source_sha256=SHA256,
    )
    draft = StructuredDraft(
        structured_draft_id=f"{content_id}-draft",
        version=1,
        source_package_id=package_id,
        raw_values=(RawValue(key="raw-value", value="source value", evidence_ids=(evidence_id,)),),
        model_values=(
            ModelValue(
                key="model-value",
                value="model value",
                confidence=0.9,
                evidence_ids=(evidence_id,),
            ),
        ),
        source_evidence=(evidence,),
    )
    item = AssessmentItem(
        assessment_item_id=item_id,
        version=1,
        section="reading",
        item_form="multiple_choice",
        stimuli=(
            Stimulus(
                stimulus_id=f"{content_id}-stimulus",
                version=1,
                kind="text",
                value="Canonical reading stimulus",
                source_evidence=(evidence,),
            ),
        ),
        response_spec=ResponseSpec(
            response_spec_id=f"{content_id}-response",
            version=1,
            kind="selected",
            options=("A", "B"),
        ),
        scoring_spec=ScoringSpec(
            scoring_spec_id=f"{content_id}-scoring",
            version=1,
            kind="deterministic",
            answer_key=("A",),
        ),
        learning_objectives=(
            LearningObjective(
                learning_objective_id=f"{content_id}-objective",
                version=1,
                name="Identify the main idea",
            ),
        ),
        source_evidence=(evidence,),
    )
    content = ContentVersion(
        content_version_id=content_id,
        version=1,
        institution_id=institution_id,
        assessment_item_id=item_id,
        assessment_item_version=1,
        state=ContentState.DRAFT,
        source_evidence=(evidence,),
    )
    return ContentBundle(
        source_package=package,
        source_assets=(asset,),
        structured_draft=draft,
        assessment_item=item,
        content_version=content,
    )


def publish_content(runtime: Runtime, institution_id: str, content_id: str) -> ContentBundle:
    bundle = bundle_fixture(institution_id, content_id)
    editor = "editor-a" if institution_id == "institution-a" else "editor-b"
    reviewer = "reviewer-a" if institution_id == "institution-a" else "reviewer-b"
    runtime.content_library.accept_controlled_input(
        context(editor, institution_id, f"{content_id}-accept"), bundle
    )
    runtime.content_library.submit(
        context(editor, institution_id, f"{content_id}-submit"), content_id, 1
    )
    runtime.content_library.approve(
        context(reviewer, institution_id, f"{content_id}-approve"), content_id, 1
    )
    runtime.content_library.publish(
        context(reviewer, institution_id, f"{content_id}-publish"), content_id, 1
    )
    return bundle


def plan_for(bundle: ContentBundle, learner_id: str, plan_id: str) -> LearningSessionPlan:
    content = bundle.content_version
    return LearningSessionPlan(
        plan_id=plan_id,
        version=1,
        learner_id=learner_id,
        institution_id=content.institution_id,
        content_versions=(
            ContentVersionRef(
                content_version_id=content.content_version_id,
                version=content.version,
                assessment_item_id=content.assessment_item_id,
                assessment_item_version=content.assessment_item_version,
            ),
        ),
    )


def practice_outcome(
    runtime: Runtime,
    bundle: ContentBundle,
    learner_id: str,
    prefix: str,
    response: str,
) -> tuple[LearningSessionPlan, LearningSession, Attempt, Evaluation]:
    institution = bundle.content_version.institution_id
    plan = plan_for(bundle, learner_id, f"{prefix}-initial-plan")
    session = runtime.practice.start_session(
        context(learner_id, institution, f"{prefix}-start"),
        plan,
        f"{prefix}-session",
    )
    attempt = runtime.practice.submit_attempt(
        context(learner_id, institution, f"{prefix}-attempt"),
        session,
        bundle.content_version.content_version_id,
        response,
        f"{prefix}-attempt",
    )
    evaluation = runtime.practice.evaluate_attempt(
        context(learner_id, institution, f"{prefix}-evaluation"), attempt
    )
    return plan, session, attempt, evaluation


def row_counts(runtime: Runtime) -> tuple[int, int, int]:
    with runtime.learner_state_repository.engine.connect() as connection:
        counts = tuple(
            int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in ("mastery_estimates", "review_plans", "learning_session_plans")
        )
    return (counts[0], counts[1], counts[2])


def test_correct_and_incorrect_derivations_are_exact_and_atomic(tmp_path: Path) -> None:
    runtime = runtime_fixture(tmp_path)
    correct_bundle = publish_content(runtime, "institution-a", "content-correct")
    initial_plan, session, attempt, evaluation = practice_outcome(
        runtime, correct_bundle, "learner-a", "correct", "A"
    )
    aggregate = runtime.learner_state.derive(
        context("learner-a", "institution-a", "derive-correct"), attempt, evaluation
    )
    mastery = aggregate.mastery_estimate
    review = aggregate.review_plan
    next_plan = aggregate.next_session_plan
    assert mastery.estimate == 0.6
    assert mastery.attempt_id == attempt.attempt_id
    assert mastery.attempt_version == attempt.version
    assert mastery.evaluation_id == evaluation.evaluation_id
    assert mastery.evaluation_version == evaluation.version
    assert (
        mastery.learning_objective_id
        == f"{correct_bundle.content_version.content_version_id}-objective"
    )
    assert review.mastery_estimate_id == mastery.mastery_estimate_id
    assert review.mastery_estimate_version == mastery.version
    assert review.content_versions == initial_plan.content_versions
    assert next_plan.plan_id != initial_plan.plan_id
    assert next_plan.mastery_estimate_id == mastery.mastery_estimate_id
    assert next_plan.mastery_estimate_version == mastery.version
    assert next_plan.review_plan_id == review.review_plan_id
    assert next_plan.review_plan_version == review.version
    assert next_plan.content_versions == review.content_versions
    assert "stimuli" not in LearningSessionPlan.model_fields
    assert "response_spec" not in LearningSessionPlan.model_fields
    assert row_counts(runtime) == (1, 1, 1)

    same = runtime.learner_state.derive(
        context("learner-a", "institution-a", "derive-correct"), attempt, evaluation
    )
    assert same == aggregate
    assert row_counts(runtime) == (1, 1, 1)
    changed_evaluation = evaluation.model_copy(update={"evaluation_id": "changed-evaluation"})
    with pytest.raises(LearnerStateConflict):
        runtime.learner_state.derive(
            context("learner-a", "institution-a", "derive-correct"),
            attempt,
            changed_evaluation,
        )
    assert row_counts(runtime) == (1, 1, 1)

    with pytest.raises(LearnerStateConflict):
        runtime.learner_state.derive(
            context("learner-a", "institution-a", "derive-correct-again"),
            attempt,
            evaluation,
        )
    assert row_counts(runtime) == (1, 1, 1)

    reevaluation = runtime.practice.evaluate_attempt(
        context("learner-a", "institution-a", "correct-reevaluation"),
        attempt,
    )
    second = runtime.learner_state.derive(
        context("learner-a", "institution-a", "derive-reevaluation"),
        attempt,
        reevaluation,
    )
    assert second.mastery_estimate.version == 2
    assert second.review_plan.version == 2
    assert second.next_session_plan.version == 2
    assert second.mastery_estimate.estimate == 0.6
    assert (
        runtime.learner_state.get_aggregate(
            context("learner-a", "institution-a", "read-history"),
            mastery.mastery_estimate_id,
            mastery.version,
        )
        == aggregate
    )
    assert (
        runtime.learner_state.get_mastery(
            context("learner-a", "institution-a", "read-mastery"),
            mastery.mastery_estimate_id,
            mastery.version,
        )
        == mastery
    )
    assert (
        runtime.learner_state.get_review_plan(
            context("learner-a", "institution-a", "read-review"),
            review.review_plan_id,
            review.version,
        )
        == review
    )
    assert (
        runtime.learner_state.get_session_plan(
            context("learner-a", "institution-a", "read-plan"),
            next_plan.plan_id,
            next_plan.version,
        )
        == next_plan
    )
    assert row_counts(runtime) == (2, 2, 2)

    incorrect_bundle = publish_content(runtime, "institution-a", "content-incorrect")
    _, _, incorrect_attempt, incorrect_evaluation = practice_outcome(
        runtime, incorrect_bundle, "learner-a", "incorrect", "B"
    )
    incorrect = runtime.learner_state.derive(
        context("learner-a", "institution-a", "derive-incorrect"),
        incorrect_attempt,
        incorrect_evaluation,
    )
    assert incorrect.mastery_estimate.estimate == 0.4
    assert incorrect.review_plan.content_versions == (
        ContentVersionRef(
            content_version_id="content-incorrect",
            version=1,
            assessment_item_id="content-incorrect-item",
            assessment_item_version=1,
        ),
    )


def test_failed_derivation_authorization_tampering_and_isolation_leave_no_rows(
    tmp_path: Path,
) -> None:
    runtime = runtime_fixture(tmp_path)
    bundle_a = publish_content(runtime, "institution-a", "content-a")
    _, _, attempt_a, evaluation_a = practice_outcome(runtime, bundle_a, "learner-a", "a", "A")
    before = row_counts(runtime)
    with pytest.raises(AuthorizationDenied):
        runtime.learner_state.derive(
            context("editor-a", "institution-a", "unauthorized"), attempt_a, evaluation_a
        )
    with pytest.raises(LearnerStateConflict):
        runtime.learner_state.derive(
            context("learner-a", "institution-a", "tampered-attempt"),
            attempt_a.model_copy(update={"response": "B"}),
            evaluation_a,
        )
    with pytest.raises(LearnerStateConflict):
        runtime.learner_state.derive(
            context("learner-a", "institution-a", "unstored-evaluation"),
            attempt_a,
            evaluation_a.model_copy(update={"evaluation_id": "missing-evaluation"}),
        )
    assert row_counts(runtime) == before == (0, 0, 0)

    aggregate = runtime.learner_state.derive(
        context("learner-a", "institution-a", "shared-derive"), attempt_a, evaluation_a
    )
    with pytest.raises(PrivateResourceNotFound) as other_learner:
        runtime.learner_state.get_aggregate(
            context("learner-a2", "institution-a", "other-learner"),
            aggregate.mastery_estimate.mastery_estimate_id,
            aggregate.mastery_estimate.version,
        )
    with pytest.raises(PrivateResourceNotFound) as missing:
        runtime.learner_state.get_aggregate(
            context("learner-a2", "institution-a", "missing"), "missing-mastery", 1
        )
    assert type(other_learner.value) is type(missing.value)
    assert str(other_learner.value) == str(missing.value)

    bundle_b = publish_content(runtime, "institution-b", "content-b")
    _, _, attempt_b, evaluation_b = practice_outcome(runtime, bundle_b, "learner-b", "b", "A")
    aggregate_b = runtime.learner_state.derive(
        context("learner-b", "institution-b", "shared-derive"), attempt_b, evaluation_b
    )
    with pytest.raises(PrivateResourceNotFound) as cross:
        runtime.learner_state.get_aggregate(
            context("learner-b", "institution-b", "cross"),
            aggregate.mastery_estimate.mastery_estimate_id,
            aggregate.mastery_estimate.version,
        )
    assert type(cross.value) is type(missing.value)
    assert str(cross.value) == str(missing.value)
    with pytest.raises(PrivateResourceNotFound):
        runtime.learner_state.derive(
            context("learner-b", "institution-b", "cross-derive"), attempt_a, evaluation_a
        )
    assert aggregate_b.mastery_estimate.institution_id == "institution-b"

    bundle_a2 = publish_content(runtime, "institution-a", "content-a2")
    _, _, attempt_a2, evaluation_a2 = practice_outcome(runtime, bundle_a2, "learner-a2", "a2", "A")
    aggregate_a2 = runtime.learner_state.derive(
        context("learner-a2", "institution-a", "shared-derive"), attempt_a2, evaluation_a2
    )
    assert aggregate_a2.mastery_estimate.learner_id == "learner-a2"
    assert (
        aggregate_a2.mastery_estimate.mastery_estimate_id
        != aggregate.mastery_estimate.mastery_estimate_id
    )
