"""Run an atomic, ignored real-fixture benchmark for Reading perception."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from toeflex_processing_node import (
    ApplePDFVisionAdapter,
    benchmark_summary,
    write_overlays,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = (REPOSITORY_ROOT / "sample_data").resolve()
LOCAL_ROOT = (REPOSITORY_ROOT / ".local").resolve()


def _digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fixture(path: Path) -> tuple[Path, str]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("fixture manifest must be a JSON object")
    source_value = document.get("source_path")
    expected_sha256 = document.get("expected_sha256")
    if not isinstance(source_value, str) or not isinstance(expected_sha256, str):
        raise ValueError("fixture manifest requires source_path and expected_sha256")
    source = (REPOSITORY_ROOT / source_value).resolve()
    if not source.is_relative_to(SAMPLE_ROOT) or not source.is_file():
        raise ValueError("fixture must resolve to an authorized sample_data file")
    return source, expected_sha256


def _safe_output_root(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(LOCAL_ROOT) or resolved == LOCAL_ROOT:
        raise ValueError("benchmark output must be a bounded .local subdirectory")
    return resolved


def run(
    fixture_manifest: Path,
    helper: Path,
    output_root: Path,
    *,
    max_pages: int | None,
) -> Path:
    source, expected_sha256 = _fixture(fixture_manifest)
    before_stat = source.stat()
    before_sha256 = _digest(source)
    if before_sha256 != expected_sha256:
        raise ValueError("fixture digest does not match the authorized manifest")
    output_root = _safe_output_root(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    run_id = (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + before_sha256[:12]
        + "-"
        + uuid4().hex[:8]
    )
    partial = output_root / f".{run_id}.partial"
    final = output_root / run_id
    partial.mkdir()
    adapter = ApplePDFVisionAdapter(helper, max_pages=max_pages)
    report = adapter.analyze(source, partial)
    overlays = write_overlays(report, partial)
    (partial / "perception_report.json").write_text(
        report.model_dump_json(by_alias=True),
        encoding="utf-8",
    )
    summary = benchmark_summary(report, before_sha256)
    (partial / "benchmark_summary.json").write_text(
        json.dumps(summary, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    files = sorted(
        path for path in partial.iterdir() if path.is_file() and path.name != ".DS_Store"
    )
    if len(overlays) != report.processed_page_count:
        raise RuntimeError("visual overlay count does not match processed pages")
    artifact_manifest = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "status": "complete",
        "fixture_sha256": before_sha256,
        "source_size_bytes": before_stat.st_size,
        "source_mtime_ns": before_stat.st_mtime_ns,
        "artifacts": [
            {
                "name": path.name,
                "sha256": _digest(path),
                "size_bytes": path.stat().st_size,
            }
            for path in files
        ],
    }
    (partial / "run_manifest.json").write_text(
        json.dumps(artifact_manifest, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    after_stat = source.stat()
    after_sha256 = _digest(source)
    if (
        after_sha256 != before_sha256
        or after_stat.st_size != before_stat.st_size
        or after_stat.st_mtime_ns != before_stat.st_mtime_ns
    ):
        raise RuntimeError("real fixture changed during the read-only benchmark")
    if any(path.name == ".DS_Store" for path in partial.iterdir()):
        raise RuntimeError("unexpected .DS_Store in benchmark output")
    partial.replace(final)
    return final


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fixture-manifest",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "slice2-real-sample.json",
    )
    parser.add_argument(
        "--helper",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "bin" / "apple-pdf-vision",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=REPOSITORY_ROOT / ".local" / "benchmarks" / "slice2-reading",
    )
    parser.add_argument("--max-pages", type=int)
    args = parser.parse_args(argv)
    if args.max_pages is not None and args.max_pages < 1:
        raise ValueError("max-pages must be positive")
    output = run(
        args.fixture_manifest.resolve(),
        args.helper.resolve(),
        args.output_root.resolve(),
        max_pages=args.max_pages,
    )
    summary = json.loads((output / "benchmark_summary.json").read_text(encoding="utf-8"))
    print(
        json.dumps(
            {
                "output": str(output),
                "selected_adapter": summary["selected_adapter"],
                "processed_pages": summary["processed_pages"],
                "run_manifest_sha256": _digest(output / "run_manifest.json"),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
