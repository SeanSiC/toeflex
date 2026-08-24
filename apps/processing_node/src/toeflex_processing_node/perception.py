"""Apple-native Reading perception adapter and registered structuring handler."""

from __future__ import annotations

import html
import json
import re
import subprocess
import zipfile
from collections.abc import Callable, Mapping
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from math import isfinite
from pathlib import Path
from statistics import fmean
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from toeflex_contracts import (
    CONTRACT_VERSION,
    EvidenceLocator,
    Progress,
    QualityFinding,
    SourceEvidence,
    StructuringJob,
    VersionRef,
)

from .artifacts import GeneratedArtifact
from .coordinator import HandlerOutput


def _to_camel(name: str) -> str:
    head, *tail = name.split("_")
    return head + "".join(part.capitalize() for part in tail)


class PerceptionModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=_to_camel,
        populate_by_name=True,
        extra="forbid",
        frozen=True,
        strict=True,
    )


class PerceptionObservation(PerceptionModel):
    page: Annotated[int, Field(ge=1)]
    text: Annotated[str, StringConstraints(min_length=1)]
    confidence: Annotated[float, Field(ge=0, le=1)]
    x: Annotated[float, Field(ge=0)]
    y: Annotated[float, Field(ge=0)]
    width: Annotated[float, Field(gt=0)]
    height: Annotated[float, Field(gt=0)]
    page_width: Annotated[float, Field(gt=0)]
    page_height: Annotated[float, Field(gt=0)]

    @model_validator(mode="after")
    def validate_bounds(self) -> PerceptionObservation:
        coordinates = (
            self.x,
            self.y,
            self.width,
            self.height,
            self.page_width,
            self.page_height,
        )
        if not all(isfinite(value) for value in coordinates):
            raise ValueError("perception coordinates must be finite")
        tolerance = 0.01
        if (
            self.x + self.width > self.page_width + tolerance
            or self.y + self.height > self.page_height + tolerance
        ):
            raise ValueError("perception coordinates exceed page bounds")
        return self


class PerceptionPage(PerceptionModel):
    page: Annotated[int, Field(ge=1)]
    width: Annotated[float, Field(gt=0)]
    height: Annotated[float, Field(gt=0)]
    embedded_text_characters: Annotated[int, Field(ge=0)]
    strategy: Literal["pdfkit-text", "vision-ocr"]
    rendered_image: str
    observations: tuple[PerceptionObservation, ...]


class PerceptionReport(PerceptionModel):
    schema_version: Literal["1.0.0"]
    adapter: Literal["apple-pdfkit-vision"]
    adapter_version: str
    source_format: Literal["pdf"]
    page_count: Annotated[int, Field(ge=1)]
    processed_page_count: Annotated[int, Field(ge=1)]
    latency_milliseconds: Annotated[int, Field(ge=0)]
    peak_resident_bytes: Annotated[int, Field(ge=0)]
    runtime_versions: dict[str, str]
    pages: tuple[PerceptionPage, ...]

    @model_validator(mode="after")
    def validate_pages(self) -> PerceptionReport:
        if self.processed_page_count != len(self.pages):
            raise ValueError("processed page count does not match page results")
        if self.processed_page_count > self.page_count:
            raise ValueError("processed page count exceeds document page count")
        expected = tuple(range(1, len(self.pages) + 1))
        if tuple(page.page for page in self.pages) != expected:
            raise ValueError("perception pages must be ordered and contiguous")
        for page in self.pages:
            for observation in page.observations:
                if (
                    observation.page != page.page
                    or abs(observation.page_width - page.width) > 0.01
                    or abs(observation.page_height - page.height) > 0.01
                ):
                    raise ValueError("observation coordinate space does not match page")
        return self


class PerceptionFinding(PerceptionModel):
    code: Literal[
        "unsupported_input",
        "resource_limit",
        "bad_coordinates",
        "missing_evidence",
        "adapter_failure",
    ]
    summary: str
    retryable: bool


class PerceptionRejected(RuntimeError):
    def __init__(self, finding: PerceptionFinding) -> None:
        self.finding = finding
        super().__init__(finding.code)


class ReadingPerceptionAdapter(Protocol):
    def analyze(self, source: Path, output: Path) -> PerceptionReport: ...


class ApplePDFVisionAdapter:
    """Invoke the compiled PDFKit/Vision helper with bounded resources."""

    def __init__(
        self,
        helper_path: Path,
        *,
        timeout_seconds: int = 300,
        peak_memory_limit_bytes: int = 1_073_741_824,
        max_pages: int | None = None,
    ) -> None:
        self._helper_path = helper_path
        self._timeout_seconds = timeout_seconds
        self._peak_memory_limit_bytes = peak_memory_limit_bytes
        self._max_pages = max_pages

    def analyze(self, source: Path, output: Path) -> PerceptionReport:
        prefix = b""
        if source.is_file():
            with source.open("rb") as stream:
                prefix = stream.read(5)
        if prefix != b"%PDF-":
            raise PerceptionRejected(
                PerceptionFinding(
                    code="unsupported_input",
                    summary="adapter accepts PDF input only",
                    retryable=False,
                )
            )
        output.mkdir(parents=True, exist_ok=True)
        command = [str(self._helper_path), str(source), str(output)]
        if self._max_pages is not None:
            command.append(str(self._max_pages))
        try:
            completed = subprocess.run(
                command,
                check=True,
                capture_output=True,
                timeout=self._timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise PerceptionRejected(
                PerceptionFinding(
                    code="resource_limit",
                    summary="adapter exceeded its latency limit",
                    retryable=True,
                )
            ) from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise PerceptionRejected(
                PerceptionFinding(
                    code="adapter_failure",
                    summary="native perception helper failed",
                    retryable=True,
                )
            ) from exc
        try:
            report = PerceptionReport.model_validate_json(completed.stdout)
        except ValueError as exc:
            raise PerceptionRejected(
                PerceptionFinding(
                    code="bad_coordinates",
                    summary="native perception output failed validation",
                    retryable=False,
                )
            ) from exc
        if report.peak_resident_bytes > self._peak_memory_limit_bytes:
            raise PerceptionRejected(
                PerceptionFinding(
                    code="resource_limit",
                    summary="adapter exceeded its peak-memory limit",
                    retryable=True,
                )
            )
        if not any(page.observations for page in report.pages):
            raise PerceptionRejected(
                PerceptionFinding(
                    code="missing_evidence",
                    summary="adapter produced no source evidence",
                    retryable=False,
                )
            )
        for page in report.pages:
            rendered = output / page.rendered_image
            if Path(page.rendered_image).name != page.rendered_image or not rendered.is_file():
                raise PerceptionRejected(
                    PerceptionFinding(
                        code="adapter_failure",
                        summary="adapter did not produce its declared page render",
                        retryable=True,
                    )
                )
        return report


def write_overlays(report: PerceptionReport, output: Path) -> tuple[Path, ...]:
    """Write review overlays aligned to the explicit top-left point space."""

    overlays: list[Path] = []
    for page in report.pages:
        rectangles = "\n".join(
            (
                f"<g><title>{html.escape(observation.text)}</title>"
                f'<rect x="{observation.x:.3f}" y="{observation.y:.3f}" '
                f'width="{observation.width:.3f}" height="{observation.height:.3f}" '
                'fill="none" stroke="#ff2d55" stroke-width="1.5"/></g>'
            )
            for observation in page.observations
        )
        svg = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {page.width:.3f} {page.height:.3f}">\n'
            f'<image href="{html.escape(page.rendered_image)}" '
            f'width="{page.width:.3f}" height="{page.height:.3f}"/>\n'
            f"{rectangles}\n</svg>\n"
        )
        path = output / f"overlay-{page.page:04d}.svg"
        path.write_text(svg, encoding="utf-8")
        overlays.append(path)
    return tuple(overlays)


def overlay_bundle(output: Path, overlays: tuple[Path, ...]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for overlay in overlays:
            archive.write(overlay, arcname=overlay.name)
        for image in sorted(output.glob("page-*.png")):
            archive.write(image, arcname=image.name)
    return buffer.getvalue()


def benchmark_summary(report: PerceptionReport, source_sha256: str) -> dict[str, object]:
    observations = [item for page in report.pages for item in page.observations]
    embedded_characters = sum(page.embedded_text_characters for page in report.pages)
    return {
        "schema_version": CONTRACT_VERSION,
        "fixture_sha256": source_sha256,
        "processed_pages": report.processed_page_count,
        "candidates": {
            "pdfkit-native-text": {
                "embedded_characters": embedded_characters,
                "pages_meeting_200_character_threshold": sum(
                    page.embedded_text_characters >= 200 for page in report.pages
                ),
                "accepted": all(page.strategy == "pdfkit-text" for page in report.pages),
            },
            "vision-accurate-ocr": {
                "observation_count": len(observations),
                "recognized_characters": sum(len(item.text) for item in observations),
                "mean_confidence": fmean(item.confidence for item in observations),
                "latency_milliseconds": report.latency_milliseconds,
                "peak_resident_bytes": report.peak_resident_bytes,
                "accepted": bool(observations),
            },
            "native-docx-textutil": {
                "accepted": False,
                "reason": "no stable page-region coordinates for the selected PDF fixture",
            },
        },
        "selected_adapter": report.adapter,
        "adapter_version": report.adapter_version,
        "runtime_versions": report.runtime_versions,
        "coordinate_space": {"unit": "points", "origin": "top_left"},
    }


def _safe_version(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._+:/-]", "-", value).strip("-")
    return cleaned[:128] or "unknown"


class AppleReadingStructuringHandler:
    """Registered PDF handler that emits unpublished draft and overlay artifacts."""

    def __init__(
        self,
        adapter: ReadingPerceptionAdapter,
        *,
        clock: Callable[[], datetime],
    ) -> None:
        self._adapter = adapter
        self._clock = clock

    def handle(
        self,
        job: StructuringJob,
        assets: Mapping[str, bytes],
        workspace: Path,
    ) -> HandlerOutput:
        if len(job.input_assets) != 1 or len(job.output_access.artifact_ids) != 2:
            raise ValueError("Reading handler requires one source and two output artifacts")
        source = job.input_assets[0]
        payload = assets.get(source.asset_id)
        if payload is None or sha256(payload).hexdigest() != source.sha256:
            raise ValueError("Reading source asset is missing or changed")
        source_path = workspace / "source.pdf"
        source_path.write_bytes(payload)
        perception_output = workspace / "perception"
        report = self._adapter.analyze(source_path, perception_output)
        overlays = write_overlays(report, perception_output)

        evidence: list[SourceEvidence] = []
        pages: list[dict[str, object]] = []
        findings: list[QualityFinding] = []
        for page in report.pages:
            blocks: list[dict[str, object]] = []
            page_evidence: list[str] = []
            for index, observation in enumerate(page.observations, start=1):
                evidence_id = f"evidence-{page.page}-{index}"
                page_evidence.append(evidence_id)
                evidence.append(
                    SourceEvidence(
                        evidence_id=evidence_id,
                        asset_id=source.asset_id,
                        source_sha256=source.sha256,
                        locator=EvidenceLocator(
                            kind="page_region",
                            page=page.page,
                            x=observation.x,
                            y=observation.y,
                            width=observation.width,
                            height=observation.height,
                            page_width=observation.page_width,
                            page_height=observation.page_height,
                            coordinate_unit="points",
                            coordinate_origin="top_left",
                        ),
                    )
                )
                blocks.append(
                    {
                        "value_kind": "model_output",
                        "text": observation.text,
                        "confidence": observation.confidence,
                        "evidence_id": evidence_id,
                    }
                )
            pages.append(
                {
                    "page": page.page,
                    "width": page.width,
                    "height": page.height,
                    "strategy": page.strategy,
                    "blocks": blocks,
                }
            )
            if not page.observations:
                findings.append(
                    QualityFinding(
                        contract_type="quality_finding",
                        schema_version=CONTRACT_VERSION,
                        finding_id=f"finding-missing-{page.page}",
                        trace=job.trace,
                        category="missing",
                        severity="blocking",
                        state="open",
                        summary="page produced no reviewable text evidence",
                        asset_ids=(source.asset_id,),
                        details={"page_number": page.page, "stage": "perception"},
                        created_at=self._clock(),
                    )
                )
            elif page.strategy == "vision-ocr":
                findings.append(
                    QualityFinding(
                        contract_type="quality_finding",
                        schema_version=CONTRACT_VERSION,
                        finding_id=f"finding-fallback-{page.page}",
                        trace=job.trace,
                        category="degraded",
                        severity="info",
                        state="open",
                        summary="embedded text was insufficient and OCR fallback was used",
                        evidence_ids=tuple(page_evidence),
                        asset_ids=(source.asset_id,),
                        details={
                            "page_number": page.page,
                            "embedded_character_count": page.embedded_text_characters,
                            "stage": "perception",
                        },
                        created_at=self._clock(),
                    )
                )
        if not evidence:
            raise PerceptionRejected(
                PerceptionFinding(
                    code="missing_evidence",
                    summary="handler produced no exact source evidence",
                    retryable=False,
                )
            )
        draft = {
            "schema_version": CONTRACT_VERSION,
            "publication_state": "unpublished",
            "review_required": True,
            "source_asset_id": source.asset_id,
            "source_sha256": source.sha256,
            "adapter": report.adapter,
            "adapter_version": report.adapter_version,
            "coordinate_space": {"unit": "points", "origin": "top_left"},
            "pages": pages,
            "benchmark": benchmark_summary(report, source.sha256),
        }
        draft_payload = json.dumps(
            draft,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        evidence_ids = tuple(item.evidence_id for item in evidence)
        runtime_versions = tuple(
            VersionRef(name=name, version=_safe_version(version))
            for name, version in sorted(report.runtime_versions.items())
        ) + (VersionRef(name="apple-pdfkit-vision", version=report.adapter_version),)
        return HandlerOutput(
            artifacts=(
                GeneratedArtifact(
                    artifact_id=job.output_access.artifact_ids[0],
                    artifact_type="structured-draft",
                    payload=draft_payload,
                    evidence_ids=evidence_ids,
                ),
                GeneratedArtifact(
                    artifact_id=job.output_access.artifact_ids[1],
                    artifact_type="source-overlay",
                    payload=overlay_bundle(perception_output, overlays),
                    evidence_ids=evidence_ids,
                ),
            ),
            source_evidence=tuple(evidence),
            quality_findings=tuple(findings),
            model_versions=(
                VersionRef(
                    name="vision-text-recognition",
                    version=_safe_version(
                        report.runtime_versions.get("vision-request-revision", "unknown")
                    ),
                ),
            ),
            runtime_versions=runtime_versions,
            progress=Progress(
                processed_units=report.processed_page_count,
                total_units=report.page_count,
            ),
        )


__all__ = [
    "ApplePDFVisionAdapter",
    "AppleReadingStructuringHandler",
    "PerceptionFinding",
    "PerceptionObservation",
    "PerceptionPage",
    "PerceptionRejected",
    "PerceptionReport",
    "ReadingPerceptionAdapter",
    "benchmark_summary",
    "overlay_bundle",
    "write_overlays",
]
