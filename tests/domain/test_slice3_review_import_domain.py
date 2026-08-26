"""Domain contracts for append-only review-draft imports."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from toeflex_cloud.corpus_intelligence import (
    CorpusReviewImport,
    DiscoveryEvidence,
    DiscoveryEvidenceKind,
    DiscoverySection,
    DiscoverySectionReviewDecision,
    DiscoverySectionReviewOutcome,
    ExamOccurrence,
    OccurrenceEvidenceKind,
    SourceAssetEvidence,
    derive_question_occurrences,
    discover_snapshot,
    freeze_corpus,
)


def _evidence(snapshot_id: str = "0" * 64) -> DiscoveryEvidence:
    return DiscoveryEvidence(
        evidence_id="evidence-1",
        snapshot_id=snapshot_id,
        relative_path="Reading/set.txt",
        source_package_id="package-1",
        source_sha256="1" * 64,
        kind=DiscoveryEvidenceKind.SOURCE_METADATA,
        section=DiscoverySection.READING,
        value="reviewer-bound source evidence",
    )


def _decision(**overrides: Any) -> DiscoverySectionReviewDecision:
    values: dict[str, Any] = {
        "decision_id": "section-decision-1",
        "snapshot_id": "0" * 64,
        "discovery_run_id": "discovery-run-1",
        "relative_path": "Reading/set.txt",
        "assigned_section": DiscoverySection.READING,
        "reviewer_user_id": "reviewer-1",
        "trace_id": "trace-1",
        "idempotency_key": "section-key-1",
        "occurred_at": datetime(2026, 8, 26, tzinfo=UTC),
        "evidence": (_evidence(),),
        "reason": "reviewed source-bound section evidence",
    }
    values.update(overrides)
    return DiscoverySectionReviewDecision(**values)


def test_section_decision_has_explicit_outcome_and_wire_alias() -> None:
    accepted = _decision()
    assert accepted.decision is DiscoverySectionReviewOutcome.READING
    assert accepted.is_ambiguous is False

    ambiguous = _decision(
        decision_id="section-decision-ambiguous",
        idempotency_key="section-key-ambiguous",
        assigned_section=None,
        ambiguous=True,
    )
    assert ambiguous.decision is DiscoverySectionReviewOutcome.AMBIGUOUS
    assert ambiguous.is_ambiguous is True

    wire = _decision(
        decision_id="section-decision-wire",
        idempotency_key="section-key-wire",
        decision="ambiguous",
        assigned_section=None,
        ambiguous=True,
    )
    assert wire.assigned_section is None
    assert wire.ambiguous is True

    with pytest.raises(ValueError, match="explicit ambiguity"):
        _decision(
            decision_id="section-decision-invalid",
            idempotency_key="section-key-invalid",
            assigned_section=None,
        )


def test_review_import_is_ordered_and_derivation_identity_includes_review_links(
    tmp_path: Path,
) -> None:
    review_import = CorpusReviewImport(
        import_id="import-1",
        snapshot_id="0" * 64,
        idempotency_key="import-key-1",
        payload_digest="2" * 64,
        reviewer_user_id="reviewer-1",
        occurred_at=datetime(2026, 8, 26, tzinfo=UTC),
        decision_ids=("decision-1", "decision-2"),
    )
    assert review_import.ordered_decision_ids == ("decision-1", "decision-2")
    with pytest.raises(ValueError, match="unique and ordered"):
        invalid_import = review_import.model_dump(mode="python")
        invalid_import["decision_ids"] = ("decision-1", "decision-1")
        CorpusReviewImport(**invalid_import)

    root = tmp_path / "corpus"
    (root / "Reading").mkdir(parents=True)
    (root / "Reading" / "set.txt").write_text(
        "Reading\nPassage: context\nQuestion 1\n",
        encoding="utf-8",
    )
    snapshot = freeze_corpus(root)
    discovery = discover_snapshot(snapshot, root=root)
    asset = snapshot.assets[0]
    accepted = ExamOccurrence(
        occurrence_id="exam-occurrence-1",
        snapshot_id=snapshot.snapshot_id,
        candidate_id="exam-candidate-1",
        source_package_id=asset.source_package_id,
        asset_evidence=(
            SourceAssetEvidence(
                snapshot_id=snapshot.snapshot_id,
                relative_path=asset.relative_path,
                source_package_id=asset.source_package_id,
                sha256=asset.sha256,
                evidence_kind=OccurrenceEvidenceKind.INDEPENDENT_SITTING,
                note="reviewed independent sitting",
            ),
        ),
        decision_id="occurrence-review-1",
        reviewer_user_id="reviewer-1",
        accepted_at=datetime(2026, 8, 26, tzinfo=UTC),
    )
    before = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(accepted,),
    )
    result = discovery.results[0]
    section_decision = DiscoverySectionReviewDecision(
        decision_id="section-review-1",
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery.run_id,
        relative_path=result.relative_path,
        assigned_section=DiscoverySection.READING,
        reviewer_user_id="reviewer-1",
        trace_id="trace-section-1",
        idempotency_key="section-key-1",
        occurred_at=datetime(2026, 8, 26, tzinfo=UTC),
        evidence=result.evidence,
        reason="reviewed section evidence",
    )
    after = derive_question_occurrences(
        snapshot,
        discovery,
        accepted_exam_occurrences=(accepted,),
        section_review_decisions=(section_decision,),
    )
    assert before.derivation_id != after.derivation_id
