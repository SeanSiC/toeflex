"""Run the complete deterministic synthetic Slice-1 private Reading loop."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from sqlalchemy import create_engine, text
from toeflex_cloud.content_library import (
    AssessmentItem,
    ContentBundle,
    ContentLibrary,
    ContentState,
    ContentVersion,
    ContentVersionRef,
    LearningObjective,
    ModelValue,
    RawValue,
    ResponseSpec,
    ScoringSpec,
    SourceAsset,
    SourceEvidence,
    SourcePackage,
    SQLAlchemyContentRepository,
    Stimulus,
    StructuredDraft,
)
from toeflex_cloud.identity_institution import (
    ActorContext,
    AuthorizationService,
    Institution,
    Membership,
    PrivateResourceNotFound,
    Role,
    User,
)
from toeflex_cloud.learner_model_planning import (
    LearnerStateService,
    LearningSessionPlan,
    SQLAlchemyLearnerStateRepository,
)
from toeflex_cloud.practice_evaluation import (
    PracticeEvaluationService,
    SQLAlchemyPracticeRepository,
)
from toeflex_contracts import (
    CONTRACT_VERSION,
    DigestRef,
    EvidenceLocator,
    IdempotencyContext,
    RunManifest,
    TraceContext,
    VersionRef,
)
from toeflex_foundation import AtomicRunBundlePublisher, PublishedRunBundle, RunBundle

if TYPE_CHECKING:
    from tools.migrations import apply
elif __package__ in (None, ""):
    from migrations import apply
else:
    from tools.migrations import apply

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATABASE_URL = f"sqlite:///{(REPOSITORY_ROOT / '.local' / 'slice1-uat.sqlite3').as_posix()}"
DEFAULT_OUTPUT_ROOT = REPOSITORY_ROOT / ".local" / "slice1-uat-runs"
WHEN = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
SYNTHETIC_SOURCE = b"toeflex-slice1-controlled-reading-source-v1\n"
CONTENT_ID = "uat-content-a"
INSTITUTION_ID = "institution-a"
LEARNER_ID = "learner-a"
SELF_REVIEWER_ID = "self-reviewer-a"
TRACE_PREFIX = "trace-slice1-uat"

CANONICAL_TABLES: tuple[str, ...] = (
    "source_packages",
    "source_assets",
    "structured_drafts",
    "assessment_items",
    "content_versions",
    "content_lifecycle_events",
    "learning_sessions",
    "practice_attempts",
    "practice_evaluations",
    "mastery_estimates",
    "review_plans",
    "learning_session_plans",
)
OPERATIONAL_TABLES: tuple[str, ...] = (
    "content_version_lifecycle_heads",
    "slice1_audit_events",
)


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )


def _model_bytes(model: BaseModel) -> bytes:
    return _json_bytes(model.model_dump(mode="json"))


def _context(operation: str, *, actor: str = LEARNER_ID) -> ActorContext:
    return ActorContext(
        actor_user_id=actor,
        institution_id=INSTITUTION_ID,
        trace_id=f"{TRACE_PREFIX}-{operation}",
        idempotency_key=f"slice1-uat-{operation}",
    )


def _authorization() -> AuthorizationService:
    institutions = (
        Institution(institution_id="institution-a", version=1, name="Institution A"),
        Institution(institution_id="institution-b", version=1, name="Institution B"),
    )
    users = (
        User(user_id=SELF_REVIEWER_ID, version=1, display_name="Self Reviewer A"),
        User(user_id=LEARNER_ID, version=1, display_name="Learner A"),
        User(user_id="learner-b", version=1, display_name="Learner B"),
    )
    memberships = (
        Membership(
            membership_id="membership-self-reviewer-a",
            version=1,
            institution_id=INSTITUTION_ID,
            user_id=SELF_REVIEWER_ID,
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR, Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-learner-a",
            version=1,
            institution_id=INSTITUTION_ID,
            user_id=LEARNER_ID,
            roles=frozenset({Role.LEARNER}),
        ),
        Membership(
            membership_id="membership-learner-b",
            version=1,
            institution_id="institution-b",
            user_id="learner-b",
            roles=frozenset({Role.LEARNER}),
        ),
    )
    return AuthorizationService(
        institutions=institutions,
        users=users,
        memberships=memberships,
    )


def _bundle(source_sha256: str) -> ContentBundle:
    package_id = f"{CONTENT_ID}-package"
    asset_id = f"{CONTENT_ID}-asset"
    evidence_id = f"{CONTENT_ID}-evidence"
    item_id = f"{CONTENT_ID}-item"
    evidence = SourceEvidence(
        evidence_id=evidence_id,
        asset_id=asset_id,
        source_sha256=source_sha256,
        locator=EvidenceLocator(kind="page", page=1),
    )
    package = SourcePackage(
        source_package_id=package_id,
        version=1,
        institution_id=INSTITUTION_ID,
        asset_ids=frozenset({asset_id}),
    )
    asset = SourceAsset(
        source_asset_id=asset_id,
        version=1,
        source_package_id=package_id,
        filename="synthetic-reading.txt",
        source_sha256=source_sha256,
    )
    draft = StructuredDraft(
        structured_draft_id=f"{CONTENT_ID}-draft",
        version=1,
        source_package_id=package_id,
        raw_values=(
            RawValue(
                key="raw-question",
                value="Synthetic source question",
                evidence_ids=(evidence_id,),
            ),
        ),
        model_values=(
            ModelValue(
                key="model-question",
                value="Synthetic model interpretation",
                confidence=0.9,
                evidence_ids=(evidence_id,),
            ),
        ),
        source_evidence=(evidence,),
    )
    item = AssessmentItem(
        assessment_item_id=item_id,
        version=1,
        section="reading",
        item_form="multiple_choice",
        stimuli=(
            Stimulus(
                stimulus_id=f"{CONTENT_ID}-stimulus",
                version=1,
                kind="text",
                value="Canonical synthetic reading stimulus",
                source_evidence=(evidence,),
            ),
        ),
        response_spec=ResponseSpec(
            response_spec_id=f"{CONTENT_ID}-response",
            version=1,
            kind="selected",
            options=("A", "B"),
        ),
        scoring_spec=ScoringSpec(
            scoring_spec_id=f"{CONTENT_ID}-scoring",
            version=1,
            kind="deterministic",
            answer_key=("A",),
        ),
        learning_objectives=(
            LearningObjective(
                learning_objective_id=f"{CONTENT_ID}-objective",
                version=1,
                name="Identify the main idea",
            ),
        ),
        source_evidence=(evidence,),
    )
    content = ContentVersion(
        content_version_id=CONTENT_ID,
        version=1,
        institution_id=INSTITUTION_ID,
        assessment_item_id=item_id,
        assessment_item_version=1,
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


def _row_counts(
    engine: Any,
    *,
    tables: tuple[str, ...] = CANONICAL_TABLES,
) -> dict[str, int]:
    with engine.connect() as connection:
        return {
            table: int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in tables
        }


def _ensure_sqlite_parent(database_url: str) -> None:
    if database_url.startswith("sqlite:///") and not database_url.endswith(":memory:"):
        Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)


def _build_run(
    database_url: str,
    run_id: str,
) -> tuple[RunBundle, dict[str, int]]:
    apply(database_url)
    engine = create_engine(database_url)
    authorization = _authorization()
    content_repository = SQLAlchemyContentRepository(engine)
    content_library = ContentLibrary(authorization, content_repository, clock=lambda: WHEN)
    practice_repository = SQLAlchemyPracticeRepository(engine)
    practice = PracticeEvaluationService(
        authorization,
        content_library,
        content_repository,
        practice_repository,
        clock=lambda: WHEN,
    )
    learner_state_repository = SQLAlchemyLearnerStateRepository(engine)
    learner_state = LearnerStateService(
        authorization,
        practice_repository,
        content_repository,
        learner_state_repository,
        clock=lambda: WHEN,
    )
    source_sha256 = _sha256(SYNTHETIC_SOURCE)
    bundle = _bundle(source_sha256)
    try:
        existing_input = content_repository.get_bundle(CONTENT_ID, 1, INSTITUTION_ID)
    except PrivateResourceNotFound:
        content_library.accept_controlled_input(_context("accept", actor=SELF_REVIEWER_ID), bundle)
    else:
        existing_content_as_draft = existing_input.content_version.model_copy(
            update={"state": ContentState.DRAFT}
        )
        if (
            existing_input.source_package != bundle.source_package
            or existing_input.source_assets != bundle.source_assets
            or existing_input.structured_draft != bundle.structured_draft
            or existing_input.assessment_item != bundle.assessment_item
            or existing_content_as_draft != bundle.content_version
        ):
            raise RuntimeError("Stored UAT input conflicts with the deterministic fixture")
    content_library.submit(_context("submit", actor=SELF_REVIEWER_ID), CONTENT_ID, 1)
    content_library.approve(_context("approve", actor=SELF_REVIEWER_ID), CONTENT_ID, 1)
    published = content_library.publish(_context("publish", actor=SELF_REVIEWER_ID), CONTENT_ID, 1)
    initial_plan = LearningSessionPlan(
        plan_id="slice1-uat-initial-plan",
        version=1,
        learner_id=LEARNER_ID,
        institution_id=INSTITUTION_ID,
        content_versions=(
            ContentVersionRef(
                content_version_id=CONTENT_ID,
                version=1,
                assessment_item_id=bundle.assessment_item.assessment_item_id,
                assessment_item_version=bundle.assessment_item.version,
            ),
        ),
    )
    session = practice.start_session(_context("start"), initial_plan, "slice1-uat-session")
    attempt = practice.submit_attempt(
        _context("attempt"), session, CONTENT_ID, "B", "slice1-uat-attempt"
    )
    evaluation = practice.evaluate_attempt(_context("evaluation"), attempt)
    aggregate = learner_state.derive(_context("derive"), attempt, evaluation)

    # Every canonical read is reopened through the public scoped seams before
    # any output bundle is built or published.
    stored_bundle = content_repository.get_bundle(CONTENT_ID, 1, INSTITUTION_ID)
    stored_published = content_library.get(
        _context("read-content", actor=SELF_REVIEWER_ID), CONTENT_ID, 1
    )
    lifecycle_events = content_library.history(
        _context("read-history", actor=SELF_REVIEWER_ID), CONTENT_ID, 1
    )
    business_audit_events = practice_repository.audit_events(INSTITUTION_ID)
    stored_session = practice.get_session(_context("read-session"), session.session_id, 1)
    stored_attempt = practice.get_attempt(_context("read-attempt"), attempt.attempt_id, 1)
    stored_evaluations = practice.evaluations(
        _context("read-evaluation"), attempt.attempt_id, attempt.version
    )
    stored_aggregate = learner_state.get_aggregate(
        _context("read-state"), aggregate.mastery_estimate.mastery_estimate_id, 1
    )
    if (
        stored_bundle.source_package != bundle.source_package
        or stored_bundle.source_assets != bundle.source_assets
        or stored_bundle.structured_draft != bundle.structured_draft
        or stored_bundle.assessment_item != bundle.assessment_item
        or stored_bundle.content_version != stored_published
        or stored_published != published
        or stored_session != session
        or stored_attempt != attempt
        or stored_evaluations != (evaluation,)
        or stored_aggregate != aggregate
        or tuple(event.action for event in lifecycle_events)
        != ("accept", "submit", "approve", "publish")
        or tuple(event.operation for event in business_audit_events)
        != (
            "start_session",
            "submit_attempt",
            "evaluate_attempt",
            "derive_learner_state",
        )
        or any(event.occurred_at != WHEN for event in business_audit_events)
        or evaluation.is_correct
        or aggregate.mastery_estimate.estimate != 0.4
    ):
        raise RuntimeError("Slice-1 UAT verification did not match deterministic outcomes")

    counts = _row_counts(engine)
    operational_counts = _row_counts(engine, tables=OPERATIONAL_TABLES)
    artifacts: dict[str, bytes] = {
        "source_package.json": _model_bytes(bundle.source_package),
        "source_assets.json": _json_bytes(
            [asset.model_dump(mode="json") for asset in bundle.source_assets]
        ),
        "structured_draft.json": _model_bytes(bundle.structured_draft),
        "assessment_item.json": _model_bytes(bundle.assessment_item),
        "published_content.json": _model_bytes(stored_published),
        "lifecycle_events.json": _json_bytes(
            [event.model_dump(mode="json") for event in lifecycle_events]
        ),
        "initial_plan.json": _model_bytes(initial_plan),
        "learning_session.json": _model_bytes(stored_session),
        "attempt.json": _model_bytes(stored_attempt),
        "evaluation.json": _model_bytes(evaluation),
        "mastery_estimate.json": _model_bytes(stored_aggregate.mastery_estimate),
        "review_plan.json": _model_bytes(stored_aggregate.review_plan),
        "next_session_plan.json": _model_bytes(stored_aggregate.next_session_plan),
        "state_counts.json": _json_bytes({"canonical": counts, "operational": operational_counts}),
    }
    artifact_hashes = tuple(
        DigestRef(subject_id=f"artifacts/{name}", sha256=_sha256(value))
        for name, value in sorted(artifacts.items())
    )
    input_manifest = {
        "schema_version": "slice1.uat.input-manifest.v1",
        "run_id": run_id,
        "sources": [
            {
                "source_id": "synthetic-reading-source-v1",
                "sha256": source_sha256,
                "synthetic": True,
                "asset_id": bundle.source_assets[0].source_asset_id,
            }
        ],
    }
    lifecycle_audit_lines = b"".join(
        _json_bytes(
            {
                "event": event.action,
                "event_id": event.event_id,
                "actor_user_id": event.actor_user_id,
                "institution_id": event.institution_id,
                "content_version_id": event.content_version_id,
                "content_version_version": event.content_version_version,
                "before_state": event.before_state.value,
                "after_state": event.after_state.value,
                "trace_id": event.trace_id,
                "idempotency_key": event.idempotency_key,
                "occurred_at": event.occurred_at.isoformat(),
                "before_identity": [
                    {
                        "resource_type": "content_version",
                        "resource_id": event.content_version_id,
                        "version": event.content_version_version,
                    }
                ],
                "after_identity": [
                    {
                        "resource_type": "content_version",
                        "resource_id": event.content_version_id,
                        "version": event.content_version_version,
                    }
                ],
            }
        )
        for event in lifecycle_events
    )
    business_audit_lines = b"".join(
        _json_bytes(
            {
                "event": event.operation,
                "event_id": event.event_id,
                "actor_user_id": event.actor_user_id,
                "institution_id": event.institution_id,
                "trace_id": event.trace_id,
                "idempotency_key": event.idempotency_key,
                "occurred_at": event.occurred_at.isoformat(),
                "before_identity": [
                    {
                        "resource_type": identity.resource_type,
                        "resource_id": identity.resource_id,
                        "version": identity.version,
                    }
                    for identity in event.before_identity
                ],
                "after_identity": [
                    {
                        "resource_type": identity.resource_type,
                        "resource_id": identity.resource_id,
                        "version": identity.version,
                    }
                    for identity in event.after_identity
                ],
                "reason": event.reason,
            }
        )
        for event in business_audit_events
    )
    metrics = {
        "schema_version": "slice1.uat.metrics.v1",
        "run_id": run_id,
        "canonical_row_counts": counts,
        "operational_row_counts": operational_counts,
        "evaluation_is_correct": evaluation.is_correct,
        "mastery_estimate": stored_aggregate.mastery_estimate.estimate,
        "self_review_actions": [
            event.action for event in lifecycle_events if event.action in {"submit", "approve"}
        ],
        "published_content_state": stored_published.state.value,
    }
    run_manifest = RunManifest(
        contract_type="run_manifest",
        schema_version=CONTRACT_VERSION,
        run_id=run_id,
        run_kind="uat",
        trace=TraceContext(trace_id=f"{TRACE_PREFIX}-run", span_id="span-publish"),
        idempotency=IdempotencyContext(key=f"slice1-uat-run-{run_id}", scope="slice1-uat"),
        status="complete",
        source_digests=(
            DigestRef(subject_id="synthetic-reading-source-v1", sha256=source_sha256),
            DigestRef(subject_id=bundle.source_assets[0].source_asset_id, sha256=source_sha256),
        ),
        content_versions=(
            VersionRef(name=CONTENT_ID, version="1"),
            VersionRef(name="assessment-item", version="1"),
        ),
        model_versions=(
            VersionRef(name="slice1-selected-scoring", version="1"),
            VersionRef(name="slice1-mastery-prior-step", version="1"),
        ),
        artifact_hashes=artifact_hashes,
        started_at=WHEN,
        completed_at=WHEN,
    )
    files: Mapping[str, bytes] = {
        "run_manifest.json": _model_bytes(run_manifest),
        "input_manifest.json": _json_bytes(input_manifest),
        "quality_findings.json": _json_bytes([]),
        "errors.json": _json_bytes([]),
        "audit_events.jsonl": lifecycle_audit_lines + business_audit_lines,
        "metrics.json": _json_bytes(metrics),
    }
    return RunBundle(run_id=run_id, files=files, artifacts=artifacts), counts


def run_controlled_uat(
    database_url: str,
    output_root: Path,
    run_id: str,
    *,
    inject_failure_before_publish: bool = False,
) -> PublishedRunBundle:
    """Execute and atomically publish one deterministic synthetic private loop."""

    _ensure_sqlite_parent(database_url)
    bundle, _ = _build_run(database_url, run_id)
    if inject_failure_before_publish:
        raise RuntimeError("injected Slice-1 UAT failure before publication")
    return AtomicRunBundlePublisher(output_root).publish(bundle)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", default=DEFAULT_DATABASE_URL)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--run-id", default="slice1-uat-v1")
    args = parser.parse_args(argv)
    published = run_controlled_uat(args.database_url, args.output_root, args.run_id)
    print(
        json.dumps(
            {
                "run_id": published.run_id,
                "bundle_sha256": published.bundle_sha256,
                "path": str(published.path),
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
