"""Explicit Institution-scoped authorization for the Slice-1 private loop."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import StringConstraints
from toeflex_contracts import ContractModel

from .domain import Institution, Membership, Role, User

Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$",
    ),
]
IdempotencyKey = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^\S+$")]


class ActorContext(ContractModel):
    """Required context for every private action."""

    actor_user_id: Identifier
    institution_id: Identifier
    trace_id: Identifier
    idempotency_key: IdempotencyKey


class PrivateAction(StrEnum):
    """Named private actions and their minimum Slice-1 role requirements."""

    SUBMIT = "submit"
    SUBMIT_SOURCE_PACKAGE = "submit"
    SUBMIT_CONTENT = "submit"
    RETURN = "return"
    RETURN_CONTENT = "return"
    APPROVE = "approve"
    APPROVE_CONTENT = "approve"
    PUBLISH = "publish"
    PUBLISH_CONTENT = "publish"
    SUPERSEDE = "supersede"
    SUPERSEDE_CONTENT = "supersede"
    WITHDRAW = "withdraw"
    WITHDRAW_CONTENT = "withdraw"
    READ = "read"
    READ_CONTENT = "read"
    READ_PRIVATE_CONTENT = "read_private_content"
    LIST = "list"
    LIST_CONTENT = "list"
    COUNT = "count"
    COUNT_CONTENT = "count"
    START_SESSION = "start_session"
    SUBMIT_RESPONSE = "submit_response"
    DERIVE_LEARNER_STATE = "derive_learner_state"


PrivateActionValue = Literal[
    "submit",
    "return",
    "approve",
    "publish",
    "supersede",
    "withdraw",
    "read",
    "read_private_content",
    "list",
    "count",
    "start_session",
    "submit_response",
    "derive_learner_state",
]


class AuthorizationDecision(ContractModel):
    """Safe success projection; it contains no private resource detail."""

    action: PrivateActionValue
    actor_user_id: Identifier
    institution_id: Identifier


class PrivateResourceNotFound(LookupError):
    """Stable not-found result used for both missing and cross-Institution resources."""

    code = "private_resource_not_found"
    message = "private resource not found"

    def __init__(self) -> None:
        super().__init__(self.message)


class AuthorizationDenied(PermissionError):
    """Stable role/context denial that does not disclose resource existence."""

    code = "private_action_not_authorized"
    message = "private action not authorized"

    def __init__(self) -> None:
        super().__init__(self.message)


class AuthorizationService:
    """Authorize private actions from exact, explicit identity records."""

    _ROLE_REQUIREMENTS: dict[PrivateActionValue, frozenset[Role]] = {
        "submit": frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        "return": frozenset({Role.INSTITUTION_REVIEWER}),
        "approve": frozenset({Role.INSTITUTION_REVIEWER}),
        "publish": frozenset({Role.INSTITUTION_REVIEWER}),
        "supersede": frozenset({Role.INSTITUTION_REVIEWER}),
        "withdraw": frozenset({Role.INSTITUTION_REVIEWER}),
        "read": frozenset(
            {
                Role.INSTITUTION_CONTENT_EDITOR,
                Role.INSTITUTION_REVIEWER,
                Role.INSTRUCTOR,
                Role.LEARNER,
            }
        ),
        "read_private_content": frozenset(
            {
                Role.INSTITUTION_CONTENT_EDITOR,
                Role.INSTITUTION_REVIEWER,
            }
        ),
        "list": frozenset(
            {
                Role.INSTITUTION_CONTENT_EDITOR,
                Role.INSTITUTION_REVIEWER,
                Role.INSTRUCTOR,
                Role.LEARNER,
            }
        ),
        "count": frozenset(
            {
                Role.INSTITUTION_CONTENT_EDITOR,
                Role.INSTITUTION_REVIEWER,
                Role.INSTRUCTOR,
                Role.LEARNER,
            }
        ),
        "start_session": frozenset({Role.LEARNER}),
        "submit_response": frozenset({Role.LEARNER}),
        "derive_learner_state": frozenset({Role.LEARNER}),
    }
    _RESOURCE_ACTIONS = frozenset(
        {
            "submit",
            "return",
            "approve",
            "publish",
            "supersede",
            "withdraw",
            "read",
            "read_private_content",
            "start_session",
            "submit_response",
            "derive_learner_state",
        }
    )

    def __init__(
        self,
        *,
        institutions: tuple[Institution, ...],
        users: tuple[User, ...],
        memberships: tuple[Membership, ...],
    ) -> None:
        self._institutions = self._index_institutions(institutions)
        self._users = self._index_users(users)
        self._memberships = self._index_memberships(memberships)

    @staticmethod
    def _index_institutions(
        institutions: tuple[Institution, ...],
    ) -> dict[str, Institution]:
        indexed = {institution.institution_id: institution for institution in institutions}
        if len(indexed) != len(institutions):
            raise ValueError("institution identities must be unique")
        return indexed

    @staticmethod
    def _index_users(users: tuple[User, ...]) -> dict[str, User]:
        indexed = {user.user_id: user for user in users}
        if len(indexed) != len(users):
            raise ValueError("user identities must be unique")
        return indexed

    def _index_memberships(
        self,
        memberships: tuple[Membership, ...],
    ) -> dict[tuple[str, str], Membership]:
        indexed: dict[tuple[str, str], Membership] = {}
        membership_ids: set[str] = set()
        for membership in memberships:
            if membership.membership_id in membership_ids:
                raise ValueError("membership identities must be unique")
            membership_ids.add(membership.membership_id)
            if membership.institution_id not in self._institutions:
                raise ValueError("membership references an unknown institution")
            if membership.user_id not in self._users:
                raise ValueError("membership references an unknown user")
            key = (membership.institution_id, membership.user_id)
            if key in indexed:
                raise ValueError("user may have only one membership per institution")
            indexed[key] = membership
        return indexed

    @classmethod
    def _action_value(cls, action: PrivateAction | PrivateActionValue | str) -> PrivateActionValue:
        try:
            return PrivateAction(action).value
        except ValueError as exc:
            raise AuthorizationDenied from exc

    def authorize(
        self,
        context: ActorContext,
        action: PrivateAction | PrivateActionValue | str,
        *,
        resource_institution_id: Identifier | None = None,
    ) -> AuthorizationDecision:
        """Authorize one action without exposing private-resource existence."""

        action_value = self._action_value(action)
        if context.actor_user_id not in self._users:
            raise AuthorizationDenied
        if context.institution_id not in self._institutions:
            raise AuthorizationDenied
        membership = self._memberships.get((context.institution_id, context.actor_user_id))
        if membership is None:
            raise AuthorizationDenied
        if action_value in self._RESOURCE_ACTIONS:
            if resource_institution_id is None or resource_institution_id != context.institution_id:
                raise PrivateResourceNotFound
        required_roles = self._ROLE_REQUIREMENTS[action_value]
        if membership.roles.isdisjoint(required_roles):
            raise AuthorizationDenied
        return AuthorizationDecision(
            action=action_value,
            actor_user_id=context.actor_user_id,
            institution_id=context.institution_id,
        )

    def require(
        self,
        context: ActorContext,
        action: PrivateAction | PrivateActionValue | str,
        *,
        resource_institution_id: Identifier | None = None,
    ) -> AuthorizationDecision:
        """Alias for callers that prefer an explicit guard verb."""

        return self.authorize(
            context,
            action,
            resource_institution_id=resource_institution_id,
        )


__all__ = [
    "ActorContext",
    "AuthorizationDecision",
    "AuthorizationDenied",
    "AuthorizationService",
    "PrivateAction",
    "PrivateResourceNotFound",
]
