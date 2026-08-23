"""Create foundation schema metadata and transactional projection outbox."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "schema_metadata",
        sa.Column("key", sa.String(length=100), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "projection_outbox",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("topic", sa.String(length=160), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False, unique=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_projection_outbox_unpublished",
        "projection_outbox",
        ["published_at", "occurred_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_projection_outbox_unpublished", table_name="projection_outbox")
    op.drop_table("projection_outbox")
    op.drop_table("schema_metadata")
