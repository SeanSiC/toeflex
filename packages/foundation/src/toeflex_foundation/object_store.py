"""Checksum-preserving local object storage behind a small application port."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .diagnostics import DiagnosticCode, FoundationObjectStoreError


@dataclass(frozen=True, slots=True)
class ObjectRecord:
    """Authoritative metadata returned by an object-port operation."""

    key: str
    sha256: str
    size: int
    metadata: Mapping[str, str]


class ObjectStore(Protocol):
    """Port for immutable/versioned large artifacts."""

    def put(
        self,
        key: str,
        data: bytes,
        *,
        expected_sha256: str | None = None,
        metadata: Mapping[str, str] | None = None,
    ) -> ObjectRecord: ...

    def get(self, key: str) -> bytes: ...

    def head(self, key: str) -> ObjectRecord: ...

    def delete(self, key: str) -> None: ...


def _validate_key(key: str) -> str:
    if not isinstance(key, str) or not key or key.startswith("/"):
        raise FoundationObjectStoreError(
            "object key must be a non-empty relative path",
            code=DiagnosticCode.OBJECT_INVALID_KEY,
            details={"field": "key"},
        )
    candidate = Path(key)
    if any(part in ("", ".", "..") for part in candidate.parts) or candidate.drive:
        raise FoundationObjectStoreError(
            "object key contains an unsafe path component",
            code=DiagnosticCode.OBJECT_INVALID_KEY,
            details={"field": "key"},
        )
    return candidate.as_posix()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FilesystemObjectStore:
    """Atomic local filesystem substitute for object storage.

    Objects are immutable by key.  Repeating an identical ``put`` is
    idempotent; attempting to replace a key with different bytes is a
    conflict rather than an overwrite.
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        safe_key = _validate_key(key)
        path = (self.root / safe_key).absolute()
        try:
            path.relative_to(self.root)
        except ValueError as exc:  # pragma: no cover - defensive on odd Path implementations
            raise FoundationObjectStoreError(
                "object key escapes the configured object root",
                code=DiagnosticCode.OBJECT_INVALID_KEY,
                details={"field": "key"},
            ) from exc

        return path

    def _metadata_path(self, object_path: Path) -> Path:
        return object_path.with_name(object_path.name + ".metadata")

    def put(
        self,
        key: str,
        data: bytes,
        *,
        expected_sha256: str | None = None,
        metadata: Mapping[str, str] | None = None,
    ) -> ObjectRecord:
        if not isinstance(data, bytes):
            raise FoundationObjectStoreError(
                "object data must be bytes",
                code=DiagnosticCode.OBJECT_CONFLICT,
                details={"field": "data"},
            )
        object_path = self._path(key)
        actual = _digest(data)
        if expected_sha256 is not None and actual != expected_sha256:
            raise FoundationObjectStoreError(
                "object bytes do not match the expected digest",
                code=DiagnosticCode.OBJECT_DIGEST_MISMATCH,
                details={"expected_hash": expected_sha256, "actual_hash": actual},
            )
        if object_path.exists():
            existing = self.head(key)
            if existing.sha256 == actual and existing.size == len(data):
                return existing
            raise FoundationObjectStoreError(
                "object key already contains different bytes",
                code=DiagnosticCode.OBJECT_CONFLICT,
                details={"field": "key", "actual_hash": existing.sha256, "expected_hash": actual},
            )

        object_path.parent.mkdir(parents=True, exist_ok=True)
        object_metadata = {str(name): str(value) for name, value in (metadata or {}).items()}
        # Metadata is not trusted as a source of object identity; the content
        # digest remains authoritative and is persisted alongside the object.
        metadata_lines = "\n".join(
            f"{key}={object_metadata[key]}" for key in sorted(object_metadata)
        )
        metadata_bytes = (actual + "\n" + metadata_lines).encode()
        temp_path: Path | None = None
        meta_temp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=object_path.parent,
                prefix=".object-",
                delete=False,
            ) as temp:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                temp_path = Path(temp.name)
            os.replace(temp_path, object_path)
            temp_path = None
            metadata_path = self._metadata_path(object_path)
            with tempfile.NamedTemporaryFile(
                dir=metadata_path.parent,
                prefix=".metadata-",
                delete=False,
            ) as meta:
                meta.write(metadata_bytes)
                meta.flush()
                os.fsync(meta.fileno())
                meta_temp = Path(meta.name)
            assert meta_temp is not None
            os.replace(meta_temp, metadata_path)
            meta_temp = None
        except OSError as exc:
            raise FoundationObjectStoreError(
                "object publication failed",
                code=DiagnosticCode.OBJECT_CONFLICT,
                details={"operation": "put", "key": key},
            ) from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
            if meta_temp is not None:
                meta_temp.unlink(missing_ok=True)
        return ObjectRecord(key, actual, len(data), object_metadata)

    def head(self, key: str) -> ObjectRecord:
        object_path = self._path(key)
        if not object_path.is_file():
            raise FoundationObjectStoreError(
                "object was not found",
                code=DiagnosticCode.OBJECT_NOT_FOUND,
                details={"field": "key"},
            )
        try:
            lines = self._metadata_path(object_path).read_text(encoding="utf-8").splitlines()
            sha256 = lines[0]
            metadata = dict(line.split("=", 1) for line in lines[1:] if "=" in line)
            size = object_path.stat().st_size
        except (OSError, IndexError, ValueError) as exc:
            raise FoundationObjectStoreError(
                "object metadata is unreadable",
                code=DiagnosticCode.OBJECT_CONFLICT,
                details={"operation": "head", "field": "metadata"},
            ) from exc
        return ObjectRecord(key, sha256, size, metadata)

    def get(self, key: str) -> bytes:
        object_path = self._path(key)
        if not object_path.is_file():
            raise FoundationObjectStoreError(
                "object was not found",
                code=DiagnosticCode.OBJECT_NOT_FOUND,
                details={"field": "key"},
            )
        try:
            data = object_path.read_bytes()
        except OSError as exc:
            raise FoundationObjectStoreError(
                "object read failed",
                code=DiagnosticCode.OBJECT_CONFLICT,
                details={"operation": "get", "field": "key"},
            ) from exc
        record = self.head(key)
        actual = _digest(data)
        if actual != record.sha256:
            raise FoundationObjectStoreError(
                "object bytes failed integrity verification",
                code=DiagnosticCode.OBJECT_DIGEST_MISMATCH,
                details={"actual_hash": actual, "expected_hash": record.sha256},
            )
        return data

    def delete(self, key: str) -> None:
        object_path = self._path(key)
        if not object_path.exists():
            return
        try:
            object_path.unlink()
            self._metadata_path(object_path).unlink(missing_ok=True)
        except OSError as exc:
            raise FoundationObjectStoreError(
                "object deletion failed",
                code=DiagnosticCode.OBJECT_CONFLICT,
                details={"operation": "delete", "field": "key"},
            ) from exc

    put_bytes = put
    read = get
    metadata = head


LocalFilesystemObjectStore = FilesystemObjectStore
LocalObjectStore = FilesystemObjectStore


__all__ = [
    "ObjectRecord",
    "ObjectStore",
    "FilesystemObjectStore",
    "LocalFilesystemObjectStore",
    "LocalObjectStore",
]
