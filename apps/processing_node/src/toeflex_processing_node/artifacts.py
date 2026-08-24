"""Atomic artifact staging and publication behind the Processing Node seam."""

from __future__ import annotations

import json
import shutil
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict
from toeflex_contracts import ArtifactEntry, ArtifactManifest, StructuringJob


class GeneratedArtifact(BaseModel):
    """One registered handler output before it crosses the artifact boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    artifact_id: str
    artifact_type: str
    payload: bytes
    evidence_ids: tuple[str, ...]


class ArtifactPublicationError(RuntimeError):
    """Staging or atomic publication failed without exposing artifact contents."""


class ArtifactPublisher(Protocol):
    """Two-phase publisher: stage privately, then commit one complete manifest."""

    def stage(
        self,
        job: StructuringJob,
        artifacts: tuple[GeneratedArtifact, ...],
    ) -> tuple[ArtifactEntry, ...]: ...

    def commit(self, manifest: ArtifactManifest) -> None: ...

    def abort(self, job_id: str, attempt_id: str) -> None: ...


class AtomicDirectoryArtifactPublisher:
    """Filesystem adapter whose final directory appears through one rename."""

    def __init__(self, root: Path) -> None:
        self._root = root

    @staticmethod
    def _key(job_id: str, attempt_id: str) -> str:
        return sha256(f"{job_id}:{attempt_id}".encode()).hexdigest()

    def _staging_path(self, job_id: str, attempt_id: str) -> Path:
        return self._root / ".staging" / self._key(job_id, attempt_id)

    def _completed_path(self, job_id: str, attempt_id: str) -> Path:
        return self._root / "completed" / self._key(job_id, attempt_id)

    @staticmethod
    def _artifact_filename(artifact_id: str) -> str:
        return f"artifact-{sha256(artifact_id.encode()).hexdigest()}.bin"

    def stage(
        self,
        job: StructuringJob,
        artifacts: tuple[GeneratedArtifact, ...],
    ) -> tuple[ArtifactEntry, ...]:
        expected = set(job.output_access.artifact_ids)
        supplied = {artifact.artifact_id for artifact in artifacts}
        if not artifacts or supplied != expected or len(supplied) != len(artifacts):
            raise ArtifactPublicationError("handler outputs do not match task access")
        staging = self._staging_path(job.job_id, job.attempt_id)
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        entries: list[ArtifactEntry] = []
        index: list[dict[str, str | int]] = []
        try:
            for artifact in artifacts:
                digest = sha256(artifact.payload).hexdigest()
                filename = self._artifact_filename(artifact.artifact_id)
                (staging / filename).write_bytes(artifact.payload)
                entry = ArtifactEntry(
                    artifact_id=artifact.artifact_id,
                    artifact_type=artifact.artifact_type,
                    sha256=digest,
                    size_bytes=len(artifact.payload),
                    evidence_ids=artifact.evidence_ids,
                )
                entries.append(entry)
                index.append(
                    {
                        "artifact_id": artifact.artifact_id,
                        "filename": filename,
                        "sha256": digest,
                        "size_bytes": len(artifact.payload),
                    }
                )
            (staging / "staged_artifacts.json").write_text(
                json.dumps(index, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise ArtifactPublicationError("artifact staging failed") from exc
        return tuple(entries)

    def commit(self, manifest: ArtifactManifest) -> None:
        staging = self._staging_path(manifest.job_id, manifest.attempt_id)
        completed = self._completed_path(manifest.job_id, manifest.attempt_id)
        manifest_name = "artifact_manifest.json"
        if completed.exists():
            path = completed / manifest_name
            if not path.is_file():
                raise ArtifactPublicationError("published bundle is incomplete")
            existing = ArtifactManifest.model_validate_json(path.read_text(encoding="utf-8"))
            if existing != manifest:
                raise ArtifactPublicationError("published manifest conflicts")
            return
        if not staging.is_dir():
            raise ArtifactPublicationError("staged artifact set is unavailable")
        try:
            index_value = json.loads(
                (staging / "staged_artifacts.json").read_text(encoding="utf-8")
            )
            if not isinstance(index_value, list):
                raise ArtifactPublicationError("staged artifact index is invalid")
            index = {
                str(item["artifact_id"]): item
                for item in index_value
                if isinstance(item, dict) and "artifact_id" in item
            }
            if set(index) != {artifact.artifact_id for artifact in manifest.artifacts}:
                raise ArtifactPublicationError("manifest artifacts do not match staging")
            for artifact in manifest.artifacts:
                item = index[artifact.artifact_id]
                filename = item.get("filename")
                if not isinstance(filename, str):
                    raise ArtifactPublicationError("staged artifact filename is invalid")
                payload = (staging / filename).read_bytes()
                if (
                    sha256(payload).hexdigest() != artifact.sha256
                    or len(payload) != artifact.size_bytes
                    or item.get("sha256") != artifact.sha256
                    or item.get("size_bytes") != artifact.size_bytes
                ):
                    raise ArtifactPublicationError("staged artifact digest conflicts")
            (staging / manifest_name).write_text(
                manifest.model_dump_json(),
                encoding="utf-8",
            )
            completed.parent.mkdir(parents=True, exist_ok=True)
            staging.replace(completed)
        except ArtifactPublicationError:
            raise
        except (KeyError, OSError, TypeError, ValueError) as exc:
            raise ArtifactPublicationError("atomic artifact publication failed") from exc

    def read_published(self, manifest: ArtifactManifest, artifact_id: str) -> bytes:
        """Read one exact committed artifact after rechecking its manifest binding."""

        entries = tuple(
            artifact for artifact in manifest.artifacts if artifact.artifact_id == artifact_id
        )
        if len(entries) != 1:
            raise ArtifactPublicationError("published artifact identity is unavailable")
        completed = self._completed_path(manifest.job_id, manifest.attempt_id)
        manifest_path = completed / "artifact_manifest.json"
        index_path = completed / "staged_artifacts.json"
        try:
            stored_manifest = ArtifactManifest.model_validate_json(
                manifest_path.read_text(encoding="utf-8")
            )
            if stored_manifest != manifest:
                raise ArtifactPublicationError("published manifest conflicts")
            index_value = json.loads(index_path.read_text(encoding="utf-8"))
            if not isinstance(index_value, list):
                raise ArtifactPublicationError("published artifact index is invalid")
            index = {
                str(item["artifact_id"]): item
                for item in index_value
                if isinstance(item, dict) and "artifact_id" in item
            }
            item = index.get(artifact_id)
            if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
                raise ArtifactPublicationError("published artifact identity is unavailable")
            payload = (completed / str(item["filename"])).read_bytes()
            entry = entries[0]
            if sha256(payload).hexdigest() != entry.sha256 or len(payload) != entry.size_bytes:
                raise ArtifactPublicationError("published artifact digest conflicts")
            return payload
        except ArtifactPublicationError:
            raise
        except (KeyError, OSError, TypeError, ValueError) as exc:
            raise ArtifactPublicationError("published artifact read failed") from exc

    def abort(self, job_id: str, attempt_id: str) -> None:
        staging = self._staging_path(job_id, attempt_id)
        if staging.exists():
            shutil.rmtree(staging)


__all__ = [
    "ArtifactPublicationError",
    "ArtifactPublisher",
    "AtomicDirectoryArtifactPublisher",
    "GeneratedArtifact",
]
