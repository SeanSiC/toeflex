"""Execute Gate S1 and atomically publish its evidence manifest."""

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

SLICE1_TESTS: tuple[str, ...] = (
    "tests/domain/test_slice1_contracts.py",
    "tests/isolation/test_slice1_authorization.py",
    "tests/integration/test_slice1_content_repository.py",
    "tests/domain/test_slice1_content_lifecycle.py",
    "tests/integration/test_slice1_practice_evaluation.py",
    "tests/integration/test_slice1_learner_state.py",
    "tests/uat/test_slice1_uat.py",
)

SLICE1_MODULE_ROOTS: tuple[Path, ...] = (
    Path("apps/cloud_control_plane/src/toeflex_cloud/content_library"),
    Path("apps/cloud_control_plane/src/toeflex_cloud/identity_institution"),
    Path("apps/cloud_control_plane/src/toeflex_cloud/practice_evaluation"),
    Path("apps/cloud_control_plane/src/toeflex_cloud/learner_model_planning"),
)


def _slice1_module_inputs() -> tuple[Path, ...]:
    """Return every Python source file in the Slice 1 owned modules.

    The module roots themselves are anchored by their package ``__init__.py``
    files below.  Discovering the remaining Python files at Gate construction
    time means a new public seam is automatically included in the digest set.
    """

    inputs: set[Path] = set()
    for root in SLICE1_MODULE_ROOTS:
        package_root = REPOSITORY_ROOT / root
        inputs.add(root / "__init__.py")
        inputs.update(path.relative_to(REPOSITORY_ROOT) for path in package_root.rglob("*.py"))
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
            "pyproject.toml",
            ".python-version",
            ".node-version",
            "uv.lock",
            "apps/web/package.json",
            "apps/web/pnpm-lock.yaml",
            "docs/development/slice1-baseline.md",
            "apps/cloud_control_plane/alembic.ini",
            "apps/cloud_control_plane/migrations/env.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0001_foundation.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0002_slice1_content.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0003_slice1_practice.py",
            "apps/cloud_control_plane/migrations/versions/20260824_0004_slice1_learner_state.py",
            "apps/cloud_control_plane/src/toeflex_cloud/relational.py",
            "tools/migrations.py",
            "tools/run_foundation_gate.py",
            "tools/run_slice1_uat.py",
            "tools/run_slice1_gate.py",
            "tests/uat/test_slice1_gate.py",
            *SLICE1_TESTS,
        )
    ),
    *_slice1_module_inputs(),
)


def default_checks(
    *,
    database_url: str,
    output_root: Path,
    run_id: str,
) -> tuple[GateCheck, ...]:
    """Return the aggregate, targeted, and exact double-UAT Gate checks."""

    uat = (
        sys.executable,
        "tools/run_slice1_uat.py",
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
            "slice1-targeted",
            (sys.executable, "-m", "pytest", *SLICE1_TESTS, "-q"),
        ),
        GateCheck("slice1-uat", uat),
        GateCheck("slice1-uat-rerun", uat),
    )


def _default_output() -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return REPOSITORY_ROOT / ".local" / "gates" / f"slice1-{timestamp}-{uuid.uuid4().hex[:8]}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    parser.add_argument("--uat-database-url")
    parser.add_argument("--uat-output-root", type=Path)
    parser.add_argument("--uat-run-id")
    parser.add_argument(
        "--inject-failure",
        choices=("aggregate", "slice1-targeted", "slice1-uat", "slice1-uat-rerun"),
    )
    args = parser.parse_args(argv)
    output = args.output or _default_output()
    default_database = output.parent / f"{output.name}-uat.sqlite3"
    uat_database_url = args.uat_database_url or f"sqlite:///{default_database}"
    uat_output_root = args.uat_output_root or output.parent / f"{output.name}-uat-runs"
    uat_run_id = args.uat_run_id or f"{output.name}-uat"
    return run_gate(
        output=output,
        checks=default_checks(
            database_url=uat_database_url,
            output_root=uat_output_root,
            run_id=uat_run_id,
        ),
        required_inputs=REQUIRED_INPUTS,
        inject_failure=args.inject_failure,
        gate_name="slice1",
    )


if __name__ == "__main__":
    raise SystemExit(main())
