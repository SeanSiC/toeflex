"""Persist Slice-3 occurrence candidates, review decisions, and accepted facts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0008"
down_revision: str | Sequence[str] | None = "20260824_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create review-required candidates and append-only reviewed records."""

    op.create_table(
        "exam_occurrence_candidates",
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("asset_evidence_json", sa.Text(), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status = 'review_required'",
            name="ck_exam_occurrence_candidates_status",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_exam_occurrence_candidates_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "source_package_id"],
            [
                "corpus_snapshot_packages.snapshot_id",
                "corpus_snapshot_packages.source_package_id",
            ],
            name="fk_exam_occurrence_candidates_package",
        ),
        sa.PrimaryKeyConstraint("candidate_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "candidate_id",
            name="uq_exam_occurrence_candidates_snapshot_identity",
        ),
    )
    op.create_index(
        "ix_exam_occurrence_candidates_snapshot",
        "exam_occurrence_candidates",
        ["snapshot_id", "candidate_id"],
    )

    op.create_table(
        "raw_duplicate_candidates",
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("candidate_kind", sa.String(length=32), nullable=False),
        sa.Column("member_evidence_json", sa.Text(), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("primary_asset_path", sa.Text(), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "candidate_kind IN ('exact_bytes', 'alternate_format')",
            name="ck_raw_duplicate_candidates_kind",
        ),
        sa.CheckConstraint(
            "status = 'review_required'",
            name="ck_raw_duplicate_candidates_status",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_raw_duplicate_candidates_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("candidate_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "candidate_id",
            name="uq_raw_duplicate_candidates_snapshot_identity",
        ),
    )
    op.create_index(
        "ix_raw_duplicate_candidates_snapshot",
        "raw_duplicate_candidates",
        ["snapshot_id", "candidate_id"],
    )

    op.create_table(
        "occurrence_review_decisions",
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("subject_type", sa.String(length=64), nullable=False),
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=4096), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "subject_type IN ('exam_occurrence_candidate', 'raw_duplicate_candidate')",
            name="ck_occurrence_review_decisions_subject",
        ),
        sa.CheckConstraint(
            "decision IN ('accept', 'reject', 'ambiguous')",
            name="ck_occurrence_review_decisions_value",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_occurrence_review_decisions_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("decision_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "idempotency_key",
            name="uq_occurrence_review_decisions_idempotency",
        ),
    )
    op.create_index(
        "ix_occurrence_review_decisions_subject",
        "occurrence_review_decisions",
        ["snapshot_id", "subject_type", "candidate_id", "occurred_at", "decision_id"],
    )

    op.create_table(
        "exam_occurrences",
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("contribution_count", sa.Integer(), nullable=False),
        sa.Column("asset_evidence_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "contribution_count = 1",
            name="ck_exam_occurrences_contribution_count",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_exam_occurrences_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "source_package_id"],
            [
                "corpus_snapshot_packages.snapshot_id",
                "corpus_snapshot_packages.source_package_id",
            ],
            name="fk_exam_occurrences_package",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["exam_occurrence_candidates.candidate_id"],
            name="fk_exam_occurrences_candidate",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["occurrence_review_decisions.decision_id"],
            name="fk_exam_occurrences_decision",
        ),
        sa.PrimaryKeyConstraint("occurrence_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "candidate_id",
            name="uq_exam_occurrences_snapshot_candidate",
        ),
    )
    op.create_index(
        "ix_exam_occurrences_snapshot",
        "exam_occurrences",
        ["snapshot_id", "occurrence_id"],
    )

    op.create_table(
        "exam_occurrence_assets",
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["occurrence_id"],
            ["exam_occurrences.occurrence_id"],
            name="fk_exam_occurrence_assets_occurrence",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_exam_occurrence_assets_asset",
        ),
        sa.PrimaryKeyConstraint("occurrence_id", "relative_path"),
    )
    op.create_index(
        "ix_exam_occurrence_assets_snapshot_path",
        "exam_occurrence_assets",
        ["snapshot_id", "relative_path"],
    )

    op.create_table(
        "raw_duplicate_groups",
        sa.Column("group_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("candidate_id", sa.String(length=128), nullable=False),
        sa.Column("primary_asset_path", sa.Text(), nullable=False),
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("member_evidence_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_raw_duplicate_groups_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["raw_duplicate_candidates.candidate_id"],
            name="fk_raw_duplicate_groups_candidate",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["occurrence_review_decisions.decision_id"],
            name="fk_raw_duplicate_groups_decision",
        ),
        sa.PrimaryKeyConstraint("group_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "candidate_id",
            name="uq_raw_duplicate_groups_snapshot_candidate",
        ),
    )
    op.create_index(
        "ix_raw_duplicate_groups_snapshot",
        "raw_duplicate_groups",
        ["snapshot_id", "group_id"],
    )

    op.create_table(
        "raw_duplicate_group_members",
        sa.Column("group_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["raw_duplicate_groups.group_id"],
            name="fk_raw_duplicate_group_members_group",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_raw_duplicate_group_members_asset",
        ),
        sa.PrimaryKeyConstraint("group_id", "relative_path"),
        sa.UniqueConstraint(
            "snapshot_id",
            "relative_path",
            name="uq_raw_duplicate_group_members_snapshot_path",
        ),
    )
    op.create_index(
        "ix_raw_duplicate_group_members_snapshot_path",
        "raw_duplicate_group_members",
        ["snapshot_id", "relative_path"],
    )


def downgrade() -> None:
    """Remove S3-02 tables in dependency order."""

    op.drop_index(
        "ix_raw_duplicate_group_members_snapshot_path",
        table_name="raw_duplicate_group_members",
    )
    op.drop_table("raw_duplicate_group_members")
    op.drop_index("ix_raw_duplicate_groups_snapshot", table_name="raw_duplicate_groups")
    op.drop_table("raw_duplicate_groups")
    op.drop_index("ix_exam_occurrence_assets_snapshot_path", table_name="exam_occurrence_assets")
    op.drop_table("exam_occurrence_assets")
    op.drop_index("ix_exam_occurrences_snapshot", table_name="exam_occurrences")
    op.drop_table("exam_occurrences")
    op.drop_index(
        "ix_occurrence_review_decisions_subject",
        table_name="occurrence_review_decisions",
    )
    op.drop_table("occurrence_review_decisions")
    op.drop_index(
        "ix_raw_duplicate_candidates_snapshot",
        table_name="raw_duplicate_candidates",
    )
    op.drop_table("raw_duplicate_candidates")
    op.drop_index(
        "ix_exam_occurrence_candidates_snapshot",
        table_name="exam_occurrence_candidates",
    )
    op.drop_table("exam_occurrence_candidates")
