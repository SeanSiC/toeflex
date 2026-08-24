"""Deterministic learner-state derivation for the private Reading loop."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256

from pydantic import ValidationError

from toeflex_cloud.content_library.domain import ContentVersionRef
from toeflex_cloud.content_library.repository import ContentRepository
from toeflex_cloud.identity_institution.authorization import (
    ActorContext,
    AuthorizationService,
    PrivateAction,
    PrivateResourceNotFound,
)
from toeflex_cloud.practice_evaluation.domain import Attempt, Evaluation
from toeflex_cloud.practice_evaluation.repository import (
    AuditResourceIdentity,
    BusinessAuditEvent,
    PracticeRepository,
)

from .domain import LearningSessionPlan, MasteryEstimate, ReviewPlan
from .repository import (
    LearnerStateAggregate,
    LearnerStateConflict,
    LearnerStateRecord,
    LearnerStateRepository,
)


class LearnerStateService:
    """Build and atomically persist one exact Attempt/Evaluation derivation."""

    def __init__(
        self,
        authorization: AuthorizationService,
        practice_repository: PracticeRepository,
        content_repository: ContentRepository,
        repository: LearnerStateRepository,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._authorization = authorization
        self._practice_repository = practice_repository
        self._content_repository = content_repository
        self._repository = repository
        self._clock = clock or (lambda: datetime.now(UTC))

    def _authorize(self, context: ActorContext, action: PrivateAction) -> None:
        self._authorization.authorize(
            context,
            action,
            resource_institution_id=context.institution_id,
        )

    def _same_request(
        self,
        record: LearnerStateRecord,
        context: ActorContext,
        attempt: Attempt,
        evaluation: Evaluation,
    ) -> bool:
        mastery = record.aggregate.mastery_estimate
        if not (
            record.actor_user_id == context.actor_user_id
            and record.trace_id == context.trace_id
            and record.idempotency_key == context.idempotency_key
            and mastery.learner_id == context.actor_user_id
            and mastery.institution_id == context.institution_id
            and mastery.attempt_id == attempt.attempt_id
            and mastery.attempt_version == attempt.version
            and mastery.evaluation_id == evaluation.evaluation_id
            and mastery.evaluation_version == evaluation.version
        ):
            return False
        try:
            stored_attempt = self._practice_repository.get_attempt(
                attempt.attempt_id,
                attempt.version,
                context.institution_id,
            )
            stored_evaluations = self._practice_repository.evaluations(
                attempt.attempt_id,
                attempt.version,
                context.institution_id,
            )
        except PrivateResourceNotFound:
            return False
        return stored_attempt == attempt and evaluation in stored_evaluations

    @staticmethod
    def _content_ref(attempt: Attempt) -> ContentVersionRef:
        return ContentVersionRef(
            content_version_id=attempt.content_version_id,
            version=attempt.content_version_version,
            assessment_item_id=attempt.assessment_item_id,
            assessment_item_version=attempt.assessment_item_version,
        )

    def _validate_inputs(
        self,
        context: ActorContext,
        attempt: Attempt,
        evaluation: Evaluation,
    ) -> tuple[str, int, ContentVersionRef]:
        if (
            attempt.institution_id != context.institution_id
            or attempt.learner_id != context.actor_user_id
        ):
            raise PrivateResourceNotFound
        stored_attempt = self._practice_repository.get_attempt(
            attempt.attempt_id,
            attempt.version,
            context.institution_id,
        )
        if stored_attempt != attempt:
            raise LearnerStateConflict
        stored_evaluations = self._practice_repository.evaluations(
            attempt.attempt_id,
            attempt.version,
            context.institution_id,
        )
        if evaluation not in stored_evaluations:
            raise LearnerStateConflict
        if (
            evaluation.attempt_id != attempt.attempt_id
            or evaluation.attempt_version != attempt.version
            or evaluation.assessment_item_id != attempt.assessment_item_id
            or evaluation.assessment_item_version != attempt.assessment_item_version
            or evaluation.content_version_id != attempt.content_version_id
            or evaluation.content_version_version != attempt.content_version_version
            or evaluation.response_spec_id != attempt.response_spec_id
            or evaluation.response_spec_version != attempt.response_spec_version
            or evaluation.scoring_spec_id != attempt.scoring_spec_id
            or evaluation.scoring_spec_version != attempt.scoring_spec_version
        ):
            raise LearnerStateConflict
        bundle = self._content_repository.get_bundle(
            attempt.content_version_id,
            attempt.content_version_version,
            context.institution_id,
        )
        item = bundle.assessment_item
        if (
            bundle.content_version.institution_id != context.institution_id
            or bundle.content_version.assessment_item_id != attempt.assessment_item_id
            or bundle.content_version.assessment_item_version != attempt.assessment_item_version
            or item.assessment_item_id != attempt.assessment_item_id
            or item.version != attempt.assessment_item_version
            or item.response_spec.response_spec_id != attempt.response_spec_id
            or item.response_spec.version != attempt.response_spec_version
            or item.scoring_spec.scoring_spec_id != attempt.scoring_spec_id
            or item.scoring_spec.version != attempt.scoring_spec_version
            or attempt.response not in item.response_spec.options
            or evaluation.kind != "deterministic"
            or evaluation.is_correct != (attempt.response in item.scoring_spec.answer_key)
        ):
            raise LearnerStateConflict
        objective = item.learning_objectives[0]
        return objective.learning_objective_id, objective.version, self._content_ref(attempt)

    @staticmethod
    def _stable_id(prefix: str, *parts: str) -> str:
        material = ":".join(parts)
        return f"{prefix}-" + sha256(material.encode("utf-8")).hexdigest()

    @staticmethod
    def _audit_event_id(
        context: ActorContext,
        after_identity: tuple[AuditResourceIdentity, ...],
    ) -> str:
        material = "|".join(
            (
                "derive_learner_state",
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
        aggregate: LearnerStateAggregate,
    ) -> BusinessAuditEvent:
        after_identity = (
            AuditResourceIdentity(
                "mastery_estimate",
                aggregate.mastery_estimate.mastery_estimate_id,
                aggregate.mastery_estimate.version,
            ),
            AuditResourceIdentity(
                "review_plan",
                aggregate.review_plan.review_plan_id,
                aggregate.review_plan.version,
            ),
            AuditResourceIdentity(
                "learning_session_plan",
                aggregate.next_session_plan.plan_id,
                aggregate.next_session_plan.version,
            ),
        )
        return BusinessAuditEvent(
            event_id=self._audit_event_id(context, after_identity),
            operation="derive_learner_state",
            actor_user_id=context.actor_user_id,
            institution_id=context.institution_id,
            trace_id=context.trace_id,
            idempotency_key=context.idempotency_key,
            occurred_at=self._clock(),
            before_identity=(),
            after_identity=after_identity,
        )

    def derive(
        self,
        context: ActorContext,
        attempt: Attempt,
        evaluation: Evaluation,
    ) -> LearnerStateAggregate:
        existing = self._repository.aggregate_by_idempotency(
            context.idempotency_key,
            context.institution_id,
            context.actor_user_id,
        )
        if existing is not None:
            if not self._same_request(existing, context, attempt, evaluation):
                raise LearnerStateConflict
            self._authorize(context, PrivateAction.DERIVE_LEARNER_STATE)
            return existing.aggregate

        self._authorize(context, PrivateAction.DERIVE_LEARNER_STATE)
        objective_id, objective_version, content_ref = self._validate_inputs(
            context,
            attempt,
            evaluation,
        )
        identity_parts = (
            context.institution_id,
            context.actor_user_id,
            objective_id,
            str(objective_version),
        )
        mastery_id = self._stable_id("mastery", *identity_parts)
        review_id = self._stable_id("review", *identity_parts)
        plan_id = self._stable_id("plan", *identity_parts)
        mastery_version = self._repository.next_mastery_version(
            mastery_id,
            context.institution_id,
        )
        review_version = self._repository.next_review_version(review_id, context.institution_id)
        plan_version = self._repository.next_session_plan_version(
            plan_id,
            context.institution_id,
        )
        estimate = 0.6 if evaluation.is_correct else 0.4
        try:
            mastery = MasteryEstimate(
                mastery_estimate_id=mastery_id,
                version=mastery_version,
                learner_id=context.actor_user_id,
                institution_id=context.institution_id,
                learning_objective_id=objective_id,
                learning_objective_version=objective_version,
                attempt_id=attempt.attempt_id,
                attempt_version=attempt.version,
                evaluation_id=evaluation.evaluation_id,
                evaluation_version=evaluation.version,
                estimate=estimate,
            )
            review = ReviewPlan(
                review_plan_id=review_id,
                version=review_version,
                learner_id=context.actor_user_id,
                institution_id=context.institution_id,
                mastery_estimate_id=mastery.mastery_estimate_id,
                mastery_estimate_version=mastery.version,
                content_versions=(content_ref,),
            )
            next_plan = LearningSessionPlan(
                plan_id=plan_id,
                version=plan_version,
                learner_id=context.actor_user_id,
                institution_id=context.institution_id,
                mastery_estimate_id=mastery.mastery_estimate_id,
                mastery_estimate_version=mastery.version,
                review_plan_id=review.review_plan_id,
                review_plan_version=review.version,
                content_versions=(content_ref,),
            )
        except ValidationError as exc:
            raise LearnerStateConflict from exc
        aggregate = LearnerStateAggregate(
            mastery_estimate=mastery,
            review_plan=review,
            next_session_plan=next_plan,
        )
        try:
            return self._repository.store_aggregate(
                aggregate,
                actor_user_id=context.actor_user_id,
                trace_id=context.trace_id,
                idempotency_key=context.idempotency_key,
                audit_event=self._audit_event(context, aggregate),
            )
        except LearnerStateConflict:
            retry = self._repository.aggregate_by_idempotency(
                context.idempotency_key,
                context.institution_id,
                context.actor_user_id,
            )
            if retry is not None and self._same_request(retry, context, attempt, evaluation):
                return retry.aggregate
            raise

    def get_aggregate(
        self,
        context: ActorContext,
        mastery_estimate_id: str,
        version: int,
    ) -> LearnerStateAggregate:
        self._authorize(context, PrivateAction.READ)
        aggregate = self._repository.get_aggregate(
            mastery_estimate_id,
            version,
            context.institution_id,
        )
        if aggregate.mastery_estimate.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        return aggregate

    def get_mastery(
        self,
        context: ActorContext,
        mastery_estimate_id: str,
        version: int,
    ) -> MasteryEstimate:
        return self.get_aggregate(context, mastery_estimate_id, version).mastery_estimate

    def get_review_plan(
        self,
        context: ActorContext,
        review_plan_id: str,
        version: int,
    ) -> ReviewPlan:
        self._authorize(context, PrivateAction.READ)
        review = self._repository.get_review_plan(
            review_plan_id,
            version,
            context.institution_id,
        )
        if review.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        return review

    def get_session_plan(
        self,
        context: ActorContext,
        plan_id: str,
        version: int,
    ) -> LearningSessionPlan:
        self._authorize(context, PrivateAction.READ)
        plan = self._repository.get_session_plan(
            plan_id,
            version,
            context.institution_id,
        )
        if plan.learner_id != context.actor_user_id:
            raise PrivateResourceNotFound
        return plan


__all__ = ["LearnerStateService"]
