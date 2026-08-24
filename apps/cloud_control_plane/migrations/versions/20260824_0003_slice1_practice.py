"""Create the authoritative Slice-1 practice and evaluation schema."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0003"
down_revision: str | Sequence[str] | None = "20260824_0002"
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
        "learning_sessions",
        sa.Column("session_id", _IDENTITY, nullable=False),
        sa.Column("version", _VERSION, nullable=False),
        sa.Column("learner_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("plan_id", _IDENTITY, nullable=False),
        sa.Column("plan_version", _VERSION, nullable=False),
        sa.Column("content_versions_json", sa.Text(), nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_learning_sessions_positive_version"),
        sa.CheckConstraint("plan_version > 0", name="ck_learning_sessions_positive_plan_version"),
        sa.PrimaryKeyConstraint("session_id", "version"),
        sa.UniqueConstraint(
            "session_id",
            "version",
            "institution_id",
            name="uq_learning_sessions_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_learning_sessions_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_learning_sessions_institution",
        "learning_sessions",
        ["institution_id", "session_id", "version"],
    )

    op.create_table(
        "practice_attempts",
        sa.Column("attempt_id", _IDENTITY, nullable=False),
        sa.Column("version", _VERSION, nullable=False),
        sa.Column("learner_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("session_id", _IDENTITY, nullable=False),
        sa.Column("session_version", _VERSION, nullable=False),
        sa.Column("assessment_item_id", _IDENTITY, nullable=False),
        sa.Column("assessment_item_version", _VERSION, nullable=False),
        sa.Column("response_spec_id", _IDENTITY, nullable=False),
        sa.Column("response_spec_version", _VERSION, nullable=False),
        sa.Column("scoring_spec_id", _IDENTITY, nullable=False),
        sa.Column("scoring_spec_version", _VERSION, nullable=False),
        sa.Column("content_version_id", _IDENTITY, nullable=False),
        sa.Column("content_version_version", _VERSION, nullable=False),
        sa.Column("response", sa.Text(), nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_practice_attempts_positive_version"),
        sa.CheckConstraint(
            "session_version > 0",
            name="ck_practice_attempts_positive_session_version",
        ),
        sa.CheckConstraint(
            "assessment_item_version > 0",
            name="ck_practice_attempts_positive_item_version",
        ),
        sa.CheckConstraint(
            "response_spec_version > 0",
            name="ck_practice_attempts_positive_response_version",
        ),
        sa.CheckConstraint(
            "scoring_spec_version > 0",
            name="ck_practice_attempts_positive_scoring_version",
        ),
        sa.CheckConstraint(
            "content_version_version > 0",
            name="ck_practice_attempts_positive_content_version",
        ),
        sa.ForeignKeyConstraint(
            ["session_id", "session_version", "institution_id"],
            [
                "learning_sessions.session_id",
                "learning_sessions.version",
                "learning_sessions.institution_id",
            ],
            name="fk_practice_attempts_session",
        ),
        sa.ForeignKeyConstraint(
            ["content_version_id", "content_version_version", "institution_id"],
            [
                "content_versions.content_version_id",
                "content_versions.version",
                "content_versions.institution_id",
            ],
            name="fk_practice_attempts_content",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_item_id", "assessment_item_version", "institution_id"],
            [
                "assessment_items.assessment_item_id",
                "assessment_items.version",
                "assessment_items.institution_id",
            ],
            name="fk_practice_attempts_item",
        ),
        sa.PrimaryKeyConstraint("attempt_id", "version"),
        sa.UniqueConstraint(
            "attempt_id",
            "version",
            "institution_id",
            name="uq_practice_attempts_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_practice_attempts_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_practice_attempts_institution",
        "practice_attempts",
        ["institution_id", "attempt_id", "version"],
    )
    op.create_index(
        "ix_practice_attempts_session",
        "practice_attempts",
        ["session_id", "session_version", "institution_id"],
    )

    op.create_table(
        "practice_evaluations",
        sa.Column("evaluation_id", _IDENTITY, nullable=False),
        sa.Column("version", _VERSION, nullable=False),
        sa.Column("learner_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("attempt_id", _IDENTITY, nullable=False),
        sa.Column("attempt_version", _VERSION, nullable=False),
        sa.Column("assessment_item_id", _IDENTITY, nullable=False),
        sa.Column("assessment_item_version", _VERSION, nullable=False),
        sa.Column("response_spec_id", _IDENTITY, nullable=False),
        sa.Column("response_spec_version", _VERSION, nullable=False),
        sa.Column("content_version_id", _IDENTITY, nullable=False),
        sa.Column("content_version_version", _VERSION, nullable=False),
        sa.Column("scoring_spec_id", _IDENTITY, nullable=False),
        sa.Column("scoring_spec_version", _VERSION, nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_practice_evaluations_positive_version"),
        sa.CheckConstraint(
            "attempt_version > 0",
            name="ck_practice_evaluations_positive_attempt_version",
        ),
        sa.CheckConstraint(
            "assessment_item_version > 0",
            name="ck_practice_evaluations_positive_item_version",
        ),
        sa.CheckConstraint(
            "response_spec_version > 0",
            name="ck_practice_evaluations_positive_response_version",
        ),
        sa.CheckConstraint(
            "content_version_version > 0",
            name="ck_practice_evaluations_positive_content_version",
        ),
        sa.CheckConstraint(
            "scoring_spec_version > 0",
            name="ck_practice_evaluations_positive_scoring_version",
        ),
        sa.CheckConstraint("kind = 'deterministic'", name="ck_practice_evaluations_kind"),
        sa.ForeignKeyConstraint(
            ["attempt_id", "attempt_version", "institution_id"],
            [
                "practice_attempts.attempt_id",
                "practice_attempts.version",
                "practice_attempts.institution_id",
            ],
            name="fk_practice_evaluations_attempt",
        ),
        sa.ForeignKeyConstraint(
            ["content_version_id", "content_version_version", "institution_id"],
            [
                "content_versions.content_version_id",
                "content_versions.version",
                "content_versions.institution_id",
            ],
            name="fk_practice_evaluations_content",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_item_id", "assessment_item_version", "institution_id"],
            [
                "assessment_items.assessment_item_id",
                "assessment_items.version",
                "assessment_items.institution_id",
            ],
            name="fk_practice_evaluations_item",
        ),
        sa.PrimaryKeyConstraint("evaluation_id", "version"),
        sa.UniqueConstraint(
            "evaluation_id",
            "version",
            "institution_id",
            name="uq_practice_evaluations_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_practice_evaluations_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_practice_evaluations_institution",
        "practice_evaluations",
        ["institution_id", "evaluation_id", "version"],
    )
    op.create_index(
        "ix_practice_evaluations_attempt",
        "practice_evaluations",
        ["attempt_id", "attempt_version", "institution_id", "version"],
    )

    op.create_table(
        "slice1_audit_events",
        sa.Column("event_order", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", _IDENTITY, nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", _IDENTITY, nullable=False),
        sa.Column("institution_id", _INSTITUTION, nullable=False),
        sa.Column("trace_id", _TRACE, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("occurred_at", _OCCURRED_AT, nullable=False),
        sa.Column("before_identity_json", sa.Text(), nullable=False),
        sa.Column("after_identity_json", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "operation IN ('start_session', 'submit_attempt', 'evaluate_attempt', "
            "'derive_learner_state')",
            name="ck_slice1_audit_events_operation",
        ),
        sa.PrimaryKeyConstraint("event_order"),
        sa.UniqueConstraint("event_id", name="uq_slice1_audit_events_event_id"),
        sa.UniqueConstraint(
            "institution_id",
            "actor_user_id",
            "idempotency_key",
            name="uq_slice1_audit_events_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_slice1_audit_events_institution_order",
        "slice1_audit_events",
        ["institution_id", "event_order"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_slice1_audit_events_institution_order",
        table_name="slice1_audit_events",
    )
    op.drop_table("slice1_audit_events")
    op.drop_index("ix_practice_evaluations_attempt", table_name="practice_evaluations")
    op.drop_index("ix_practice_evaluations_institution", table_name="practice_evaluations")
    op.drop_table("practice_evaluations")
    op.drop_index("ix_practice_attempts_session", table_name="practice_attempts")
    op.drop_index("ix_practice_attempts_institution", table_name="practice_attempts")
    op.drop_table("practice_attempts")
    op.drop_index("ix_learning_sessions_institution", table_name="learning_sessions")
    op.drop_table("learning_sessions")
