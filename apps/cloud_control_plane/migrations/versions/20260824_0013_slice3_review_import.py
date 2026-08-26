"""Persist append-only Slice-3 section decisions and review-import identities."""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0013"
down_revision: str | Sequence[str] | None = "20260824_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _one_identity(rows: Sequence[object], *, label: str, blueprint_id: str) -> str:
    values = tuple(str(row) for row in rows)
    if len(values) != 1:
        raise RuntimeError(
            f"cannot backfill {label} for Blueprint {blueprint_id}: "
            f"expected one immutable source, found {len(values)}"
        )
    return values[0]


def _backfill_blueprint_sources() -> None:
    """Upgrade existing 0012 Blueprints without guessing ambiguous history."""

    connection = op.get_bind()
    rows = tuple(
        connection.execute(
            sa.text(
                "SELECT blueprint_id, snapshot_id, discovery_run_id, derivation_version, "
                "clustering_version, accepted_decision_ids_json, payload_json "
                "FROM corpus_blueprints ORDER BY blueprint_id"
            )
        ).mappings()
    )
    for row in rows:
        blueprint_id = str(row["blueprint_id"])
        try:
            payload = json.loads(str(row["payload_json"]))
            accepted_decision_ids = tuple(json.loads(str(row["accepted_decision_ids_json"])))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"cannot backfill malformed Blueprint payload: {blueprint_id}"
            ) from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"cannot backfill malformed Blueprint payload: {blueprint_id}")

        derivation_id = payload.get("derivation_id")
        if not isinstance(derivation_id, str) or not derivation_id:
            derivation_rows = connection.execute(
                sa.text(
                    "SELECT derivation_id FROM question_occurrence_derivations "
                    "WHERE snapshot_id = :snapshot_id AND discovery_run_id = :run_id "
                    "AND derivation_version = :derivation_version"
                ),
                {
                    "snapshot_id": row["snapshot_id"],
                    "run_id": row["discovery_run_id"],
                    "derivation_version": row["derivation_version"],
                },
            ).scalars()
            derivation_id = _one_identity(
                tuple(derivation_rows),
                label="Question Occurrence derivation",
                blueprint_id=blueprint_id,
            )

        candidate_set_id = payload.get("candidate_set_id")
        if not isinstance(candidate_set_id, str) or not candidate_set_id:
            candidate_rows = tuple(
                connection.execute(
                    sa.text(
                        "SELECT candidate_set_id, payload_json "
                        "FROM question_cluster_candidate_sets "
                        "WHERE snapshot_id = :snapshot_id "
                        "AND clustering_version = :clustering_version "
                        "ORDER BY candidate_set_id"
                    ),
                    {
                        "snapshot_id": row["snapshot_id"],
                        "clustering_version": row["clustering_version"],
                    },
                ).mappings()
            )
            decision_candidate_ids = set()
            if accepted_decision_ids:
                decision_rows = connection.execute(
                    sa.text(
                        "SELECT candidate_id FROM question_cluster_decisions "
                        "WHERE decision_id IN :decision_ids"
                    ).bindparams(sa.bindparam("decision_ids", expanding=True)),
                    {"decision_ids": accepted_decision_ids},
                ).scalars()
                decision_candidate_ids = {str(value) for value in decision_rows}
                if len(decision_candidate_ids) != len(accepted_decision_ids):
                    raise RuntimeError(
                        f"cannot backfill incomplete cluster decisions for Blueprint {blueprint_id}"
                    )
            matching_candidate_sets: list[str] = []
            for candidate_row in candidate_rows:
                try:
                    candidate_payload = json.loads(str(candidate_row["payload_json"]))
                    candidate_ids = {
                        str(item["candidate_id"])
                        for item in candidate_payload.get("candidates", ())
                        if isinstance(item, dict) and "candidate_id" in item
                    }
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    raise RuntimeError(
                        f"cannot backfill malformed cluster candidates for Blueprint {blueprint_id}"
                    ) from exc
                if decision_candidate_ids <= candidate_ids:
                    matching_candidate_sets.append(str(candidate_row["candidate_set_id"]))
            candidate_set_id = _one_identity(
                matching_candidate_sets,
                label="Question Cluster candidate set",
                blueprint_id=blueprint_id,
            )

        payload["derivation_id"] = derivation_id
        payload["candidate_set_id"] = candidate_set_id
        connection.execute(
            sa.text(
                "UPDATE corpus_blueprints SET derivation_id = :derivation_id, "
                "candidate_set_id = :candidate_set_id, payload_json = :payload_json "
                "WHERE blueprint_id = :blueprint_id"
            ),
            {
                "blueprint_id": blueprint_id,
                "derivation_id": derivation_id,
                "candidate_set_id": candidate_set_id,
                "payload_json": json.dumps(
                    payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            },
        )


def upgrade() -> None:
    """Add the immutable review overlay without changing discovery output."""

    op.create_table(
        "discovery_section_review_decisions",
        sa.Column("decision_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("discovery_run_id", sa.String(length=128), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("assigned_section", sa.String(length=32), nullable=True),
        sa.Column("ambiguous", sa.Boolean(), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=4096), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "assigned_section IS NULL OR assigned_section IN "
            "('reading', 'listening', 'speaking', 'writing')",
            name="ck_discovery_section_review_decisions_section",
        ),
        sa.CheckConstraint(
            "((ambiguous = 1 AND assigned_section IS NULL) OR "
            "(ambiguous = 0 AND assigned_section IS NOT NULL))",
            name="ck_discovery_section_review_decisions_outcome",
        ),
        sa.CheckConstraint(
            "length(trim(reason)) > 0",
            name="ck_discovery_section_review_decisions_reason",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_discovery_section_review_decisions_snapshot",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["discovery_run_id"],
            ["discovery_runs.run_id"],
            name="fk_discovery_section_review_decisions_run",
        ),
        sa.ForeignKeyConstraint(
            ["discovery_run_id", "relative_path"],
            ["discovery_asset_results.run_id", "discovery_asset_results.relative_path"],
            name="fk_discovery_section_review_decisions_result",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "relative_path"],
            ["corpus_snapshot_assets.snapshot_id", "corpus_snapshot_assets.relative_path"],
            name="fk_discovery_section_review_decisions_asset",
        ),
        sa.PrimaryKeyConstraint("decision_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "idempotency_key",
            name="uq_discovery_section_review_decisions_idempotency",
        ),
        sa.UniqueConstraint(
            "snapshot_id",
            "discovery_run_id",
            "relative_path",
            name="uq_discovery_section_review_decisions_subject",
        ),
    )
    op.create_index(
        "ix_discovery_section_review_decisions_subject",
        "discovery_section_review_decisions",
        ["snapshot_id", "discovery_run_id", "relative_path", "occurred_at", "decision_id"],
    )

    op.create_table(
        "corpus_review_imports",
        sa.Column("import_id", sa.String(length=128), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("payload_digest", sa.String(length=64), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=128), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decision_ids_json", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["corpus_snapshots.snapshot_id"],
            name="fk_corpus_review_imports_snapshot",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("import_id"),
        sa.UniqueConstraint(
            "snapshot_id",
            "idempotency_key",
            name="uq_corpus_review_imports_idempotency",
        ),
    )
    op.create_index(
        "ix_corpus_review_imports_snapshot",
        "corpus_review_imports",
        ["snapshot_id", "occurred_at", "import_id"],
    )

    # Bind every Blueprint to the exact Question Occurrence derivation used to
    # compute its denominator.  A snapshot/run/version tuple is no longer
    # sufficient once reviewed reruns can coexist.
    op.add_column(
        "corpus_blueprints",
        sa.Column("derivation_id", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "ix_corpus_blueprints_derivation",
        "corpus_blueprints",
        ["snapshot_id", "discovery_run_id", "derivation_id"],
    )
    op.add_column(
        "corpus_blueprints",
        sa.Column("candidate_set_id", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "ix_corpus_blueprints_candidate_set",
        "corpus_blueprints",
        ["snapshot_id", "clustering_version", "candidate_set_id"],
    )
    _backfill_blueprint_sources()
    with op.batch_alter_table("corpus_blueprints") as batch_op:
        batch_op.alter_column("derivation_id", existing_type=sa.String(length=128), nullable=False)
        batch_op.alter_column(
            "candidate_set_id",
            existing_type=sa.String(length=128),
            nullable=False,
        )

    # Candidate-set identity includes the upstream blocker count in the
    # content-bound ID used by the replay pipeline.  Drop the older identity
    # guard so two historical, review-dependent candidate sets can coexist.
    with op.batch_alter_table("question_cluster_candidate_sets") as batch_op:
        batch_op.drop_constraint("uq_question_cluster_candidate_sets_identity", type_="unique")

    # Review-driven reruns are separate immutable derivations.  The old
    # identity constraints made a second payload for the same snapshot/run or
    # stable occurrence impossible, even though each derivation is keyed by its
    # own content-bound derivation_id.
    with op.batch_alter_table("question_occurrence_derivations") as batch_op:
        batch_op.drop_constraint("uq_question_occurrence_derivations_identity", type_="unique")

    # These nullable relational links supplement the immutable payload.  They
    # keep existing derivations valid and make a reviewed occurrence's audit
    # inputs reconstructable without mutating DiscoveryRun.
    with op.batch_alter_table("question_occurrences") as batch_op:
        batch_op.drop_constraint("uq_question_occurrences_identity", type_="unique")
        batch_op.add_column(
            sa.Column("section_review_decision_id", sa.String(length=128), nullable=True)
        )
        batch_op.add_column(
            sa.Column("occurrence_review_decision_id", sa.String(length=128), nullable=True)
        )
    op.create_index(
        "ix_question_occurrences_section_review_decision",
        "question_occurrences",
        ["section_review_decision_id"],
    )
    op.create_index(
        "ix_question_occurrences_occurrence_review_decision",
        "question_occurrences",
        ["occurrence_review_decision_id"],
    )


def downgrade() -> None:
    """Remove only the review overlay introduced by this revision."""

    op.drop_index("ix_corpus_blueprints_candidate_set", table_name="corpus_blueprints")
    op.drop_index("ix_corpus_blueprints_derivation", table_name="corpus_blueprints")
    with op.batch_alter_table("corpus_blueprints") as batch_op:
        batch_op.drop_column("candidate_set_id")
        batch_op.drop_column("derivation_id")
    op.drop_index(
        "ix_question_occurrences_occurrence_review_decision",
        table_name="question_occurrences",
    )
    op.drop_index(
        "ix_question_occurrences_section_review_decision",
        table_name="question_occurrences",
    )
    with op.batch_alter_table("question_occurrences") as batch_op:
        batch_op.drop_column("occurrence_review_decision_id")
        batch_op.drop_column("section_review_decision_id")
        batch_op.create_unique_constraint("uq_question_occurrences_identity", ["occurrence_id"])
    with op.batch_alter_table("question_occurrence_derivations") as batch_op:
        batch_op.create_unique_constraint(
            "uq_question_occurrence_derivations_identity",
            ["snapshot_id", "discovery_run_id", "derivation_version"],
        )
    op.drop_index("ix_corpus_review_imports_snapshot", table_name="corpus_review_imports")
    op.drop_table("corpus_review_imports")
    op.drop_index(
        "ix_discovery_section_review_decisions_subject",
        table_name="discovery_section_review_decisions",
    )
    op.drop_table("discovery_section_review_decisions")
    with op.batch_alter_table("question_cluster_candidate_sets") as batch_op:
        batch_op.create_unique_constraint(
            "uq_question_cluster_candidate_sets_identity",
            [
                "snapshot_id",
                "clustering_version",
                "projection_source_digest",
                "similarity_threshold",
            ],
        )
