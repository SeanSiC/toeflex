"""Public ContentLibrary lifecycle and private-visibility tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.content_library import (
    AssessmentItem,
    ContentBundle,
    ContentLibrary,
    ContentState,
    ContentVersion,
    LearningObjective,
    LifecycleConflict,
    ModelValue,
    RawValue,
    ResponseSpec,
    ScoringSpec,
    SourceAsset,
    SourceEvidence,
    SourcePackage,
    SQLiteContentRepository,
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
from toeflex_contracts import EvidenceLocator, QualityFinding, TraceContext

from tools.migrations import apply

WHEN = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
SHA256 = "b" * 64


class Clock:
    def __init__(self, value: datetime = WHEN) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def identity_fixture() -> AuthorizationService:
    institutions = (
        Institution(institution_id="institution-a", version=1, name="Institution A"),
        Institution(institution_id="institution-b", version=1, name="Institution B"),
    )
    users = (
        User(user_id="editor-a", version=1, display_name="Editor A"),
        User(user_id="reviewer-a", version=1, display_name="Reviewer A"),
        User(user_id="self-reviewer-a", version=1, display_name="Self Reviewer A"),
        User(user_id="learner-a", version=1, display_name="Learner A"),
        User(user_id="editor-b", version=1, display_name="Editor B"),
        User(user_id="reviewer-b", version=1, display_name="Reviewer B"),
        User(user_id="learner-b", version=1, display_name="Learner B"),
    )
    memberships = (
        Membership(
            membership_id="membership-editor-a",
            institution_id="institution-a",
            user_id="editor-a",
            version=1,
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        ),
        Membership(
            membership_id="membership-reviewer-a",
            institution_id="institution-a",
            user_id="reviewer-a",
            version=1,
            roles=frozenset({Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-self-reviewer-a",
            institution_id="institution-a",
            user_id="self-reviewer-a",
            version=1,
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR, Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-learner-a",
            institution_id="institution-a",
            user_id="learner-a",
            version=1,
            roles=frozenset({Role.LEARNER}),
        ),
        Membership(
            membership_id="membership-editor-b",
            institution_id="institution-b",
            user_id="editor-b",
            version=1,
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        ),
        Membership(
            membership_id="membership-reviewer-b",
            institution_id="institution-b",
            user_id="reviewer-b",
            version=1,
            roles=frozenset({Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-learner-b",
            institution_id="institution-b",
            user_id="learner-b",
            version=1,
            roles=frozenset({Role.LEARNER}),
        ),
    )
    return AuthorizationService(
        institutions=institutions,
        users=users,
        memberships=memberships,
    )


def context(
    user_id: str,
    institution_id: str,
    key: str,
    *,
    trace: str | None = None,
) -> ActorContext:
    return ActorContext(
        actor_user_id=user_id,
        institution_id=institution_id,
        trace_id=trace or f"trace-{key}",
        idempotency_key=key,
    )


def bundle_fixture(
    institution_id: str = "institution-a",
    content_id: str = "content-a",
    *,
    with_content_evidence: bool = True,
    blocking: bool = False,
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
        raw_values=(RawValue(key="raw-prompt", value="source value", evidence_ids=(evidence_id,)),),
        model_values=(
            ModelValue(
                key="model-prompt",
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
                value="Canonical stimulus",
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
    findings: tuple[QualityFinding, ...] = ()
    if blocking:
        findings = (
            QualityFinding(
                contract_type="quality_finding",
                schema_version="1.0.0",
                finding_id=f"{content_id}-finding",
                trace=TraceContext(trace_id=f"{content_id}-finding-trace", span_id="span-1"),
                category="ambiguous",
                severity="blocking",
                state="open",
                summary="Unresolved ambiguity",
                evidence_ids=(evidence_id,),
                asset_ids=(asset_id,),
                created_at=WHEN,
            ),
        )
        draft = draft.model_copy(update={"quality_findings": findings})
    content = ContentVersion(
        content_version_id=content_id,
        assessment_item_id=item_id,
        assessment_item_version=1,
        version=1,
        institution_id=institution_id,
        state=ContentState.DRAFT,
        source_evidence=(evidence,) if with_content_evidence else (),
        quality_findings=findings,
    )
    return ContentBundle(
        source_package=package,
        source_assets=(asset,),
        structured_draft=draft,
        assessment_item=item,
        content_version=content,
    )


def library_fixture(
    tmp_path: Path,
    *,
    clock: Clock | None = None,
) -> tuple[ContentLibrary, SQLiteContentRepository, Clock]:
    path = tmp_path / "lifecycle.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{path}"
    apply(url)
    repository = SQLiteContentRepository(create_engine(url))
    active_clock = clock or Clock()
    return (
        ContentLibrary(identity_fixture(), repository, clock=active_clock),
        repository,
        active_clock,
    )


def publish(
    library: ContentLibrary,
    *,
    content_id: str = "content-a",
    institution_id: str = "institution-a",
    editor_id: str = "editor-a",
    reviewer_id: str = "reviewer-a",
    key_prefix: str = "flow",
) -> None:
    library.submit(
        context(editor_id, institution_id, f"{key_prefix}-submit"),
        content_id,
        1,
    )
    library.approve(
        context(reviewer_id, institution_id, f"{key_prefix}-approve"),
        content_id,
        1,
    )
    library.publish(
        context(reviewer_id, institution_id, f"{key_prefix}-publish"),
        content_id,
        1,
    )


def test_ingest_requires_editor_and_exact_bundle_linkage(tmp_path: Path) -> None:
    library, repository, _ = library_fixture(tmp_path)
    bundle = bundle_fixture()
    with pytest.raises(PrivateResourceNotFound):
        library.accept_controlled_input(
            context("editor-b", "institution-b", "cross-ingest"),
            bundle,
        )
    with pytest.raises(AuthorizationDenied):
        library.accept_controlled_input(
            context("learner-a", "institution-a", "learner-ingest"),
            bundle,
        )
    accept_context = context("editor-a", "institution-a", "accept")
    accepted = library.accept_controlled_input(accept_context, bundle)
    assert accepted == repository.get_bundle("content-a", 1, "institution-a")
    assert library.accept_controlled_input(accept_context, bundle) == accepted
    assert tuple(event.action for event in repository.events("content-a", 1, "institution-a")) == (
        "accept",
    )
    with pytest.raises(LifecycleConflict):
        library.accept_controlled_input(
            context("editor-a", "institution-a", "accept", trace="changed-trace"),
            bundle,
        )
    malformed = bundle_fixture(content_id="content-malformed")
    malformed_asset = malformed.source_assets[0].model_copy(
        update={"source_package_id": "other-package"}
    )
    malformed_bundle = ContentBundle(
        source_package=malformed.source_package,
        source_assets=(malformed_asset,),
        structured_draft=malformed.structured_draft,
        assessment_item=malformed.assessment_item,
        content_version=malformed.content_version,
    )
    with pytest.raises(ValueError):
        library.accept_controlled_input(
            context("editor-a", "institution-a", "malformed"),
            malformed_bundle,
        )

    blocking = bundle_fixture(content_id="content-bypass", blocking=True)
    bypass = ContentBundle(
        source_package=blocking.source_package,
        source_assets=blocking.source_assets,
        structured_draft=blocking.structured_draft,
        assessment_item=blocking.assessment_item,
        content_version=blocking.content_version.model_copy(update={"quality_findings": ()}),
    )
    with pytest.raises(ValueError, match="quality findings must match"):
        library.accept_controlled_input(
            context("editor-a", "institution-a", "blocking-bypass"),
            bypass,
        )


def test_valid_transitions_return_resubmit_publish_and_history(tmp_path: Path) -> None:
    library, repository, _ = library_fixture(tmp_path)
    bundle = bundle_fixture()
    library.accept_controlled_input(context("editor-a", "institution-a", "accept"), bundle)
    library.submit(context("editor-a", "institution-a", "submit-1"), "content-a", 1)
    library.return_content(
        context("reviewer-a", "institution-a", "return-1"),
        "content-a",
        1,
    )
    assert repository.get_content("content-a", 1, "institution-a").state is ContentState.RETURNED
    library.submit(context("editor-a", "institution-a", "submit-2"), "content-a", 1)
    library.approve(context("reviewer-a", "institution-a", "approve-1"), "content-a", 1)
    library.publish(context("reviewer-a", "institution-a", "publish-1"), "content-a", 1)
    assert (
        library.get(context("reviewer-a", "institution-a", "read"), "content-a", 1).state
        is ContentState.PUBLISHED
    )
    assert tuple(
        event.action
        for event in library.history(
            context("reviewer-a", "institution-a", "history"), "content-a", 1
        )
    ) == ("accept", "submit", "return", "submit", "approve", "publish")


def test_invalid_edges_and_publication_prerequisites_emit_no_events(tmp_path: Path) -> None:
    library, repository, _ = library_fixture(tmp_path)
    library.accept_controlled_input(
        context("editor-a", "institution-a", "accept"),
        bundle_fixture(),
    )
    for operation, user, key in (
        (library.return_content, "reviewer-a", "bad-return"),
        (library.approve, "reviewer-a", "bad-approve"),
        (library.publish, "reviewer-a", "bad-publish"),
        (library.supersede, "reviewer-a", "bad-supersede"),
        (library.withdraw, "reviewer-a", "bad-withdraw"),
    ):
        with pytest.raises(LifecycleConflict):
            operation(context(user, "institution-a", key), "content-a", 1)
    assert tuple(event.action for event in repository.events("content-a", 1, "institution-a")) == (
        "accept",
    )

    library.submit(context("editor-a", "institution-a", "submit"), "content-a", 1)
    with pytest.raises(LifecycleConflict):
        library.publish(context("reviewer-a", "institution-a", "unreviewed"), "content-a", 1)
    assert tuple(event.action for event in repository.events("content-a", 1, "institution-a")) == (
        "accept",
        "submit",
    )

    library2, repository2, _ = library_fixture(tmp_path / "missing")
    library2.accept_controlled_input(
        context("editor-a", "institution-a", "accept-missing"),
        bundle_fixture(content_id="content-missing", with_content_evidence=False),
    )
    library2.submit(context("editor-a", "institution-a", "submit-missing"), "content-missing", 1)
    library2.approve(
        context("reviewer-a", "institution-a", "approve-missing"),
        "content-missing",
        1,
    )
    with pytest.raises(LifecycleConflict):
        library2.publish(
            context("reviewer-a", "institution-a", "publish-missing"),
            "content-missing",
            1,
        )
    assert tuple(
        event.action for event in repository2.events("content-missing", 1, "institution-a")
    ) == ("accept", "submit", "approve")

    library3, repository3, _ = library_fixture(tmp_path / "blocking")
    library3.accept_controlled_input(
        context("editor-a", "institution-a", "accept-blocking"),
        bundle_fixture(content_id="content-blocking", blocking=True),
    )
    library3.submit(context("editor-a", "institution-a", "submit-blocking"), "content-blocking", 1)
    library3.approve(
        context("reviewer-a", "institution-a", "approve-blocking"),
        "content-blocking",
        1,
    )
    with pytest.raises(LifecycleConflict):
        library3.publish(
            context("reviewer-a", "institution-a", "publish-blocking"),
            "content-blocking",
            1,
        )
    assert tuple(
        event.action for event in repository3.events("content-blocking", 1, "institution-a")
    ) == ("accept", "submit", "approve")


def test_self_review_retry_and_changed_retry_conflict(tmp_path: Path) -> None:
    clock = Clock()
    library, repository, _ = library_fixture(tmp_path, clock=clock)
    library.accept_controlled_input(
        context("self-reviewer-a", "institution-a", "accept-self"),
        bundle_fixture(),
    )
    submit_context = context("self-reviewer-a", "institution-a", "submit-self")
    library.submit(submit_context, "content-a", 1, reason="first submission")
    clock.value = WHEN + timedelta(minutes=5)
    retried = library.submit(submit_context, "content-a", 1, reason="first submission")
    assert retried.state is ContentState.READY_FOR_REVIEW
    assert tuple(event.action for event in repository.events("content-a", 1, "institution-a")) == (
        "accept",
        "submit",
    )
    with pytest.raises(LifecycleConflict):
        library.submit(submit_context, "content-a", 1, reason="changed submission")
    library.approve(
        context("self-reviewer-a", "institution-a", "approve-self"),
        "content-a",
        1,
    )
    history = repository.events("content-a", 1, "institution-a")
    assert tuple(event.action for event in history) == ("accept", "submit", "approve")
    assert history[1].actor_user_id == history[2].actor_user_id
    assert history[1].event_id != history[2].event_id


def test_retry_returns_original_outcome_after_later_transitions(tmp_path: Path) -> None:
    library, repository, _ = library_fixture(tmp_path)
    library.accept_controlled_input(
        context("editor-a", "institution-a", "accept"),
        bundle_fixture(),
    )
    submit_context = context("editor-a", "institution-a", "submit")
    library.submit(submit_context, "content-a", 1)
    library.approve(context("reviewer-a", "institution-a", "approve"), "content-a", 1)
    library.publish(context("reviewer-a", "institution-a", "publish"), "content-a", 1)

    assert library.submit(submit_context, "content-a", 1).state is ContentState.READY_FOR_REVIEW
    assert repository.get_content("content-a", 1, "institution-a").state is ContentState.PUBLISHED
    assert tuple(event.action for event in repository.events("content-a", 1, "institution-a")) == (
        "accept",
        "submit",
        "approve",
        "publish",
    )


def test_private_reads_and_idempotency_are_institution_scoped(tmp_path: Path) -> None:
    library, repository, _ = library_fixture(tmp_path)
    library.accept_controlled_input(
        context("editor-a", "institution-a", "accept-a"),
        bundle_fixture(),
    )
    library.accept_controlled_input(
        context("editor-b", "institution-b", "accept-b"),
        bundle_fixture(institution_id="institution-b", content_id="content-b"),
    )
    learner = context("learner-a", "institution-a", "learner-private")
    with pytest.raises(AuthorizationDenied):
        library.get(learner, "content-a", 1)
    with pytest.raises(AuthorizationDenied):
        library.list_private(learner)
    with pytest.raises(AuthorizationDenied):
        library.events(learner, "content-a", 1)

    shared_key = "same-key-in-two-institutions"
    library.submit(context("editor-a", "institution-a", shared_key), "content-a", 1)
    library.submit(context("editor-b", "institution-b", shared_key), "content-b", 1)
    assert tuple(event.action for event in repository.events("content-a", 1, "institution-a")) == (
        "accept",
        "submit",
    )
    assert tuple(event.action for event in repository.events("content-b", 1, "institution-b")) == (
        "accept",
        "submit",
    )


def test_supersede_withdraw_and_learner_isolation(tmp_path: Path) -> None:
    library, repository, _ = library_fixture(tmp_path)
    library.accept_controlled_input(
        context("editor-a", "institution-a", "accept-a"),
        bundle_fixture(),
    )
    library.accept_controlled_input(
        context("editor-b", "institution-b", "accept-b"),
        bundle_fixture(institution_id="institution-b", content_id="content-b"),
    )
    publish(library, key_prefix="publish-a")
    publish(
        library,
        content_id="content-b",
        institution_id="institution-b",
        editor_id="editor-b",
        reviewer_id="reviewer-b",
        key_prefix="publish-b",
    )
    learner_a = context("learner-a", "institution-a", "learner-a")
    learner_b = context("learner-b", "institution-b", "learner-b")
    assert library.get_learner_visible(learner_a, "content-a", 1).state is ContentState.PUBLISHED
    with pytest.raises(PrivateResourceNotFound) as cross:
        library.get_learner_visible(learner_a, "content-b", 1)
    with pytest.raises(PrivateResourceNotFound) as missing:
        library.get_learner_visible(learner_a, "missing", 1)
    assert str(cross.value) == str(missing.value)
    assert tuple(item.content_version_id for item in library.list(learner_a)) == ("content-a",)
    assert library.count(learner_a) == 1
    assert tuple(item.content_version_id for item in library.list(learner_b)) == ("content-b",)
    assert library.count(learner_b) == 1

    published_a = repository.get_bundle("content-a", 1, "institution-a").content_version
    published_b = repository.get_bundle("content-b", 1, "institution-b").content_version
    assert published_a.state is published_b.state is ContentState.PUBLISHED

    supersede_context = context("reviewer-a", "institution-a", "supersede-a")
    library.supersede(
        supersede_context,
        "content-a",
        1,
    )
    assert (
        library.get(
            context("reviewer-a", "institution-a", "read-superseded"),
            "content-a",
            1,
        ).state
        is ContentState.SUPERSEDED
    )
    assert repository.get_bundle("content-a", 1, "institution-a").content_version == published_a
    assert repository.list_content("institution-a", ContentState.PUBLISHED) == ()
    assert repository.count_content("institution-a", ContentState.PUBLISHED) == 0
    assert library.supersede(supersede_context, "content-a", 1).state is ContentState.SUPERSEDED
    with pytest.raises(LifecycleConflict):
        library.withdraw(
            context("reviewer-a", "institution-a", "withdraw-after-supersede"),
            "content-a",
            1,
        )
    with pytest.raises(PrivateResourceNotFound):
        library.get_learner_visible(learner_a, "content-a", 1)
    library.withdraw(
        context("reviewer-b", "institution-b", "withdraw-b"),
        "content-b",
        1,
    )
    assert repository.get_bundle("content-b", 1, "institution-b").content_version == published_b
    assert repository.get_content("content-b", 1, "institution-b").state is ContentState.WITHDRAWN
    with repository.engine.connect() as connection:
        stored_states = {
            str(row["content_version_id"]): str(row["state"])
            for row in connection.execute(
                text(
                    "SELECT content_version_id, state FROM content_versions "
                    "WHERE content_version_id IN ('content-a', 'content-b')"
                )
            ).mappings()
        }
        current_states = {
            str(row["content_version_id"]): str(row["state"])
            for row in connection.execute(
                text(
                    "SELECT content_version_id, state FROM content_version_lifecycle_heads "
                    "WHERE content_version_id IN ('content-a', 'content-b')"
                )
            ).mappings()
        }
    assert stored_states == {"content-a": "published", "content-b": "published"}
    assert current_states == {"content-a": "superseded", "content-b": "withdrawn"}
    assert repository.events("content-a", 1, "institution-a")[-1].action == "supersede"
    assert repository.events("content-b", 1, "institution-b")[-1].action == "withdraw"
