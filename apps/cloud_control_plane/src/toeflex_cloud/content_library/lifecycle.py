"""Audited Institution-private ContentVersion lifecycle operations."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, cast

from pydantic import ValidationError

from toeflex_cloud.identity_institution.authorization import (
    ActorContext,
    AuthorizationService,
    PrivateAction,
    PrivateResourceNotFound,
)

from .domain import (
    AssessmentItem,
    ContentLifecycleEvent,
    ContentState,
    ContentVersion,
    StructuredDraft,
    StructuringDraftConversion,
    StructuringDraftReceipt,
)
from .repository import ContentBundle, ContentRepository, RepositoryConflict
from .structuring import StructuringConversionError, validate_reviewed_draft

LifecycleAction = Literal[
    "accept",
    "submit",
    "return",
    "approve",
    "publish",
    "supersede",
    "withdraw",
]


class LifecycleConflict(ValueError):
    """A lifecycle request conflicts with exact state or idempotency history."""

    code = "content_lifecycle_conflict"
    message = "content lifecycle conflict"

    def __init__(self) -> None:
        super().__init__(self.message)


class ContentLibrary:
    """The publication-authoritative service over the relational repository."""

    def __init__(
        self,
        authorization: AuthorizationService,
        repository: ContentRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._authorization = authorization
        self._repository = repository
        self._clock = clock or (lambda: datetime.now(UTC))

    def _authorize(self, context: ActorContext, action: PrivateAction) -> None:
        # The context Institution is the only resource scope known before a
        # lookup. The repository applies the second exact resource predicate.
        self._authorization.authorize(
            context,
            action,
            resource_institution_id=context.institution_id,
        )

    @staticmethod
    def _reason(reason: str | None) -> str | None:
        if reason is None:
            return None
        if not reason.strip() or len(reason) > 4096:
            raise LifecycleConflict
        return reason

    @staticmethod
    def _event_id(
        context: ActorContext,
        action: LifecycleAction,
        content_version_id: str,
        version: int,
        reason: str | None,
    ) -> str:
        material = "|".join(
            (
                action,
                context.actor_user_id,
                context.institution_id,
                content_version_id,
                str(version),
                context.trace_id,
                context.idempotency_key,
                reason or "",
            )
        )
        return "lifecycle-" + sha256(material.encode("utf-8")).hexdigest()

    def _event(
        self,
        context: ActorContext,
        action: PrivateAction,
        content: ContentVersion,
        accepted: ContentVersion,
        reason: str | None,
    ) -> ContentLifecycleEvent:
        return self._event_for_identity(
            context,
            cast(LifecycleAction, action.value),
            content.content_version_id,
            content.version,
            content.state,
            accepted.state,
            reason,
        )

    def _event_for_identity(
        self,
        context: ActorContext,
        action: LifecycleAction,
        content_version_id: str,
        version: int,
        before_state: ContentState,
        after_state: ContentState,
        reason: str | None,
    ) -> ContentLifecycleEvent:
        return ContentLifecycleEvent(
            event_id=self._event_id(context, action, content_version_id, version, reason),
            action=action,
            actor_user_id=context.actor_user_id,
            institution_id=context.institution_id,
            content_version_id=content_version_id,
            content_version_version=version,
            before_state=before_state,
            after_state=after_state,
            trace_id=context.trace_id,
            idempotency_key=context.idempotency_key,
            occurred_at=self._clock(),
            reason=reason,
        )

    @staticmethod
    def _same_event_operation(
        existing: ContentLifecycleEvent,
        requested: ContentLifecycleEvent,
    ) -> bool:
        """Compare all retry inputs while allowing an injected clock to advance."""

        return existing.model_copy(update={"occurred_at": requested.occurred_at}) == requested

    def accept_controlled_input(
        self,
        context: ActorContext,
        bundle: ContentBundle,
    ) -> ContentBundle:
        """Authorize an editor and persist one already-linked initial DRAFT bundle."""

        self._authorization.authorize(
            context,
            PrivateAction.SUBMIT,
            resource_institution_id=bundle.content_version.institution_id,
        )
        if bundle.content_version.state is not ContentState.DRAFT:
            raise LifecycleConflict
        event = self._event_for_identity(
            context,
            "accept",
            bundle.content_version.content_version_id,
            bundle.content_version.version,
            ContentState.DRAFT,
            ContentState.DRAFT,
            None,
        )
        try:
            return self._repository.store_bundle(bundle, audit_event=event)
        except RepositoryConflict as exc:
            raise LifecycleConflict from exc

    def accept_structuring_result(
        self,
        context: ActorContext,
        conversion: StructuringDraftConversion,
    ) -> StructuringDraftReceipt:
        """Persist an exact Processing Node result without creating canonical content."""

        self._authorization.authorize(
            context,
            PrivateAction.SUBMIT,
            resource_institution_id=conversion.source_package.institution_id,
        )
        receipt = StructuringDraftReceipt(
            conversion=conversion,
            accepted_by_user_id=context.actor_user_id,
            trace_id=context.trace_id,
            idempotency_key=context.idempotency_key,
            accepted_at=self._clock(),
        )
        try:
            return self._repository.store_structuring_draft(receipt)
        except RepositoryConflict as exc:
            raise LifecycleConflict from exc

    def accept_reviewed_structuring_content(
        self,
        context: ActorContext,
        result_id: str,
        reviewed_draft: StructuredDraft,
        assessment_item: AssessmentItem,
        content_version: ContentVersion,
    ) -> ContentBundle:
        """Bind explicit human-reviewed canonical input into the Slice 1 lifecycle."""

        receipt = self._repository.get_structuring_draft(
            result_id,
            context.institution_id,
        )
        try:
            validate_reviewed_draft(
                receipt.conversion.structured_draft,
                reviewed_draft,
            )
        except StructuringConversionError as exc:
            raise LifecycleConflict from exc
        bundle = ContentBundle(
            source_package=receipt.conversion.source_package,
            source_assets=receipt.conversion.source_assets,
            structured_draft=reviewed_draft,
            assessment_item=assessment_item,
            content_version=content_version,
        )
        return self.accept_controlled_input(context, bundle)

    def _approval_exists(self, content: ContentVersion, institution_id: str) -> bool:
        history = self._repository.events(
            content.content_version_id,
            content.version,
            institution_id,
        )
        latest_review_start = -1
        for index, event in enumerate(history):
            if event.action in {"submit", "return"}:
                latest_review_start = index
        return any(
            index > latest_review_start
            and event.action == "approve"
            and event.before_state is ContentState.READY_FOR_REVIEW
            and event.after_state is ContentState.READY_FOR_REVIEW
            for index, event in enumerate(history)
        )

    def _retry_or_none(
        self,
        context: ActorContext,
        action: PrivateAction,
        content_version_id: str,
        version: int,
        reason: str | None,
    ) -> ContentVersion | None:
        existing = self._repository.event_by_idempotency(
            context.idempotency_key,
            context.institution_id,
        )
        if existing is None:
            return None
        try:
            requested = self._event_for_identity(
                context,
                cast(LifecycleAction, action.value),
                content_version_id,
                version,
                existing.before_state,
                existing.after_state,
                reason,
            )
        except ValidationError as exc:
            raise LifecycleConflict from exc
        if not self._same_event_operation(existing, requested):
            raise LifecycleConflict
        self._authorize(context, action)
        current = self._repository.get_content(
            content_version_id,
            version,
            context.institution_id,
        )
        return current.model_copy(update={"state": existing.after_state})

    def _apply(
        self,
        context: ActorContext,
        action: PrivateAction,
        content_version_id: str,
        version: int,
        *,
        target: ContentState,
        reason: str | None,
    ) -> ContentVersion:
        reason = self._reason(reason)
        retry = self._retry_or_none(
            context,
            action,
            content_version_id,
            version,
            reason,
        )
        if retry is not None:
            return retry
        self._authorize(context, action)

        content = self._repository.get_content(
            content_version_id,
            version,
            context.institution_id,
        )
        if action is PrivateAction.PUBLISH and not self._approval_exists(
            content,
            context.institution_id,
        ):
            raise LifecycleConflict
        try:
            if action is PrivateAction.APPROVE:
                if content.state is not ContentState.READY_FOR_REVIEW:
                    raise LifecycleConflict
                accepted = content
            else:
                accepted = content.transition(target)
        except ValueError as exc:
            raise LifecycleConflict from exc

        event = self._event(context, action, content, accepted, reason)
        try:
            return self._repository.append_event(event)
        except RepositoryConflict as exc:
            # A concurrent identical request may have committed between the
            # first lookup and append. Resolve it through the same safe retry
            # projection without exposing another Institution's event.
            retry = self._retry_or_none(
                context,
                action,
                content_version_id,
                version,
                reason,
            )
            if retry is not None:
                return retry
            raise LifecycleConflict from exc

    def submit(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
        *,
        reason: str | None = None,
    ) -> ContentVersion:
        return self._apply(
            context,
            PrivateAction.SUBMIT,
            content_version_id,
            version,
            target=ContentState.READY_FOR_REVIEW,
            reason=reason,
        )

    def return_content(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
        *,
        reason: str | None = None,
    ) -> ContentVersion:
        return self._apply(
            context,
            PrivateAction.RETURN,
            content_version_id,
            version,
            target=ContentState.RETURNED,
            reason=reason,
        )

    def approve(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
        *,
        reason: str | None = None,
    ) -> ContentVersion:
        return self._apply(
            context,
            PrivateAction.APPROVE,
            content_version_id,
            version,
            target=ContentState.READY_FOR_REVIEW,
            reason=reason,
        )

    def publish(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
        *,
        reason: str | None = None,
    ) -> ContentVersion:
        return self._apply(
            context,
            PrivateAction.PUBLISH,
            content_version_id,
            version,
            target=ContentState.PUBLISHED,
            reason=reason,
        )

    def supersede(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
        *,
        reason: str | None = None,
    ) -> ContentVersion:
        return self._apply(
            context,
            PrivateAction.SUPERSEDE,
            content_version_id,
            version,
            target=ContentState.SUPERSEDED,
            reason=reason,
        )

    def withdraw(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
        *,
        reason: str | None = None,
    ) -> ContentVersion:
        return self._apply(
            context,
            PrivateAction.WITHDRAW,
            content_version_id,
            version,
            target=ContentState.WITHDRAWN,
            reason=reason,
        )

    # Explicit verbs keep the public seam discoverable without changing policy.
    submit_content = submit
    return_to_editor = return_content
    approve_content = approve
    publish_content = publish
    supersede_content = supersede
    withdraw_content = withdraw

    def get(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
    ) -> ContentVersion:
        self._authorize(context, PrivateAction.READ_PRIVATE_CONTENT)
        return self._repository.get_content(
            content_version_id,
            version,
            context.institution_id,
        )

    def get_learner_visible(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
    ) -> ContentVersion:
        self._authorize(context, PrivateAction.READ)
        content = self._repository.get_content(
            content_version_id,
            version,
            context.institution_id,
        )
        if content.state is not ContentState.PUBLISHED:
            raise PrivateResourceNotFound
        return content

    def list(self, context: ActorContext) -> tuple[ContentVersion, ...]:
        self._authorize(context, PrivateAction.LIST)
        return self._repository.list_content(
            context.institution_id,
            state=ContentState.PUBLISHED,
        )

    def count(self, context: ActorContext) -> int:
        self._authorize(context, PrivateAction.COUNT)
        return self._repository.count_content(
            context.institution_id,
            state=ContentState.PUBLISHED,
        )

    def list_private(self, context: ActorContext) -> tuple[ContentVersion, ...]:
        self._authorize(context, PrivateAction.READ_PRIVATE_CONTENT)
        return self._repository.list_content(context.institution_id)

    def events(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
    ) -> tuple[ContentLifecycleEvent, ...]:
        self._authorize(context, PrivateAction.READ_PRIVATE_CONTENT)
        return self._repository.events(
            content_version_id,
            version,
            context.institution_id,
        )

    def history(
        self,
        context: ActorContext,
        content_version_id: str,
        version: int,
    ) -> tuple[ContentLifecycleEvent, ...]:
        return self.events(context, content_version_id, version)


__all__ = ["ContentLibrary", "LifecycleConflict"]
