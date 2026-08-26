"""Persist unpublished Slice-3 broad-discovery results and evidence."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0009"
down_revision: str | Sequence[str] | None = "20260824_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create deterministic discovery runs without publication tables."""

    op.create_table(
        "discovery_runs",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_version", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("eligible_asset_count", sa.Integer(), nullable=False),
        sa.Column("processed_asset_count", sa.Integer(), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("finding_count", sa.Integer(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('complete', 'partial', 'failed')",
            name="ck_discovery_runs_status",
        ),
        sa.CheckConstraint(
            "eligible_asset_count >= 0 AND processed_asset_count >= 0",
            name="ck_discovery_runs_counts",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_discovery_runs_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "run_id",
            name="uq_discovery_runs_snapshot_identity",
        ),
    )
    op.create_index(
        "ix_discovery_runs_snapshot",
        "discovery_runs",
        ["snapshot_id", "run_id"],
    )

    op.create_table(
        "discovery_asset_results",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("media_type", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("assigned_section", sa.String(length=32), nullable=True),
        sa.Column("assignment_status", sa.String(length=32), nullable=False),
        sa.Column("assignment_confidence", sa.String(length=32), nullable=True),
        sa.Column("coarse_text_sha256", sa.String(length=64), nullable=True),
        sa.Column("coarse_text_char_count", sa.Integer(), nullable=False),
        sa.Column("coarse_text_excerpt", sa.Text(), nullable=True),
        sa.Column("media_metadata_json", sa.Text(), nullable=False),
        sa.Column("boundaries_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('completed', 'degraded', 'unresolved', 'failed')",
            name="ck_discovery_asset_results_status",
        ),
        sa.CheckConstraint(
            "assignment_status IN ('proposed', 'unassigned', 'conflicting')",
            name="ck_discovery_asset_results_assignment",
        ),
        sa.CheckConstraint(
            "assigned_section IS NULL OR assigned_section IN "
            "('reading', 'listening', 'speaking', 'writing')",
            name="ck_discovery_asset_results_section",
        ),
        sa.CheckConstraint(
            "assignment_confidence IS NULL OR assignment_confidence IN ('high', 'medium', 'low')",
            name="ck_discovery_asset_results_confidence",
        ),
        sa.CheckConstraint(
            "coarse_text_char_count >= 0",
            name="ck_discovery_asset_results_text_count",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["discovery_runs.run_id"],
            name="fk_discovery_asset_results_run",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_discovery_asset_results_asset",
        ),
        sa.PrimaryKeyConstraint("run_id", "relative_path"),
    )
    op.create_index(
        "ix_discovery_asset_results_snapshot_status",
        "discovery_asset_results",
        ["snapshot_id", "status", "relative_path"],
    )

    op.create_table(
        "discovery_findings",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("finding_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("message", sa.String(length=4096), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'blocking')",
            name="ck_discovery_findings_severity",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["discovery_runs.run_id"],
            name="fk_discovery_findings_run",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_discovery_findings_asset",
        ),
        sa.PrimaryKeyConstraint("run_id", "finding_id"),
    )
    op.create_index(
        "ix_discovery_findings_path",
        "discovery_findings",
        ["snapshot_id", "relative_path", "finding_id"],
    )

    op.create_table(
        "discovery_evidence",
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["discovery_runs.run_id"],
            name="fk_discovery_evidence_run",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_discovery_evidence_asset",
        ),
        sa.PrimaryKeyConstraint("run_id", "evidence_id"),
    )
    op.create_index(
        "ix_discovery_evidence_path",
        "discovery_evidence",
        ["snapshot_id", "relative_path", "evidence_id"],
    )


def downgrade() -> None:
    """Drop discovery rows in dependency order."""

    op.drop_index("ix_discovery_evidence_path", table_name="discovery_evidence")
    op.drop_table("discovery_evidence")
    op.drop_index("ix_discovery_findings_path", table_name="discovery_findings")
    op.drop_table("discovery_findings")
    op.drop_index(
        "ix_discovery_asset_results_snapshot_status",
        table_name="discovery_asset_results",
    )
    op.drop_table("discovery_asset_results")
    op.drop_index("ix_discovery_runs_snapshot", table_name="discovery_runs")
    op.drop_table("discovery_runs")
