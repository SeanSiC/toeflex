"""Cloud control-plane HTTP boundary."""

from typing import Annotated, Literal, Protocol

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, ValidationError

from .corpus_intelligence.review_import import (
    LocalReviewDraft,
    ReviewArtifactError,
    ReviewAuthorizationError,
    ReviewImportConflict,
    ReviewImportContext,
    ReviewImportError,
    ReviewImportResult,
)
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


class ReviewImportHandler(Protocol):
    def import_draft(
        self,
        draft: LocalReviewDraft,
        context: ReviewImportContext,
    ) -> ReviewImportResult: ...


def health() -> CloudHealth:
    """Expose identifiers and status only; never source or learner content."""

    return CloudHealth(
        deployable="cloud-control-plane",
        status="ok",
        modules=tuple(ModuleHealth.model_validate(item) for item in module_health()),
    )


def _error(status_code: int, error: ReviewImportError) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": error.code, "message": str(error)},
    )


def create_app(review_import_service: ReviewImportHandler | None = None) -> FastAPI:
    """Create the app, keeping the local review importer disabled by default."""

    application = FastAPI(
        title="TOEFLex cloud control plane",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    application.get("/health", response_model=CloudHealth)(health)

    @application.post(
        "/api/corpus-intelligence/review-imports",
        response_model=ReviewImportResult,
    )
    def import_corpus_review(
        draft: LocalReviewDraft,
        reviewer_user_id: Annotated[str, Header(alias="X-TOEFLex-Reviewer-User-Id")],
        trace_id: Annotated[str, Header(alias="X-TOEFLex-Trace-Id")],
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    ) -> ReviewImportResult:
        if review_import_service is None:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "review_importer_disabled",
                    "message": "the audited local review importer is not configured",
                },
            )
        try:
            context = ReviewImportContext(
                reviewer_user_id=reviewer_user_id,
                trace_id=trace_id,
                idempotency_key=idempotency_key,
            )
            return review_import_service.import_draft(draft, context)
        except ReviewAuthorizationError as exc:
            raise _error(403, exc) from exc
        except ReviewImportConflict as exc:
            raise _error(409, exc) from exc
        except (ReviewArtifactError, ReviewImportError) as exc:
            raise _error(422, exc) from exc
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "review_import_context_invalid",
                    "message": "review import audit headers are invalid",
                },
            ) from exc

    return application


app = create_app()


__all__ = ["CloudHealth", "ModuleHealth", "app", "create_app", "health"]
