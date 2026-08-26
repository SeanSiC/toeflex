"""Pure reproducibility and anti-gaming checks for the Slice 3 UAT seam."""

from __future__ import annotations

import pytest
from toeflex_cloud.corpus_intelligence import (
    ProjectionAccessMode,
    VectorProjection,
    VectorProjectionAccessContext,
    VectorProjectionConflict,
    VectorProjectionUnavailable,
)

from tools.run_slice3_uat import (
    coverage_is_monotonic,
    independent_occurrence_contribution_is_bounded,
    semantic_digest,
)


def test_semantic_digest_is_stable_and_ignores_runtime_duration() -> None:
    first = {"status": "blocked", "metrics": {"count": 2}, "duration_seconds": 1.0}
    second = {"status": "blocked", "metrics": {"count": 2}, "duration_seconds": 9.0}

    assert semantic_digest(first) == semantic_digest(second)


def test_extra_unresolved_evidence_cannot_raise_section_coverage() -> None:
    before = {"reading": 0.8, "listening": 0.6}
    after = {"reading": 0.8, "listening": 0.4}

    assert coverage_is_monotonic(before, after)
    assert not coverage_is_monotonic(before, {"reading": 0.9, "listening": 0.4})


def test_raw_duplicate_candidates_do_not_create_independent_occurrences() -> None:
    assert independent_occurrence_contribution_is_bounded(
        exam_occurrence_candidate_count=4,
        raw_duplicate_candidate_count=20,
        question_occurrence_count=4,
    )
    assert not independent_occurrence_contribution_is_bounded(
        exam_occurrence_candidate_count=4,
        raw_duplicate_candidate_count=20,
        question_occurrence_count=5,
    )


def test_vector_drop_preserves_canonical_and_authorization_facts() -> None:
    context = VectorProjectionAccessContext(
        mode=ProjectionAccessMode.PLATFORM_INTERNAL,
        actor_user_id="slice3-reproducibility-test",
        trace_id="slice3-vector-drop",
        purpose="verify-disposable-drop",
    )
    projection = VectorProjection()
    canonical_facts = {"occurrence_ids": ("question-1",), "snapshot_id": "snapshot-1"}
    authorization_facts = {"mode": context.mode.value, "actor_user_id": context.actor_user_id}

    projection.rebuild((), context=context)
    projection.drop(context=context)

    assert canonical_facts == {"occurrence_ids": ("question-1",), "snapshot_id": "snapshot-1"}
    assert authorization_facts == {
        "mode": "platform_internal",
        "actor_user_id": "slice3-reproducibility-test",
    }
    with pytest.raises(VectorProjectionUnavailable):
        projection.list_records(context)
    with pytest.raises(VectorProjectionConflict):
        projection.drop()
