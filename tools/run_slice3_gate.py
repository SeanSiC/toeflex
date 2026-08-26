"""Execute Gate S3 checks and atomically publish its evidence manifest."""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tools.run_foundation_gate import GateCheck, run_gate
elif __package__ in (None, ""):
    from run_foundation_gate import GateCheck, run_gate
else:
    from tools.run_foundation_gate import GateCheck, run_gate

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

SLICE3_TESTS: tuple[str, ...] = (
    "tests/domain/test_slice3_inventory.py",
    "tests/integration/test_slice3_inventory_repository.py",
    "tests/integration/test_slice3_inventory_cli.py",
    "tests/domain/test_slice3_occurrences.py",
    "tests/integration/test_slice3_occurrence_repository.py",
    "tests/integration/test_slice3_occurrences_cli.py",
    "tests/domain/test_slice3_discovery.py",
    "tests/integration/test_slice3_discovery_repository.py",
    "tests/integration/test_slice3_discovery_cli.py",
    "tests/domain/test_slice3_question_occurrences.py",
    "tests/integration/test_slice3_question_occurrences_repository.py",
    "tests/integration/test_slice3_question_occurrences_cli.py",
    "tests/domain/test_slice3_vector_projection.py",
    "tests/integration/test_slice3_vector_projection_cli.py",
    "tests/domain/test_slice3_clustering.py",
    "tests/integration/test_slice3_clustering_repository.py",
    "tests/integration/test_slice3_clustering_cli.py",
    "tests/domain/test_slice3_blueprint.py",
    "tests/integration/test_slice3_blueprint_repository.py",
    "tests/integration/test_slice3_blueprint_cli.py",
    "tests/domain/test_slice3_reproducibility.py",
    "tests/domain/test_slice3_review_import_domain.py",
    "tests/integration/test_slice3_review_import_repository.py",
    "tests/integration/test_slice3_review_import_service.py",
    "tests/contract/test_slice3_review_import_api.py",
    "tests/uat/test_slice3_gate.py",
    "tests/uat/test_slice3_review_api.py",
    "tests/integration/test_migrations.py",
)

SLICE3_MODULE_ROOTS: tuple[Path, ...] = (
    Path("apps/cloud_control_plane/src/toeflex_cloud/corpus_intelligence"),
)


def _slice3_module_inputs() -> tuple[Path, ...]:
    inputs: set[Path] = set()
    for root in SLICE3_MODULE_ROOTS:
        inputs.update(
            path.relative_to(REPOSITORY_ROOT) for path in (REPOSITORY_ROOT / root).rglob("*.py")
        )
    return tuple(sorted(inputs))


def _review_web_inputs() -> tuple[Path, ...]:
    root = REPOSITORY_ROOT / "apps" / "web"
    inputs = {
        path.relative_to(REPOSITORY_ROOT)
        for path in (root / "src").rglob("*")
        if path.is_file() and path.suffix in {".css", ".ts", ".tsx"}
    }
    inputs.update(
        Path("apps/web") / name
        for name in (
            ".prettierignore",
            ".prettierrc.json",
            "eslint.config.js",
            "index.html",
            "package.json",
            "pnpm-lock.yaml",
            "tsconfig.json",
            "vite.config.ts",
            "vitest.config.ts",
        )
    )
    return tuple(sorted(inputs))


REQUIRED_INPUTS: tuple[Path, ...] = (
    *tuple(
        Path(value)
        for value in (
            "AGENTS.md",
            "CONTEXT.md",
            "TOEFLEX_PRODUCT_SPEC_v0.1.md",
            "TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md",
            "TOEFLEX_IMPLEMENTATION_PLAN_v0.1.md",
            "docs/adr/0001-hybrid-persistence.md",
            "docs/adr/0002-corpus-derived-blueprint.md",
            "docs/adr/0003-cloud-control-plane-local-workers.md",
            "docs/adr/0004-application-workspace.md",
            "docs/adr/0005-persistence-and-workflow.md",
            "docs/adr/0006-identity-agents-and-configuration.md",
            "docs/adr/0007-processing-node-runtime.md",
            "docs/development/development-baseline.md",
            "docs/development/slice1-baseline.md",
            "docs/development/slice2-baseline.md",
            "docs/development/slice3-baseline.md",
            "pyproject.toml",
            ".python-version",
            ".node-version",
            "uv.lock",
            "apps/cloud_control_plane/alembic.ini",
            "apps/cloud_control_plane/migrations/env.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0007_slice3_corpus_snapshot.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0008_slice3_exam_occurrences.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0009_slice3_broad_discovery.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0010_slice3_question_occurrences.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0011_slice3_question_clusters.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0012_slice3_blueprint.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0013_slice3_review_import.py",
            "apps/cloud_control_plane/src/toeflex_cloud/application.py",
            "tools/migrations.py",
            "tools/run_foundation_gate.py",
            "tools/run_slice3_inventory.py",
            "tools/run_slice3_occurrences.py",
            "tools/run_slice3_discovery.py",
            "tools/run_slice3_question_occurrences.py",
            "tools/run_slice3_vector_projection.py",
            "tools/run_slice3_clustering.py",
            "tools/run_slice3_blueprint.py",
            "tools/run_slice3_uat.py",
            "tools/run_slice3_gate.py",
            "tools/run_slice3_review_api.py",
            *SLICE3_TESTS,
        )
    ),
    *_slice3_module_inputs(),
    *_review_web_inputs(),
)


def default_checks(
    *,
    source_root: Path,
    output_root: Path,
    run_id: str,
    database_url: str | None = None,
) -> tuple[GateCheck, ...]:
    uat_values = [
        sys.executable,
        "tools/run_slice3_uat.py",
        "--source-root",
        str(source_root),
        "--output-root",
        str(output_root),
        "--run-id",
        run_id,
    ]
    if database_url is not None:
        uat_values.extend(("--database-url", database_url))
    uat = tuple(uat_values)
    diagnostic_uat = (*uat, "--allow-blocked")
    acceptance = (*uat, "--verify-existing")
    return (
        GateCheck("aggregate", (sys.executable, "tools/dev.py", "check")),
        GateCheck(
            "slice3-targeted",
            (sys.executable, "-m", "pytest", *SLICE3_TESTS, "-q"),
        ),
        GateCheck("slice3-real-uat", diagnostic_uat),
        GateCheck("slice3-real-uat-rerun", diagnostic_uat),
        GateCheck("slice3-acceptance", acceptance),
    )


def _default_output() -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return REPOSITORY_ROOT / ".local" / "gates" / f"slice3-{timestamp}-{uuid.uuid4().hex[:8]}"


def main(argv: tuple[str, ...] | list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-gate")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source-root", type=Path, default=REPOSITORY_ROOT / "sample_data")
    parser.add_argument("--uat-output-root", type=Path)
    parser.add_argument("--uat-run-id")
    parser.add_argument(
        "--database-url",
        help="optional pre-migrated review database used by the Slice 3 UAT chain",
    )
    parser.add_argument(
        "--inject-failure",
        choices=(
            "aggregate",
            "slice3-targeted",
            "slice3-real-uat",
            "slice3-real-uat-rerun",
            "slice3-acceptance",
        ),
    )
    args = parser.parse_args(argv)
    output = args.output or _default_output()
    uat_output = args.uat_output_root or output.parent / f"{output.name}-uat-runs"
    run_id = args.uat_run_id or f"{output.name}-uat"
    checks = default_checks(
        source_root=args.source_root.resolve(),
        output_root=uat_output.resolve(),
        run_id=run_id,
        database_url=args.database_url,
    )
    return run_gate(
        output=output,
        checks=checks,
        required_inputs=REQUIRED_INPUTS,
        inject_failure=args.inject_failure,
        gate_name="slice3",
    )


if __name__ == "__main__":
    raise SystemExit(main())
