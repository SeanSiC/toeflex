"""Create the authoritative Slice-1 content and lifecycle schema."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0002"
down_revision: str | Sequence[str] | None = "20260824_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_packages",
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("asset_ids_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_source_packages_positive_version"),
        sa.PrimaryKeyConstraint("source_package_id", "version"),
        sa.UniqueConstraint(
            "source_package_id",
            "version",
            "institution_id",
            name="uq_source_packages_scoped_identity",
        ),
    )
    op.create_index(
        "ix_source_packages_institution",
        "source_packages",
        ["institution_id", "source_package_id", "version"],
    )

    op.create_table(
        "source_assets",
        sa.Column("source_asset_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_version", sa.Integer(), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_source_assets_positive_version"),
        sa.CheckConstraint(
            "source_package_version > 0",
            name="ck_source_assets_positive_package_version",
        ),
        sa.ForeignKeyConstraint(
            ["source_package_id", "source_package_version", "institution_id"],
            [
                "source_packages.source_package_id",
                "source_packages.version",
                "source_packages.institution_id",
            ],
            name="fk_source_assets_package",
        ),
        sa.PrimaryKeyConstraint("source_asset_id", "version"),
        sa.UniqueConstraint(
            "source_asset_id",
            "version",
            "institution_id",
            name="uq_source_assets_scoped_identity",
        ),
    )
    op.create_index(
        "ix_source_assets_package",
        "source_assets",
        ["source_package_id", "source_package_version", "source_asset_id", "version"],
    )
    op.create_index(
        "ix_source_assets_institution",
        "source_assets",
        ["institution_id", "source_asset_id", "version"],
    )

    op.create_table(
        "structured_drafts",
        sa.Column("structured_draft_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_version", sa.Integer(), nullable=False),
        sa.Column("raw_values_json", sa.Text(), nullable=False),
        sa.Column("model_values_json", sa.Text(), nullable=False),
        sa.Column("source_evidence_json", sa.Text(), nullable=False),
        sa.Column("quality_findings_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_structured_drafts_positive_version"),
        sa.CheckConstraint(
            "source_package_version > 0",
            name="ck_structured_drafts_positive_package_version",
        ),
        sa.ForeignKeyConstraint(
            ["source_package_id", "source_package_version", "institution_id"],
            [
                "source_packages.source_package_id",
                "source_packages.version",
                "source_packages.institution_id",
            ],
            name="fk_structured_drafts_package",
        ),
        sa.PrimaryKeyConstraint("structured_draft_id", "version"),
        sa.UniqueConstraint(
            "structured_draft_id",
            "version",
            "institution_id",
            name="uq_structured_drafts_scoped_identity",
        ),
    )
    op.create_index(
        "ix_structured_drafts_package",
        "structured_drafts",
        ["source_package_id", "source_package_version", "structured_draft_id", "version"],
    )
    op.create_index(
        "ix_structured_drafts_institution",
        "structured_drafts",
        ["institution_id", "structured_draft_id", "version"],
    )

    op.create_table(
        "assessment_items",
        sa.Column("assessment_item_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("source_evidence_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_assessment_items_positive_version"),
        sa.PrimaryKeyConstraint("assessment_item_id", "version"),
        sa.UniqueConstraint(
            "assessment_item_id",
            "version",
            "institution_id",
            name="uq_assessment_items_scoped_identity",
        ),
    )
    op.create_index(
        "ix_assessment_items_institution",
        "assessment_items",
        ["institution_id", "assessment_item_id", "version"],
    )

    op.create_table(
        "content_versions",
        sa.Column("content_version_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_id", sa.String(length=128), nullable=False),
        sa.Column("source_package_version", sa.Integer(), nullable=False),
        sa.Column("structured_draft_id", sa.String(length=128), nullable=False),
        sa.Column("structured_draft_version", sa.Integer(), nullable=False),
        sa.Column("assessment_item_id", sa.String(length=128), nullable=False),
        sa.Column("assessment_item_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("source_evidence_json", sa.Text(), nullable=False),
        sa.Column("quality_findings_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_content_versions_positive_version"),
        sa.CheckConstraint(
            "source_package_version > 0",
            name="ck_content_versions_positive_package_version",
        ),
        sa.CheckConstraint(
            "structured_draft_version > 0",
            name="ck_content_versions_positive_draft_version",
        ),
        sa.CheckConstraint(
            "assessment_item_version > 0",
            name="ck_content_versions_positive_item_version",
        ),
        sa.CheckConstraint(
            "state IN ('draft', 'ready_for_review', 'returned', 'published', "
            "'superseded', 'withdrawn')",
            name="ck_content_versions_state",
        ),
        sa.ForeignKeyConstraint(
            ["source_package_id", "source_package_version", "institution_id"],
            [
                "source_packages.source_package_id",
                "source_packages.version",
                "source_packages.institution_id",
            ],
            name="fk_content_versions_package",
        ),
        sa.ForeignKeyConstraint(
            ["structured_draft_id", "structured_draft_version", "institution_id"],
            [
                "structured_drafts.structured_draft_id",
                "structured_drafts.version",
                "structured_drafts.institution_id",
            ],
            name="fk_content_versions_draft",
        ),
        sa.ForeignKeyConstraint(
            ["assessment_item_id", "assessment_item_version", "institution_id"],
            [
                "assessment_items.assessment_item_id",
                "assessment_items.version",
                "assessment_items.institution_id",
            ],
            name="fk_content_versions_item",
        ),
        sa.PrimaryKeyConstraint("content_version_id", "version"),
        sa.UniqueConstraint(
            "content_version_id",
            "version",
            "institution_id",
            name="uq_content_versions_scoped_identity",
        ),
    )
    op.create_index(
        "ix_content_versions_institution_state",
        "content_versions",
        ["institution_id", "state", "content_version_id", "version"],
    )

    op.create_table(
        "content_version_lifecycle_heads",
        sa.Column("content_version_id", sa.String(length=128), nullable=False),
        sa.Column("content_version_version", sa.Integer(), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.CheckConstraint(
            "content_version_version > 0",
            name="ck_content_lifecycle_heads_positive_version",
        ),
        sa.CheckConstraint(
            "state IN ('draft', 'ready_for_review', 'returned', 'published', "
            "'superseded', 'withdrawn')",
            name="ck_content_lifecycle_heads_state",
        ),
        sa.ForeignKeyConstraint(
            ["content_version_id", "content_version_version", "institution_id"],
            [
                "content_versions.content_version_id",
                "content_versions.version",
                "content_versions.institution_id",
            ],
            name="fk_content_lifecycle_heads_content_version",
        ),
        sa.PrimaryKeyConstraint("content_version_id", "content_version_version"),
    )
    op.create_index(
        "ix_content_lifecycle_heads_institution_state",
        "content_version_lifecycle_heads",
        ["institution_id", "state", "content_version_id", "content_version_version"],
    )

    op.create_table(
        "content_lifecycle_events",
        sa.Column("event_order", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.String(length=128), nullable=False),
        sa.Column("institution_id", sa.String(length=128), nullable=False),
        sa.Column("content_version_id", sa.String(length=128), nullable=False),
        sa.Column("content_version_version", sa.Integer(), nullable=False),
        sa.Column("before_state", sa.String(length=32), nullable=False),
        sa.Column("after_state", sa.String(length=32), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "action IN ('accept', 'submit', 'return', 'approve', 'publish', 'supersede', "
            "'withdraw')",
            name="ck_content_events_action",
        ),
        sa.CheckConstraint(
            "before_state IN ('draft', 'ready_for_review', 'returned', 'published', "
            "'superseded', 'withdrawn')",
            name="ck_content_events_before_state",
        ),
        sa.CheckConstraint(
            "after_state IN ('draft', 'ready_for_review', 'returned', 'published', "
            "'superseded', 'withdrawn')",
            name="ck_content_events_after_state",
        ),
        sa.CheckConstraint(
            "content_version_version > 0",
            name="ck_content_events_positive_content_version",
        ),
        sa.ForeignKeyConstraint(
            ["content_version_id", "content_version_version", "institution_id"],
            [
                "content_versions.content_version_id",
                "content_versions.version",
                "content_versions.institution_id",
            ],
            name="fk_content_events_content_version",
        ),
        sa.PrimaryKeyConstraint("event_order"),
        sa.UniqueConstraint("event_id", name="uq_content_events_event_id"),
        sa.UniqueConstraint(
            "institution_id",
            "idempotency_key",
            name="uq_content_events_institution_idempotency_key",
        ),
    )
    op.create_index(
        "ix_content_events_content_order",
        "content_lifecycle_events",
        ["content_version_id", "content_version_version", "event_order"],
    )
    op.create_index(
        "ix_content_events_institution",
        "content_lifecycle_events",
        ["institution_id", "event_order"],
    )


def downgrade() -> None:
    op.drop_index("ix_content_events_institution", table_name="content_lifecycle_events")
    op.drop_index("ix_content_events_content_order", table_name="content_lifecycle_events")
    op.drop_table("content_lifecycle_events")
    op.drop_index(
        "ix_content_lifecycle_heads_institution_state",
        table_name="content_version_lifecycle_heads",
    )
    op.drop_table("content_version_lifecycle_heads")
    op.drop_index("ix_content_versions_institution_state", table_name="content_versions")
    op.drop_table("content_versions")
    op.drop_index("ix_assessment_items_institution", table_name="assessment_items")
    op.drop_table("assessment_items")
    op.drop_index("ix_structured_drafts_institution", table_name="structured_drafts")
    op.drop_index("ix_structured_drafts_package", table_name="structured_drafts")
    op.drop_table("structured_drafts")
    op.drop_index("ix_source_assets_institution", table_name="source_assets")
    op.drop_index("ix_source_assets_package", table_name="source_assets")
    op.drop_table("source_assets")
    op.drop_index("ix_source_packages_institution", table_name="source_packages")
    op.drop_table("source_packages")
