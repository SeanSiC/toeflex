"""Persist review-only corpus-derived Blueprints and Coverage Reports."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0012"
down_revision: str | Sequence[str] | None = "20260824_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create immutable Blueprint, report, section, and ranking tables."""

    op.create_table(
        "corpus_blueprints",
        sa.Column("blueprint_id", sa.String(length=128), nullable=False),
        sa.Column("schema_version", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("canonical_version", sa.String(length=128), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("policy_version", sa.String(length=128), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("scope_kind", sa.String(length=64), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=True),
        sa.Column("source_digest", sa.String(length=64), nullable=False),
        sa.Column("accepted_decision_ids_json", sa.Text(), nullable=False),
        sa.Column("ranked_cluster_count", sa.Integer(), nullable=False),
        sa.Column("unassigned_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("upstream_blocker_count", sa.Integer(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("review_required", sa.Boolean(), nullable=False),
        sa.Column("published", sa.Boolean(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "scope_kind IN ('public', 'institution_private')",
            name="ck_corpus_blueprints_scope_kind",
        ),
        sa.CheckConstraint(
            "ranked_cluster_count >= 0 AND unassigned_occurrence_count >= 0 "
            "AND upstream_blocker_count >= 0",
            name="ck_corpus_blueprints_counts",
        ),
        sa.CheckConstraint("review_required = 1", name="ck_corpus_blueprints_review_required"),
        sa.CheckConstraint("published = 0", name="ck_corpus_blueprints_unpublished"),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_corpus_blueprints_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("blueprint_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "clustering_version",
            "policy_version",
            "scope",
            "source_digest",
            name="uq_corpus_blueprints_identity",
        ),
    )
    op.create_index(
        "ix_corpus_blueprints_snapshot",
        "corpus_blueprints",
        ["snapshot_id", "clustering_version", "policy_version", "blueprint_id"],
    )

    op.create_table(
        "coverage_reports",
        sa.Column("report_id", sa.String(length=128), nullable=False),
        sa.Column("blueprint_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("canonical_version", sa.String(length=128), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("policy_version", sa.String(length=128), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("source_digest", sa.String(length=64), nullable=False),
        sa.Column("unassigned_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("upstream_blocker_count", sa.Integer(), nullable=False),
        sa.Column("blocker_codes_json", sa.Text(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("planned", sa.Boolean(), nullable=False),
        sa.Column("publication_ready", sa.Boolean(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "unassigned_occurrence_count >= 0 AND upstream_blocker_count >= 0",
            name="ck_coverage_reports_counts",
        ),
        sa.CheckConstraint("planned = 1", name="ck_coverage_reports_planned"),
        sa.CheckConstraint(
            "publication_ready = 0", name="ck_coverage_reports_not_publication_ready"
        ),
        sa.ForeignKeyConstraint(
            ["blueprint_id"],
            ["corpus_blueprints.blueprint_id"],
            name="fk_coverage_reports_blueprint",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_coverage_reports_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("report_id"),
        sa.UniqueConstraint("blueprint_id", name="uq_coverage_reports_blueprint"),
    )
    op.create_index(
        "ix_coverage_reports_snapshot",
        "coverage_reports",
        ["snapshot_id", "clustering_version", "policy_version", "report_id"],
    )

    op.create_table(
        "blueprint_sections",
        sa.Column("blueprint_id", sa.String(length=128), nullable=False),
        sa.Column("report_id", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("valid_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("unresolved_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("denominator", sa.Integer(), nullable=False),
        sa.Column("planned_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("planned_coverage", sa.Float(), nullable=False),
        sa.Column("publication_ready_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("publication_ready_coverage", sa.Float(), nullable=False),
        sa.Column("required_coverage", sa.Float(), nullable=False),
        sa.Column("selected_cluster_ids_json", sa.Text(), nullable=False),
        sa.Column("blocker_codes_json", sa.Text(), nullable=False),
        sa.Column("coverage_met", sa.Boolean(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_blueprint_sections_section",
        ),
        sa.CheckConstraint(
            "valid_occurrence_count >= 0 AND unresolved_occurrence_count >= 0 "
            "AND denominator >= 0 AND planned_occurrence_count >= 0 "
            "AND publication_ready_occurrence_count >= 0",
            name="ck_blueprint_sections_counts",
        ),
        sa.CheckConstraint(
            "planned_coverage >= 0.0 AND planned_coverage <= 1.0 "
            "AND publication_ready_coverage >= 0.0 AND publication_ready_coverage <= 1.0 "
            "AND required_coverage >= 0.0 AND required_coverage <= 1.0",
            name="ck_blueprint_sections_coverage",
        ),
        sa.ForeignKeyConstraint(
            ["blueprint_id"],
            ["corpus_blueprints.blueprint_id"],
            name="fk_blueprint_sections_blueprint",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["coverage_reports.report_id"],
            name="fk_blueprint_sections_report",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("blueprint_id", "section"),
    )
    op.create_index(
        "ix_blueprint_sections_report",
        "blueprint_sections",
        ["report_id", "section"],
    )

    op.create_table(
        "blueprint_ranked_clusters",
        sa.Column("blueprint_id", sa.String(length=128), nullable=False),
        sa.Column("cluster_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("policy_version", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("frequency", sa.Integer(), nullable=False),
        sa.Column("selected", sa.Boolean(), nullable=False),
        sa.Column("member_occurrence_ids_json", sa.Text(), nullable=False),
        sa.Column("member_source_paths_json", sa.Text(), nullable=False),
        sa.Column("member_source_sha256s_json", sa.Text(), nullable=False),
        sa.Column("accepted_decision_id", sa.String(length=128), nullable=False),
        sa.Column("accepted_decision_evidence_digest", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_blueprint_ranked_clusters_section",
        ),
        sa.CheckConstraint(
            "rank >= 1 AND frequency > 0", name="ck_blueprint_ranked_clusters_counts"
        ),
        sa.ForeignKeyConstraint(
            ["blueprint_id"],
            ["corpus_blueprints.blueprint_id"],
            name="fk_blueprint_ranked_clusters_blueprint",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["question_clusters.cluster_id"],
            name="fk_blueprint_ranked_clusters_cluster",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_blueprint_ranked_clusters_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("blueprint_id", "cluster_id"),
        sa.UniqueConstraint(
            "blueprint_id",
            "section",
            "rank",
            name="uq_blueprint_ranked_clusters_rank",
        ),
    )
    op.create_index(
        "ix_blueprint_ranked_clusters_section",
        "blueprint_ranked_clusters",
        ["blueprint_id", "section", "rank", "cluster_id"],
    )


def downgrade() -> None:
    """Drop Blueprint tables in dependency order."""

    op.drop_index(
        "ix_blueprint_ranked_clusters_section",
        table_name="blueprint_ranked_clusters",
    )
    op.drop_table("blueprint_ranked_clusters")
    op.drop_index("ix_blueprint_sections_report", table_name="blueprint_sections")
    op.drop_table("blueprint_sections")
    op.drop_index("ix_coverage_reports_snapshot", table_name="coverage_reports")
    op.drop_table("coverage_reports")
    op.drop_index("ix_corpus_blueprints_snapshot", table_name="corpus_blueprints")
    op.drop_table("corpus_blueprints")
