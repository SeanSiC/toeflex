"""Run the local audited review-import API and its fixed Gate S3 subprocess."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

import uvicorn
from toeflex_cloud.application import create_app
from toeflex_cloud.corpus_intelligence.review_import import (
    GateS3RunResult,
    ReviewImportService,
)

if TYPE_CHECKING:
    from tools.migrations import apply
elif __package__ in (None, ""):
    from migrations import apply
else:
    from tools.migrations import apply

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_ROOT = REPOSITORY_ROOT / "sample_data"
DEFAULT_GATE_OUTPUT_ROOT = REPOSITORY_ROOT / ".local" / "gates"
DEFAULT_DATABASE_URL = f"sqlite:///{REPOSITORY_ROOT / '.local' / 'slice3-review.sqlite3'}"


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _validate_gate_roots(source_root: Path, gate_output_root: Path) -> None:
    source = source_root.resolve()
    output = gate_output_root.resolve()
    if not source.is_dir():
        raise ValueError("Gate S3 source root must be an existing directory")
    if _is_relative_to(output, source) or _is_relative_to(source, output):
        raise ValueError("Gate S3 output must be separate from the read-only source root")
    if any(part.casefold() == "sample_data" for part in output.parts):
        raise ValueError("Gate S3 output must not be written under sample_data")
    if _is_relative_to(output, REPOSITORY_ROOT.resolve()) and not _is_relative_to(
        output,
        (REPOSITORY_ROOT / ".local").resolve(),
    ):
        raise ValueError("repository-local Gate S3 output must be under .local")


def _json_object(path: Path) -> dict[str, object] | None:
    try:
        value = json.loads(path.read_bytes())
    except OSError, TypeError, ValueError, json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    return cast(dict[str, object], value)


def classify_gate_result(
    *,
    exit_code: int,
    gate_output: Path,
    review_bundle: Path,
) -> GateS3RunResult:
    """Classify a completed Gate without hiding infrastructure or test failures."""

    gate = _json_object(gate_output / "run_manifest.json")
    review = _json_object(review_bundle / "run_manifest.json")
    status: Literal["passed", "review_required", "failed"] = "failed"
    if gate is not None and review is not None:
        checks = gate.get("checks")
        check_rows = checks if isinstance(checks, list) else []
        failed_names = {
            str(row.get("name"))
            for row in check_rows
            if isinstance(row, dict) and row.get("exit_code") != 0
        }
        if exit_code == 0 and gate.get("complete") is True and review.get("status") == "passed":
            status = "passed"
        elif (
            failed_names == {"slice3-acceptance"}
            and review.get("error") is None
            and review.get("review_required") is True
        ):
            status = "review_required"
    return GateS3RunResult(
        status=status,
        output_root=str(gate_output.resolve()),
        review_bundle_root=str(review_bundle.resolve()),
        exit_code=exit_code,
    )


class SubprocessGateS3Runner:
    """Invoke only the repository-owned Gate command with fixed arguments."""

    def __init__(self, *, source_root: Path, gate_output_root: Path) -> None:
        _validate_gate_roots(source_root, gate_output_root)
        self._source_root = source_root.resolve()
        self._gate_output_root = gate_output_root.resolve()

    def run(self, *, import_id: str, database_url: str) -> GateS3RunResult:
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        suffix = import_id.rsplit("-", 1)[-1][:12]
        name = f"slice3-review-{timestamp}-{suffix}"
        gate_output = self._gate_output_root / name
        review_bundle = self._gate_output_root / f"{name}-uat-runs"
        run_id = f"{name}-uat"
        completed = subprocess.run(
            (
                sys.executable,
                "tools/run_slice3_gate.py",
                "--source-root",
                str(self._source_root),
                "--output",
                str(gate_output),
                "--uat-output-root",
                str(review_bundle),
                "--uat-run-id",
                run_id,
                "--database-url",
                database_url,
            ),
            cwd=REPOSITORY_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        return classify_gate_result(
            exit_code=completed.returncode,
            gate_output=gate_output,
            review_bundle=review_bundle,
        )


def main(argv: tuple[str, ...] | list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-slice3-review-api")
    parser.add_argument("--review-bundle-root", type=Path, required=True)
    parser.add_argument("--database-url", default=DEFAULT_DATABASE_URL)
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument("--gate-output-root", type=Path, default=DEFAULT_GATE_OUTPUT_ROOT)
    parser.add_argument("--reviewer-user-id", action="append", required=True)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    apply(args.database_url)
    service = ReviewImportService(
        review_bundle_root=args.review_bundle_root,
        database_url=args.database_url,
        allowed_reviewer_user_ids=frozenset(args.reviewer_user_id),
        gate_runner=SubprocessGateS3Runner(
            source_root=args.source_root,
            gate_output_root=args.gate_output_root,
        ),
    )
    uvicorn.run(create_app(service), host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
