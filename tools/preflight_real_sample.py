"""Run the read-only real-sample preflight from an ignored selection manifest."""

import argparse
import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from toeflex_foundation import (
    DefaultPreflightPolicy,
    PreflightRequest,
    SourceInput,
    preflight_or_raise,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = (REPOSITORY_ROOT / "sample_data").resolve()
LOCAL_OUTPUT_ROOT = (REPOSITORY_ROOT / ".local").resolve()


def _git_check(args: Sequence[str]) -> bool:
    result = subprocess.run(
        ["git", *args],
        cwd=REPOSITORY_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def _tracked(path: Path) -> bool:
    try:
        relative = path.absolute().relative_to(REPOSITORY_ROOT).as_posix()
    except ValueError:
        return True
    return _git_check(("ls-files", "--error-unmatch", "--", relative))


def _output_allowed(path: Path) -> bool:
    absolute = path.absolute()
    if absolute != LOCAL_OUTPUT_ROOT and LOCAL_OUTPUT_ROOT not in absolute.parents:
        return False
    relative = absolute.relative_to(REPOSITORY_ROOT).as_posix()
    return _git_check(("check-ignore", "--no-index", "--quiet", relative))


def _mapping(value: Any, *, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field} must be an object")
    return value


def _string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


def load_request(path: Path) -> PreflightRequest:
    raw = json.loads(path.read_text(encoding="utf-8"))
    manifest = _mapping(raw, field="manifest")
    if manifest.get("schema_version") != "foundation.real-sample-selection.v1":
        raise ValueError("unsupported real-sample selection schema_version")
    source_mode = _string(manifest.get("source_mode"), field="source_mode")
    inputs_raw = manifest.get("inputs")
    if not isinstance(inputs_raw, list) or not inputs_raw:
        raise ValueError("inputs must be a non-empty list")

    inputs: list[SourceInput] = []
    for index, value in enumerate(inputs_raw):
        item = _mapping(value, field=f"inputs[{index}]")
        relative = Path(_string(item.get("path"), field=f"inputs[{index}].path"))
        if relative.is_absolute():
            raise ValueError("real-sample input paths must be repository-relative")
        absolute = (REPOSITORY_ROOT / relative).resolve()
        if absolute != SAMPLE_ROOT and SAMPLE_ROOT not in absolute.parents:
            raise ValueError("real-sample inputs must remain under sample_data")
        inputs.append(
            SourceInput(
                absolute,
                _string(item.get("sha256"), field=f"inputs[{index}].sha256"),
            )
        )

    output_relative = Path(_string(manifest.get("output_root"), field="output_root"))
    if output_relative.is_absolute():
        raise ValueError("output_root must be repository-relative")
    policy = DefaultPreflightPolicy(
        tracked_checker=_tracked,
        write_required_checker=lambda _path: source_mode != "read_only",
        output_checker=_output_allowed,
    )
    return PreflightRequest(
        inputs,
        (REPOSITORY_ROOT / output_relative).resolve(),
        policy=policy,
        require_hashes=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args(argv)
    report = preflight_or_raise(load_request(args.manifest))
    print(
        json.dumps(
            {
                "status": "passed",
                "input_count": len(report.input_hashes),
                "source_hashes": sorted(report.input_hashes.values()),
                "checked_output_file_count": len(report.checked_output_files),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
