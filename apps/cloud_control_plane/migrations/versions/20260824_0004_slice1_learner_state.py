"""Create the authoritative Slice-1 learner-state derivation schema."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0004"
down_revision: str | Sequence[str] | None = "20260824_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_IDENTITY = sa.String(length=128)
_VERSION = sa.Integer()
_INSTITUTION = sa.String(length=128)
_TRACE = sa.String(length=128)
_IDEMPOTENCY = sa.String(length=160)
_OCCURRED_AT = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "mastery_estimates",
        sa.Column("mastery_estimate_id", _IDENTITY, nullable=False),
        sa.Column("version", _VERSION, nullable=False),
        sa.Column("learner_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("learning_objective_id", _IDENTITY, nullable=False),
        sa.Column("learning_objective_version", _VERSION, nullable=False),
        sa.Column("attempt_id", _IDENTITY, nullable=False),
        sa.Column("attempt_version", _VERSION, nullable=False),
        sa.Column("evaluation_id", _IDENTITY, nullable=False),
        sa.Column("evaluation_version", _VERSION, nullable=False),
        sa.Column("estimate", sa.Float(), nullable=False),
        sa.Column("review_plan_id", _IDENTITY, nullable=False),
        sa.Column("review_plan_version", _VERSION, nullable=False),
        sa.Column("session_plan_id", _IDENTITY, nullable=False),
        sa.Column("session_plan_version", _VERSION, nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_mastery_estimates_positive_version"),
        sa.CheckConstraint(
            "learning_objective_version > 0",
            name="ck_mastery_estimates_positive_objective_version",
        ),
        sa.CheckConstraint(
            "attempt_version > 0",
            name="ck_mastery_estimates_positive_attempt_version",
        ),
        sa.CheckConstraint(
            "evaluation_version > 0",
            name="ck_mastery_estimates_positive_evaluation_version",
        ),
        sa.CheckConstraint(
            "review_plan_version > 0",
            name="ck_mastery_estimates_positive_review_version",
        ),
        sa.CheckConstraint(
            "session_plan_version > 0",
            name="ck_mastery_estimates_positive_session_plan_version",
        ),
        sa.CheckConstraint("estimate >= 0 AND estimate <= 1", name="ck_mastery_estimates_range"),
        sa.ForeignKeyConstraint(
            ["attempt_id", "attempt_version", "institution_id"],
            [
                "practice_attempts.attempt_id",
                "practice_attempts.version",
                "practice_attempts.institution_id",
            ],
            name="fk_mastery_estimates_attempt",
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_id", "evaluation_version", "institution_id"],
            [
                "practice_evaluations.evaluation_id",
                "practice_evaluations.version",
                "practice_evaluations.institution_id",
            ],
            name="fk_mastery_estimates_evaluation",
        ),
        sa.PrimaryKeyConstraint("mastery_estimate_id", "version"),
        sa.UniqueConstraint(
            "mastery_estimate_id",
            "version",
            "institution_id",
            name="uq_mastery_estimates_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_mastery_estimates_scoped_idempotency",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "learner_id",
            "learning_objective_id",
            "learning_objective_version",
            "evaluation_id",
            "evaluation_version",
            name="uq_mastery_estimates_evaluation_application",
        ),
    )
    op.create_index(
        "ix_mastery_estimates_institution",
        "mastery_estimates",
        ["institution_id", "mastery_estimate_id", "version"],
    )

    op.create_table(
        "review_plans",
        sa.Column("review_plan_id", _IDENTITY, nullable=False),
        sa.Column("version", _VERSION, nullable=False),
        sa.Column("learner_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("mastery_estimate_id", _IDENTITY, nullable=False),
        sa.Column("mastery_estimate_version", _VERSION, nullable=False),
        sa.Column("content_versions_json", sa.Text(), nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_review_plans_positive_version"),
        sa.CheckConstraint(
            "mastery_estimate_version > 0",
            name="ck_review_plans_positive_mastery_version",
        ),
        sa.ForeignKeyConstraint(
            ["mastery_estimate_id", "mastery_estimate_version", "institution_id"],
            [
                "mastery_estimates.mastery_estimate_id",
                "mastery_estimates.version",
                "mastery_estimates.institution_id",
            ],
            name="fk_review_plans_mastery",
        ),
        sa.PrimaryKeyConstraint("review_plan_id", "version"),
        sa.UniqueConstraint(
            "review_plan_id",
            "version",
            "institution_id",
            name="uq_review_plans_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_review_plans_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_review_plans_institution",
        "review_plans",
        ["institution_id", "review_plan_id", "version"],
    )

    op.create_table(
        "learning_session_plans",
        sa.Column("plan_id", _IDENTITY, nullable=False),
        sa.Column("version", _VERSION, nullable=False),
        sa.Column("learner_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("mastery_estimate_id", _IDENTITY, nullable=False),
        sa.Column("mastery_estimate_version", _VERSION, nullable=False),
        sa.Column("review_plan_id", _IDENTITY, nullable=False),
        sa.Column("review_plan_version", _VERSION, nullable=False),
        sa.Column("content_versions_json", sa.Text(), nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_learning_session_plans_positive_version"),
        sa.CheckConstraint(
            "mastery_estimate_version > 0",
            name="ck_learning_session_plans_positive_mastery_version",
        ),
        sa.CheckConstraint(
            "review_plan_version > 0",
            name="ck_learning_session_plans_positive_review_version",
        ),
        sa.ForeignKeyConstraint(
            ["mastery_estimate_id", "mastery_estimate_version", "institution_id"],
            [
                "mastery_estimates.mastery_estimate_id",
                "mastery_estimates.version",
                "mastery_estimates.institution_id",
            ],
            name="fk_learning_session_plans_mastery",
        ),
        sa.ForeignKeyConstraint(
            ["review_plan_id", "review_plan_version", "institution_id"],
            ["review_plans.review_plan_id", "review_plans.version", "review_plans.institution_id"],
            name="fk_learning_session_plans_review",
        ),
        sa.PrimaryKeyConstraint("plan_id", "version"),
        sa.UniqueConstraint(
            "plan_id",
            "version",
            "institution_id",
            name="uq_learning_session_plans_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_learning_session_plans_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_learning_session_plans_institution",
        "learning_session_plans",
        ["institution_id", "plan_id", "version"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_learning_session_plans_institution",
        table_name="learning_session_plans",
    )
    op.drop_table("learning_session_plans")
    op.drop_index("ix_review_plans_institution", table_name="review_plans")
    op.drop_table("review_plans")
    op.drop_index("ix_mastery_estimates_institution", table_name="mastery_estimates")
    op.drop_table("mastery_estimates")
