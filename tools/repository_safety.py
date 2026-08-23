"""Verify Phase F tracking boundaries without reading real source content."""

import subprocess
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
IGNORE_PROBES = (
    ".DS_Store",
    "sample_data/authorized-source.pdf",
    ".env",
    "secrets/value.txt",
    "models/model.bin",
    ".local/toeflex.db",
    "runs/example/run_manifest.json",
    "transcripts/example.json",
    "learner_recordings/example.wav",
)
FORBIDDEN_TRACKED_PARTS = {
    ".DS_Store",
    ".env",
    ".local",
    "credentials",
    "learner_recordings",
    "models",
    "runs",
    "sample_data",
    "secrets",
    "transcripts",
    "uat_output",
}
FORBIDDEN_DATABASE_ENDINGS = (
    ".db",
    ".db-shm",
    ".db-wal",
    ".sqlite",
    ".sqlite-shm",
    ".sqlite-wal",
    ".sqlite3",
    ".sqlite3-shm",
    ".sqlite3-wal",
)


def _git(args: Sequence[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPOSITORY_ROOT,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )


def verify_ignore_rules() -> None:
    for probe in IGNORE_PROBES:
        result = _git(("check-ignore", "--no-index", "--quiet", probe))
        if result.returncode != 0:
            raise RuntimeError(f"required ignore rule is missing for safe probe: {probe}")


def verify_tracked_inventory() -> None:
    result = _git(("ls-files", "-z"))
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "unable to inventory tracked files")
    for raw_path in result.stdout.split("\0"):
        if not raw_path:
            continue
        path = PurePosixPath(raw_path)
        if FORBIDDEN_TRACKED_PARTS.intersection(path.parts):
            raise RuntimeError(f"unsafe tracked path: {raw_path}")
        if path.name.lower().endswith(FORBIDDEN_DATABASE_ENDINGS):
            raise RuntimeError(f"tracked local database: {raw_path}")


def verify_patch_integrity() -> None:
    result = _git(("diff", "--check"))
    if result.returncode != 0:
        raise RuntimeError(result.stdout.strip() or result.stderr.strip())
    staged = _git(("diff", "--cached", "--check"))
    if staged.returncode != 0:
        raise RuntimeError(staged.stdout.strip() or staged.stderr.strip())


def main() -> int:
    verify_ignore_rules()
    verify_tracked_inventory()
    verify_patch_integrity()
    print("repository safety: passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
