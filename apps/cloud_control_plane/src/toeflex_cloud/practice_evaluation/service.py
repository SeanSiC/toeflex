"""Authorized deterministic Reading practice and evaluation service."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256

from pydantic import ValidationError

from toeflex_cloud.content_library.domain import ContentVersionRef
from toeflex_cloud.content_library.lifecycle import ContentLibrary
from toeflex_cloud.content_library.repository import ContentRepository
from toeflex_cloud.identity_institution.authorization import (
    ActorContext,
    AuthorizationService,
    PrivateAction,
    PrivateResourceNotFound,
)
from toeflex_cloud.learner_model_planning.domain import LearningSessionPlan

from .domain import Attempt, Evaluation, LearningSession
from .repository import (
    AttemptRecord,
    AuditResourceIdentity,
    BusinessAuditEvent,
    EvaluationRecord,
    PracticeConflict,
    PracticeRepository,
    SessionRecord,
)


class PracticeEvaluationService:
    """The narrow learner-facing Reading practice vertical slice."""

    def __init__(
        self,
        authorization: AuthorizationService,
        content_library: ContentLibrary,
        content_repository: ContentRepository,
        repository: PracticeRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._authorization = authorization
        self._content_library = content_library
        self._content_repository = content_repository
        self._repository = repository
        self._clock = clock or (lambda: datetime.now(UTC))

    def _authorize(self, context: ActorContext, action: PrivateAction) -> None:
        self._authorization.authorize(
            context,
            action,
            resource_institution_id=context.institution_id,
        )

    @staticmethod
    def _evaluation_id(attempt: Attempt) -> str:
        material = f"{attempt.institution_id}:{attempt.attempt_id}:{attempt.version}"
        return "evaluation-" + sha256(material.encode("utf-8")).hexdigest()

    @staticmethod
    def _audit_event_id(
        context: ActorContext,
        operation: str,
        after_identity: tuple[AuditResourceIdentity, ...],
    ) -> str:
        material = "|".join(
            (
                operation,
                context.actor_user_id,
                context.institution_id,
                context.trace_id,
                context.idempotency_key,
                *(
                    f"{item.resource_type}:{item.resource_id}:{item.version}"
                    for item in after_identity
                ),
            )
        )
        return "audit-" + sha256(material.encode("utf-8")).hexdigest()

    def _audit_event(
        self,
        context: ActorContext,
        operation: str,
        after_identity: tuple[AuditResourceIdentity, ...],
    ) -> BusinessAuditEvent:
        return BusinessAuditEvent(
            event_id=self._audit_event_id(context, operation, after_identity),
            operation=operation,
            actor_user_id=context.actor_user_id,
            institution_id=context.institution_id,
            trace_id=context.trace_id,
            idempotency_key=context.idempotency_key,
            occurred_at=self._clock(),
            before_identity=(),
            after_identity=after_identity,
        )

    @staticmethod
    def _same_session_request(
        record: SessionRecord,
        context: ActorContext,
        plan: LearningSessionPlan,
        session_id: str,
        version: int,
    ) -> bool:
        session = record.session
        return (
            session.session_id == session_id
            and session.version == version
            and session.learner_id == context.actor_user_id
            and session.institution_id == context.institution_id
            and session.plan_id == plan.plan_id
            and session.plan_version == plan.version
            and session.content_versions == plan.content_versions
            and record.actor_user_id == context.actor_user_id
            and record.trace_id == context.trace_id
            and record.idempotency_key == context.idempotency_key
        )

    @staticmethod
    def _same_attempt_request(
        record: AttemptRecord,
        context: ActorContext,
        session: LearningSession,
        content_version_id: str,
        response: str,
        attempt_id: str,
        version: int,
    ) -> bool:
        attempt = record.attempt
        return (
            attempt.attempt_id == attempt_id
            and attempt.version == version
            and attempt.learner_id == context.actor_user_id
            and attempt.institution_id == context.institution_id
            and attempt.session_id == session.session_id
            and attempt.session_version == session.version
            and attempt.content_version_id == content_version_id
            and attempt.response == response
            and record.actor_user_id == context.actor_user_id
            and record.trace_id == context.trace_id
            and record.idempotency_key == context.idempotency_key
        )

    def _same_evaluation_request(
        self,
        record: EvaluationRecord,
        context: ActorContext,
        attempt: Attempt,
    ) -> bool:
        evaluation = record.evaluation
        if (
            record.actor_user_id != context.actor_user_id
            or record.trace_id != context.trace_id
            or record.idempotency_key != context.idempotency_key
            or evaluation.attempt_id != attempt.attempt_id
            or evaluation.attempt_version != attempt.version
        ):
            return False
        try:
            stored_attempt = self._repository.get_attempt(
                attempt.attempt_id,
                attempt.version,
                context.institution_id,
            )
        except PrivateResourceNotFound:
            return False
        return stored_attempt == attempt

    def _validate_content_ref(
        self,
        context: ActorContext,
        reference: ContentVersionRef,
    ) -> None:
        visible = self._content_library.get_learner_visible(
            context,
            reference.content_version_id,
            reference.version,
        )
        if (
            visible.assessment_item_id != reference.assessment_item_id
            or visible.assessment_item_version != reference.assessment_item_version
        ):
            raise PracticeConflict
        bundle = self._content_repository.get_bundle(
            reference.content_version_id,
            reference.version,
            context.institution_id,
        )
        if bundle.content_version != visible:
            raise PracticeConflict

    def start_session(
        self,
        context: ActorContext,
        plan: LearningSessionPlan,
        session_id: str,
    ) -> LearningSession:
        existing = self._repository.session_by_idempotency(
            context.idempotency_key,
            context.institution_id,
            context.actor_user_id,
        )
        if existing is not None:
            if not self._same_session_request(existing, context, plan, session_id, 1):
                raise PracticeConflict
            self._authorize(context, PrivateAction.START_SESSION)
            return existing.session

        self._authorize(context, PrivateAction.START_SESSION)
        if plan.institution_id != context.institution_id:
            raise PrivateResourceNotFound
        if plan.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        if len({reference for reference in plan.content_versions}) != len(plan.content_versions):
            raise PracticeConflict
        for reference in plan.content_versions:
            self._validate_content_ref(context, reference)
        try:
            session = LearningSession(
                session_id=session_id,
                version=1,
                learner_id=context.actor_user_id,
                institution_id=context.institution_id,
                plan_id=plan.plan_id,
                plan_version=plan.version,
                content_versions=plan.content_versions,
            )
        except ValidationError as exc:
            raise PracticeConflict from exc
        return self._repository.store_session(
            session,
            actor_user_id=context.actor_user_id,
            trace_id=context.trace_id,
            idempotency_key=context.idempotency_key,
            audit_event=self._audit_event(
                context,
                "start_session",
                (AuditResourceIdentity("learning_session", session.session_id, session.version),),
            ),
        )

    def submit_attempt(
        self,
        context: ActorContext,
        session: LearningSession,
        content_version_id: str,
        response: str,
        attempt_id: str,
    ) -> Attempt:
        existing = self._repository.attempt_by_idempotency(
            context.idempotency_key,
            context.institution_id,
            context.actor_user_id,
        )
        if existing is not None:
            if not self._same_attempt_request(
                existing,
                context,
                session,
                content_version_id,
                response,
                attempt_id,
                1,
            ):
                raise PracticeConflict
            self._authorize(context, PrivateAction.SUBMIT_RESPONSE)
            return existing.attempt

        self._authorize(context, PrivateAction.SUBMIT_RESPONSE)
        if session.institution_id != context.institution_id:
            raise PrivateResourceNotFound
        if session.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        stored_session = self._repository.get_session(
            session.session_id,
            session.version,
            context.institution_id,
        )
        if stored_session != session:
            raise PracticeConflict
        reference = next(
            (
                item
                for item in session.content_versions
                if item.content_version_id == content_version_id
            ),
            None,
        )
        if reference is None:
            raise PrivateResourceNotFound
        self._validate_content_ref(context, reference)
        bundle = self._content_repository.get_bundle(
            content_version_id,
            reference.version,
            context.institution_id,
        )
        if response not in bundle.assessment_item.response_spec.options:
            raise PracticeConflict
        try:
            attempt = Attempt(
                attempt_id=attempt_id,
                version=1,
                learner_id=context.actor_user_id,
                institution_id=context.institution_id,
                session_id=session.session_id,
                session_version=session.version,
                assessment_item_id=reference.assessment_item_id,
                assessment_item_version=reference.assessment_item_version,
                response_spec_id=bundle.assessment_item.response_spec.response_spec_id,
                response_spec_version=bundle.assessment_item.response_spec.version,
                scoring_spec_id=bundle.assessment_item.scoring_spec.scoring_spec_id,
                scoring_spec_version=bundle.assessment_item.scoring_spec.version,
                content_version_id=reference.content_version_id,
                content_version_version=reference.version,
                response=response,
            )
        except ValidationError as exc:
            raise PracticeConflict from exc
        return self._repository.store_attempt(
            attempt,
            actor_user_id=context.actor_user_id,
            trace_id=context.trace_id,
            idempotency_key=context.idempotency_key,
            audit_event=self._audit_event(
                context,
                "submit_attempt",
                (AuditResourceIdentity("practice_attempt", attempt.attempt_id, attempt.version),),
            ),
        )

    def evaluate_attempt(self, context: ActorContext, attempt: Attempt) -> Evaluation:
        existing = self._repository.evaluation_by_idempotency(
            context.idempotency_key,
            context.institution_id,
            context.actor_user_id,
        )
        if existing is not None:
            if not self._same_evaluation_request(existing, context, attempt):
                raise PracticeConflict
            self._authorize(context, PrivateAction.SUBMIT_RESPONSE)
            return existing.evaluation

        self._authorize(context, PrivateAction.SUBMIT_RESPONSE)
        if attempt.institution_id != context.institution_id:
            raise PrivateResourceNotFound
        if attempt.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        stored_attempt = self._repository.get_attempt(
            attempt.attempt_id,
            attempt.version,
            context.institution_id,
        )
        if stored_attempt != attempt:
            raise PracticeConflict
        session = self._repository.get_session(
            attempt.session_id,
            attempt.session_version,
            context.institution_id,
        )
        if session.learner_id != attempt.learner_id:
            raise PracticeConflict
        # Evaluation is allowed to replay an exact historical attempt after
        # publication has ended.  The repository still applies the explicit
        # Institution predicate; learner authorization was checked above.
        bundle = self._content_repository.get_bundle(
            attempt.content_version_id,
            attempt.content_version_version,
            context.institution_id,
        )
        content = bundle.content_version
        if (
            content.assessment_item_id != attempt.assessment_item_id
            or content.assessment_item_version != attempt.assessment_item_version
        ):
            raise PracticeConflict
        scoring = bundle.assessment_item.scoring_spec
        if (
            attempt.response_spec_id != bundle.assessment_item.response_spec.response_spec_id
            or attempt.response_spec_version != bundle.assessment_item.response_spec.version
            or attempt.scoring_spec_id != scoring.scoring_spec_id
            or attempt.scoring_spec_version != scoring.version
        ):
            raise PracticeConflict
        if (
            scoring.kind != "deterministic"
            or bundle.assessment_item.response_spec.kind != "selected"
        ):
            raise PracticeConflict
        if attempt.response not in bundle.assessment_item.response_spec.options:
            raise PracticeConflict
        evaluation_id = self._evaluation_id(attempt)
        evaluation_version = self._repository.next_evaluation_version(
            evaluation_id,
            context.institution_id,
        )
        evaluation = Evaluation(
            evaluation_id=evaluation_id,
            version=evaluation_version,
            attempt_id=attempt.attempt_id,
            attempt_version=attempt.version,
            assessment_item_id=attempt.assessment_item_id,
            assessment_item_version=attempt.assessment_item_version,
            response_spec_id=bundle.assessment_item.response_spec.response_spec_id,
            response_spec_version=bundle.assessment_item.response_spec.version,
            content_version_id=attempt.content_version_id,
            content_version_version=attempt.content_version_version,
            scoring_spec_id=scoring.scoring_spec_id,
            scoring_spec_version=scoring.version,
            kind="deterministic",
            is_correct=attempt.response in scoring.answer_key,
        )
        try:
            return self._repository.append_evaluation(
                evaluation,
                learner_id=attempt.learner_id,
                institution_id=attempt.institution_id,
                actor_user_id=context.actor_user_id,
                trace_id=context.trace_id,
                idempotency_key=context.idempotency_key,
                audit_event=self._audit_event(
                    context,
                    "evaluate_attempt",
                    (
                        AuditResourceIdentity(
                            "practice_evaluation", evaluation.evaluation_id, evaluation.version
                        ),
                    ),
                ),
            )
        except PracticeConflict:
            retry = self._repository.evaluation_by_idempotency(
                context.idempotency_key,
                context.institution_id,
                context.actor_user_id,
            )
            if retry is not None and self._same_evaluation_request(retry, context, attempt):
                return retry.evaluation
            raise

    def get_session(self, context: ActorContext, session_id: str, version: int) -> LearningSession:
        self._authorize(context, PrivateAction.READ)
        session = self._repository.get_session(session_id, version, context.institution_id)
        if session.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        return session

    def get_attempt(self, context: ActorContext, attempt_id: str, version: int) -> Attempt:
        self._authorize(context, PrivateAction.READ)
        attempt = self._repository.get_attempt(attempt_id, version, context.institution_id)
        if attempt.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        return attempt

    def evaluations(
        self,
        context: ActorContext,
        attempt_id: str,
        version: int,
    ) -> tuple[Evaluation, ...]:
        self._authorize(context, PrivateAction.READ)
        attempt = self._repository.get_attempt(attempt_id, version, context.institution_id)
        if attempt.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        return self._repository.evaluations(attempt_id, version, context.institution_id)


__all__ = ["PracticeEvaluationService"]
