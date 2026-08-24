"""Non-sensitive local recovery state for the outbound coordinator."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, field_validator
from toeflex_contracts import ArtifactManifest


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must include an explicit UTC offset")
    return value


class CoordinatorRecoveryState(BaseModel):
    """Enough metadata to clean or resume one interrupted attempt."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    phase: Literal["active", "prepared", "published", "blocked"]
    job_id: str
    attempt_id: str
    workspace_path: str
    updated_at: datetime
    manifest: ArtifactManifest | None = None

    _updated_at_utc = field_validator("updated_at")(_utc)


class CoordinatorStateStore(Protocol):
    """Persistence port for one coordinator's current attempt."""

    def load(self) -> CoordinatorRecoveryState | None: ...

    def save(self, state: CoordinatorRecoveryState) -> None: ...

    def clear(self) -> None: ...


class FileCoordinatorStateStore:
    """Atomic JSON state file containing identities and manifests, never source bytes."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> CoordinatorRecoveryState | None:
        if not self._path.exists():
            return None
        return CoordinatorRecoveryState.model_validate_json(self._path.read_text(encoding="utf-8"))

    def save(self, state: CoordinatorRecoveryState) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(f"{self._path.suffix}.tmp")
        temporary.write_text(state.model_dump_json(), encoding="utf-8")
        temporary.replace(self._path)

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)


__all__ = [
    "CoordinatorRecoveryState",
    "CoordinatorStateStore",
    "FileCoordinatorStateStore",
]
