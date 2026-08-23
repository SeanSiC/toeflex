import json
import sys
from pathlib import Path

from tools.run_foundation_gate import GateCheck, run_gate


def test_gate_runner_writes_failed_manifest_and_returns_nonzero(tmp_path: Path) -> None:
    output = tmp_path / "failed-gate"
    checks = (
        GateCheck("accepted", (sys.executable, "-c", "raise SystemExit(0)")),
        GateCheck("rejected", (sys.executable, "-c", "raise SystemExit(0)")),
    )

    assert (
        run_gate(
            output=output,
            checks=checks,
            required_inputs=(),
            inject_failure="rejected",
        )
        == 1
    )

    manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert manifest["complete"] is False
    assert manifest["checks"][-1]["name"] == "rejected"
    assert manifest["checks"][-1]["exit_code"] == 97


def test_gate_runner_publishes_passing_attempt_atomically(tmp_path: Path) -> None:
    output = tmp_path / "passed-gate"
    assert (
        run_gate(
            output=output,
            checks=(GateCheck("accepted", (sys.executable, "-c", "raise SystemExit(0)")),),
            required_inputs=(),
        )
        == 0
    )

    manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "passed"
    assert manifest["complete"] is True
    assert not list(tmp_path.glob(".*.staging-*"))


def test_gate_runner_records_missing_command_as_a_failed_attempt(tmp_path: Path) -> None:
    output = tmp_path / "missing-command"
    assert (
        run_gate(
            output=output,
            checks=(GateCheck("missing", ("definitely-not-a-toeflex-command",)),),
            required_inputs=(),
        )
        == 1
    )

    manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert manifest["complete"] is False
    assert manifest["checks"][0]["exit_code"] == 96
