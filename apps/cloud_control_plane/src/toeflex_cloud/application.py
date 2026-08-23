"""Minimal Phase F cloud health application."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict

from .module_registry import module_health


class ModuleHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    name: str
    status: Literal["available"]


class CloudHealth(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deployable: Literal["cloud-control-plane"]
    status: Literal["ok"]
    modules: tuple[ModuleHealth, ...]


app = FastAPI(
    title="TOEFLex cloud control plane",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.get("/health", response_model=CloudHealth)
def health() -> CloudHealth:
    """Expose identifiers and status only; never source or learner content."""

    return CloudHealth(
        deployable="cloud-control-plane",
        status="ok",
        modules=tuple(ModuleHealth.model_validate(item) for item in module_health()),
    )
