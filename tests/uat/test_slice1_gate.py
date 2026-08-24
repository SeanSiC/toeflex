"""Gate S1 command composition and manifest-label checks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tools.run_foundation_gate import GateCheck, run_gate
from tools.run_slice1_gate import (
    REPOSITORY_ROOT,
    REQUIRED_INPUTS,
    SLICE1_MODULE_ROOTS,
    default_checks,
)


def test_slice1_checks_include_targeted_and_identical_double_uat(tmp_path: Path) -> None:
    checks = default_checks(
        database_url=f"sqlite:///{tmp_path / 'slice1.sqlite3'}",
        output_root=tmp_path / "runs",
        run_id="slice1-gate-test",
    )
    assert tuple(check.name for check in checks) == (
        "aggregate",
        "slice1-targeted",
        "slice1-uat",
        "slice1-uat-rerun",
    )
    assert checks[2].argv == checks[3].argv
    assert "tests/uat/test_slice1_uat.py" in checks[1].argv


def test_gate_manifest_records_slice1_identity(tmp_path: Path) -> None:
    output = tmp_path / "slice1-gate"
    assert (
        run_gate(
            output=output,
            checks=(GateCheck("accepted", (sys.executable, "-c", "raise SystemExit(0)")),),
            required_inputs=(),
            gate_name="slice1",
        )
        == 0
    )
    manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["gate"] == "slice1"
    assert manifest["status"] == "passed"
    assert manifest["complete"] is True


def test_required_inputs_cover_slice1_modules_and_evidence_doc() -> None:
    required_inputs = set(REQUIRED_INPUTS)
    module_python_files = {
        path.relative_to(REPOSITORY_ROOT)
        for module_root in SLICE1_MODULE_ROOTS
        for path in (REPOSITORY_ROOT / module_root).rglob("*.py")
    }

    assert module_python_files <= required_inputs
    assert Path("docs/development/slice1-baseline.md") in required_inputs
    assert Path("apps/cloud_control_plane/alembic.ini") in required_inputs
    assert Path("apps/cloud_control_plane/migrations/env.py") in required_inputs
    assert (
        Path("apps/cloud_control_plane/migrations/versions/20260824_0001_foundation.py")
        in required_inputs
    )
    assert Path("apps/cloud_control_plane/src/toeflex_cloud/relational.py") in required_inputs
    assert len(REQUIRED_INPUTS) == len(required_inputs)
    assert all(
        ".local" not in path.parts and "sample_data" not in path.parts for path in required_inputs
    )
