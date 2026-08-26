"""Contract tests for the local, draft-only Slice 3 review importer API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest
from fastapi import HTTPException
from toeflex_cloud.application import create_app
from toeflex_cloud.corpus_intelligence.review_import import (
    GateS3RunResult,
    LocalReviewDraft,
    ReviewDraftDecision,
    ReviewDraftEvidence,
    ReviewImportContext,
    ReviewImportResult,
)

_PATH = "/api/corpus-intelligence/review-imports"
_HEADERS = {
    "X-TOEFLex-Reviewer-User-Id",
    "X-TOEFLex-Trace-Id",
    "Idempotency-Key",
}
_RESULT_FIELDS = {
    "artifact_schema_version",
    "import_id",
    "snapshot_id",
    "status",
    "imported_decision_count",
    "replayed_decision_count",
    "gate",
}


def _endpoint(application: Any) -> Any:
    return next(
        route.endpoint
        for route in application.routes
        if route.path == _PATH and "POST" in route.methods
    )


def _route(application: Any) -> Any:
    return next(
        route for route in application.routes if route.path == _PATH and "POST" in route.methods
    )


def _draft() -> LocalReviewDraft:
    return LocalReviewDraft(
        artifact_schema_version="toeflex.local-review-draft.v1",
        draft_only=True,
        human_review_required=True,
        message="reviewed one candidate",
        published=False,
        snapshot_id="0" * 64,
        clustering_version="cluster-v1",
        source_bundle_schema_version="toeflex.corpus-review-bundle.v1",
        decisions=(
            ReviewDraftDecision(
                candidate_id="candidate-1",
                subject_type="exam_review",
                decision="accept",
                reviewer_user_id="reviewer-1",
                occurred_at=datetime(2026, 8, 26, tzinfo=UTC),
                reason="source evidence confirms this occurrence",
                evidence=(
                    ReviewDraftEvidence(
                        relative_path="Reading/set.txt",
                        source_package_id="package-1",
                        sha256="1" * 64,
                        location="page 1",
                        evidence_kind="source_metadata",
                    ),
                ),
            ),
        ),
    )


class _FakeReviewImportService:
    def __init__(self, result: ReviewImportResult) -> None:
        self.result = result
        self.calls: list[tuple[LocalReviewDraft, ReviewImportContext]] = []

    def import_draft(
        self,
        draft: LocalReviewDraft,
        context: ReviewImportContext,
    ) -> ReviewImportResult:
        self.calls.append((draft, context))
        return self.result


def _result() -> ReviewImportResult:
    return ReviewImportResult(
        import_id="review-import-1",
        snapshot_id="0" * 64,
        status="review_required",
        imported_decision_count=1,
        replayed_decision_count=0,
        gate=GateS3RunResult(
            status="review_required",
            output_root="/tmp/gate",
            review_bundle_root="/tmp/review-bundle",
            exit_code=1,
        ),
    )


def test_default_app_disables_review_import_with_503() -> None:
    with pytest.raises(HTTPException) as raised:
        _endpoint(create_app())(
            _draft(),
            reviewer_user_id="reviewer-1",
            trace_id="trace-1",
            idempotency_key="import-1",
        )

    assert raised.value.status_code == 503
    detail = cast(Any, raised.value.detail)
    assert detail["code"] == "review_importer_disabled"


def test_review_import_route_has_exact_headers_and_response_contract() -> None:
    route = _route(create_app())

    assert route.methods == {"POST"}
    assert {parameter.alias for parameter in route.dependant.header_params} == _HEADERS
    assert route.response_model is ReviewImportResult
    assert set(ReviewImportResult.model_fields) == _RESULT_FIELDS


def test_configured_route_forwards_draft_and_trusted_headers() -> None:
    result = _result()
    service = _FakeReviewImportService(result)
    response = _endpoint(create_app(service))(
        _draft(),
        reviewer_user_id="reviewer-1",
        trace_id="trace-1",
        idempotency_key="import-1",
    )

    assert response is result
    assert service.calls == [
        (
            _draft(),
            ReviewImportContext(
                reviewer_user_id="reviewer-1",
                trace_id="trace-1",
                idempotency_key="import-1",
            ),
        ),
    ]


def test_configured_route_rejects_invalid_audit_headers_without_calling_service() -> None:
    service = _FakeReviewImportService(_result())

    with pytest.raises(HTTPException) as raised:
        _endpoint(create_app(service))(
            _draft(),
            reviewer_user_id="not allowed whitespace",
            trace_id="trace-1",
            idempotency_key="import-1",
        )

    assert raised.value.status_code == 422
    assert cast(Any, raised.value.detail)["code"] == "review_import_context_invalid"
    assert service.calls == []
