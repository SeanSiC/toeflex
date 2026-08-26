"""Persist source-bound Question Occurrences and explicit feature findings."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0010"
down_revision: str | Sequence[str] | None = "20260824_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create review-required Question Occurrences without canonical content."""

    op.create_table(
        "question_occurrence_derivations",
        sa.Column("derivation_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("accepted_exam_occurrence_count", sa.Integer(), nullable=False),
        sa.Column("blocked_candidate_count", sa.Integer(), nullable=False),
        sa.Column("occurrence_count", sa.Integer(), nullable=False),
        sa.Column("finding_count", sa.Integer(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "accepted_exam_occurrence_count >= 0 AND blocked_candidate_count >= 0 "
            "AND occurrence_count >= 0 AND finding_count >= 0",
            name="ck_question_occurrence_derivations_counts",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_question_occurrence_derivations_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["discovery_run_id"],
            ["discovery_runs.run_id"],
            name="fk_question_occurrence_derivations_discovery_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("derivation_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "discovery_run_id",
            "derivation_version",
            name="uq_question_occurrence_derivations_identity",
        ),
    )
    op.create_index(
        "ix_question_occurrence_derivations_snapshot",
        "question_occurrence_derivations",
        ["snapshot_id", "discovery_run_id", "derivation_id"],
    )

    op.create_table(
        "question_occurrences",
        sa.Column("derivation_id", sa.String(length=128), nullable=False),
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("exam_occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("boundary_id", sa.String(length=128), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("derivation_version", sa.String(length=128), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "section IN ('reading', 'listening', 'speaking', 'writing')",
            name="ck_question_occurrences_section",
        ),
        sa.CheckConstraint(
            "status = 'review_required'",
            name="ck_question_occurrences_status",
        ),
        sa.ForeignKeyConstraint(
            ["derivation_id"],
            ["question_occurrence_derivations.derivation_id"],
            name="fk_question_occurrences_derivation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_question_occurrences_asset",
        ),
        sa.ForeignKeyConstraint(
            ["exam_occurrence_id"],
            ["exam_occurrences.occurrence_id"],
            name="fk_question_occurrences_exam_occurrence",
        ),
        sa.PrimaryKeyConstraint("derivation_id", "occurrence_id"),
        sa.UniqueConstraint(
            "occurrence_id",
            name="uq_question_occurrences_identity",
        ),
    )
    op.create_index(
        "ix_question_occurrences_source",
        "question_occurrences",
        ["snapshot_id", "relative_path", "section", "occurrence_id"],
    )

    op.create_table(
        "question_occurrence_locations",
        sa.Column("derivation_id", sa.String(length=128), nullable=False),
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("location_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("boundary_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("section", sa.String(length=32), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=4096), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("ordinal >= 1", name="ck_question_occurrence_locations_ordinal"),
        sa.CheckConstraint(
            "start_offset >= 0 AND end_offset > start_offset",
            name="ck_question_occurrence_locations_range",
        ),
        sa.ForeignKeyConstraint(
            ["derivation_id", "occurrence_id"],
            ["question_occurrences.derivation_id", "question_occurrences.occurrence_id"],
            name="fk_question_occurrence_locations_occurrence",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("derivation_id", "occurrence_id", "location_id"),
    )
    op.create_index(
        "ix_question_occurrence_locations_source",
        "question_occurrence_locations",
        ["snapshot_id", "relative_path", "boundary_id"],
    )

    op.create_table(
        "question_occurrence_features",
        sa.Column("derivation_id", sa.String(length=128), nullable=False),
        sa.Column("occurrence_id", sa.String(length=128), nullable=False),
        sa.Column("component_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("availability", sa.String(length=32), nullable=False),
        sa.Column("value_sha256", sa.String(length=64), nullable=True),
        sa.Column("text_excerpt", sa.Text(), nullable=True),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("note", sa.String(length=4096), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('original_content', 'stimulus', 'response', 'answer')",
            name="ck_question_occurrence_features_kind",
        ),
        sa.CheckConstraint(
            "availability IN ('available', 'degraded', 'missing')",
            name="ck_question_occurrence_features_availability",
        ),
        sa.ForeignKeyConstraint(
            ["derivation_id", "occurrence_id"],
            ["question_occurrences.derivation_id", "question_occurrences.occurrence_id"],
            name="fk_question_occurrence_features_occurrence",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("derivation_id", "occurrence_id", "component_id"),
    )
    op.create_index(
        "ix_question_occurrence_features_kind",
        "question_occurrence_features",
        ["derivation_id", "kind", "availability"],
    )

    op.create_table(
        "question_occurrence_findings",
        sa.Column("derivation_id", sa.String(length=128), nullable=False),
        sa.Column("finding_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("code", sa.String(length=96), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("message", sa.String(length=4096), nullable=False),
        sa.Column("exam_occurrence_id", sa.String(length=128), nullable=True),
        sa.Column("exam_occurrence_candidate_id", sa.String(length=128), nullable=True),
        sa.Column("raw_duplicate_candidate_id", sa.String(length=128), nullable=True),
        sa.Column("relative_path", sa.Text(), nullable=True),
        sa.Column("source_evidence_json", sa.Text(), nullable=False),
        sa.Column("discovery_evidence_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'blocking')",
            name="ck_question_occurrence_findings_severity",
        ),
        sa.ForeignKeyConstraint(
            ["derivation_id"],
            ["question_occurrence_derivations.derivation_id"],
            name="fk_question_occurrence_findings_derivation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["discovery_run_id"],
            ["discovery_runs.run_id"],
            name="fk_question_occurrence_findings_discovery_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("derivation_id", "finding_id"),
    )
    op.create_index(
        "ix_question_occurrence_findings_code",
        "question_occurrence_findings",
        ["snapshot_id", "code", "relative_path"],
    )


def downgrade() -> None:
    """Drop Question Occurrence rows in dependency order."""

    op.drop_index(
        "ix_question_occurrence_findings_code",
        table_name="question_occurrence_findings",
    )
    op.drop_table("question_occurrence_findings")
    op.drop_index(
        "ix_question_occurrence_features_kind",
        table_name="question_occurrence_features",
    )
    op.drop_table("question_occurrence_features")
    op.drop_index(
        "ix_question_occurrence_locations_source",
        table_name="question_occurrence_locations",
    )
    op.drop_table("question_occurrence_locations")
    op.drop_index("ix_question_occurrences_source", table_name="question_occurrences")
    op.drop_table("question_occurrences")
    op.drop_index(
        "ix_question_occurrence_derivations_snapshot",
        table_name="question_occurrence_derivations",
    )
    op.drop_table("question_occurrence_derivations")
