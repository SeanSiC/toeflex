"""Relational repository tests for the controlled private Reading bundle."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from toeflex_cloud.content_library import (
    AssessmentItem,
    ContentBundle,
    ContentLifecycleEvent,
    ContentState,
    ContentVersion,
    LearningObjective,
    ModelValue,
    RawValue,
    RepositoryConflict,
    ResponseSpec,
    ScoringSpec,
    SourceAsset,
    SourceEvidence,
    SourcePackage,
    SQLiteContentRepository,
    Stimulus,
    StructuredDraft,
)
from toeflex_cloud.identity_institution import PrivateResourceNotFound
from toeflex_contracts import EvidenceLocator

from tools.migrations import apply

WHEN = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
SHA256 = "a" * 64


def bundle_fixture() -> ContentBundle:
    evidence = SourceEvidence(
        evidence_id="evidence-1",
        asset_id="asset-1",
        source_sha256=SHA256,
        locator=EvidenceLocator(kind="page", page=1),
    )
    package = SourcePackage(
        source_package_id="package-1",
        version=1,
        institution_id="institution-a",
        asset_ids=frozenset({"asset-1"}),
    )
    asset = SourceAsset(
        source_asset_id="asset-1",
        version=1,
        source_package_id=package.source_package_id,
        filename="reading.pdf",
        source_sha256=SHA256,
    )
    draft = StructuredDraft(
        structured_draft_id="draft-1",
        version=1,
        source_package_id=package.source_package_id,
        raw_values=(
            RawValue(
                key="raw-prompt",
                value="raw source value",
                evidence_ids=("evidence-1",),
            ),
        ),
        model_values=(
            ModelValue(
                key="model-prompt",
                value="model output value",
                confidence=0.8,
                evidence_ids=("evidence-1",),
            ),
        ),
        source_evidence=(evidence,),
    )
    item = AssessmentItem(
        assessment_item_id="item-1",
        version=1,
        section="reading",
        item_form="multiple_choice",
        stimuli=(
            Stimulus(
                stimulus_id="stimulus-1",
                version=1,
                kind="text",
                value="Canonical reading stimulus",
                source_evidence=(evidence,),
            ),
        ),
        response_spec=ResponseSpec(
            response_spec_id="response-1",
            version=1,
            kind="selected",
            options=("A", "B"),
        ),
        scoring_spec=ScoringSpec(
            scoring_spec_id="scoring-1",
            version=1,
            kind="deterministic",
            answer_key=("A",),
        ),
        learning_objectives=(
            LearningObjective(
                learning_objective_id="objective-1",
                version=1,
                name="Identify the main idea",
            ),
        ),
        source_evidence=(evidence,),
    )
    content = ContentVersion(
        content_version_id="content-1",
        assessment_item_id=item.assessment_item_id,
        assessment_item_version=item.version,
        version=1,
        institution_id=package.institution_id,
        state=ContentState.DRAFT,
        source_evidence=(evidence,),
    )
    return ContentBundle(
        source_package=package,
        source_assets=(asset,),
        structured_draft=draft,
        assessment_item=item,
        content_version=content,
    )


def event_fixture(
    *,
    action: Literal["accept", "submit"] = "submit",
    before: ContentState = ContentState.DRAFT,
    after: ContentState = ContentState.READY_FOR_REVIEW,
    idempotency_key: str = "submit-1",
    reason: str | None = "submitted",
) -> ContentLifecycleEvent:
    return ContentLifecycleEvent(
        event_id=f"event-{idempotency_key}",
        action=action,
        actor_user_id="editor-a",
        institution_id="institution-a",
        content_version_id="content-1",
        content_version_version=1,
        before_state=before,
        after_state=after,
        trace_id=f"trace-{idempotency_key}",
        idempotency_key=idempotency_key,
        occurred_at=WHEN,
        reason=reason,
    )


def accept_event() -> ContentLifecycleEvent:
    return event_fixture(
        action="accept",
        before=ContentState.DRAFT,
        after=ContentState.DRAFT,
        idempotency_key="accept-1",
        reason=None,
    )


def repository_fixture(tmp_path: Path) -> tuple[SQLiteContentRepository, str]:
    path = tmp_path / "content.sqlite3"
    url = f"sqlite:///{path}"
    apply(url)
    return SQLiteContentRepository(create_engine(url)), url


def table_counts(repository: SQLiteContentRepository) -> dict[str, int]:
    with repository.engine.connect() as connection:
        return {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "source_packages",
                "source_assets",
                "structured_drafts",
                "assessment_items",
                "content_versions",
                "content_version_lifecycle_heads",
                "content_lifecycle_events",
            )
        }


def test_store_reopen_and_raw_model_canonical_separation(tmp_path: Path) -> None:
    repository, url = repository_fixture(tmp_path)
    bundle = bundle_fixture()

    assert repository.store_bundle(bundle, audit_event=accept_event()) == bundle
    counts = table_counts(repository)
    assert counts == {
        "source_packages": 1,
        "source_assets": 1,
        "structured_drafts": 1,
        "assessment_items": 1,
        "content_versions": 1,
        "content_version_lifecycle_heads": 1,
        "content_lifecycle_events": 1,
    }

    with repository.engine.connect() as connection:
        draft_payload, item_payload, content_payload = connection.execute(
            text(
                "SELECT structured_drafts.payload_json, assessment_items.payload_json, "
                "content_versions.payload_json FROM structured_drafts "
                "JOIN assessment_items ON assessment_items.assessment_item_id = :item_id "
                "JOIN content_versions ON content_versions.content_version_id = :content_id"
            ),
            {"item_id": "item-1", "content_id": "content-1"},
        ).one()
    assert {"raw_values", "model_values"}.issubset(json.loads(draft_payload))
    assert "raw_values" not in json.loads(item_payload)
    assert "model_values" not in json.loads(item_payload)
    assert "raw_values" not in json.loads(content_payload)
    assert "model_values" not in json.loads(content_payload)

    reopened = SQLiteContentRepository(create_engine(url))
    assert reopened.get_bundle("content-1", 1, "institution-a") == bundle


def test_all_tenant_foreign_keys_are_scoped_and_enforced(tmp_path: Path) -> None:
    repository, _ = repository_fixture(tmp_path)
    repository.store_bundle(bundle_fixture(), audit_event=accept_event())
    tenant_tables = (
        "source_assets",
        "structured_drafts",
        "content_versions",
        "content_version_lifecycle_heads",
        "content_lifecycle_events",
        "practice_attempts",
        "practice_evaluations",
        "mastery_estimates",
        "review_plans",
        "learning_session_plans",
    )
    with repository.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        for table in tenant_tables:
            rows = connection.exec_driver_sql(f"PRAGMA foreign_key_list({table})").mappings()
            constraints: dict[int, set[tuple[str, str]]] = {}
            for row in rows:
                constraints.setdefault(int(row["id"]), set()).add(
                    (str(row["from"]), str(row["to"]))
                )
            assert constraints
            assert all(
                ("institution_id", "institution_id") in columns for columns in constraints.values()
            )

    with pytest.raises(IntegrityError):
        with repository.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO source_assets "
                    "(source_asset_id, version, institution_id, source_package_id, "
                    "source_package_version, source_sha256, payload_json) VALUES "
                    "('cross-asset', 1, 'institution-b', 'package-1', 1, :digest, '{}')"
                ),
                {"digest": SHA256},
            )


def test_store_retry_conflict_and_scoped_reads_are_deterministic(tmp_path: Path) -> None:
    repository, _ = repository_fixture(tmp_path)
    bundle = bundle_fixture()
    repository.store_bundle(bundle, audit_event=accept_event())
    counts = table_counts(repository)

    assert repository.store_bundle(bundle, audit_event=accept_event()) == bundle
    assert table_counts(repository) == counts

    changed_draft = bundle.structured_draft.model_copy(
        update={
            "raw_values": (
                RawValue(
                    key="raw-prompt",
                    value="changed source value",
                    evidence_ids=("evidence-1",),
                ),
            )
        }
    )
    changed = ContentBundle(
        source_package=bundle.source_package,
        source_assets=bundle.source_assets,
        structured_draft=changed_draft,
        assessment_item=bundle.assessment_item,
        content_version=bundle.content_version,
    )
    with pytest.raises(RepositoryConflict):
        repository.store_bundle(changed, audit_event=accept_event())
    assert table_counts(repository) == counts

    with pytest.raises(PrivateResourceNotFound) as cross_institution:
        repository.get_content("content-1", 1, "institution-b")
    with pytest.raises(PrivateResourceNotFound) as missing:
        repository.get_content("missing-content", 1, "institution-a")
    assert type(cross_institution.value) is type(missing.value)
    assert str(cross_institution.value) == str(missing.value)
    assert repository.list_content("institution-b") == ()
    assert repository.count_content("institution-b") == 0


def test_event_update_is_atomic_and_idempotent(tmp_path: Path) -> None:
    repository, _ = repository_fixture(tmp_path)
    initial_event = accept_event()
    repository.store_bundle(bundle_fixture(), audit_event=initial_event)
    event = event_fixture()

    updated = repository.append_event(event)
    assert updated.state is ContentState.READY_FOR_REVIEW
    assert (
        repository.get_content("content-1", 1, "institution-a").state
        is ContentState.READY_FOR_REVIEW
    )
    assert repository.events("content-1", 1, "institution-a") == (initial_event, event)
    counts = table_counts(repository)

    assert repository.append_event(event) == updated
    assert table_counts(repository) == counts

    later_retry = event.model_copy(update={"occurred_at": datetime(2026, 8, 24, 12, 1, tzinfo=UTC)})
    assert repository.append_event(later_retry) == updated
    assert table_counts(repository) == counts

    changed = event.model_copy(update={"reason": "changed"})
    with pytest.raises(RepositoryConflict):
        repository.append_event(changed)
    assert table_counts(repository) == counts
    assert repository.events("content-1", 1, "institution-a") == (initial_event, event)
