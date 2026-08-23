"""Publish one deterministic synthetic Phase F run bundle atomically."""

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from toeflex_contracts import (
    CONTRACT_VERSION,
    DigestRef,
    IdempotencyContext,
    RunManifest,
    TraceContext,
)
from toeflex_foundation import AtomicRunBundlePublisher, RunBundle

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC_INPUT = b"synthetic-foundation-input-v1"
HEALTH_ARTIFACT = b'{"deployables":["cloud-control-plane","processing-node"],"status":"ok"}\n'


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8") + b"\n"


def build_bundle(run_id: str) -> RunBundle:
    observed_at = datetime(2026, 8, 24, tzinfo=UTC)
    run_manifest = RunManifest(
        contract_type="run_manifest",
        schema_version=CONTRACT_VERSION,
        run_id=run_id,
        run_kind="uat",
        trace=TraceContext(trace_id="trace-foundation-sample", span_id="span-publish"),
        idempotency=IdempotencyContext(key="foundation-sample-v1", scope="foundation-sample"),
        status="complete",
        source_digests=(
            DigestRef(subject_id="foundation-fixture", sha256=_sha256(SYNTHETIC_INPUT)),
        ),
        artifact_hashes=(
            DigestRef(subject_id="artifacts/health.json", sha256=_sha256(HEALTH_ARTIFACT)),
        ),
        started_at=observed_at,
        completed_at=observed_at,
    )
    files: Mapping[str, bytes] = {
        "run_manifest.json": run_manifest.model_dump_json().encode("utf-8") + b"\n",
        "input_manifest.json": _json_bytes(
            {
                "schema_version": "foundation.input-manifest.v1",
                "sources": [
                    {
                        "source_id": "foundation-fixture",
                        "sha256": _sha256(SYNTHETIC_INPUT),
                        "synthetic": True,
                    }
                ],
            }
        ),
        "quality_findings.json": _json_bytes([]),
        "errors.json": _json_bytes([]),
        "audit_events.jsonl": _json_bytes(
            {
                "event": "foundation.sample.published",
                "run_id": run_id,
                "trace_id": "trace-foundation-sample",
            }
        ),
        "metrics.json": _json_bytes({"schema_version": "foundation.metrics.v1", "duration_ms": 0}),
    }
    return RunBundle(run_id=run_id, files=files, artifacts={"health.json": HEALTH_ARTIFACT})


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", type=Path, default=REPOSITORY_ROOT / ".local" / "runs")
    parser.add_argument("--run-id", default="foundation-sample-v1")
    args = parser.parse_args(argv)
    published = AtomicRunBundlePublisher(args.output_root).publish(build_bundle(args.run_id))
    print(
        json.dumps(
            {
                "run_id": published.run_id,
                "bundle_sha256": published.bundle_sha256,
                "path": str(published.path),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
