"""Build the versioned Apple PDFKit/Vision helper into ignored local tooling."""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
from collections.abc import Sequence
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SOURCE = REPOSITORY_ROOT / "apps" / "processing_node" / "native" / "apple_pdf_vision.swift"


def build(output: Path) -> Path:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("Apple PDFKit/Vision helper requires Apple Silicon macOS")
    output.parent.mkdir(parents=True, exist_ok=True)
    module_cache = REPOSITORY_ROOT / ".local" / "swift-module-cache"
    clang_cache = REPOSITORY_ROOT / ".local" / "clang-module-cache"
    module_cache.mkdir(parents=True, exist_ok=True)
    clang_cache.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    environment["SWIFT_MODULECACHE_PATH"] = str(module_cache)
    environment["CLANG_MODULE_CACHE_PATH"] = str(clang_cache)
    subprocess.run(
        ["xcrun", "swiftc", str(SOURCE), "-O", "-o", str(output)],
        check=True,
        cwd=REPOSITORY_ROOT,
        env=environment,
    )
    return output


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "bin" / "apple-pdf-vision",
    )
    args = parser.parse_args(argv)
    built = build(args.output.resolve())
    print(f"apple perception helper: built {built}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
