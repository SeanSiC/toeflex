"""Create persistent Slice 2 Processing Node and job orchestration tables."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0005"
down_revision: str | Sequence[str] | None = "20260824_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER = sa.String(length=128)
_INSTITUTION = sa.String(length=128)
_IDEMPOTENCY = sa.String(length=160)
_STATE = sa.String(length=32)
_TIMESTAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "processing_nodes",
        sa.Column("node_id", _IDENTIFIER, nullable=False),
        sa.Column("profile_id", _IDENTIFIER, nullable=False),
        sa.Column("profile_version", _IDENTIFIER, nullable=False),
        sa.Column("state", _STATE, nullable=False),
        sa.Column("registered_at", _TIMESTAMP, nullable=False),
        sa.Column("last_seen_at", _TIMESTAMP, nullable=False),
        sa.Column("profile_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "state IN ('active', 'revoked')",
            name="ck_processing_nodes_state",
        ),
        sa.PrimaryKeyConstraint("node_id"),
    )
    op.create_index(
        "ix_processing_nodes_capability",
        "processing_nodes",
        ["state", "profile_id", "profile_version"],
    )

    op.create_table(
        "structuring_jobs",
        sa.Column("job_id", _IDENTIFIER, nullable=False),
        sa.Column("institution_scope_id", _INSTITUTION, nullable=False),
        sa.Column("source_package_id", _IDENTIFIER, nullable=False),
        sa.Column("idempotency_key", _IDEMPOTENCY, nullable=False),
        sa.Column("state", _STATE, nullable=False),
        sa.Column("current_attempt_number", sa.Integer(), nullable=False),
        sa.Column("request_json", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("failure_json", sa.Text(), nullable=True),
        sa.Column("created_at", _TIMESTAMP, nullable=False),
        sa.Column("updated_at", _TIMESTAMP, nullable=False),
        sa.CheckConstraint(
            "state IN ('queued', 'leased', 'running', 'retry_wait', "
            "'succeeded', 'failed', 'cancelled')",
            name="ck_structuring_jobs_state",
        ),
        sa.CheckConstraint(
            "current_attempt_number >= 0",
            name="ck_structuring_jobs_attempt_number",
        ),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint(
            "job_id",
            "institution_scope_id",
            name="uq_structuring_jobs_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_scope_id",
            "idempotency_key",
            name="uq_structuring_jobs_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_structuring_jobs_queue",
        "structuring_jobs",
        ["state", "created_at", "job_id"],
    )
    op.create_index(
        "ix_structuring_jobs_institution",
        "structuring_jobs",
        ["institution_scope_id", "job_id", "state"],
    )

    op.create_table(
        "structuring_attempts",
        sa.Column("attempt_id", _IDENTIFIER, nullable=False),
        sa.Column("job_id", _IDENTIFIER, nullable=False),
        sa.Column("institution_scope_id", _INSTITUTION, nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("node_id", _IDENTIFIER, nullable=False),
        sa.Column("state", _STATE, nullable=False),
        sa.Column("lease_id", _IDENTIFIER, nullable=False),
        sa.Column("lease_deadline", _TIMESTAMP, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("attempt_number > 0", name="ck_structuring_attempts_number"),
        sa.CheckConstraint(
            "state IN ('leased', 'running', 'succeeded', 'failed', 'expired', 'cancelled')",
            name="ck_structuring_attempts_state",
        ),
        sa.ForeignKeyConstraint(
            ["job_id", "institution_scope_id"],
            ["structuring_jobs.job_id", "structuring_jobs.institution_scope_id"],
            name="fk_structuring_attempts_job",
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["processing_nodes.node_id"],
            name="fk_structuring_attempts_node",
        ),
        sa.PrimaryKeyConstraint("attempt_id"),
        sa.UniqueConstraint(
            "job_id",
            "attempt_number",
            name="uq_structuring_attempts_job_number",
        ),
        sa.UniqueConstraint("lease_id", name="uq_structuring_attempts_lease"),
    )
    op.create_index(
        "ix_structuring_attempts_deadline",
        "structuring_attempts",
        ["state", "lease_deadline", "job_id"],
    )

    op.create_table(
        "structuring_job_events",
        sa.Column("event_id", _IDENTIFIER, nullable=False),
        sa.Column("job_id", _IDENTIFIER, nullable=False),
        sa.Column("institution_scope_id", _INSTITUTION, nullable=False),
        sa.Column("attempt_id", _IDENTIFIER, nullable=True),
        sa.Column("event_type", _STATE, nullable=False),
        sa.Column("state", _STATE, nullable=False),
        sa.Column("trace_id", _IDENTIFIER, nullable=False),
        sa.Column("occurred_at", _TIMESTAMP, nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id", "institution_scope_id"],
            ["structuring_jobs.job_id", "structuring_jobs.institution_scope_id"],
            name="fk_structuring_job_events_job",
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["structuring_attempts.attempt_id"],
            name="fk_structuring_job_events_attempt",
        ),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_structuring_job_events_scoped_history",
        "structuring_job_events",
        ["institution_scope_id", "job_id", "occurred_at", "event_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_structuring_job_events_scoped_history",
        table_name="structuring_job_events",
    )
    op.drop_table("structuring_job_events")
    op.drop_index(
        "ix_structuring_attempts_deadline",
        table_name="structuring_attempts",
    )
    op.drop_table("structuring_attempts")
    op.drop_index("ix_structuring_jobs_institution", table_name="structuring_jobs")
    op.drop_index("ix_structuring_jobs_queue", table_name="structuring_jobs")
    op.drop_table("structuring_jobs")
    op.drop_index("ix_processing_nodes_capability", table_name="processing_nodes")
    op.drop_table("processing_nodes")
