"""Convert exact Processing Node output into reviewable, non-canonical content."""

from __future__ import annotations

from hashlib import sha256
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from toeflex_contracts import CONTRACT_VERSION, ArtifactManifest, QualityFinding

from .domain import (
    ModelValue,
    RawValue,
    SourceAsset,
    SourcePackage,
    StructuredDraft,
    StructuringDraftConversion,
    _canonical_manifest_sha256,
)


class StructuringConversionError(ValueError):
    """A result or artifact does not support an exact, reviewable conversion."""

    code = "structuring_conversion_conflict"
    message = "structuring result cannot be converted"

    def __init__(self) -> None:
        super().__init__(self.message)


class _ArtifactModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class _CoordinateSpace(_ArtifactModel):
    unit: Literal["points"]
    origin: Literal["top_left"]


class _DraftBlock(_ArtifactModel):
    value_kind: Literal["model_output"]
    text: Annotated[str, StringConstraints(min_length=1)]
    confidence: Annotated[float, Field(ge=0, le=1)]
    evidence_id: str


class _DraftPage(_ArtifactModel):
    page: Annotated[int, Field(ge=1)]
    width: Annotated[float, Field(gt=0)]
    height: Annotated[float, Field(gt=0)]
    strategy: Literal["pdfkit-text", "vision-ocr"]
    blocks: tuple[_DraftBlock, ...]


class _ReadingDraftArtifact(_ArtifactModel):
    schema_version: Literal["1.0.0"]
    publication_state: Literal["unpublished"]
    review_required: Literal[True]
    source_asset_id: str
    source_sha256: str
    adapter: str
    adapter_version: str
    coordinate_space: _CoordinateSpace
    pages: tuple[_DraftPage, ...]
    benchmark: dict[str, object]


def _finding(
    manifest: ArtifactManifest,
    *,
    suffix: str,
    category: Literal["missing", "ambiguous", "duplicate", "unsupported"],
    severity: Literal["warning", "blocking"],
    summary: str,
    evidence_ids: tuple[str, ...] = (),
    details: dict[str, Any] | None = None,
) -> QualityFinding:
    if manifest.completed_at is None:
        raise StructuringConversionError
    return QualityFinding(
        contract_type="quality_finding",
        schema_version=CONTRACT_VERSION,
        finding_id=f"conversion-{suffix}",
        trace=manifest.trace,
        category=category,
        severity=severity,
        state="open",
        summary=summary,
        evidence_ids=evidence_ids,
        asset_ids=tuple(asset.asset_id for asset in manifest.source_assets),
        details=details or {"stage": "content_conversion"},
        created_at=manifest.completed_at,
    )


def convert_structuring_result(
    manifest: ArtifactManifest,
    structured_artifact_payload: bytes,
    source_package: SourcePackage,
    source_assets: tuple[SourceAsset, ...],
) -> StructuringDraftConversion:
    """Validate and convert a complete result while keeping model output non-canonical."""

    try:
        entries = tuple(
            entry for entry in manifest.artifacts if entry.artifact_type == "structured-draft"
        )
        if manifest.status != "complete" or len(entries) != 1:
            raise StructuringConversionError
        entry = entries[0]
        if (
            len(structured_artifact_payload) != entry.size_bytes
            or sha256(structured_artifact_payload).hexdigest() != entry.sha256
        ):
            raise StructuringConversionError
        artifact = _ReadingDraftArtifact.model_validate_json(structured_artifact_payload)
        if artifact.schema_version != manifest.artifact_schema_version:
            raise StructuringConversionError
        if len(manifest.source_assets) != 1:
            raise StructuringConversionError
        source_ref = manifest.source_assets[0]
        if (
            artifact.source_asset_id != source_ref.asset_id
            or artifact.source_sha256 != source_ref.sha256
        ):
            raise StructuringConversionError
        evidence_index = {item.evidence_id: item for item in manifest.source_evidence}
        if any(item not in evidence_index for item in entry.evidence_ids):
            raise StructuringConversionError

        findings = list(manifest.quality_findings)
        model_values: list[ModelValue] = []
        page_numbers = [page.page for page in artifact.pages]
        duplicates = sorted({page for page in page_numbers if page_numbers.count(page) > 1})
        if duplicates:
            findings.append(
                _finding(
                    manifest,
                    suffix="duplicate-pages",
                    category="duplicate",
                    severity="blocking",
                    summary="duplicate page identities require review",
                    details={"stage": "content_conversion", "page_numbers": duplicates},
                )
            )
        for page_index, page in enumerate(artifact.pages, start=1):
            if not page.blocks:
                findings.append(
                    _finding(
                        manifest,
                        suffix=f"missing-page-{page.page}-{page_index}",
                        category="missing",
                        severity="blocking",
                        summary="page contains no model output for review",
                        details={
                            "stage": "content_conversion",
                            "page_number": page.page,
                        },
                    )
                )
            ambiguous: list[str] = []
            for block_index, block in enumerate(page.blocks, start=1):
                if block.evidence_id not in evidence_index:
                    raise StructuringConversionError
                if block.evidence_id not in entry.evidence_ids:
                    raise StructuringConversionError
                model_values.append(
                    ModelValue(
                        key=f"page-{page.page:04d}-block-{block_index:04d}",
                        value=block.text,
                        confidence=block.confidence,
                        evidence_ids=(block.evidence_id,),
                    )
                )
                if block.confidence < 0.8:
                    ambiguous.append(block.evidence_id)
            if ambiguous:
                findings.append(
                    _finding(
                        manifest,
                        suffix=f"ambiguous-page-{page.page}-{page_index}",
                        category="ambiguous",
                        severity="warning",
                        summary="low-confidence model output requires review",
                        evidence_ids=tuple(ambiguous),
                        details={
                            "stage": "content_conversion",
                            "page_number": page.page,
                            "evidence_count": len(ambiguous),
                        },
                    )
                )

        findings.extend(
            (
                _finding(
                    manifest,
                    suffix="missing-key",
                    category="missing",
                    severity="blocking",
                    summary="no reviewed scoring key is present in perception output",
                ),
                _finding(
                    manifest,
                    suffix="unsupported-item-structure",
                    category="unsupported",
                    severity="blocking",
                    summary="assessment item structure requires explicit human review",
                ),
            )
        )
        if len({finding.finding_id for finding in findings}) != len(findings):
            raise StructuringConversionError
        raw_values = tuple(
            RawValue(
                key=f"source-asset-{index:04d}",
                value=f"{asset.source_asset_id}:{asset.source_sha256}",
                evidence_ids=tuple(
                    evidence.evidence_id
                    for evidence in manifest.source_evidence
                    if evidence.asset_id == asset.source_asset_id
                ),
            )
            for index, asset in enumerate(source_assets, start=1)
        )
        draft = StructuredDraft(
            structured_draft_id="draft-" + sha256(manifest.result_id.encode()).hexdigest(),
            version=1,
            source_package_id=source_package.source_package_id,
            raw_values=raw_values,
            model_values=tuple(model_values),
            source_evidence=manifest.source_evidence,
            quality_findings=tuple(findings),
        )
        manifest_sha256 = _canonical_manifest_sha256(manifest)
        if manifest.manifest_sha256 is not None and manifest.manifest_sha256 != manifest_sha256:
            raise StructuringConversionError
        return StructuringDraftConversion(
            result_manifest=manifest,
            manifest_sha256=manifest_sha256,
            structured_artifact_id=entry.artifact_id,
            structured_artifact_sha256=entry.sha256,
            source_package=source_package,
            source_assets=source_assets,
            structured_draft=draft,
        )
    except StructuringConversionError:
        raise
    except (TypeError, ValueError) as exc:
        raise StructuringConversionError from exc


def validate_reviewed_draft(
    original: StructuredDraft,
    reviewed: StructuredDraft,
) -> None:
    """Allow explicit finding resolution without changing raw/model provenance."""

    if (
        reviewed.structured_draft_id != original.structured_draft_id
        or reviewed.version < original.version
        or reviewed.source_package_id != original.source_package_id
        or reviewed.raw_values != original.raw_values
        or reviewed.model_values != original.model_values
        or reviewed.source_evidence != original.source_evidence
    ):
        raise StructuringConversionError
    if reviewed != original and reviewed.version == original.version:
        raise StructuringConversionError
    original_findings = {finding.finding_id: finding for finding in original.quality_findings}
    reviewed_findings = {finding.finding_id: finding for finding in reviewed.quality_findings}
    if set(original_findings) != set(reviewed_findings):
        raise StructuringConversionError
    for finding_id, original_finding in original_findings.items():
        reviewed_finding = reviewed_findings[finding_id]
        immutable_fields = (
            "contract_type",
            "schema_version",
            "finding_id",
            "trace",
            "category",
            "severity",
            "summary",
            "confidence",
            "evidence_ids",
            "asset_ids",
            "details",
            "created_at",
        )
        if any(
            getattr(original_finding, field) != getattr(reviewed_finding, field)
            for field in immutable_fields
        ):
            raise StructuringConversionError


__all__ = [
    "StructuringConversionError",
    "convert_structuring_result",
    "validate_reviewed_draft",
]
