"""Execute the complete Phase F Gate and atomically publish its attempt manifest."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class GateCheck:
    name: str
    argv: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    argv: tuple[str, ...]
    exit_code: int
    duration_seconds: float


def default_checks(real_sample_manifest: Path | None = None) -> tuple[GateCheck, ...]:
    checks = [
        GateCheck("aggregate", (sys.executable, "tools/dev.py", "check")),
        GateCheck("cloud-deployable", ("toeflex-cloud", "health")),
        GateCheck("processing-node-deployable", ("toeflex-processing-node", "health")),
        GateCheck("atomic-sample", (sys.executable, "tools/sample_run.py")),
    ]
    if real_sample_manifest is not None:
        checks.append(
            GateCheck(
                "real-sample-preflight",
                (
                    sys.executable,
                    "tools/preflight_real_sample.py",
                    "--manifest",
                    str(real_sample_manifest),
                ),
            )
        )
    return tuple(checks)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _required_input_digests(paths: Sequence[Path]) -> dict[str, str]:
    digests: dict[str, str] = {}
    for path in paths:
        absolute = path if path.is_absolute() else REPOSITORY_ROOT / path
        if not absolute.is_file():
            raise FileNotFoundError(f"required locked input is missing: {path}")
        digests[absolute.relative_to(REPOSITORY_ROOT).as_posix()] = _sha256(absolute)
    return digests


def _publish_manifest(destination: Path, payload: dict[str, object]) -> None:
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(f"Gate output already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.parent / f".{destination.name}.staging-{uuid.uuid4().hex}"
    staging.mkdir()
    manifest = staging / "run_manifest.json"
    with manifest.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staging, destination)


def run_gate(
    *,
    output: Path,
    checks: Sequence[GateCheck],
    required_inputs: Sequence[Path],
    inject_failure: str | None = None,
    gate_name: str = "foundation",
) -> int:
    run_id = str(uuid.uuid4())
    started_at = datetime.now(UTC)
    results: list[CheckResult] = []
    status = "passed"

    try:
        input_digests = _required_input_digests(required_inputs)
    except (FileNotFoundError, ValueError) as error:
        input_digests = {}
        status = "failed"
        results.append(CheckResult("locked-inputs", (), 98, 0.0))
        print(str(error), file=sys.stderr)

    if status == "passed":
        for check in checks:
            started = time.monotonic()
            if check.name == inject_failure:
                exit_code = 97
            else:
                try:
                    exit_code = subprocess.run(
                        check.argv,
                        cwd=REPOSITORY_ROOT,
                        check=False,
                    ).returncode
                except OSError:
                    exit_code = 96
            duration = round(time.monotonic() - started, 6)
            results.append(CheckResult(check.name, check.argv, exit_code, duration))
            if exit_code != 0:
                status = "failed"
                break

    completed_at = datetime.now(UTC)
    payload: dict[str, object] = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "gate": gate_name,
        "status": status,
        "complete": status == "passed",
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "input_digests": input_digests,
        "checks": [asdict(result) for result in results],
    }
    _publish_manifest(output, payload)
    print(f"{gate_name} gate: {status}; manifest={output}")
    return 0 if status == "passed" else 1


def _default_output() -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return REPOSITORY_ROOT / ".local" / "gates" / f"foundation-{timestamp}-{uuid.uuid4().hex[:8]}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--real-sample-manifest", type=Path)
    parser.add_argument(
        "--inject-failure",
        choices=("aggregate", "cloud-deployable", "processing-node-deployable", "atomic-sample"),
    )
    args = parser.parse_args(argv)
    required_inputs = (
        Path("AGENTS.md"),
        Path("CONTEXT.md"),
        Path("TOEFLEX_PRODUCT_SPEC_v0.1.md"),
        Path("TOEFLEX_SYSTEM_ARCHITECTURE_v0.1.md"),
        Path("TOEFLEX_IMPLEMENTATION_PLAN_v0.1.md"),
        Path("docs/adr/0001-hybrid-persistence.md"),
        Path("docs/adr/0002-corpus-derived-blueprint.md"),
        Path("docs/adr/0003-cloud-control-plane-local-workers.md"),
        Path("docs/adr/0004-application-workspace.md"),
        Path("docs/adr/0005-persistence-and-workflow.md"),
        Path("docs/adr/0006-identity-agents-and-configuration.md"),
        Path("docs/adr/0007-processing-node-runtime.md"),
        Path("pyproject.toml"),
        Path(".python-version"),
        Path(".node-version"),
        Path("uv.lock"),
        Path("apps/web/package.json"),
        Path("apps/web/pnpm-lock.yaml"),
        Path("contracts/v1/structuring_job.schema.json"),
        Path("contracts/v1/artifact_manifest.schema.json"),
        Path("contracts/v1/run_manifest.schema.json"),
        Path("contracts/v1/quality_finding.schema.json"),
        Path("contracts/v1/error_outcome.schema.json"),
        Path("docs/development/development-baseline.md"),
        Path("docs/development/repository-baseline.md"),
    )
    output = args.output or _default_output()
    return run_gate(
        output=output,
        checks=default_checks(args.real_sample_manifest),
        required_inputs=required_inputs,
        inject_failure=args.inject_failure,
    )


if __name__ == "__main__":
    raise SystemExit(main())
