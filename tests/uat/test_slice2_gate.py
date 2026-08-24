"""Gate S2 command composition and locked-input coverage tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from tools.run_foundation_gate import GateCheck, run_gate
from tools.run_slice2_gate import (
    REPOSITORY_ROOT,
    REQUIRED_INPUTS,
    SLICE2_MODULE_ROOTS,
    default_checks,
)


def test_slice2_checks_include_real_double_uat_and_slice1_regression(tmp_path: Path) -> None:
    checks = default_checks(
        fixture_manifest=tmp_path / "fixture.json",
        helper=tmp_path / "helper",
        database_url=f"sqlite:///{tmp_path / 'slice2.sqlite3'}",
        output_root=tmp_path / "runs",
        run_id="slice2-gate-test",
        slice1_output=tmp_path / "slice1-regression",
    )
    assert tuple(check.name for check in checks) == (
        "aggregate",
        "slice2-targeted",
        "apple-helper-build",
        "slice2-real-uat",
        "slice2-real-uat-rerun",
        "slice1-regression",
    )
    assert checks[3].argv == checks[4].argv
    assert "tests/integration/test_processing_node_coordinator.py" in checks[1].argv
    assert checks[-1].argv[1] == "tools/run_slice1_gate.py"


def test_gate_manifest_records_slice2_identity(tmp_path: Path) -> None:
    output = tmp_path / "slice2-gate"
    assert (
        run_gate(
            output=output,
            checks=(GateCheck("accepted", (sys.executable, "-c", "raise SystemExit(0)")),),
            required_inputs=(),
            gate_name="slice2",
        )
        == 0
    )
    manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["gate"] == "slice2"
    assert manifest["status"] == "passed"
    assert manifest["complete"] is True


def test_required_inputs_cover_slice2_modules_contracts_and_evidence_doc() -> None:
    required_inputs = set(REQUIRED_INPUTS)
    module_python_files = {
        path.relative_to(REPOSITORY_ROOT)
        for module_root in SLICE2_MODULE_ROOTS
        for path in (REPOSITORY_ROOT / module_root).rglob("*.py")
    }
    assert module_python_files <= required_inputs
    assert Path("docs/development/slice2-baseline.md") in required_inputs
    assert Path("apps/processing_node/native/apple_pdf_vision.swift") in required_inputs
    assert Path("contracts/v1/processing_node_capability.schema.json") in required_inputs
    assert Path("tools/run_slice2_uat.py") in required_inputs
    assert len(REQUIRED_INPUTS) == len(required_inputs)
    assert all(
        ".local" not in path.parts and "sample_data" not in path.parts for path in required_inputs
    )
