"""Attach Processing Node manifests to reviewable Structured Drafts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0006"
down_revision: str | Sequence[str] | None = "20260824_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "structuring_result_drafts",
        sa.Column("result_id", sa.String(length=128), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("job_id", sa.String(length=128), nullable=False),
        sa.Column("attempt_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_version", sa.Integer(), nullable=False),
        sa.Column("structured_draft_id", sa.String(length=128), nullable=False),
        sa.Column("structured_draft_version", sa.Integer(), nullable=False),
        sa.Column("structured_artifact_id", sa.String(length=128), nullable=False),
        sa.Column("structured_artifact_sha256", sa.String(length=64), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("accepted_by_user_id", sa.String(length=128), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "source_package_version > 0",
            name="ck_structuring_result_drafts_package_version",
        ),
        sa.CheckConstraint(
            "structured_draft_version > 0",
            name="ck_structuring_result_drafts_draft_version",
        ),
        sa.ForeignKeyConstraint(
            ["source_package_id", "source_package_version", "institution_id"],
            [
                "source_packages.source_package_id",
                "source_packages.version",
                "source_packages.institution_id",
            ],
            name="fk_structuring_result_drafts_package",
        ),
        sa.ForeignKeyConstraint(
            ["structured_draft_id", "structured_draft_version", "institution_id"],
            [
                "structured_drafts.structured_draft_id",
                "structured_drafts.version",
                "structured_drafts.institution_id",
            ],
            name="fk_structuring_result_drafts_draft",
        ),
        sa.PrimaryKeyConstraint("result_id"),
        sa.UniqueConstraint(
            "result_id",
            "institution_id",
            name="uq_structuring_result_drafts_scoped_identity",
        ),
        sa.UniqueConstraint(
            "institution_id",
            "idempotency_key",
            name="uq_structuring_result_drafts_scoped_idempotency",
        ),
    )
    op.create_index(
        "ix_structuring_result_drafts_review",
        "structuring_result_drafts",
        ["institution_id", "accepted_at", "result_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_structuring_result_drafts_review",
        table_name="structuring_result_drafts",
    )
    op.drop_table("structuring_result_drafts")
