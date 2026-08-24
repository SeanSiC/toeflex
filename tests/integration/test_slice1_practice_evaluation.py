"""Relational tests for the private Reading practice/evaluation seam."""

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
from toeflex_cloud.learner_model_planning import LearningSessionPlan
from toeflex_cloud.practice_evaluation import (
    PracticeConflict,
    PracticeEvaluationService,
    SQLAlchemyPracticeRepository,
)
from toeflex_contracts import EvidenceLocator

from tools.migrations import apply

SHA256 = "c" * 64


@dataclass(frozen=True)
class Runtime:
    authorization: AuthorizationService
    content_library: ContentLibrary
    content_repository: SQLAlchemyContentRepository
    practice: PracticeEvaluationService
    practice_repository: SQLAlchemyPracticeRepository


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
    database = tmp_path / "practice.sqlite3"
    url = f"sqlite:///{database}"
    apply(url)
    engine = create_engine(url)
    authorization = authorization_fixture()
    content_repository = SQLAlchemyContentRepository(engine)
    content_library = ContentLibrary(authorization, content_repository)
    practice_repository = SQLAlchemyPracticeRepository(engine)
    return Runtime(
        authorization=authorization,
        content_library=content_library,
        content_repository=content_repository,
        practice=PracticeEvaluationService(
            authorization,
            content_library,
            content_repository,
            practice_repository,
        ),
        practice_repository=practice_repository,
    )


def bundle_fixture(
    institution_id: str,
    content_id: str,
) -> ContentBundle:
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


def controlled_content(
    runtime: Runtime,
    institution_id: str,
    content_id: str,
    *,
    publish: bool = True,
) -> ContentBundle:
    bundle = bundle_fixture(institution_id, content_id)
    editor = "editor-a" if institution_id == "institution-a" else "editor-b"
    reviewer = "reviewer-a" if institution_id == "institution-a" else "reviewer-b"
    runtime.content_library.accept_controlled_input(
        context(editor, institution_id, f"{content_id}-accept"),
        bundle,
    )
    if publish:
        runtime.content_library.submit(
            context(editor, institution_id, f"{content_id}-submit"),
            content_id,
            1,
        )
        runtime.content_library.approve(
            context(reviewer, institution_id, f"{content_id}-approve"),
            content_id,
            1,
        )
        runtime.content_library.publish(
            context(reviewer, institution_id, f"{content_id}-publish"),
            content_id,
            1,
        )
    return bundle


def plan_for(
    bundle: ContentBundle,
    learner_id: str,
    institution_id: str,
    plan_id: str,
) -> LearningSessionPlan:
    content = bundle.content_version
    return LearningSessionPlan(
        plan_id=plan_id,
        version=1,
        learner_id=learner_id,
        institution_id=institution_id,
        content_versions=(
            ContentVersionRef(
                content_version_id=content.content_version_id,
                version=content.version,
                assessment_item_id=content.assessment_item_id,
                assessment_item_version=content.assessment_item_version,
            ),
        ),
    )


def row_counts(runtime: Runtime) -> tuple[int, int, int]:
    with runtime.practice_repository.engine.connect() as connection:
        counts = tuple(
            int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "learning_sessions",
                "practice_attempts",
                "practice_evaluations",
            )
        )
    return (counts[0], counts[1], counts[2])


def test_reading_practice_scoring_retries_and_immutable_exact_bindings(tmp_path: Path) -> None:
    runtime = runtime_fixture(tmp_path)
    bundle = controlled_content(runtime, "institution-a", "content-a")
    plan = plan_for(bundle, "learner-a", "institution-a", "plan-a")

    def learner(key: str) -> ActorContext:
        return context("learner-a", "institution-a", key)

    session = runtime.practice.start_session(learner("start-a"), plan, "session-a")
    assert session.plan_id == plan.plan_id
    assert session.plan_version == plan.version
    assert session.content_versions[0].version == bundle.content_version.version
    counts_after_session = row_counts(runtime)
    assert runtime.practice.start_session(learner("start-a"), plan, "session-a") == session
    assert row_counts(runtime) == counts_after_session

    with pytest.raises(PracticeConflict):
        runtime.practice.start_session(learner("start-a"), plan, "rewritten-session")
    with pytest.raises(AuthorizationDenied):
        runtime.practice.start_session(
            context("editor-a", "institution-a", "editor-start"),
            plan,
            "editor-session",
        )

    attempt = runtime.practice.submit_attempt(
        learner("attempt-a"),
        session,
        "content-a",
        "A",
        "attempt-a",
    )
    assert attempt.assessment_item_id == bundle.assessment_item.assessment_item_id
    assert attempt.assessment_item_version == bundle.assessment_item.version
    assert attempt.response_spec_id == bundle.assessment_item.response_spec.response_spec_id
    assert attempt.response_spec_version == bundle.assessment_item.response_spec.version
    assert attempt.scoring_spec_id == bundle.assessment_item.scoring_spec.scoring_spec_id
    assert attempt.scoring_spec_version == bundle.assessment_item.scoring_spec.version
    counts_after_attempt = row_counts(runtime)
    assert (
        runtime.practice.submit_attempt(
            learner("attempt-a"), session, "content-a", "A", "attempt-a"
        )
        == attempt
    )
    assert row_counts(runtime) == counts_after_attempt
    with pytest.raises(PracticeConflict):
        runtime.practice.submit_attempt(
            learner("attempt-a"), session, "content-a", "B", "attempt-a"
        )
    with pytest.raises(PracticeConflict):
        runtime.practice.submit_attempt(
            learner("attempt-rewrite"), session, "content-a", "B", "attempt-a"
        )
    with pytest.raises(PracticeConflict):
        runtime.practice.submit_attempt(
            learner("invalid-response"), session, "content-a", "C", "attempt-c"
        )
    with pytest.raises(AuthorizationDenied):
        runtime.practice.submit_attempt(
            context("editor-a", "institution-a", "editor-attempt"),
            session,
            "content-a",
            "A",
            "editor-attempt",
        )
    with pytest.raises(PrivateResourceNotFound):
        runtime.practice.submit_attempt(
            context("learner-b", "institution-b", "cross-attempt"),
            session,
            "content-a",
            "A",
            "cross-attempt",
        )
    assert row_counts(runtime) == counts_after_attempt

    evaluation_one = runtime.practice.evaluate_attempt(learner("evaluation-a1"), attempt)
    assert evaluation_one.version == 1
    assert evaluation_one.is_correct is True
    assert evaluation_one.response_spec_id == attempt.response_spec_id
    assert evaluation_one.response_spec_version == attempt.response_spec_version
    assert evaluation_one.scoring_spec_id == attempt.scoring_spec_id
    assert evaluation_one.scoring_spec_version == attempt.scoring_spec_version
    counts_after_evaluation = row_counts(runtime)
    assert runtime.practice.evaluate_attempt(learner("evaluation-a1"), attempt) == evaluation_one
    assert row_counts(runtime) == counts_after_evaluation
    with pytest.raises(PracticeConflict):
        runtime.practice.evaluate_attempt(
            learner("evaluation-a1"),
            attempt.model_copy(update={"response": "B"}),
        )
    assert row_counts(runtime) == counts_after_evaluation

    evaluation_two = runtime.practice.evaluate_attempt(learner("evaluation-a2"), attempt)
    assert evaluation_two.version == 2
    assert evaluation_two.is_correct is True
    assert runtime.practice.evaluations(
        learner("history-a"), attempt.attempt_id, attempt.version
    ) == (evaluation_one, evaluation_two)
    with pytest.raises(PrivateResourceNotFound) as other_learner_attempt:
        runtime.practice.get_attempt(
            context("learner-a2", "institution-a", "read-other-attempt"),
            attempt.attempt_id,
            attempt.version,
        )
    with pytest.raises(PrivateResourceNotFound) as missing_attempt:
        runtime.practice.get_attempt(
            context("learner-a2", "institution-a", "read-missing-attempt"),
            "missing-attempt",
            1,
        )
    assert type(other_learner_attempt.value) is type(missing_attempt.value)
    assert str(other_learner_attempt.value) == str(missing_attempt.value)
    with pytest.raises(PrivateResourceNotFound) as other_learner_history:
        runtime.practice.evaluations(
            context("learner-a2", "institution-a", "read-other-history"),
            attempt.attempt_id,
            attempt.version,
        )
    with pytest.raises(PrivateResourceNotFound) as missing_history:
        runtime.practice.evaluations(
            context("learner-a2", "institution-a", "read-missing-history"),
            "missing-attempt",
            1,
        )
    assert type(other_learner_history.value) is type(missing_history.value)
    assert str(other_learner_history.value) == str(missing_history.value)

    wrong_attempt = runtime.practice.submit_attempt(
        learner("attempt-wrong"),
        session,
        "content-a",
        "B",
        "attempt-wrong",
    )
    wrong_evaluation = runtime.practice.evaluate_attempt(learner("evaluation-wrong"), wrong_attempt)
    assert wrong_evaluation.is_correct is False


def test_published_only_new_sessions_and_private_direct_reads(tmp_path: Path) -> None:
    runtime = runtime_fixture(tmp_path)
    published_a = controlled_content(runtime, "institution-a", "content-a")
    published_b = controlled_content(runtime, "institution-b", "content-b")
    draft = controlled_content(runtime, "institution-a", "content-draft", publish=False)
    plan_a = plan_for(published_a, "learner-a", "institution-a", "plan-a")
    plan_b = plan_for(published_b, "learner-b", "institution-b", "plan-b")
    draft_plan = plan_for(draft, "learner-a", "institution-a", "draft-plan")

    session_a = runtime.practice.start_session(
        context("learner-a", "institution-a", "shared-session-key"), plan_a, "session-a"
    )
    session_b = runtime.practice.start_session(
        context("learner-b", "institution-b", "shared-session-key"), plan_b, "session-b"
    )
    # Idempotency keys are scoped independently by actor and Institution.
    assert session_a.session_id != session_b.session_id
    attempt_a = runtime.practice.submit_attempt(
        context("learner-a", "institution-a", "shared-attempt-key"),
        session_a,
        "content-a",
        "A",
        "attempt-shared-a",
    )
    attempt_b = runtime.practice.submit_attempt(
        context("learner-b", "institution-b", "shared-attempt-key"),
        session_b,
        "content-b",
        "A",
        "attempt-shared-b",
    )
    evaluation_a = runtime.practice.evaluate_attempt(
        context("learner-a", "institution-a", "shared-evaluation-key"), attempt_a
    )
    evaluation_b = runtime.practice.evaluate_attempt(
        context("learner-b", "institution-b", "shared-evaluation-key"), attempt_b
    )
    assert evaluation_a.version == evaluation_b.version == 1
    assert evaluation_a.is_correct is evaluation_b.is_correct is True
    with pytest.raises(PrivateResourceNotFound) as cross:
        runtime.practice.get_session(
            context("learner-b", "institution-b", "read-cross"), "session-a", 1
        )
    with pytest.raises(PrivateResourceNotFound) as missing:
        runtime.practice.get_session(
            context("learner-b", "institution-b", "read-missing"), "missing-session", 1
        )
    assert type(cross.value) is type(missing.value)
    assert str(cross.value) == str(missing.value)
    with pytest.raises(PrivateResourceNotFound) as cross_attempt:
        runtime.practice.get_attempt(
            context("learner-b", "institution-b", "read-cross-attempt"),
            attempt_a.attempt_id,
            attempt_a.version,
        )
    with pytest.raises(PrivateResourceNotFound) as missing_attempt:
        runtime.practice.get_attempt(
            context("learner-b", "institution-b", "read-missing-attempt"),
            "missing-attempt",
            1,
        )
    assert type(cross_attempt.value) is type(missing_attempt.value)
    assert str(cross_attempt.value) == str(missing_attempt.value)
    with pytest.raises(PrivateResourceNotFound) as cross_history:
        runtime.practice.evaluations(
            context("learner-b", "institution-b", "read-cross-history"),
            attempt_a.attempt_id,
            attempt_a.version,
        )
    with pytest.raises(PrivateResourceNotFound) as missing_history:
        runtime.practice.evaluations(
            context("learner-b", "institution-b", "read-missing-history"),
            "missing-attempt",
            1,
        )
    assert type(cross_history.value) is type(missing_history.value)
    assert str(cross_history.value) == str(missing_history.value)

    session_a2_plan = plan_for(published_a, "learner-a2", "institution-a", "plan-a2")
    with pytest.raises(PrivateResourceNotFound) as other_learner:
        runtime.practice.get_session(
            context("learner-a2", "institution-a", "read-other-learner"), "session-a", 1
        )
    assert type(other_learner.value) is type(missing.value)
    assert str(other_learner.value) == str(missing.value)
    with pytest.raises(PrivateResourceNotFound):
        runtime.practice.start_session(
            context("learner-a", "institution-a", "start-draft"),
            draft_plan,
            "session-draft",
        )

    # The same key must not couple two different actors in one Institution.
    first = runtime.practice.start_session(
        context("learner-a", "institution-a", "same-key"), plan_a, "session-same-a"
    )
    second = runtime.practice.start_session(
        context("learner-a2", "institution-a", "same-key"),
        session_a2_plan,
        "session-same-a2",
    )
    assert first.session_id != second.session_id


@pytest.mark.parametrize("terminal_action", ("supersede", "withdraw"))
def test_terminal_content_keeps_historical_replay_but_rejects_new_session(
    tmp_path: Path,
    terminal_action: str,
) -> None:
    runtime = runtime_fixture(tmp_path)
    bundle = controlled_content(runtime, "institution-a", f"content-{terminal_action}")
    plan = plan_for(bundle, "learner-a", "institution-a", f"plan-{terminal_action}")

    def learner(key: str) -> ActorContext:
        return context("learner-a", "institution-a", key)

    session = runtime.practice.start_session(
        learner(f"start-{terminal_action}"), plan, f"session-{terminal_action}"
    )
    attempt = runtime.practice.submit_attempt(
        learner(f"attempt-{terminal_action}"),
        session,
        bundle.content_version.content_version_id,
        "A",
        f"attempt-{terminal_action}",
    )
    evaluation = runtime.practice.evaluate_attempt(
        learner(f"evaluation-{terminal_action}"), attempt
    )
    reviewer = "reviewer-a"
    terminal_context = context(reviewer, "institution-a", f"terminal-{terminal_action}")
    if terminal_action == "supersede":
        runtime.content_library.supersede(
            terminal_context, bundle.content_version.content_version_id, 1
        )
    else:
        runtime.content_library.withdraw(
            terminal_context, bundle.content_version.content_version_id, 1
        )

    assert (
        runtime.practice.get_session(
            learner(f"replay-session-{terminal_action}"), session.session_id, session.version
        )
        == session
    )
    assert (
        runtime.practice.get_attempt(
            learner(f"replay-attempt-{terminal_action}"), attempt.attempt_id, attempt.version
        )
        == attempt
    )
    assert runtime.practice.evaluations(
        learner(f"replay-evaluation-{terminal_action}"), attempt.attempt_id, attempt.version
    ) == (evaluation,)
    replayed_evaluation = runtime.practice.evaluate_attempt(
        learner(f"reevaluate-{terminal_action}"),
        attempt,
    )
    assert replayed_evaluation.version == 2
    assert replayed_evaluation.is_correct is evaluation.is_correct
    assert runtime.practice.evaluations(
        learner(f"replay-after-reevaluation-{terminal_action}"),
        attempt.attempt_id,
        attempt.version,
    ) == (evaluation, replayed_evaluation)
    with pytest.raises(PrivateResourceNotFound):
        runtime.practice.start_session(
            learner(f"new-after-{terminal_action}"), plan, f"new-session-{terminal_action}"
        )
