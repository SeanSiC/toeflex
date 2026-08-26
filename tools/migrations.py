"""Cross-platform migration checks and local migration commands."""

import argparse
import sqlite3
import tempfile
from collections.abc import Sequence
from pathlib import Path

from alembic import command
from alembic.config import Config

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = REPOSITORY_ROOT / "apps" / "cloud_control_plane" / "alembic.ini"
EXPECTED_TABLES = {
    "alembic_version",
    "assessment_items",
    "corpus_snapshot_assets",
    "corpus_snapshot_findings",
    "corpus_snapshot_packages",
    "corpus_snapshots",
    "content_lifecycle_events",
    "content_version_lifecycle_heads",
    "content_versions",
    "discovery_asset_results",
    "discovery_evidence",
    "discovery_findings",
    "discovery_runs",
    "discovery_section_review_decisions",
    "learning_sessions",
    "learning_session_plans",
    "mastery_estimates",
    "question_occurrence_derivations",
    "question_occurrence_features",
    "question_occurrence_findings",
    "question_occurrence_locations",
    "question_occurrences",
    "question_cluster_candidate_sets",
    "question_cluster_candidates",
    "question_cluster_decisions",
    "question_clusters",
    "question_cluster_memberships",
    "corpus_blueprints",
    "corpus_review_imports",
    "coverage_reports",
    "blueprint_sections",
    "blueprint_ranked_clusters",
    "exam_occurrence_assets",
    "exam_occurrence_candidates",
    "exam_occurrences",
    "occurrence_review_decisions",
    "practice_attempts",
    "practice_evaluations",
    "processing_nodes",
    "projection_outbox",
    "review_plans",
    "schema_metadata",
    "slice1_audit_events",
    "source_assets",
    "source_packages",
    "raw_duplicate_candidates",
    "raw_duplicate_group_members",
    "raw_duplicate_groups",
    "structured_drafts",
    "structuring_attempts",
    "structuring_job_events",
    "structuring_jobs",
    "structuring_result_drafts",
}


def _config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def apply(database_url: str) -> None:
    command.upgrade(_config(database_url), "head")


def rollback(database_url: str) -> None:
    command.downgrade(_config(database_url), "base")


def _sqlite_tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {str(row[0]) for row in rows}


def check() -> None:
    with tempfile.TemporaryDirectory(prefix="toeflex-migrations-") as directory:
        working = Path(directory)
        cycle_path = working / "cycle.sqlite3"
        cycle_url = f"sqlite:///{cycle_path.as_posix()}"
        apply(cycle_url)
        if _sqlite_tables(cycle_path) != EXPECTED_TABLES:
            raise RuntimeError("migration apply did not create the expected schema")
        rollback(cycle_url)
        if _sqlite_tables(cycle_path) != {"alembic_version"}:
            raise RuntimeError("migration rollback left application tables behind")

        rebuild_path = working / "clean-rebuild.sqlite3"
        apply(f"sqlite:///{rebuild_path.as_posix()}")
        if _sqlite_tables(rebuild_path) != EXPECTED_TABLES:
            raise RuntimeError("clean migration rebuild did not create the expected schema")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("apply", "rollback", "check"))
    parser.add_argument("--database-url", default="sqlite:///.local/toeflex.db")
    args = parser.parse_args(argv)
    if args.action == "apply":
        apply(args.database_url)
    elif args.action == "rollback":
        rollback(args.database_url)
    else:
        check()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
