"""Persist immutable Slice-3 Corpus Snapshots and complete inventories."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0007"
down_revision: str | Sequence[str] | None = "20260824_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "corpus_snapshots",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.String(length=128), nullable=False),
        sa.Column("policy_version", sa.String(length=128), nullable=False),
        sa.Column("source_root_label", sa.String(length=512), nullable=False),
        sa.Column("inventory_json", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("snapshot_id"),
    )

    op.create_table(
        "corpus_snapshot_packages",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_corpus_snapshot_packages_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "source_package_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "relative_path",
            name="uq_corpus_snapshot_packages_path",
        ),
    )
    op.create_index(
        "ix_corpus_snapshot_packages_path",
        "corpus_snapshot_packages",
        ["snapshot_id", "relative_path"],
    )

    op.create_table(
        "corpus_snapshot_assets",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("media_type", sa.String(length=160), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("size_bytes >= 0", name="ck_corpus_snapshot_assets_size"),
        sa.CheckConstraint(
            "status IN ('eligible', 'rejected', 'unsupported')",
            name="ck_corpus_snapshot_assets_status",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_corpus_snapshot_assets_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "source_package_id"],
            ["corpus_snapshot_packages.snapshot_id", "corpus_snapshot_packages.source_package_id"],
            name="fk_corpus_snapshot_assets_package",
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "relative_path"),
    )
    op.create_index(
        "ix_corpus_snapshot_assets_package",
        "corpus_snapshot_assets",
        ["snapshot_id", "source_package_id", "relative_path"],
    )
    op.create_index(
        "ix_corpus_snapshot_assets_status",
        "corpus_snapshot_assets",
        ["snapshot_id", "status", "media_type"],
    )

    op.create_table(
        "corpus_snapshot_findings",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("finding_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("message", sa.String(length=512), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'blocking')",
            name="ck_corpus_snapshot_findings_severity",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_corpus_snapshot_findings_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_corpus_snapshot_findings_asset",
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "finding_id"),
    )
    op.create_index(
        "ix_corpus_snapshot_findings_path",
        "corpus_snapshot_findings",
        ["snapshot_id", "relative_path", "finding_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_corpus_snapshot_findings_path",
        table_name="corpus_snapshot_findings",
    )
    op.drop_table("corpus_snapshot_findings")
    op.drop_index(
        "ix_corpus_snapshot_assets_status",
        table_name="corpus_snapshot_assets",
    )
    op.drop_index(
        "ix_corpus_snapshot_assets_package",
        table_name="corpus_snapshot_assets",
    )
    op.drop_table("corpus_snapshot_assets")
    op.drop_index(
        "ix_corpus_snapshot_packages_path",
        table_name="corpus_snapshot_packages",
    )
    op.drop_table("corpus_snapshot_packages")
    op.drop_table("corpus_snapshots")
