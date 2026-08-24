"""Deterministic, unpublished coarse discovery over a frozen Corpus Snapshot.

The pass intentionally stops at source-asset structure.  It extracts only
low-cost text and metadata that can be reproduced from the frozen bytes; all
section assignments and item/stimulus boundaries remain proposals with exact
evidence for later review.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Final
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from .domain import (
    DISCOVERY_DERIVATION_VERSION,
    CorpusSnapshot,
    DiscoveryAssetResult,
    DiscoveryAssetStatus,
    DiscoveryAssignmentStatus,
    DiscoveryBoundary,
    DiscoveryBoundaryKind,
    DiscoveryConfidence,
    DiscoveryEvidence,
    DiscoveryEvidenceKind,
    DiscoveryFinding,
    DiscoveryFindingCode,
    DiscoveryMetadataFact,
    DiscoveryRun,
    DiscoverySection,
    FindingSeverity,
    InventoryAsset,
    InventoryStatus,
)

MAX_DOCX_BYTES: Final[int] = 32 * 1024 * 1024
MAX_TEXT_BYTES: Final[int] = 16 * 1024 * 1024
MAX_EXCERPT_CHARS: Final[int] = 4096
MAX_BOUNDARIES: Final[int] = 256

_SECTION_TOKENS: Final[dict[DiscoverySection, tuple[str, ...]]] = {
    DiscoverySection.READING: ("reading", "read", "阅读", "阅读部分", "阅读篇章"),
    DiscoverySection.LISTENING: ("listening", "listen", "听力", "音频", "听力原文"),
    DiscoverySection.SPEAKING: ("speaking", "speak", "口语"),
    DiscoverySection.WRITING: ("writing", "write", "写作"),
}
_ITEM_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:(?:question|q)\s*\d+|\d{1,3})\s*[.)、:：-]?\s*",
    re.IGNORECASE,
)
_STIMULUS_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:passage|lecture|conversation|article|文章|讲座|对话|听力)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _ReadResult:
    """Stable bytes read from one source descriptor."""

    digest: str
    data: bytes
    size: int
    limited: bool = False


@dataclass(frozen=True, slots=True)
class _SourceFailure:
    code: DiscoveryFindingCode
    message: str


def _stable_id(prefix: str, *parts: str) -> str:
    digest = sha256("\0".join(parts).encode("utf-8")).hexdigest()[:40]
    return f"{prefix}-{digest}"


def _asset_evidence(
    snapshot: CorpusSnapshot,
    asset: InventoryAsset,
    *,
    kind: DiscoveryEvidenceKind,
    value: str,
    section: DiscoverySection | None = None,
    scope: str = "asset",
) -> DiscoveryEvidence:
    evidence_id = _stable_id(
        "discovery-evidence",
        snapshot.snapshot_id,
        asset.relative_path,
        kind.value,
        section.value if section is not None else "",
        scope,
        value,
    )
    return DiscoveryEvidence(
        evidence_id=evidence_id,
        snapshot_id=snapshot.snapshot_id,
        relative_path=asset.relative_path,
        source_package_id=asset.source_package_id,
        source_sha256=asset.sha256,
        kind=kind,
        section=section,
        value=value,
    )


def _finding(
    snapshot: CorpusSnapshot,
    asset: InventoryAsset,
    *,
    code: DiscoveryFindingCode,
    severity: FindingSeverity,
    message: str,
    evidence: tuple[DiscoveryEvidence, ...] = (),
) -> DiscoveryFinding:
    return DiscoveryFinding(
        finding_id=_stable_id(
            "discovery-finding", snapshot.snapshot_id, asset.relative_path, code.value
        ),
        run_id="discovery-pending",
        snapshot_id=snapshot.snapshot_id,
        relative_path=asset.relative_path,
        code=code,
        severity=severity,
        message=message,
        evidence=evidence,
    )


def _stat_fingerprint(stat_result: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        int(stat_result.st_dev),
        int(stat_result.st_ino),
        int(stat_result.st_mode),
        int(stat_result.st_size),
        int(stat_result.st_mtime_ns),
    )


def _read_stable(path: Path, asset: InventoryAsset, limit: int) -> _ReadResult | _SourceFailure:
    """Hash and read bounded bytes without following symlinks."""

    try:
        before = path.lstat()
    except OSError:
        return _SourceFailure(DiscoveryFindingCode.SOURCE_MISSING, "source asset is missing")
    if path.is_symlink() or not path.is_file():
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_MISSING,
            "frozen source asset is no longer a regular file",
        )
    if int(before.st_size) != asset.size_bytes:
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_SIZE_MISMATCH,
            f"source size changed: expected {asset.size_bytes}, observed {before.st_size}",
        )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_MISSING, "source asset could not be opened"
        )
    try:
        with os.fdopen(descriptor, "rb", closefd=True) as stream:
            opened = os.fstat(stream.fileno())
            if _stat_fingerprint(opened) != _stat_fingerprint(before):
                return _SourceFailure(
                    DiscoveryFindingCode.SOURCE_DIGEST_MISMATCH,
                    "source metadata changed before extraction",
                )
            digest = sha256()
            chunks: list[bytes] = []
            collected = 0
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                if collected < limit:
                    keep = chunk[: limit - collected]
                    chunks.append(keep)
                    collected += len(keep)
            after = os.fstat(stream.fileno())
            if _stat_fingerprint(after) != _stat_fingerprint(before):
                return _SourceFailure(
                    DiscoveryFindingCode.SOURCE_DIGEST_MISMATCH,
                    "source metadata changed while extracting",
                )
            actual_digest = digest.hexdigest()
            if actual_digest != asset.sha256:
                return _SourceFailure(
                    DiscoveryFindingCode.SOURCE_DIGEST_MISMATCH,
                    f"source digest changed: expected {asset.sha256}, observed {actual_digest}",
                )
            return _ReadResult(
                digest=actual_digest,
                data=b"".join(chunks),
                size=int(after.st_size),
                limited=asset.size_bytes > limit,
            )
    except OSError:
        return _SourceFailure(DiscoveryFindingCode.SOURCE_MISSING, "source asset could not be read")


def _inspect_metadata(path: Path, asset: InventoryAsset) -> _SourceFailure | tuple[bool, int]:
    try:
        before = path.lstat()
    except OSError:
        return _SourceFailure(DiscoveryFindingCode.SOURCE_MISSING, "source asset is missing")
    if path.is_symlink() or not path.is_file():
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_MISSING,
            "frozen source asset is no longer a regular file",
        )
    if int(before.st_size) != asset.size_bytes:
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_SIZE_MISMATCH,
            f"source size changed: expected {asset.size_bytes}, observed {before.st_size}",
        )
    try:
        after = path.stat()
    except OSError:
        return _SourceFailure(DiscoveryFindingCode.SOURCE_MISSING, "source asset disappeared")
    if _stat_fingerprint(after) != _stat_fingerprint(before):
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_DIGEST_MISMATCH,
            "source metadata changed while reading metadata",
        )
    return True, int(after.st_size)


def _safe_source_path(root: Path, relative_path: str) -> Path | _SourceFailure:
    candidate = root.joinpath(*PurePosixPath(relative_path).parts)
    try:
        resolved = candidate.resolve()
        resolved_root = root.resolve()
    except OSError:
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_MISSING, "source root could not be resolved"
        )
    if resolved != resolved_root and resolved_root not in resolved.parents:
        return _SourceFailure(
            DiscoveryFindingCode.SOURCE_MISSING,
            "source asset path escaped the supplied root",
        )
    return resolved


def _path_sections(relative_path: str) -> tuple[tuple[DiscoverySection, str], ...]:
    lowered = relative_path.casefold()
    found: list[tuple[DiscoverySection, str]] = []
    for section, tokens in _SECTION_TOKENS.items():
        for token in tokens:
            if token.isascii():
                match = re.search(rf"(?<![a-z]){re.escape(token)}(?![a-z])", lowered)
            else:
                match = re.search(re.escape(token), lowered)
            if match is not None:
                found.append((section, token))
                break
    return tuple(found)


def _text_sections(text: str) -> tuple[tuple[DiscoverySection, str], ...]:
    lowered = text.casefold()
    found: list[tuple[DiscoverySection, str]] = []
    for section, tokens in _SECTION_TOKENS.items():
        for token in tokens:
            if token.isascii():
                match = re.search(rf"(?<![a-z]){re.escape(token)}(?![a-z])", lowered)
            else:
                match = re.search(re.escape(token), lowered)
            if match is not None:
                found.append((section, token))
                break
    return tuple(found)


def _section_proposal(
    snapshot: CorpusSnapshot,
    asset: InventoryAsset,
    *,
    text: str | None,
) -> tuple[
    DiscoverySection | None,
    DiscoveryAssignmentStatus,
    DiscoveryConfidence | None,
    tuple[DiscoveryEvidence, ...],
]:
    path_matches = _path_sections(asset.relative_path)
    text_matches = _text_sections(text or "")
    evidence: list[DiscoveryEvidence] = [
        _asset_evidence(
            snapshot,
            asset,
            kind=DiscoveryEvidenceKind.PATH_METADATA,
            value=f"relative_path={asset.relative_path}",
            scope="path",
        )
    ]
    for section, token in path_matches:
        evidence.append(
            _asset_evidence(
                snapshot,
                asset,
                kind=DiscoveryEvidenceKind.PATH_METADATA,
                section=section,
                value=f"section_token={token}",
                scope="path-token",
            )
        )
    for section, token in text_matches:
        evidence.append(
            _asset_evidence(
                snapshot,
                asset,
                kind=DiscoveryEvidenceKind.TEXT_TOKEN,
                section=section,
                value=f"section_token={token}",
                scope="text-token",
            )
        )
    sections = {section for section, _ in path_matches + text_matches}
    if len(sections) > 1:
        return None, DiscoveryAssignmentStatus.CONFLICTING, None, tuple(evidence)
    if not sections:
        return None, DiscoveryAssignmentStatus.UNASSIGNED, None, tuple(evidence)
    section = next(iter(sections))
    has_path = any(item[0] is section for item in path_matches)
    has_text = any(item[0] is section for item in text_matches)
    confidence = (
        DiscoveryConfidence.HIGH
        if has_path and has_text
        else DiscoveryConfidence.MEDIUM
        if has_path
        else DiscoveryConfidence.LOW
    )
    return section, DiscoveryAssignmentStatus.PROPOSED, confidence, tuple(evidence)


def _extract_docx(raw: bytes) -> tuple[str, tuple[DiscoveryMetadataFact, ...]]:
    try:
        with ZipFile(BytesIO(raw)) as archive:
            names = archive.namelist()
            if any(name.startswith("/") or ".." in PurePosixPath(name).parts for name in names):
                raise ValueError("docx archive contains an unsafe member path")
            document_info = archive.getinfo("word/document.xml")
            if document_info.file_size > MAX_DOCX_BYTES:
                raise OverflowError("document.xml exceeds the extraction limit")
            with archive.open(document_info) as stream:
                document = stream.read(MAX_DOCX_BYTES + 1)
            if len(document) > MAX_DOCX_BYTES:
                raise OverflowError("document.xml exceeds the extraction limit")
    except (BadZipFile, KeyError, ValueError) as exc:
        raise ValueError("docx archive structure is invalid") from exc
    except OverflowError:
        raise
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as exc:
        raise ValueError("docx document XML is invalid") from exc
    paragraphs: list[str] = []
    for paragraph in root.iter():
        if paragraph.tag.rsplit("}", 1)[-1] != "p":
            continue
        values = [
            node.text or "" for node in paragraph.iter() if node.tag.rsplit("}", 1)[-1] == "t"
        ]
        if values:
            paragraphs.append("".join(values))
    return "\n".join(paragraphs), (
        DiscoveryMetadataFact(key="format", value="docx"),
        DiscoveryMetadataFact(key="member_count", value=str(len(names))),
        DiscoveryMetadataFact(key="paragraph_count", value=str(len(paragraphs))),
    )


def _extract_text(raw: bytes, suffix: str) -> tuple[str, tuple[DiscoveryMetadataFact, ...]]:
    encoding = "utf-8"
    if suffix == ".rtf":
        encoding = "utf-8"
    return raw.decode(encoding, errors="replace"), (
        DiscoveryMetadataFact(key="format", value=suffix.removeprefix(".") or "text"),
        DiscoveryMetadataFact(key="encoding", value=encoding),
    )


def _boundaries(
    snapshot: CorpusSnapshot,
    asset: InventoryAsset,
    text: str,
) -> tuple[DiscoveryBoundary, ...]:
    lines = text.splitlines(keepends=True)
    offsets: list[tuple[int, str]] = []
    offset = 0
    for line in lines:
        offsets.append((offset, line.rstrip("\r\n")))
        offset += len(line)
    if not offsets and text:
        offsets.append((0, text))
    starts: list[tuple[DiscoveryBoundaryKind, int, str]] = []
    for start, line in offsets:
        if _ITEM_RE.match(line):
            starts.append((DiscoveryBoundaryKind.ITEM, start, line.strip()))
        elif _STIMULUS_RE.match(line):
            starts.append((DiscoveryBoundaryKind.STIMULUS, start, line.strip()))
    output: list[DiscoveryBoundary] = []
    for ordinal, (kind, start, label) in enumerate(starts[:MAX_BOUNDARIES], start=1):
        next_start = len(text)
        if ordinal < len(starts):
            next_start = starts[ordinal][1]
        end = max(start + 1, next_start)
        evidence = _asset_evidence(
            snapshot,
            asset,
            kind=DiscoveryEvidenceKind.BOUNDARY_TEXT,
            value=label[:4096] or kind.value,
            scope=f"boundary-{ordinal}",
        )
        output.append(
            DiscoveryBoundary(
                boundary_id=_stable_id(
                    "discovery-boundary",
                    snapshot.snapshot_id,
                    asset.relative_path,
                    kind.value,
                    str(ordinal),
                    str(start),
                    str(end),
                ),
                kind=kind,
                ordinal=ordinal,
                start_offset=start,
                end_offset=end,
                label=label[:4096] or kind.value,
                evidence=evidence,
            )
        )
    return tuple(output)


def _result_for_asset(
    snapshot: CorpusSnapshot,
    asset: InventoryAsset,
    *,
    root: Path | None,
) -> tuple[DiscoveryAssetResult, tuple[DiscoveryFinding, ...]]:
    suffix = PurePosixPath(asset.relative_path).suffix.casefold()
    evidence: list[DiscoveryEvidence] = []
    findings: list[DiscoveryFinding] = []
    text: str | None = None
    metadata = [
        DiscoveryMetadataFact(key="media_type", value=asset.media_type),
        DiscoveryMetadataFact(key="size_bytes", value=str(asset.size_bytes)),
    ]
    failure: _SourceFailure | None = None
    limited = False
    if root is not None:
        source_path = _safe_source_path(root, asset.relative_path)
        if isinstance(source_path, _SourceFailure):
            failure = source_path
        elif suffix == ".docx":
            raw = _read_stable(source_path, asset, MAX_DOCX_BYTES)
            if isinstance(raw, _SourceFailure):
                failure = raw
            else:
                limited = raw.limited
                metadata.append(DiscoveryMetadataFact(key="source_digest_verified", value="true"))
                if limited:
                    findings.append(
                        _finding(
                            snapshot,
                            asset,
                            code=DiscoveryFindingCode.EXTRACTION_LIMIT,
                            severity=FindingSeverity.WARNING,
                            message="DOCX source exceeds the bounded extraction limit",
                        )
                    )
                else:
                    try:
                        extracted_text, docx_metadata = _extract_docx(raw.data)
                        text = extracted_text or None
                        metadata.extend(docx_metadata)
                    except OverflowError:
                        limited = True
                    except ValueError as exc:
                        failure = _SourceFailure(
                            DiscoveryFindingCode.ZIP_STRUCTURE_INVALID,
                            str(exc),
                        )
        elif suffix in {".txt", ".rtf"}:
            raw = _read_stable(source_path, asset, MAX_TEXT_BYTES)
            if isinstance(raw, _SourceFailure):
                failure = raw
            else:
                metadata.append(DiscoveryMetadataFact(key="source_digest_verified", value="true"))
                limited = raw.limited
                if not limited:
                    extracted_text, text_metadata = _extract_text(raw.data, suffix)
                    text = extracted_text or None
                    metadata.extend(text_metadata)
                else:
                    findings.append(
                        _finding(
                            snapshot,
                            asset,
                            code=DiscoveryFindingCode.EXTRACTION_LIMIT,
                            severity=FindingSeverity.WARNING,
                            message="text source exceeds the bounded extraction limit",
                        )
                    )
        else:
            inspected = _inspect_metadata(source_path, asset)
            if isinstance(inspected, _SourceFailure):
                failure = inspected
            else:
                metadata.append(DiscoveryMetadataFact(key="source_digest_verified", value="false"))
                metadata.append(DiscoveryMetadataFact(key="metadata_stat_verified", value="true"))
    else:
        metadata.append(DiscoveryMetadataFact(key="source_digest_verified", value="false"))
        findings.append(
            _finding(
                snapshot,
                asset,
                code=DiscoveryFindingCode.COARSE_TEXT_UNAVAILABLE,
                severity=FindingSeverity.WARNING,
                message="source root was not supplied; only frozen path metadata was inspected",
            )
        )
    section, assignment_status, confidence, section_evidence = _section_proposal(
        snapshot,
        asset,
        text=text,
    )
    evidence.append(
        _asset_evidence(
            snapshot,
            asset,
            kind=DiscoveryEvidenceKind.MEDIA_METADATA,
            value=f"media_type={asset.media_type};size_bytes={asset.size_bytes}",
            scope="media-metadata",
        )
    )
    if text is not None:
        evidence.append(
            _asset_evidence(
                snapshot,
                asset,
                kind=(
                    DiscoveryEvidenceKind.DOCX_TEXT
                    if suffix == ".docx"
                    else DiscoveryEvidenceKind.SOURCE_METADATA
                ),
                value=(
                    f"coarse_text_sha256={sha256(text.encode('utf-8')).hexdigest()};"
                    f"char_count={len(text)}"
                ),
                scope="coarse-text",
            )
        )
    evidence.extend(section_evidence)
    if failure is not None:
        findings.append(
            _finding(
                snapshot,
                asset,
                code=failure.code,
                severity=FindingSeverity.BLOCKING,
                message=failure.message,
                evidence=tuple(evidence[:1]),
            )
        )
        if failure.code is DiscoveryFindingCode.SOURCE_SIZE_MISMATCH:
            findings.append(
                _finding(
                    snapshot,
                    asset,
                    code=DiscoveryFindingCode.SOURCE_DIGEST_MISMATCH,
                    severity=FindingSeverity.BLOCKING,
                    message="source bytes changed relative to the frozen snapshot",
                    evidence=tuple(evidence[:1]),
                )
            )
        if failure.code is DiscoveryFindingCode.ZIP_STRUCTURE_INVALID:
            findings.append(
                _finding(
                    snapshot,
                    asset,
                    code=DiscoveryFindingCode.EXTRACTION_FAILED,
                    severity=FindingSeverity.BLOCKING,
                    message="coarse document extraction failed",
                    evidence=tuple(evidence[:1]),
                )
            )
    if section is None and assignment_status is DiscoveryAssignmentStatus.CONFLICTING:
        findings.append(
            _finding(
                snapshot,
                asset,
                code=DiscoveryFindingCode.CONFLICTING_SECTION,
                severity=FindingSeverity.BLOCKING,
                message="coarse section evidence proposes more than one section",
                evidence=tuple(evidence),
            )
        )
    elif section is None:
        findings.append(
            _finding(
                snapshot,
                asset,
                code=DiscoveryFindingCode.UNASSIGNED_SECTION,
                severity=FindingSeverity.BLOCKING,
                message="no reliable coarse section evidence was found",
                evidence=tuple(evidence),
            )
        )
    if (
        text is None
        and failure is None
        and not any(
            finding.code is DiscoveryFindingCode.COARSE_TEXT_UNAVAILABLE for finding in findings
        )
    ):
        findings.append(
            _finding(
                snapshot,
                asset,
                code=DiscoveryFindingCode.COARSE_TEXT_UNAVAILABLE,
                severity=FindingSeverity.WARNING,
                message="no low-cost text extractor is available for this media type",
                evidence=tuple(evidence[:1]),
            )
        )
    boundaries = _boundaries(snapshot, asset, text) if text else ()
    if text and not boundaries:
        findings.append(
            _finding(
                snapshot,
                asset,
                code=DiscoveryFindingCode.NO_BOUNDARY_EVIDENCE,
                severity=FindingSeverity.WARNING,
                message="coarse text contained no conservative item or stimulus boundary",
                evidence=tuple(evidence[:1]),
            )
        )
    if failure is not None:
        status = DiscoveryAssetStatus.FAILED
    elif section is None:
        status = DiscoveryAssetStatus.UNRESOLVED
    elif text is None or limited:
        status = DiscoveryAssetStatus.DEGRADED
    else:
        status = DiscoveryAssetStatus.COMPLETED
    excerpt = text[:MAX_EXCERPT_CHARS] if text else None
    result = DiscoveryAssetResult(
        run_id="discovery-pending",
        snapshot_id=snapshot.snapshot_id,
        relative_path=asset.relative_path,
        source_package_id=asset.source_package_id,
        source_sha256=asset.sha256,
        media_type=asset.media_type,
        status=status,
        assigned_section=section,
        assignment_status=assignment_status,
        assignment_confidence=confidence,
        evidence=tuple(evidence),
        coarse_text_excerpt=excerpt,
        coarse_text_sha256=sha256(text.encode("utf-8")).hexdigest() if text else None,
        coarse_text_char_count=len(text) if text else 0,
        media_metadata=tuple(metadata),
        boundaries=boundaries,
    )
    return result, tuple(findings)


def discover_snapshot(
    snapshot: CorpusSnapshot,
    *,
    root: Path | str | None = None,
    discovery_version: str = DISCOVERY_DERIVATION_VERSION,
) -> DiscoveryRun:
    """Run deterministic coarse discovery for every eligible snapshot asset.

    ``root`` is read-only and optional.  Omitting it still emits one result per
    eligible asset from frozen metadata, but marks unavailable extraction as a
    reviewer-visible warning rather than silently treating it as complete.
    """

    resolved_root = Path(root).expanduser().resolve() if root is not None else None
    if resolved_root is not None and (not resolved_root.exists() or not resolved_root.is_dir()):
        raise ValueError("discovery source root must be an existing directory")
    assets = tuple(
        sorted(
            (asset for asset in snapshot.assets if asset.status is InventoryStatus.ELIGIBLE),
            key=lambda asset: asset.relative_path,
        )
    )
    results: list[DiscoveryAssetResult] = []
    findings: list[DiscoveryFinding] = []
    for asset in assets:
        result, asset_findings = _result_for_asset(snapshot, asset, root=resolved_root)
        results.append(result)
        findings.extend(asset_findings)
    return DiscoveryRun.create(
        snapshot_id=snapshot.snapshot_id,
        eligible_asset_count=len(assets),
        results=tuple(results),
        findings=tuple(
            sorted(findings, key=lambda finding: (finding.relative_path, finding.finding_id))
        ),
        discovery_version=discovery_version,
    )


__all__ = ["DISCOVERY_DERIVATION_VERSION", "discover_snapshot"]
