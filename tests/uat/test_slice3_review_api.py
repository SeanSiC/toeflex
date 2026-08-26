"""Gate S3 result classification tests for the local review-import runner."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.run_slice3_review_api import classify_gate_result

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _manifest(root: Path, name: str, payload: object) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(json.dumps(payload), encoding="utf-8")


def _gate_checks(*failed: str) -> list[dict[str, object]]:
    names = ("aggregate", "slice3-targeted", "slice3-real-uat", "slice3-acceptance")
    return [{"name": name, "exit_code": 1 if name in failed else 0} for name in names]


def test_documented_review_api_script_entrypoint_is_runnable() -> None:
    completed = subprocess.run(
        (sys.executable, "tools/run_slice3_review_api.py", "--help"),
        cwd=_REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    assert "toeflex-slice3-review-api" in completed.stdout


def test_classifier_reports_passed_gate(tmp_path: Path) -> None:
    gate_output = tmp_path / "gate"
    review_bundle = tmp_path / "review-bundle"
    _manifest(
        gate_output,
        "run_manifest.json",
        {"complete": True, "checks": _gate_checks()},
    )
    _manifest(review_bundle, "run_manifest.json", {"status": "passed", "error": None})

    result = classify_gate_result(
        exit_code=0,
        gate_output=gate_output,
        review_bundle=review_bundle,
    )

    assert result.status == "passed"
    assert result.exit_code == 0
    assert result.output_root == str(gate_output.resolve())
    assert result.review_bundle_root == str(review_bundle.resolve())


def test_classifier_reports_review_required_only_for_final_acceptance_blocker(
    tmp_path: Path,
) -> None:
    gate_output = tmp_path / "gate"
    review_bundle = tmp_path / "review-bundle"
    _manifest(
        gate_output,
        "run_manifest.json",
        {"complete": False, "checks": _gate_checks("slice3-acceptance")},
    )
    _manifest(
        review_bundle,
        "run_manifest.json",
        {"status": "failed", "review_required": True, "error": None},
    )

    result = classify_gate_result(
        exit_code=1,
        gate_output=gate_output,
        review_bundle=review_bundle,
    )

    assert result.status == "review_required"


@pytest.mark.parametrize(
    ("failed_checks", "review_manifest"),
    [
        (("aggregate",), {"status": "failed", "review_required": True, "error": None}),
        (("slice3-acceptance",), {"status": "failed", "review_required": True, "error": "boom"}),
    ],
)
def test_classifier_reports_failed_for_earlier_or_infrastructure_failure(
    tmp_path: Path,
    failed_checks: tuple[str, ...],
    review_manifest: dict[str, object],
) -> None:
    gate_output = tmp_path / "gate"
    review_bundle = tmp_path / "review-bundle"
    _manifest(
        gate_output,
        "run_manifest.json",
        {"complete": False, "checks": _gate_checks(*failed_checks)},
    )
    _manifest(review_bundle, "run_manifest.json", review_manifest)

    result = classify_gate_result(
        exit_code=1,
        gate_output=gate_output,
        review_bundle=review_bundle,
    )

    assert result.status == "failed"


def test_classifier_reports_failed_when_manifests_are_missing(tmp_path: Path) -> None:
    result = classify_gate_result(
        exit_code=1,
        gate_output=tmp_path / "missing-gate",
        review_bundle=tmp_path / "missing-review-bundle",
    )

    assert result.status == "failed"
