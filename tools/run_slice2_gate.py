"""Execute Gate S2 and atomically publish its evidence manifest."""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Sequence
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

SLICE2_TESTS: tuple[str, ...] = (
    "tests/contract/test_versioned_contracts.py",
    "tests/contract/test_structuring_job_result_contracts.py",
    "tests/integration/test_slice2_orchestration.py",
    "tests/integration/test_processing_node_coordinator.py",
    "tests/domain/test_reading_perception.py",
    "tests/integration/test_slice2_content_ingestion.py",
    "tests/uat/test_slice2_gate.py",
)

SLICE2_MODULE_ROOTS: tuple[Path, ...] = (
    Path("packages/contracts/src/toeflex_contracts"),
    Path("apps/cloud_control_plane/src/toeflex_cloud/structuring_orchestration"),
    Path("apps/cloud_control_plane/src/toeflex_cloud/content_library"),
    Path("apps/processing_node/src/toeflex_processing_node"),
)


def _slice2_module_inputs() -> tuple[Path, ...]:
    inputs: set[Path] = set()
    for root in SLICE2_MODULE_ROOTS:
        inputs.update(
            path.relative_to(REPOSITORY_ROOT) for path in (REPOSITORY_ROOT / root).rglob("*.py")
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
            "pyproject.toml",
            ".python-version",
            ".node-version",
            "uv.lock",
            "apps/web/package.json",
            "apps/web/pnpm-lock.yaml",
            "apps/cloud_control_plane/alembic.ini",
            "apps/cloud_control_plane/migrations/env.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0005_slice2_orchestration.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0006_slice2_content_ingestion.py",
            "apps/processing_node/native/apple_pdf_vision.swift",
            "contracts/v1/structuring_job.schema.json",
            "contracts/v1/artifact_manifest.schema.json",
            "contracts/v1/processing_node_capability.schema.json",
            "tools/build_apple_pdf_vision.py",
            "tools/benchmark_reading_perception.py",
            "tools/run_foundation_gate.py",
            "tools/run_slice1_gate.py",
            "tools/run_slice2_uat.py",
            "tools/run_slice2_gate.py",
            "tools/migrations.py",
            "tools/validate_contracts.py",
            *SLICE2_TESTS,
        )
    ),
    *_slice2_module_inputs(),
)


def default_checks(
    *,
    fixture_manifest: Path,
    helper: Path,
    database_url: str,
    output_root: Path,
    run_id: str,
    slice1_output: Path,
) -> tuple[GateCheck, ...]:
    uat = (
        sys.executable,
        "tools/run_slice2_uat.py",
        "--fixture-manifest",
        str(fixture_manifest),
        "--helper",
        str(helper),
        "--database-url",
        database_url,
        "--output-root",
        str(output_root),
        "--run-id",
        run_id,
    )
    return (
        GateCheck("aggregate", (sys.executable, "tools/dev.py", "check")),
        GateCheck(
            "slice2-targeted",
            (sys.executable, "-m", "pytest", *SLICE2_TESTS, "-q"),
        ),
        GateCheck(
            "apple-helper-build",
            (
                sys.executable,
                "tools/build_apple_pdf_vision.py",
                "--output",
                str(helper),
            ),
        ),
        GateCheck("slice2-real-uat", uat),
        GateCheck("slice2-real-uat-rerun", uat),
        GateCheck(
            "slice1-regression",
            (
                sys.executable,
                "tools/run_slice1_gate.py",
                "--output",
                str(slice1_output),
            ),
        ),
    )


def _default_output() -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return REPOSITORY_ROOT / ".local" / "gates" / f"slice2-{timestamp}-{uuid.uuid4().hex[:8]}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--fixture-manifest",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "slice2-real-sample.json",
    )
    parser.add_argument(
        "--helper",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "bin" / "apple-pdf-vision",
    )
    parser.add_argument("--uat-database-url")
    parser.add_argument("--uat-output-root", type=Path)
    parser.add_argument("--uat-run-id")
    parser.add_argument(
        "--inject-failure",
        choices=(
            "aggregate",
            "slice2-targeted",
            "apple-helper-build",
            "slice2-real-uat",
            "slice2-real-uat-rerun",
            "slice1-regression",
        ),
    )
    args = parser.parse_args(argv)
    output = args.output or _default_output()
    database = output.parent / f"{output.name}-uat.sqlite3"
    database_url = args.uat_database_url or f"sqlite:///{database}"
    output_root = args.uat_output_root or output.parent / f"{output.name}-uat-runs"
    run_id = args.uat_run_id or f"{output.name}-uat"
    checks = default_checks(
        fixture_manifest=args.fixture_manifest.resolve(),
        helper=args.helper.resolve(),
        database_url=database_url,
        output_root=output_root.resolve(),
        run_id=run_id,
        slice1_output=output.parent / f"{output.name}-slice1-regression",
    )
    return run_gate(
        output=output,
        checks=checks,
        required_inputs=REQUIRED_INPUTS,
        inject_failure=args.inject_failure,
        gate_name="slice2",
    )


if __name__ == "__main__":
    raise SystemExit(main())
