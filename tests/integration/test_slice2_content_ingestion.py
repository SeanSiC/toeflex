"""Processing result to reviewed Slice 1 Reading-loop integration tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from toeflex_cloud.content_library import (
    AssessmentItem,
    ContentLibrary,
    ContentState,
    ContentVersion,
    ContentVersionRef,
    LearningObjective,
    LifecycleConflict,
    ResponseSpec,
    ScoringSpec,
    SourceAsset,
    SourcePackage,
    SQLiteContentRepository,
    Stimulus,
    StructuredDraft,
    StructuringDraftConversion,
    convert_structuring_result,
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
    SQLiteLearnerStateRepository,
)
from toeflex_cloud.practice_evaluation import (
    PracticeEvaluationService,
    SQLitePracticeRepository,
)
from toeflex_contracts import (
    CONTRACT_VERSION,
    ArtifactEntry,
    ArtifactManifest,
    CleanupOutcome,
    EvidenceLocator,
    IdempotencyContext,
    Progress,
    QualityFinding,
    SourceAssetRef,
    SourceEvidence,
    TraceContext,
)

from tools.migrations import apply

NOW = datetime(2026, 8, 24, 12, 0, tzinfo=UTC)
SOURCE_SHA = "a" * 64


def context(user_id: str, institution_id: str, key: str) -> ActorContext:
    return ActorContext(
        actor_user_id=user_id,
        institution_id=institution_id,
        trace_id=f"trace-{key}",
        idempotency_key=key,
    )


def authorization() -> AuthorizationService:
    institutions = (
        Institution(institution_id="institution-a", version=1, name="Institution A"),
        Institution(institution_id="institution-b", version=1, name="Institution B"),
    )
    users = (
        User(user_id="editor-a", version=1, display_name="Editor A"),
        User(user_id="reviewer-a", version=1, display_name="Reviewer A"),
        User(user_id="learner-a", version=1, display_name="Learner A"),
        User(user_id="editor-b", version=1, display_name="Editor B"),
    )
    memberships = (
        Membership(
            membership_id="membership-editor-a",
            institution_id="institution-a",
            user_id="editor-a",
            version=1,
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        ),
        Membership(
            membership_id="membership-reviewer-a",
            institution_id="institution-a",
            user_id="reviewer-a",
            version=1,
            roles=frozenset({Role.INSTITUTION_REVIEWER}),
        ),
        Membership(
            membership_id="membership-learner-a",
            institution_id="institution-a",
            user_id="learner-a",
            version=1,
            roles=frozenset({Role.LEARNER}),
        ),
        Membership(
            membership_id="membership-editor-b",
            institution_id="institution-b",
            user_id="editor-b",
            version=1,
            roles=frozenset({Role.INSTITUTION_CONTENT_EDITOR}),
        ),
    )
    return AuthorizationService(
        institutions=institutions,
        users=users,
        memberships=memberships,
    )


def source_inventory() -> tuple[SourcePackage, tuple[SourceAsset, ...]]:
    package = SourcePackage(
        source_package_id="package-a",
        version=1,
        institution_id="institution-a",
        asset_ids=frozenset({"asset-a"}),
    )
    asset = SourceAsset(
        source_asset_id="asset-a",
        version=1,
        source_package_id=package.source_package_id,
        filename="reading.pdf",
        source_sha256=SOURCE_SHA,
    )
    return package, (asset,)


def result_fixture() -> tuple[ArtifactManifest, bytes]:
    payload = json.dumps(
        {
            "schema_version": CONTRACT_VERSION,
            "publication_state": "unpublished",
            "review_required": True,
            "source_asset_id": "asset-a",
            "source_sha256": SOURCE_SHA,
            "adapter": "apple-pdfkit-vision",
            "adapter_version": "1.0.0",
            "coordinate_space": {"unit": "points", "origin": "top_left"},
            "pages": [
                {
                    "page": 1,
                    "width": 600.0,
                    "height": 800.0,
                    "strategy": "vision-ocr",
                    "blocks": [
                        {
                            "value_kind": "model_output",
                            "text": "Model extracted passage fragment",
                            "confidence": 0.72,
                            "evidence_id": "evidence-a",
                        }
                    ],
                }
            ],
            "benchmark": {"schema_version": CONTRACT_VERSION},
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    evidence = SourceEvidence(
        evidence_id="evidence-a",
        asset_id="asset-a",
        source_sha256=SOURCE_SHA,
        locator=EvidenceLocator(
            kind="page_region",
            page=1,
            x=10.0,
            y=20.0,
            width=100.0,
            height=30.0,
            page_width=600.0,
            page_height=800.0,
            coordinate_unit="points",
            coordinate_origin="top_left",
        ),
    )
    manifest = ArtifactManifest(
        contract_type="artifact_manifest",
        schema_version=CONTRACT_VERSION,
        result_id="result-a",
        job_id="job-a",
        attempt_id="attempt-a",
        trace=TraceContext(trace_id="trace-job-a", span_id="span-job-a"),
        idempotency=IdempotencyContext(key="job-a", scope="structuring_job"),
        status="complete",
        institution_scope_id="institution-a",
        source_package_id="package-a",
        source_assets=(SourceAssetRef(asset_id="asset-a", sha256=SOURCE_SHA),),
        input_schema_version=CONTRACT_VERSION,
        artifact_schema_version=CONTRACT_VERSION,
        quality_profile="publication",
        quality_profile_version=CONTRACT_VERSION,
        source_manifest_sha256="b" * 64,
        artifacts=(
            ArtifactEntry(
                artifact_id="artifact-draft-a",
                artifact_type="structured-draft",
                sha256=sha256(payload).hexdigest(),
                size_bytes=len(payload),
                evidence_ids=(evidence.evidence_id,),
            ),
        ),
        source_evidence=(evidence,),
        progress=Progress(processed_units=1, total_units=1),
        cleanup=CleanupOutcome(status="completed", completed_at=NOW),
        started_at=NOW,
        completed_at=NOW,
    )
    return manifest, payload


def runtime(
    tmp_path: Path,
) -> tuple[
    ContentLibrary,
    SQLiteContentRepository,
    PracticeEvaluationService,
    LearnerStateService,
    str,
]:
    url = f"sqlite:///{tmp_path / 'slice2-content.sqlite3'}"
    apply(url)
    auth = authorization()
    repository = SQLiteContentRepository(create_engine(url))
    library = ContentLibrary(auth, repository, clock=lambda: NOW)
    practice_repository = SQLitePracticeRepository(create_engine(url))
    practice = PracticeEvaluationService(
        auth,
        library,
        repository,
        practice_repository,
        clock=lambda: NOW,
    )
    learner_repository = SQLiteLearnerStateRepository(create_engine(url))
    learner_state = LearnerStateService(
        auth,
        practice_repository,
        repository,
        learner_repository,
        clock=lambda: NOW,
    )
    return library, repository, practice, learner_state, url


def canonical(
    draft: StructuredDraft,
    *,
    content_id: str,
) -> tuple[AssessmentItem, ContentVersion]:
    evidence = draft.source_evidence[0]
    item = AssessmentItem(
        assessment_item_id=f"{content_id}-item",
        version=1,
        section="reading",
        item_form="multiple_choice",
        stimuli=(
            Stimulus(
                stimulus_id=f"{content_id}-stimulus",
                version=1,
                kind="text",
                value="Human-reviewed canonical passage and question",
                source_evidence=(evidence,),
            ),
        ),
        response_spec=ResponseSpec(
            response_spec_id=f"{content_id}-response",
            version=1,
            kind="selected",
            options=("A", "B"),
        ),
        scoring_spec=ScoringSpec(
            scoring_spec_id=f"{content_id}-scoring",
            version=1,
            kind="deterministic",
            answer_key=("A",),
        ),
        learning_objectives=(
            LearningObjective(
                learning_objective_id=f"{content_id}-objective",
                version=1,
                name="Identify the main idea",
            ),
        ),
        source_evidence=(evidence,),
    )
    content = ContentVersion(
        content_version_id=content_id,
        assessment_item_id=item.assessment_item_id,
        assessment_item_version=item.version,
        version=1,
        institution_id="institution-a",
        state=ContentState.DRAFT,
        source_evidence=(evidence,),
        quality_findings=draft.quality_findings,
    )
    return item, content


def accept_result(library: ContentLibrary) -> StructuredDraft:
    manifest, payload = result_fixture()
    package, assets = source_inventory()
    conversion = convert_structuring_result(manifest, payload, package, assets)
    receipt = library.accept_structuring_result(
        context("editor-a", "institution-a", "accept-result"),
        conversion,
    )
    assert (
        library.accept_structuring_result(
            context("editor-a", "institution-a", "accept-result"),
            conversion,
        )
        == receipt
    )
    return receipt.conversion.structured_draft


def test_conversion_model_rejects_manifest_and_evidence_tampering() -> None:
    manifest, payload = result_fixture()
    package, assets = source_inventory()
    conversion = convert_structuring_result(manifest, payload, package, assets)

    wrong_digest = conversion.model_dump(mode="python")
    wrong_digest["manifest_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="manifest digest"):
        StructuringDraftConversion.model_validate(wrong_digest)

    evidence = conversion.structured_draft.source_evidence[0]
    locator = evidence.locator.model_copy(update={"x": 11.0})
    changed_evidence = evidence.model_copy(update={"locator": locator})
    changed_draft = conversion.structured_draft.model_copy(
        update={"source_evidence": (changed_evidence,)}
    )
    wrong_evidence = conversion.model_dump(mode="python")
    wrong_evidence["structured_draft"] = changed_draft
    with pytest.raises(ValueError, match="Source Evidence"):
        StructuringDraftConversion.model_validate(wrong_evidence)

    node_finding = QualityFinding(
        contract_type="quality_finding",
        schema_version=CONTRACT_VERSION,
        finding_id="node-finding-a",
        trace=manifest.trace,
        category="degraded",
        severity="warning",
        state="open",
        summary="Processing Node retained a review finding",
        evidence_ids=("evidence-a",),
        asset_ids=("asset-a",),
        details={"stage": "perception"},
        created_at=NOW,
    )
    manifest_with_finding = manifest.model_copy(update={"quality_findings": (node_finding,)})
    conversion_with_finding = convert_structuring_result(
        manifest_with_finding,
        payload,
        package,
        assets,
    )
    dropped_finding = conversion_with_finding.model_dump(mode="python")
    draft = conversion_with_finding.structured_draft
    dropped_finding["structured_draft"] = draft.model_copy(
        update={
            "quality_findings": tuple(
                finding
                for finding in draft.quality_findings
                if finding.finding_id != node_finding.finding_id
            )
        }
    )
    with pytest.raises(ValueError, match="Processing Node quality findings"):
        StructuringDraftConversion.model_validate(dropped_finding)


def test_result_becomes_private_reviewable_draft_without_canonical_content(
    tmp_path: Path,
) -> None:
    library, repository, _, _, url = runtime(tmp_path)
    draft = accept_result(library)
    categories = {finding.category for finding in draft.quality_findings}
    assert {"ambiguous", "missing", "unsupported"}.issubset(categories)
    assert draft.raw_values[0].value == f"asset-a:{SOURCE_SHA}"
    assert draft.model_values[0].value == "Model extracted passage fragment"
    with pytest.raises(PrivateResourceNotFound):
        repository.get_structuring_draft("result-a", "institution-b")
    with create_engine(url).connect() as connection:
        counts = tuple(
            int(connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in (
                "structuring_result_drafts",
                "structured_drafts",
                "assessment_items",
                "content_versions",
            )
        )
    assert counts == (1, 1, 0, 0)


def test_blockers_prevent_publication_and_reviewed_content_reuses_practice_loop(
    tmp_path: Path,
) -> None:
    library, _, practice, learner_state, _ = runtime(tmp_path)
    draft = accept_result(library)
    item, content = canonical(draft, content_id="content-blocked")
    library.accept_reviewed_structuring_content(
        context("editor-a", "institution-a", "accept-blocked"),
        "result-a",
        draft,
        item,
        content,
    )
    library.submit(
        context("editor-a", "institution-a", "submit-blocked"),
        content.content_version_id,
        content.version,
    )
    library.approve(
        context("reviewer-a", "institution-a", "approve-blocked"),
        content.content_version_id,
        content.version,
    )
    with pytest.raises(LifecycleConflict):
        library.publish(
            context("reviewer-a", "institution-a", "publish-blocked"),
            content.content_version_id,
            content.version,
        )

    resolved = tuple(
        finding
        if finding.severity != "blocking"
        else finding.__class__.model_validate(
            {
                **finding.model_dump(mode="python"),
                "state": "accepted",
                "resolved_at": NOW,
                "resolution_note": "Reviewer supplied and verified canonical structure",
            }
        )
        for finding in draft.quality_findings
    )
    reviewed = draft.model_copy(update={"version": 2, "quality_findings": resolved})
    reviewed = StructuredDraft.model_validate(reviewed.model_dump(mode="python"))
    reviewed_item, reviewed_content = canonical(reviewed, content_id="content-reviewed")
    library.accept_reviewed_structuring_content(
        context("editor-a", "institution-a", "accept-reviewed"),
        "result-a",
        reviewed,
        reviewed_item,
        reviewed_content,
    )
    library.submit(
        context("editor-a", "institution-a", "submit-reviewed"),
        reviewed_content.content_version_id,
        reviewed_content.version,
    )
    library.approve(
        context("reviewer-a", "institution-a", "approve-reviewed"),
        reviewed_content.content_version_id,
        reviewed_content.version,
    )
    published = library.publish(
        context("reviewer-a", "institution-a", "publish-reviewed"),
        reviewed_content.content_version_id,
        reviewed_content.version,
    )
    assert published.state is ContentState.PUBLISHED

    plan = LearningSessionPlan(
        plan_id="plan-reviewed",
        version=1,
        learner_id="learner-a",
        institution_id="institution-a",
        content_versions=(
            ContentVersionRef(
                content_version_id=reviewed_content.content_version_id,
                version=reviewed_content.version,
                assessment_item_id=reviewed_item.assessment_item_id,
                assessment_item_version=reviewed_item.version,
            ),
        ),
    )
    session = practice.start_session(
        context("learner-a", "institution-a", "start-reviewed"),
        plan,
        "session-reviewed",
    )
    attempt = practice.submit_attempt(
        context("learner-a", "institution-a", "attempt-reviewed"),
        session,
        reviewed_content.content_version_id,
        "A",
        "attempt-reviewed",
    )
    evaluation = practice.evaluate_attempt(
        context("learner-a", "institution-a", "evaluate-reviewed"),
        attempt,
    )
    assert evaluation.is_correct is True
    derived = learner_state.derive(
        context("learner-a", "institution-a", "derive-reviewed"),
        attempt,
        evaluation,
    )
    assert (
        derived.mastery_estimate.learning_objective_id
        == reviewed_item.learning_objectives[0].learning_objective_id
    )
    assert derived.next_session_plan.content_versions == plan.content_versions
