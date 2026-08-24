"""Read-only corpus inventory and frozen-snapshot verification seams.

This module never writes beneath a source root.  It hashes regular files from
an open descriptor, compares descriptor statistics before and after reading,
and rejects a run when a source file changes while it is being consumed.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Final

from .domain import (
    INVENTORY_POLICY_VERSION,
    INVENTORY_SCHEMA_VERSION,
    CorpusSnapshot,
    FindingSeverity,
    InventoryAsset,
    InventoryFinding,
    InventoryFindingCode,
    InventoryStatus,
    SnapshotVerificationResult,
    SourcePackageRelationship,
)


class InventoryError(RuntimeError):
    """Base class for read-only inventory failures."""


class SourceMutationError(InventoryError):
    """Raised when a source path changes while it is being hashed."""

    def __init__(self, relative_path: str) -> None:
        self.relative_path = relative_path
        super().__init__(f"source path changed while reading: {relative_path}")


@dataclass(frozen=True, slots=True)
class VerificationMismatch:
    """One deterministic mismatch found against a frozen snapshot."""

    relative_path: str
    reason: str
    expected: str | None = None
    actual: str | None = None


class SnapshotVerificationError(InventoryError):
    """Raised when a source root no longer matches its frozen snapshot."""

    def __init__(self, mismatches: Sequence[VerificationMismatch]) -> None:
        self.mismatches = tuple(mismatches)
        summary = ", ".join(
            f"{mismatch.relative_path}: {mismatch.reason}" for mismatch in self.mismatches[:5]
        )
        suffix = "" if len(self.mismatches) <= 5 else " (additional mismatches omitted)"
        super().__init__(f"frozen Corpus Snapshot verification failed: {summary}{suffix}")


class SourceRootError(InventoryError):
    """Raised when an inventory root is absent or is not a directory."""


_SUPPORTED_MEDIA_TYPES: Final[dict[str, str]] = {
    ".aac": "audio/aac",
    ".avi": "video/x-msvideo",
    ".bmp": "image/bmp",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".flac": "audio/flac",
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".m4a": "audio/mp4",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".ogg": "audio/ogg",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".rtf": "application/rtf",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".txt": "text/plain",
    ".wav": "audio/wav",
    ".webm": "video/webm",
    ".webp": "image/webp",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_ARCHIVE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".7z", ".arj", ".bz2", ".gz", ".iso", ".rar", ".tar", ".tgz", ".xz", ".zip"}
)
_ARCHIVE_MEDIA_TYPES: Final[dict[str, str]] = {
    ".7z": "application/x-7z-compressed",
    ".arj": "application/x-arj",
    ".bz2": "application/x-bzip2",
    ".gz": "application/gzip",
    ".iso": "application/x-iso9660-image",
    ".rar": "application/x-rar-compressed",
    ".tar": "application/x-tar",
    ".tgz": "application/gzip",
    ".xz": "application/x-xz",
    ".zip": "application/zip",
}
_CODEC_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".amr", ".ape", ".flv", ".m2ts", ".m4v", ".rm", ".rmvb", ".ts", ".vob", ".wma", ".wmv"}
)
_TEMPORARY_NAMES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"^~\$"),
    re.compile(r"^\.~lock\..*#$"),
)
_TEMPORARY_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".crdownload", ".download", ".part", ".partial", ".temp", ".tmp"}
)
_TEMPORARY_EXACT_NAMES: Final[frozenset[str]] = frozenset({"desktop.ini", "thumbs.db"})


def _relative_path(path: Path, root: Path) -> str:
    """Return one root-relative POSIX path, never an absolute host path."""

    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise SourceRootError(f"source path escaped inventory root: {path}") from exc
    rendered = PurePosixPath(*relative.parts).as_posix()
    if not rendered or rendered == "." or rendered.startswith("/") or ".." in rendered.split("/"):
        raise SourceRootError(f"invalid source-relative path: {rendered!r}")
    return rendered


def _source_package_path(relative_path: str) -> str:
    parts = PurePosixPath(relative_path).parts
    return parts[0] if len(parts) > 1 else "."


def _source_package_id(package_path: str) -> str:
    digest = sha256(package_path.encode("utf-8")).hexdigest()[:40]
    return f"package-{digest}"


def _finding_id(relative_path: str, code: InventoryFindingCode) -> str:
    digest = sha256(f"{code.value}\0{relative_path}".encode()).hexdigest()[:40]
    return f"finding-{digest}"


def _is_temporary(name: str, suffix: str) -> bool:
    lowered = name.casefold()
    return (
        lowered in _TEMPORARY_EXACT_NAMES
        or suffix.casefold() in _TEMPORARY_SUFFIXES
        or any(pattern.match(name) for pattern in _TEMPORARY_NAMES)
        or (name.endswith("~") and not name.startswith("._"))
    )


def _classify(
    relative_path: str,
) -> tuple[InventoryStatus, str, InventoryFindingCode | None, str | None]:
    path = PurePosixPath(relative_path)
    name = path.name
    lowered_name = name.casefold()
    suffix = path.suffix.casefold()
    parts = {part.casefold() for part in path.parts}

    if lowered_name == ".ds_store":
        return (
            InventoryStatus.REJECTED,
            "application/x-apple-ds-store",
            InventoryFindingCode.MACOS_METADATA,
            "Apple Finder metadata is not an eligible source asset",
        )
    if "__macosx" in parts:
        return (
            InventoryStatus.REJECTED,
            "application/x-apple-unpacked-archive-metadata",
            InventoryFindingCode.UNPACKED_ARCHIVE_DEBRIS,
            "unpacked archive metadata is not an eligible source asset",
        )
    if name.startswith("._"):
        return (
            InventoryStatus.REJECTED,
            "application/applefile",
            InventoryFindingCode.APPLEDOUBLE,
            "AppleDouble sidecar metadata is not an eligible source asset",
        )
    if _is_temporary(name, suffix):
        return (
            InventoryStatus.REJECTED,
            "application/octet-stream",
            InventoryFindingCode.TEMPORARY_DEBRIS,
            "temporary or editor debris is not an eligible source asset",
        )
    if suffix in _ARCHIVE_EXTENSIONS:
        return (
            InventoryStatus.UNSUPPORTED,
            _ARCHIVE_MEDIA_TYPES.get(suffix, "application/octet-stream"),
            InventoryFindingCode.UNSUPPORTED_ARCHIVE,
            "archives are recorded but are not unpacked by S3-01",
        )
    if suffix in _CODEC_EXTENSIONS:
        return (
            InventoryStatus.UNSUPPORTED,
            "application/octet-stream",
            InventoryFindingCode.UNSUPPORTED_CODEC,
            "this media codec is recorded but unsupported by S3-01",
        )
    media_type = _SUPPORTED_MEDIA_TYPES.get(suffix)
    if media_type is None:
        return (
            InventoryStatus.UNSUPPORTED,
            "application/octet-stream",
            InventoryFindingCode.UNSUPPORTED_FORMAT,
            "this source format is recorded but unsupported by S3-01",
        )
    return InventoryStatus.ELIGIBLE, media_type, None, None


def _stat_fingerprint(stat_result: os.stat_result) -> tuple[int, int, int, int, int]:
    """Select stat fields that prove bytes were read from one stable file."""

    return (
        int(stat_result.st_dev),
        int(stat_result.st_ino),
        int(stat_result.st_mode),
        int(stat_result.st_size),
        int(stat_result.st_mtime_ns),
    )


def _hash_regular_file(path: Path, relative_path: str, before: os.stat_result) -> str:
    """Hash one regular file and reject stat mutation during the read."""

    flags = os.O_RDONLY
    no_follow = getattr(os, "O_NOFOLLOW", 0)
    flags |= no_follow
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise SourceMutationError(relative_path) from exc
    try:
        stream = os.fdopen(descriptor, "rb", closefd=True)
        descriptor = -1
        with stream:
            opened = os.fstat(stream.fileno())
            if _stat_fingerprint(opened) != _stat_fingerprint(before):
                raise SourceMutationError(relative_path)
            digest = sha256()
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
            after = os.fstat(stream.fileno())
    finally:
        # fdopen owns the descriptor after construction. This branch is only
        # reached when ownership was not transferred successfully.
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass
    if _stat_fingerprint(after) != _stat_fingerprint(before):
        raise SourceMutationError(relative_path)
    return digest.hexdigest()


def _metadata_digest(stat_result: os.stat_result, *, symlink_target: str | None = None) -> str:
    metadata = f"{stat_result.st_mode}:{stat_result.st_size}:{symlink_target or ''}"
    return sha256(metadata.encode("utf-8")).hexdigest()


def _iter_paths(root: Path) -> Iterator[tuple[Path, str]]:
    """Yield all files and symlinked entries in deterministic lexical order."""

    def visit(directory: Path) -> Iterator[tuple[Path, str]]:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as exc:
            raise SourceRootError(f"cannot enumerate source directory: {directory}") from exc
        for entry in entries:
            path = Path(entry.path)
            relative = _relative_path(path, root)
            try:
                is_directory = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError as exc:
                raise SourceRootError(f"cannot inspect source path: {relative}") from exc
            if is_directory:
                yield from visit(path)
            elif is_file or entry.is_symlink():
                yield path, relative
            else:
                # Device nodes and other special entries are retained as
                # explicit rejected provenance facts rather than ignored.
                yield path, relative

    yield from visit(root)


def _root_path(root: Path | str) -> Path:
    resolved = Path(root).expanduser().resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise SourceRootError(f"inventory root must be an existing directory: {resolved}")
    return resolved


def freeze_corpus(
    root: Path | str,
    *,
    schema_version: str = INVENTORY_SCHEMA_VERSION,
    policy_version: str = INVENTORY_POLICY_VERSION,
) -> CorpusSnapshot:
    """Freeze all source paths below ``root`` into an immutable snapshot."""

    resolved_root = _root_path(root)
    assets: list[InventoryAsset] = []
    findings: list[InventoryFinding] = []
    packages: dict[str, SourcePackageRelationship] = {}

    for path, relative_path in _iter_paths(resolved_root):
        package_path = _source_package_path(relative_path)
        package_id = _source_package_id(package_path)
        packages.setdefault(
            package_id,
            SourcePackageRelationship(
                source_package_id=package_id,
                relative_path=package_path,
            ),
        )
        status, media_type, code, message = _classify(relative_path)
        stat_before = path.lstat()
        if path.is_symlink():
            finding_code = InventoryFindingCode.SYMLINK
            status = InventoryStatus.REJECTED
            media_type = "application/x-symlink"
            code = finding_code
            message = "symbolic links are not followed by the corpus inventory"
            digest = _metadata_digest(stat_before, symlink_target=os.readlink(path))
        elif not path.is_file():
            finding_code = InventoryFindingCode.SPECIAL_FILE
            status = InventoryStatus.REJECTED
            media_type = "application/x-special-file"
            code = finding_code
            message = "special filesystem entries are not eligible source assets"
            digest = _metadata_digest(stat_before)
        else:
            digest = _hash_regular_file(path, relative_path, stat_before)

        finding_codes: tuple[InventoryFindingCode, ...] = ()
        if code is not None and message is not None:
            finding_codes = (code,)
            severity = (
                FindingSeverity.WARNING
                if status is InventoryStatus.UNSUPPORTED
                else FindingSeverity.BLOCKING
            )
            findings.append(
                InventoryFinding(
                    finding_id=_finding_id(relative_path, code),
                    relative_path=relative_path,
                    code=code,
                    severity=severity,
                    message=message,
                )
            )

        assets.append(
            InventoryAsset(
                relative_path=relative_path,
                source_package_id=package_id,
                size_bytes=int(stat_before.st_size),
                media_type=media_type,
                sha256=digest,
                status=status,
                finding_codes=finding_codes,
            )
        )

    if not assets:
        raise SourceRootError(f"inventory root contains no source paths: {resolved_root}")
    return CorpusSnapshot.create(
        source_root_label=resolved_root.name or ".",
        packages=tuple(sorted(packages.values(), key=lambda value: value.relative_path)),
        assets=tuple(sorted(assets, key=lambda value: value.relative_path)),
        findings=tuple(sorted(findings, key=lambda value: (value.relative_path, value.code.value))),
        schema_version=schema_version,
        policy_version=policy_version,
    )


def freeze_inventory(
    root: Path | str,
    *,
    schema_version: str = INVENTORY_SCHEMA_VERSION,
    policy_version: str = INVENTORY_POLICY_VERSION,
) -> CorpusSnapshot:
    """Compatibility alias for callers that name the output an inventory."""

    return freeze_corpus(
        root,
        schema_version=schema_version,
        policy_version=policy_version,
    )


def _verify_entry(path: Path, relative_path: str) -> tuple[int, str, bool]:
    """Return current size, digest, and whether the path is a regular file."""

    stat_before = path.lstat()
    if path.is_symlink():
        return (
            int(stat_before.st_size),
            _metadata_digest(stat_before, symlink_target=os.readlink(path)),
            False,
        )
    if not path.is_file():
        return int(stat_before.st_size), _metadata_digest(stat_before), False
    return int(stat_before.st_size), _hash_regular_file(path, relative_path, stat_before), True


def verify_snapshot(
    snapshot: CorpusSnapshot,
    root: Path | str,
) -> SnapshotVerificationResult:
    """Reject unexpected, missing, changed, or reclassified source paths."""

    resolved_root = _root_path(root)
    expected = {asset.relative_path: asset for asset in snapshot.assets}
    observed: dict[str, Path] = {}
    mismatches: list[VerificationMismatch] = []
    for path, relative_path in _iter_paths(resolved_root):
        observed[relative_path] = path
        if relative_path not in expected:
            mismatches.append(VerificationMismatch(relative_path, "unexpected_file"))

    for relative_path, asset in expected.items():
        current_path = observed.get(relative_path)
        if current_path is None:
            mismatches.append(VerificationMismatch(relative_path, "missing_file"))
            continue
        try:
            size, digest, is_regular = _verify_entry(current_path, relative_path)
        except SourceMutationError:
            mismatches.append(VerificationMismatch(relative_path, "changed_while_reading"))
            continue
        if size != asset.size_bytes or digest != asset.sha256:
            mismatches.append(
                VerificationMismatch(
                    relative_path,
                    "digest_or_size_changed",
                    expected=f"{asset.size_bytes}:{asset.sha256}",
                    actual=f"{size}:{digest}",
                )
            )
        if asset.status is InventoryStatus.ELIGIBLE and not is_regular:
            mismatches.append(VerificationMismatch(relative_path, "file_is_no_longer_regular"))

    if mismatches:
        raise SnapshotVerificationError(mismatches)
    return SnapshotVerificationResult(snapshot_id=snapshot.snapshot_id, checked_files=len(expected))


def verify_frozen_snapshot(
    snapshot: CorpusSnapshot,
    root: Path | str,
) -> SnapshotVerificationResult:
    """Compatibility alias for the frozen-snapshot verification seam."""

    return verify_snapshot(snapshot, root)


__all__ = [
    "InventoryError",
    "SnapshotVerificationError",
    "SourceMutationError",
    "SourceRootError",
    "VerificationMismatch",
    "freeze_corpus",
    "freeze_inventory",
    "verify_frozen_snapshot",
    "verify_snapshot",
]
