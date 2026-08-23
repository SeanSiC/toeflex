"""One cross-platform command surface for Phase F development checks."""

import argparse
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class CommandSpec:
    name: str
    argv: tuple[str, ...]


COMMANDS = {
    "safety": CommandSpec("safety", (sys.executable, "tools/repository_safety.py")),
    "format": CommandSpec("format", ("ruff", "format", "--check", ".")),
    "lint": CommandSpec("lint", ("ruff", "check", ".")),
    "typecheck": CommandSpec("typecheck", ("mypy", "apps", "packages", "tools", "tests")),
    "contracts": CommandSpec("contracts", (sys.executable, "tools/validate_contracts.py")),
    "migrations": CommandSpec("migrations", (sys.executable, "tools/migrations.py", "check")),
    "sample": CommandSpec("sample", (sys.executable, "tools/sample_run.py")),
    "test": CommandSpec("test", ("pytest", "-q")),
    "web": CommandSpec("web", ("pnpm", "--dir", "apps/web", "check")),
}
CHECK_ORDER = (
    "safety",
    "format",
    "lint",
    "typecheck",
    "contracts",
    "migrations",
    "sample",
    "test",
    "web",
)
Executor = Callable[[CommandSpec], int]


def execute(spec: CommandSpec) -> int:
    started = time.monotonic()
    print(f"[{spec.name}] {' '.join(spec.argv)}", flush=True)
    result = subprocess.run(spec.argv, cwd=REPOSITORY_ROOT, check=False)
    duration = time.monotonic() - started
    print(f"[{spec.name}] exit={result.returncode} duration={duration:.2f}s", flush=True)
    return result.returncode


def run_aggregate(*, executor: Executor = execute, inject_failure: str | None = None) -> int:
    for name in CHECK_ORDER:
        if name == inject_failure:
            print(f"[{name}] injected failure", flush=True)
            return 97
        return_code = executor(COMMANDS[name])
        if return_code != 0:
            return return_code
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="toeflex-dev")
    parser.add_argument("command", choices=("check", *COMMANDS))
    parser.add_argument("--inject-failure", choices=CHECK_ORDER)
    args = parser.parse_args(argv)
    if args.command == "check":
        return run_aggregate(inject_failure=args.inject_failure)
    if args.inject_failure == args.command:
        return 97
    return execute(COMMANDS[args.command])


if __name__ == "__main__":
    raise SystemExit(main())
