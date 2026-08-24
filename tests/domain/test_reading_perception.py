"""Deterministic tests for Reading perception validation and handler output."""

from __future__ import annotations

import json
import zipfile
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from toeflex_contracts import (
    CONTRACT_VERSION,
    AttemptContext,
    IdempotencyContext,
    LeaseContext,
    RetentionPolicy,
    SourceAssetRef,
    StructuringJob,
    TaskAccessDescriptor,
    TraceContext,
)
from toeflex_processing_node import (
    ApplePDFVisionAdapter,
    AppleReadingStructuringHandler,
    PerceptionPage,
    PerceptionRejected,
    PerceptionReport,
    benchmark_summary,
)
from toeflex_processing_node.perception import PerceptionObservation

NOW = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
PDF_BYTES = b"%PDF-synthetic"
PDF_HASH = sha256(PDF_BYTES).hexdigest()


def report(
    *,
    observations: tuple[PerceptionObservation, ...] | None = None,
    peak_resident_bytes: int = 128_000_000,
) -> PerceptionReport:
    values = observations
    if values is None:
        values = (
            PerceptionObservation(
                page=1,
                text="Reviewable synthetic Reading text",
                confidence=0.95,
                x=10.0,
                y=20.0,
                width=200.0,
                height=30.0,
                page_width=960.0,
                page_height=540.0,
            ),
        )
    return PerceptionReport(
        schema_version=CONTRACT_VERSION,
        adapter="apple-pdfkit-vision",
        adapter_version="1.0.0",
        source_format="pdf",
        page_count=1,
        processed_page_count=1,
        latency_milliseconds=500,
        peak_resident_bytes=peak_resident_bytes,
        runtime_versions={
            "macos": "Version-26.5.2",
            "pdfkit": "1.0",
            "vision-request-revision": "3",
        },
        pages=(
            PerceptionPage(
                page=1,
                width=960.0,
                height=540.0,
                embedded_text_characters=19,
                strategy="vision-ocr",
                rendered_image="page-0001.png",
                observations=values,
            ),
        ),
    )


class FakeAdapter:
    def __init__(self, value: PerceptionReport) -> None:
        self._value = value

    def analyze(self, source: Path, output: Path) -> PerceptionReport:
        assert source.read_bytes() == PDF_BYTES
        output.mkdir(parents=True)
        (output / "page-0001.png").write_bytes(b"synthetic-png")
        return self._value


def leased_job() -> StructuringJob:
    deadline = NOW + timedelta(minutes=10)
    return StructuringJob(
        contract_type="structuring_job",
        schema_version=CONTRACT_VERSION,
        job_id="job-reading",
        attempt_id="attempt-reading",
        trace=TraceContext(trace_id="trace-reading", span_id="span-reading"),
        idempotency=IdempotencyContext(
            key="job-reading:attempt-reading",
            scope="structuring_job",
        ),
        institution_scope_id="institution-a",
        source_package_id="package-reading",
        task_type="structuring",
        quality_profile="publication",
        quality_profile_version=CONTRACT_VERSION,
        required_capabilities=("document-parse", "layout-analysis"),
        input_schema_version=CONTRACT_VERSION,
        artifact_schema_version=CONTRACT_VERSION,
        input_assets=(SourceAssetRef(asset_id="asset-reading", sha256=PDF_HASH),),
        requested_at=NOW,
        lease_deadline=deadline,
        retention=RetentionPolicy(
            cleanup_required=True,
            temporary_data_ttl_seconds=3600,
        ),
        source_manifest_sha256=PDF_HASH,
        lease=LeaseContext(
            lease_id="lease-reading",
            issued_at=NOW,
            deadline=deadline,
        ),
        attempt=AttemptContext(attempt_id="attempt-reading", number=1),
        input_access=TaskAccessDescriptor(
            access_id="input-reading",
            access_type="input",
            operation="read",
            institution_scope_id="institution-a",
            source_package_id="package-reading",
            issued_at=NOW,
            expires_at=deadline,
            asset_ids=("asset-reading",),
        ),
        output_access=TaskAccessDescriptor(
            access_id="output-reading",
            access_type="output",
            operation="write",
            institution_scope_id="institution-a",
            source_package_id="package-reading",
            issued_at=NOW,
            expires_at=deadline,
            artifact_ids=("artifact-draft", "artifact-overlay"),
        ),
    )


def helper_script(tmp_path: Path, payload: str) -> Path:
    path = tmp_path / "fake-vision-helper"
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, sys\n"
        "output = pathlib.Path(sys.argv[2])\n"
        "output.mkdir(parents=True, exist_ok=True)\n"
        "(output / 'page-0001.png').write_bytes(b'png')\n"
        f"sys.stdout.write({payload!r})\n",
        encoding="utf-8",
    )
    path.chmod(0o700)
    return path


def test_handler_emits_unpublished_draft_exact_evidence_and_overlay(tmp_path: Path) -> None:
    handler = AppleReadingStructuringHandler(FakeAdapter(report()), clock=lambda: NOW)
    output = handler.handle(
        leased_job(),
        {"asset-reading": PDF_BYTES},
        tmp_path,
    )

    assert [artifact.artifact_type for artifact in output.artifacts] == [
        "structured-draft",
        "source-overlay",
    ]
    draft = json.loads(output.artifacts[0].payload)
    assert draft["publication_state"] == "unpublished"
    assert draft["review_required"] is True
    assert draft["coordinate_space"] == {"origin": "top_left", "unit": "points"}
    assert draft["pages"][0]["blocks"][0]["value_kind"] == "model_output"
    evidence = output.source_evidence[0]
    assert evidence.locator.coordinate_origin == "top_left"
    assert evidence.locator.page == 1
    assert output.quality_findings[0].category == "degraded"
    with zipfile.ZipFile(BytesIO(output.artifacts[1].payload)) as archive:
        assert set(archive.namelist()) == {"overlay-0001.svg", "page-0001.png"}
        overlay = archive.read("overlay-0001.svg").decode("utf-8")
    assert 'x="10.000"' in overlay
    assert 'viewBox="0 0 960.000 540.000"' in overlay


def test_handler_rerun_is_deterministic_with_fixed_adapter_versions(tmp_path: Path) -> None:
    handler = AppleReadingStructuringHandler(FakeAdapter(report()), clock=lambda: NOW)
    (tmp_path / "first").mkdir()
    (tmp_path / "second").mkdir()
    first = handler.handle(
        leased_job(),
        {"asset-reading": PDF_BYTES},
        tmp_path / "first",
    )
    second = handler.handle(
        leased_job(),
        {"asset-reading": PDF_BYTES},
        tmp_path / "second",
    )

    assert first.artifacts[0].payload == second.artifacts[0].payload
    assert first.source_evidence == second.source_evidence
    assert first.quality_findings == second.quality_findings
    assert first.model_versions == second.model_versions
    assert first.runtime_versions == second.runtime_versions


def test_benchmark_uses_measured_acceptance_criteria() -> None:
    summary = benchmark_summary(report(), PDF_HASH)

    assert summary["selected_adapter"] == "apple-pdfkit-vision"
    candidates = summary["candidates"]
    assert isinstance(candidates, dict)
    assert candidates["pdfkit-native-text"]["accepted"] is False
    assert candidates["vision-accurate-ocr"]["accepted"] is True
    assert candidates["native-docx-textutil"]["accepted"] is False


def test_unsupported_input_produces_a_structured_finding(tmp_path: Path) -> None:
    source = tmp_path / "reading.docx"
    source.write_bytes(b"PK\x03\x04synthetic")
    adapter = ApplePDFVisionAdapter(tmp_path / "unused-helper")

    with pytest.raises(PerceptionRejected) as caught:
        adapter.analyze(source, tmp_path / "output")
    assert caught.value.finding.code == "unsupported_input"
    assert caught.value.finding.retryable is False


@pytest.mark.parametrize(
    ("value", "limit", "finding_code"),
    [
        (report(peak_resident_bytes=200), 100, "resource_limit"),
        (report(observations=()), 1_000_000_000, "missing_evidence"),
    ],
)
def test_resource_and_missing_evidence_limits_produce_findings(
    tmp_path: Path,
    value: PerceptionReport,
    limit: int,
    finding_code: str,
) -> None:
    source = tmp_path / "reading.pdf"
    source.write_bytes(PDF_BYTES)
    helper = helper_script(tmp_path, value.model_dump_json(by_alias=True))
    adapter = ApplePDFVisionAdapter(helper, peak_memory_limit_bytes=limit)

    with pytest.raises(PerceptionRejected) as caught:
        adapter.analyze(source, tmp_path / "output")
    assert caught.value.finding.code == finding_code


def test_bad_coordinates_produce_a_finding(tmp_path: Path) -> None:
    source = tmp_path / "reading.pdf"
    source.write_bytes(PDF_BYTES)
    invalid = json.loads(report().model_dump_json(by_alias=True))
    invalid["pages"][0]["observations"][0]["x"] = 900.0
    invalid["pages"][0]["observations"][0]["width"] = 100.0
    helper = helper_script(tmp_path, json.dumps(invalid, separators=(",", ":")))
    adapter = ApplePDFVisionAdapter(helper)

    with pytest.raises(PerceptionRejected) as caught:
        adapter.analyze(source, tmp_path / "output")
    assert caught.value.finding.code == "bad_coordinates"
