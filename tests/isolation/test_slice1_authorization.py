"""Authorization-policy tests independent of application-layer filtering."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from toeflex_cloud.identity_institution import (
    ActorContext,
    AuthorizationDenied,
    AuthorizationService,
    Institution,
    Membership,
    PrivateAction,
    PrivateResourceNotFound,
    Role,
    User,
)


def authorization_fixture() -> AuthorizationService:
    return AuthorizationService(
        institutions=(
            Institution(institution_id="institution-a", version=1, name="Institution A"),
            Institution(institution_id="institution-b", version=1, name="Institution B"),
        ),
        users=(
            User(user_id="self-reviewer-a", version=1, display_name="Self Reviewer A"),
            User(user_id="learner-a", version=1, display_name="Learner A"),
            User(user_id="learner-b", version=1, display_name="Learner B"),
        ),
        memberships=(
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
                membership_id="membership-learner-b",
                institution_id="institution-b",
                user_id="learner-b",
                version=1,
                roles=frozenset({Role.LEARNER}),
            ),
        ),
    )


def context(user_id: str, institution_id: str, key: str) -> ActorContext:
    return ActorContext(
        actor_user_id=user_id,
        institution_id=institution_id,
        trace_id=f"trace-{key}",
        idempotency_key=key,
    )


def test_actor_and_institution_context_are_mandatory() -> None:
    with pytest.raises(ValidationError):
        ActorContext(  # type: ignore[call-arg]
            actor_user_id="learner-a",
            institution_id="institution-a",
            trace_id="trace-missing-key",
        )
    with pytest.raises(AuthorizationDenied):
        authorization_fixture().authorize(
            context("unknown-user", "institution-a", "unknown-user"),
            PrivateAction.LIST,
        )


def test_same_user_may_submit_and_approve_as_distinct_authorized_actions() -> None:
    authorization = authorization_fixture()
    actor = context("self-reviewer-a", "institution-a", "self-review")
    submitted = authorization.authorize(
        actor,
        PrivateAction.SUBMIT,
        resource_institution_id="institution-a",
    )
    approved = authorization.authorize(
        actor,
        PrivateAction.APPROVE,
        resource_institution_id="institution-a",
    )
    assert submitted.action == "submit"
    assert approved.action == "approve"


def test_resource_scope_and_role_denials_use_stable_non_disclosing_errors() -> None:
    authorization = authorization_fixture()
    learner = context("learner-a", "institution-a", "learner")
    with pytest.raises(PrivateResourceNotFound) as cross:
        authorization.authorize(
            learner,
            PrivateAction.READ,
            resource_institution_id="institution-b",
        )
    with pytest.raises(PrivateResourceNotFound) as missing_scope:
        authorization.authorize(learner, PrivateAction.READ)
    assert str(cross.value) == str(missing_scope.value)

    with pytest.raises(AuthorizationDenied) as submit_denied:
        authorization.authorize(
            learner,
            PrivateAction.SUBMIT,
            resource_institution_id="institution-a",
        )
    with pytest.raises(AuthorizationDenied) as private_read_denied:
        authorization.authorize(
            learner,
            PrivateAction.READ_PRIVATE_CONTENT,
            resource_institution_id="institution-a",
        )
    assert str(submit_denied.value) == str(private_read_denied.value)


def test_list_and_count_require_an_explicit_membership() -> None:
    authorization = authorization_fixture()
    learner = context("learner-a", "institution-a", "list-count")
    assert authorization.authorize(learner, PrivateAction.LIST).institution_id == "institution-a"
    assert authorization.authorize(learner, PrivateAction.COUNT).institution_id == "institution-a"
    with pytest.raises(AuthorizationDenied):
        authorization.authorize(
            context("learner-b", "institution-a", "wrong-membership"),
            PrivateAction.LIST,
        )
