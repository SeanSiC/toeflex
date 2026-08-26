"""Persist review-only Question Cluster candidates and accepted memberships."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0011"
down_revision: str | Sequence[str] | None = "20260824_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create deterministic proposal and audited membership tables."""

    op.create_table(
        "question_cluster_candidate_sets",
        sa.Column("candidate_set_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("projection_source_digest", sa.String(length=64), nullable=False),
        sa.Column("similarity_threshold", sa.Float(), nullable=False),
        sa.Column("visible_scopes_json", sa.Text(), nullable=False),
        sa.Column("visible_occurrence_ids_json", sa.Text(), nullable=False),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("upstream_blocker_count", sa.Integer(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "candidate_count >= 0 AND upstream_blocker_count >= 0",
            name="ck_question_cluster_candidate_sets_counts",
        ),
        sa.CheckConstraint(
            "similarity_threshold >= 0.0 AND similarity_threshold <= 1.0",
            name="ck_question_cluster_candidate_sets_threshold",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_question_cluster_candidate_sets_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("candidate_set_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "clustering_version",
            "projection_source_digest",
            "similarity_threshold",
            name="uq_question_cluster_candidate_sets_identity",
        ),
    )
    op.create_index(
        "ix_question_cluster_candidate_sets_snapshot",
        "question_cluster_candidate_sets",
        ["snapshot_id", "clustering_version", "candidate_set_id"],
    )

    op.create_table(
        "question_cluster_candidates",
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("candidate_set_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("scope_kind", sa.String(length=64), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=True),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("canonical_version", sa.String(length=128), nullable=False),
        sa.Column("similarity_threshold", sa.Float(), nullable=False),
        sa.Column("left_occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("right_occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("left_relative_path", sa.Text(), nullable=False),
        sa.Column("right_relative_path", sa.Text(), nullable=False),
        sa.Column("left_source_sha256", sa.String(length=64), nullable=False),
        sa.Column("right_source_sha256", sa.String(length=64), nullable=False),
        sa.Column("similarity_score", sa.Float(), nullable=False),
        sa.Column("confidence", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("member_count", sa.Integer(), nullable=False),
        sa.Column("member_occurrence_ids_json", sa.Text(), nullable=False),
        sa.Column("pair_evidence_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_question_cluster_candidates_section",
        ),
        sa.CheckConstraint(
            "scope_kind IN ('public', 'institution_private')",
            name="ck_question_cluster_candidates_scope_kind",
        ),
        sa.CheckConstraint(
            "confidence IN ('high', 'medium', 'low')",
            name="ck_question_cluster_candidates_confidence",
        ),
        sa.CheckConstraint(
            "status = 'review_required'",
            name="ck_question_cluster_candidates_status",
        ),
        sa.CheckConstraint(
            "similarity_score >= -1.0 AND similarity_score <= 1.0",
            name="ck_question_cluster_candidates_score",
        ),
        sa.CheckConstraint(
            "similarity_threshold >= 0.0 AND similarity_threshold <= 1.0",
            name="ck_question_cluster_candidates_threshold",
        ),
        sa.CheckConstraint(
            "member_count >= 2",
            name="ck_question_cluster_candidates_member_count",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_set_id"],
            ["question_cluster_candidate_sets.candidate_set_id"],
            name="fk_question_cluster_candidates_set",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_question_cluster_candidates_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("candidate_id"),
        sa.UniqueConstraint(
            "candidate_set_id",
            "left_occurrence_id",
            "right_occurrence_id",
            name="uq_question_cluster_candidates_pair",
        ),
    )
    op.create_index(
        "ix_question_cluster_candidates_snapshot",
        "question_cluster_candidates",
        ["snapshot_id", "clustering_version", "section", "scope", "candidate_id"],
    )

    op.create_table(
        "question_cluster_decisions",
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("occurred_at", sa.String(length=64), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=4096), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_question_cluster_decisions_section",
        ),
        sa.CheckConstraint(
            "decision IN ('accept', 'reject', 'ambiguous')",
            name="ck_question_cluster_decisions_value",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["question_cluster_candidates.candidate_id"],
            name="fk_question_cluster_decisions_candidate",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_question_cluster_decisions_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("decision_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "idempotency_key",
            name="uq_question_cluster_decisions_idempotency",
        ),
        sa.UniqueConstraint(
            "snapshot_id",
            "clustering_version",
            "candidate_id",
            name="uq_question_cluster_decisions_candidate",
        ),
    )
    op.create_index(
        "ix_question_cluster_decisions_candidate",
        "question_cluster_decisions",
        ["snapshot_id", "candidate_id", "occurred_at", "decision_id"],
    )

    op.create_table(
        "question_clusters",
        sa.Column("cluster_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("canonical_version", sa.String(length=128), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("origin_candidate_id", sa.String(length=128), nullable=False),
        sa.Column("accepted_decision_id", sa.String(length=128), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("accepted_at", sa.String(length=64), nullable=False),
        sa.Column("member_occurrence_ids_json", sa.Text(), nullable=False),
        sa.Column("member_evidence_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_question_clusters_section",
        ),
        sa.ForeignKeyConstraint(
            ["origin_candidate_id"],
            ["question_cluster_candidates.candidate_id"],
            name="fk_question_clusters_candidate",
        ),
        sa.ForeignKeyConstraint(
            ["accepted_decision_id"],
            ["question_cluster_decisions.decision_id"],
            name="fk_question_clusters_decision",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_question_clusters_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cluster_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "clustering_version",
            "origin_candidate_id",
            name="uq_question_clusters_candidate",
        ),
    )
    op.create_index(
        "ix_question_clusters_snapshot",
        "question_clusters",
        ["snapshot_id", "clustering_version", "section", "scope", "cluster_id"],
    )

    op.create_table(
        "question_cluster_memberships",
        sa.Column("membership_id", sa.String(length=128), nullable=False),
        sa.Column("cluster_id", sa.String(length=128), nullable=False),
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("clustering_version", sa.String(length=128), nullable=False),
        sa.Column("canonical_version", sa.String(length=128), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_location_json", sa.Text(), nullable=False),
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("accepted_at", sa.String(length=64), nullable=False),
        sa.Column("primary_membership", sa.Boolean(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_question_cluster_memberships_section",
        ),
        sa.CheckConstraint(
            "primary_membership = 1",
            name="ck_question_cluster_memberships_primary",
        ),
        sa.ForeignKeyConstraint(
            ["cluster_id"],
            ["question_clusters.cluster_id"],
            name="fk_question_cluster_memberships_cluster",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["question_cluster_decisions.decision_id"],
            name="fk_question_cluster_memberships_decision",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_question_cluster_memberships_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("membership_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "clustering_version",
            "scope",
            "occurrence_id",
            name="uq_question_cluster_memberships_primary",
        ),
    )
    op.create_index(
        "ix_question_cluster_memberships_cluster",
        "question_cluster_memberships",
        ["snapshot_id", "clustering_version", "cluster_id", "occurrence_id"],
    )


def downgrade() -> None:
    """Drop cluster memberships and review records in dependency order."""

    op.drop_index(
        "ix_question_cluster_memberships_cluster",
        table_name="question_cluster_memberships",
    )
    op.drop_table("question_cluster_memberships")
    op.drop_index("ix_question_clusters_snapshot", table_name="question_clusters")
    op.drop_table("question_clusters")
    op.drop_index(
        "ix_question_cluster_decisions_candidate",
        table_name="question_cluster_decisions",
    )
    op.drop_table("question_cluster_decisions")
    op.drop_index(
        "ix_question_cluster_candidates_snapshot",
        table_name="question_cluster_candidates",
    )
    op.drop_table("question_cluster_candidates")
    op.drop_index(
        "ix_question_cluster_candidate_sets_snapshot",
        table_name="question_cluster_candidate_sets",
    )
    op.drop_table("question_cluster_candidate_sets")
