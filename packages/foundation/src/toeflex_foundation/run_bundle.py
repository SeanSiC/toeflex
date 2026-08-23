"""Atomic, self-describing run-bundle publication."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .diagnostics import DiagnosticCode, FoundationRunBundleError
from .preflight import DefaultPreflightPolicy, PreflightPolicy

REQUIRED_FILES: Final[tuple[str, ...]] = (
    "run_manifest.json",
    "input_manifest.json",
    "artifact_manifest.json",
    "quality_findings.json",
    "errors.json",
    "audit_events.jsonl",
    "metrics.json",
)
_PAYLOAD_FILES: Final[frozenset[str]] = frozenset(
    name for name in REQUIRED_FILES if name != "artifact_manifest.json"
)
_JSON_FILES: Final[frozenset[str]] = frozenset(
    name for name in REQUIRED_FILES if name.endswith(".json")
)
type BundleValue = (
    bytes | str | os.PathLike[str] | Mapping[str, object] | list[object] | tuple[object, ...]
)


@dataclass(frozen=True, slots=True)
class RunBundle:
    """Input payload for one run; publication adds integrity metadata."""

    run_id: str
    files: Mapping[str, BundleValue]
    artifacts: Mapping[str, BundleValue]

    def __init__(
        self,
        run_id: str,
        files: Mapping[str, BundleValue],
        artifacts: Mapping[str, BundleValue] | None = None,
    ) -> None:
        _validate_run_id(run_id)
        if not run_id:
            raise FoundationRunBundleError(
                "run_id is required",
                code=DiagnosticCode.RUN_BUNDLE_INVALID,
                details={"field": "run_id"},
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "files", dict(files))
        object.__setattr__(self, "artifacts", dict(artifacts or {}))

    @property
    def required_files(self) -> Mapping[str, BundleValue]:
        """Compatibility alias emphasizing the required logical contents."""

        return self.files


@dataclass(frozen=True, slots=True)
class PublishedRunBundle:
    run_id: str
    path: Path
    bundle_sha256: str
    artifact_manifest: Mapping[str, object]


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise FoundationRunBundleError(
            "run-bundle metadata must be JSON serializable",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"field": "manifest"},
        ) from exc


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_run_id(run_id: str) -> str:
    if (
        not isinstance(run_id, str)
        or not run_id
        or run_id in {".", ".."}
        or "\x00" in run_id
        or "/" in run_id
        or "\\" in run_id
    ):
        raise FoundationRunBundleError(
            "run_id must be a non-empty safe path component",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"field": "run_id"},
        )
    candidate = Path(run_id)
    if candidate.is_absolute() or len(candidate.parts) != 1 or candidate.name == ".DS_Store":
        raise FoundationRunBundleError(
            "run_id must be a single safe path component",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"field": "run_id"},
        )
    return run_id


def _coerce_bytes(value: BundleValue, *, name: str) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, (Mapping, list, tuple)):
        return _canonical_json(value) + b"\n"
    if not isinstance(value, os.PathLike):
        raise FoundationRunBundleError(
            "run-bundle input has an unsupported value type",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name},
        )
    path = Path(value)
    try:
        return path.read_bytes()
    except OSError as exc:
        raise FoundationRunBundleError(
            "run-bundle input could not be read",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name, "operation": "read"},
        ) from exc


def _validate_relative_name(name: str, *, artifact: bool) -> str:
    if not isinstance(name, str) or not name or name.startswith("/"):
        raise FoundationRunBundleError(
            "run-bundle file name must be a relative path",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"field": "artifact_name"},
        )
    candidate = Path(name)
    if any(part in ("", ".", "..") for part in candidate.parts) or candidate.drive:
        raise FoundationRunBundleError(
            "run-bundle file name contains an unsafe path component",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name},
        )
    normalized = candidate.as_posix()
    if normalized == ".DS_Store" or ".DS_Store" in candidate.parts:
        raise FoundationRunBundleError(
            "operating-system metadata cannot be published",
            code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
            details={"artifact_name": name},
        )
    if artifact and normalized.startswith("artifacts/"):
        normalized = normalized.removeprefix("artifacts/")
    if not artifact and "/" in normalized:
        raise FoundationRunBundleError(
            "required run-bundle files must be at the bundle root",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name},
        )
    if not normalized:
        raise FoundationRunBundleError(
            "run-bundle file name cannot be empty",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name},
        )
    return normalized


def _scan_tree(root: Path, expected: set[str], *, allow_artifacts: bool = False) -> None:
    """Reject unexpected names before hashing any staged payload."""

    observed: set[str] = set()
    for candidate in sorted(root.rglob("*")):
        relative = candidate.relative_to(root).as_posix()
        if candidate.is_symlink():
            raise FoundationRunBundleError(
                "run-bundle output contains a symlink",
                code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
                details={"path": relative},
            )
        if candidate.is_dir():
            if relative != "artifacts":
                raise FoundationRunBundleError(
                    "unexpected directory exists in run bundle",
                    code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
                    details={"path": relative},
                )
            continue
        if not candidate.is_file() or candidate.is_symlink():
            raise FoundationRunBundleError(
                "run-bundle output contains a non-regular file",
                code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
                details={"path": relative},
            )
        observed.add(relative)
        if candidate.name == ".DS_Store":
            raise FoundationRunBundleError(
                "operating-system metadata is not allowed in run output",
                code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
                details={"path": relative},
            )
    unexpected = sorted(
        path
        for path in observed - expected
        if not (allow_artifacts and path.startswith("artifacts/"))
    )
    if unexpected:
        raise FoundationRunBundleError(
            "unexpected file exists before run-bundle hashing",
            code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
            details={"path": unexpected[0]},
        )
    missing = sorted(expected - observed)
    if missing:
        raise FoundationRunBundleError(
            "required run-bundle file is missing",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": missing[0]},
        )


def _integrity_entries(root: Path) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for candidate in sorted(root.rglob("*")):
        if not candidate.is_file():
            continue
        relative = candidate.relative_to(root).as_posix()
        if relative == "artifact_manifest.json":
            continue
        data = candidate.read_bytes()
        entries.append({"path": relative, "sha256": _sha256(data), "size": len(data)})
    return entries


def _bundle_digest(run_id: str, entries: list[dict[str, object]]) -> str:
    return _sha256(_canonical_json({"run_id": run_id, "files": entries}))


def _parse_json(path: Path, *, name: str) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise FoundationRunBundleError(
            "run-bundle JSON manifest is invalid",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name},
        ) from exc


class AtomicRunBundlePublisher:
    """Publish required run artifacts with a single directory rename."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        *,
        policy: PreflightPolicy | None = None,
    ) -> None:
        self.root = Path(root).absolute()
        self.policy = policy or DefaultPreflightPolicy()

    def _validate_input(self, bundle: RunBundle) -> tuple[dict[str, bytes], dict[str, bytes]]:
        files: dict[str, bytes] = {}
        for raw_name, value in bundle.files.items():
            name = _validate_relative_name(raw_name, artifact=False)
            if name not in REQUIRED_FILES:
                raise FoundationRunBundleError(
                    "run-bundle contains an unknown root file",
                    code=DiagnosticCode.RUN_BUNDLE_UNEXPECTED_FILE,
                    details={"artifact_name": name},
                )
            if name in files:
                raise FoundationRunBundleError(
                    "run-bundle contains duplicate logical file names",
                    code=DiagnosticCode.RUN_BUNDLE_INVALID,
                    details={"artifact_name": name},
                )
            if name == "artifact_manifest.json":
                # The publisher owns this file so integrity metadata cannot be
                # supplied by a caller and accidentally be stale.
                continue
            files[name] = _coerce_bytes(value, name=name)
        missing = _PAYLOAD_FILES.difference(files)
        if missing:
            raise FoundationRunBundleError(
                "run-bundle is missing required logical content",
                code=DiagnosticCode.RUN_BUNDLE_INVALID,
                details={"artifact_name": sorted(missing)[0]},
            )
        artifacts: dict[str, bytes] = {}
        for raw_name, value in bundle.artifacts.items():
            name = _validate_relative_name(raw_name, artifact=True)
            if name in artifacts:
                raise FoundationRunBundleError(
                    "run-bundle contains duplicate artifact names",
                    code=DiagnosticCode.RUN_BUNDLE_INVALID,
                    details={"artifact_name": name},
                )
            artifacts[name] = _coerce_bytes(value, name=name)
        run_manifest = _parse_json_bytes(files["run_manifest.json"], name="run_manifest.json")
        if not isinstance(run_manifest, dict) or run_manifest.get("run_id") != bundle.run_id:
            raise FoundationRunBundleError(
                "run_manifest.json run_id does not match the bundle identifier",
                code=DiagnosticCode.RUN_BUNDLE_INVALID,
                details={"run_id": bundle.run_id, "artifact_name": "run_manifest.json"},
            )
        return files, artifacts

    def publish(
        self,
        bundle: RunBundle | str,
        files: Mapping[str, BundleValue] | None = None,
        artifacts: Mapping[str, BundleValue] | None = None,
    ) -> PublishedRunBundle:
        if isinstance(bundle, str):
            if files is None:
                raise FoundationRunBundleError(
                    "files are required when publish receives a run identifier",
                    code=DiagnosticCode.RUN_BUNDLE_INVALID,
                    details={"field": "files"},
                )
            bundle = RunBundle(bundle, files, artifacts)
        files, artifacts = self._validate_input(bundle)
        final = self.root / bundle.run_id
        if (
            self.policy.is_tracked(self.root)
            or self.policy.is_tracked(final)
            or not self.policy.output_allowed(self.root)
            or not self.policy.output_allowed(final)
        ):
            raise FoundationRunBundleError(
                "run-bundle output root is not allowed by policy",
                code=DiagnosticCode.PREFLIGHT_UNSAFE_OUTPUT,
                details={"path": self.root.as_posix()},
            )
        self.root.mkdir(parents=True, exist_ok=True)
        if final.exists():
            return self._resolve_existing(bundle.run_id, final, files, artifacts)

        stage = Path(tempfile.mkdtemp(prefix=f".{bundle.run_id}.staging-", dir=self.root))
        try:
            for name, data in files.items():
                destination = stage / name
                destination.write_bytes(data)
            artifacts_dir = stage / "artifacts"
            artifacts_dir.mkdir()
            for name, data in artifacts.items():
                destination = artifacts_dir / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            expected_payload = set(files) | {f"artifacts/{name}" for name in artifacts}
            _scan_tree(stage, expected_payload)
            entries = _integrity_entries(stage)
            digest = _bundle_digest(bundle.run_id, entries)
            manifest: dict[str, object] = {
                "schema_version": "foundation.run-bundle.v1",
                "run_id": bundle.run_id,
                "bundle_sha256": digest,
                "files": entries,
            }
            (stage / "artifact_manifest.json").write_bytes(_canonical_json(manifest) + b"\n")
            expected = expected_payload | {"artifact_manifest.json"}
            _scan_tree(stage, expected)
            self._validate_complete(stage, bundle.run_id, expected, digest)
            try:
                os.rename(stage, final)
            except FileExistsError as exc:
                # Another writer won the race.  Treat an identical result as
                # an idempotent retry and reject a divergent one.
                return self._resolve_existing(bundle.run_id, final, files, artifacts, cause=exc)
            stage = Path()
            return PublishedRunBundle(bundle.run_id, final, digest, manifest)
        except FoundationRunBundleError:
            raise
        except OSError as exc:
            raise FoundationRunBundleError(
                "atomic run-bundle publication failed",
                code=DiagnosticCode.RUN_BUNDLE_PUBLICATION_FAILED,
                details={"run_id": bundle.run_id, "operation": "rename"},
            ) from exc
        finally:
            if stage != Path():
                shutil.rmtree(stage, ignore_errors=True)

    def _resolve_existing(
        self,
        run_id: str,
        final: Path,
        files: Mapping[str, bytes],
        artifacts: Mapping[str, bytes],
        *,
        cause: BaseException | None = None,
    ) -> PublishedRunBundle:
        expected = (
            set(files) | {"artifact_manifest.json"} | {f"artifacts/{name}" for name in artifacts}
        )
        _scan_tree(final, expected)
        manifest = self._read_integrity_manifest(final, run_id)
        entries = _integrity_entries(final)
        actual = _bundle_digest(run_id, entries)
        if manifest.get("bundle_sha256") != actual:
            raise FoundationRunBundleError(
                "existing run bundle failed integrity verification",
                code=DiagnosticCode.RUN_BUNDLE_CONFLICT,
                details={"run_id": run_id},
            ) from cause
        # Compare candidate payload bytes without exposing content in errors.
        candidate_entries = _candidate_entries(run_id, files, artifacts)
        candidate_digest = _bundle_digest(run_id, candidate_entries)
        if candidate_digest != actual:
            raise FoundationRunBundleError(
                "run identifier already has a different published bundle",
                code=DiagnosticCode.RUN_BUNDLE_CONFLICT,
                details={"run_id": run_id},
            ) from cause
        return PublishedRunBundle(run_id, final, actual, manifest)

    def _read_integrity_manifest(self, path: Path, run_id: str) -> dict[str, object]:
        parsed = _parse_json(path / "artifact_manifest.json", name="artifact_manifest.json")
        if (
            not isinstance(parsed, dict)
            or parsed.get("run_id") != run_id
            or not isinstance(parsed.get("bundle_sha256"), str)
        ):
            raise FoundationRunBundleError(
                "artifact_manifest.json has invalid integrity metadata",
                code=DiagnosticCode.RUN_BUNDLE_INVALID,
                details={"artifact_name": "artifact_manifest.json", "run_id": run_id},
            )
        return parsed

    def _validate_complete(self, path: Path, run_id: str, expected: set[str], digest: str) -> None:
        manifest = self._read_integrity_manifest(path, run_id)
        if manifest.get("bundle_sha256") != digest:
            raise FoundationRunBundleError(
                "run-bundle integrity metadata does not match staged files",
                code=DiagnosticCode.RUN_BUNDLE_INVALID,
                details={"run_id": run_id},
            )
        for name in _JSON_FILES:
            _parse_json(path / name, name=name)
        # JSONL is validated line-by-line and can be empty for a run with no
        # audit events, but every present line must remain machine-readable.
        try:
            for line in (path / "audit_events.jsonl").read_text(encoding="utf-8").splitlines():
                json.loads(line)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise FoundationRunBundleError(
                "audit_events.jsonl contains invalid JSON",
                code=DiagnosticCode.RUN_BUNDLE_INVALID,
                details={"artifact_name": "audit_events.jsonl"},
            ) from exc
        _scan_tree(path, expected)

    def is_complete(self, run_id: str) -> bool:
        path = self.root / run_id
        if not path.is_dir() or not (path / "artifacts").is_dir():
            return False
        try:
            _scan_tree(path, set(REQUIRED_FILES), allow_artifacts=True)
            manifest = self._read_integrity_manifest(path, run_id)
            return manifest.get("bundle_sha256") == _bundle_digest(run_id, _integrity_entries(path))
        except FoundationRunBundleError:
            return False


def _parse_json_bytes(data: bytes, *, name: str) -> object:
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise FoundationRunBundleError(
            "run-bundle JSON manifest is invalid",
            code=DiagnosticCode.RUN_BUNDLE_INVALID,
            details={"artifact_name": name},
        ) from exc


def _candidate_entries(
    run_id: str,
    files: Mapping[str, bytes],
    artifacts: Mapping[str, bytes],
) -> list[dict[str, object]]:
    entries = [
        {"path": name, "sha256": _sha256(data), "size": len(data)}
        for name, data in files.items()
        if name != "artifact_manifest.json"
    ]
    entries.extend(
        {"path": f"artifacts/{name}", "sha256": _sha256(data), "size": len(data)}
        for name, data in artifacts.items()
    )
    return sorted(entries, key=lambda entry: str(entry["path"]))


AtomicArtifactPublisher = AtomicRunBundlePublisher
RunBundlePublisher = AtomicRunBundlePublisher


def publish_run_bundle(
    root: str | os.PathLike[str],
    bundle: RunBundle | str,
    files: Mapping[str, BundleValue] | None = None,
    artifacts: Mapping[str, BundleValue] | None = None,
) -> PublishedRunBundle:
    """Convenience seam for one-shot controlled UAT publication."""

    return AtomicRunBundlePublisher(root).publish(bundle, files, artifacts)


__all__ = [
    "REQUIRED_FILES",
    "RunBundle",
    "PublishedRunBundle",
    "AtomicRunBundlePublisher",
    "AtomicArtifactPublisher",
    "RunBundlePublisher",
    "publish_run_bundle",
]
