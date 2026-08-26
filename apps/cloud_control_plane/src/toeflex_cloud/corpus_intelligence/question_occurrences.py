"""Deterministic Question Occurrence derivation and feature evidence.

This seam consumes only accepted Exam Occurrences and the frozen S3-03
discovery output.  Unreviewed sitting candidates, unreliable section evidence,
and unavailable source boundaries remain findings; no Question Occurrence is
invented from a file or a candidate directory.
"""

from __future__ import annotations

from collections.abc import Iterable
from hashlib import sha256

from .domain import (
    QUESTION_OCCURRENCE_DERIVATION_VERSION,
    CandidateSubjectType,
    CorpusSnapshot,
    DiscoveryAssetResult,
    DiscoveryAssetStatus,
    DiscoveryAssignmentStatus,
    DiscoveryBoundary,
    DiscoveryBoundaryKind,
    DiscoveryEvidence,
    DiscoveryRun,
    DiscoverySectionReviewDecision,
    ExamOccurrence,
    FeatureAvailability,
    FindingSeverity,
    InventoryAsset,
    InventoryStatus,
    OccurrenceCandidateSet,
    OccurrenceReviewDecision,
    QuestionFeatureComponent,
    QuestionFeatureKind,
    QuestionOccurrence,
    QuestionOccurrenceDerivation,
    QuestionOccurrenceFinding,
    QuestionOccurrenceFindingCode,
    QuestionOccurrenceSet,
    QuestionSourceLocation,
    RawDuplicateGroup,
    ReviewDecisionValue,
    SourceAssetEvidence,
)


class QuestionOccurrenceDerivationConflict(ValueError):
    """Inputs cannot be safely combined into source-bound occurrences."""


def _stable_id(prefix: str, *parts: str) -> str:
    digest = sha256("\0".join(parts).encode("utf-8")).hexdigest()[:40]
    return f"{prefix}-{digest}"


def _finding(
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    *,
    code: QuestionOccurrenceFindingCode,
    message: str,
    exam_occurrence_id: str | None = None,
    exam_occurrence_candidate_id: str | None = None,
    raw_duplicate_candidate_id: str | None = None,
    relative_path: str | None = None,
    source_evidence: tuple[SourceAssetEvidence, ...] = (),
    discovery_evidence: tuple[DiscoveryEvidence, ...] = (),
) -> QuestionOccurrenceFinding:
    return QuestionOccurrenceFinding(
        finding_id=_stable_id(
            "question-finding",
            snapshot.snapshot_id,
            discovery_run.run_id,
            code.value,
            exam_occurrence_id or "",
            exam_occurrence_candidate_id or "",
            raw_duplicate_candidate_id or "",
            relative_path or "",
            *(evidence.relative_path for evidence in source_evidence),
            *(evidence.evidence_id for evidence in discovery_evidence),
        ),
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery_run.run_id,
        code=code,
        severity=FindingSeverity.BLOCKING,
        message=message,
        exam_occurrence_id=exam_occurrence_id,
        exam_occurrence_candidate_id=exam_occurrence_candidate_id,
        raw_duplicate_candidate_id=raw_duplicate_candidate_id,
        relative_path=relative_path,
        source_evidence=source_evidence,
        discovery_evidence=discovery_evidence,
    )


def _asset_by_path(snapshot: CorpusSnapshot, relative_path: str) -> InventoryAsset | None:
    for asset in snapshot.assets:
        if asset.relative_path == relative_path:
            return asset
    return None


def _feature(
    *,
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    exam_occurrence: ExamOccurrence,
    boundary: DiscoveryBoundary,
    kind: QuestionFeatureKind,
    text: str | None,
    evidence: tuple[DiscoveryEvidence, ...],
    note: str,
    derivation_version: str,
) -> QuestionFeatureComponent:
    text_value = text or ""
    available = bool(text_value.strip())
    return QuestionFeatureComponent(
        component_id=_stable_id(
            "question-feature",
            snapshot.snapshot_id,
            discovery_run.run_id,
            exam_occurrence.occurrence_id,
            boundary.boundary_id,
            kind.value,
            derivation_version,
        ),
        kind=kind,
        availability=FeatureAvailability.AVAILABLE if available else FeatureAvailability.MISSING,
        value_sha256=sha256(text_value.encode("utf-8")).hexdigest() if available else None,
        text_excerpt=text_value[:4096] if available else None,
        evidence=evidence,
        note=note,
    )


def _segment(result: DiscoveryAssetResult, boundary: DiscoveryBoundary) -> str | None:
    text = result.coarse_text_excerpt
    if text is None:
        return None
    if boundary.start_offset < 0 or boundary.end_offset > len(text):
        return None
    value = text[boundary.start_offset : boundary.end_offset]
    return value if value.strip() else None


def _source_location(
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    result: DiscoveryAssetResult,
    boundary: DiscoveryBoundary,
) -> QuestionSourceLocation:
    if result.assigned_section is None:
        raise QuestionOccurrenceDerivationConflict(
            "Question Occurrence source location requires a reliable section"
        )
    return QuestionSourceLocation(
        location_id=_stable_id(
            "question-location",
            snapshot.snapshot_id,
            discovery_run.run_id,
            result.relative_path,
            boundary.boundary_id,
        ),
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery_run.run_id,
        boundary_id=boundary.boundary_id,
        relative_path=result.relative_path,
        source_package_id=result.source_package_id,
        source_sha256=result.source_sha256,
        section=result.assigned_section,
        ordinal=boundary.ordinal,
        start_offset=boundary.start_offset,
        end_offset=boundary.end_offset,
        label=boundary.label,
        discovery_evidence=(boundary.evidence,),
    )


def _build_occurrence(
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    exam_occurrence: ExamOccurrence,
    result: DiscoveryAssetResult,
    item_boundary: DiscoveryBoundary,
    stimulus_boundary: DiscoveryBoundary | None,
    derivation_version: str,
    section_review_decision_id: str | None = None,
    occurrence_review_decision_id: str | None = None,
) -> QuestionOccurrence:
    if result.assigned_section is None:
        raise QuestionOccurrenceDerivationConflict(
            "Question Occurrence requires a reliable section"
        )
    location = _source_location(snapshot, discovery_run, result, item_boundary)
    item_text = _segment(result, item_boundary)
    stimulus_text = _segment(result, stimulus_boundary) if stimulus_boundary is not None else None
    stimulus_evidence = (stimulus_boundary.evidence,) if stimulus_boundary is not None else ()
    features = (
        _feature(
            snapshot=snapshot,
            discovery_run=discovery_run,
            exam_occurrence=exam_occurrence,
            boundary=item_boundary,
            kind=QuestionFeatureKind.ORIGINAL_CONTENT,
            text=item_text,
            evidence=(item_boundary.evidence,),
            note=(
                "exact item boundary text from the frozen discovery excerpt"
                if item_text is not None
                else "item boundary exists but exact text was unavailable"
            ),
            derivation_version=derivation_version,
        ),
        _feature(
            snapshot=snapshot,
            discovery_run=discovery_run,
            exam_occurrence=exam_occurrence,
            boundary=item_boundary,
            kind=QuestionFeatureKind.STIMULUS,
            text=stimulus_text,
            evidence=stimulus_evidence,
            note=(
                "nearest preceding explicit stimulus boundary"
                if stimulus_boundary is not None and stimulus_text is not None
                else "no separately discovered stimulus evidence is available"
            ),
            derivation_version=derivation_version,
        ),
        QuestionFeatureComponent(
            component_id=_stable_id(
                "question-feature",
                snapshot.snapshot_id,
                discovery_run.run_id,
                exam_occurrence.occurrence_id,
                item_boundary.boundary_id,
                QuestionFeatureKind.RESPONSE.value,
                derivation_version,
            ),
            kind=QuestionFeatureKind.RESPONSE,
            availability=FeatureAvailability.MISSING,
            note="response evidence is not produced by the broad discovery pass",
        ),
        QuestionFeatureComponent(
            component_id=_stable_id(
                "question-feature",
                snapshot.snapshot_id,
                discovery_run.run_id,
                exam_occurrence.occurrence_id,
                item_boundary.boundary_id,
                QuestionFeatureKind.ANSWER.value,
                derivation_version,
            ),
            kind=QuestionFeatureKind.ANSWER,
            availability=FeatureAvailability.MISSING,
            note="answer evidence is not produced by the broad discovery pass",
        ),
    )
    return QuestionOccurrence(
        occurrence_id=_stable_id(
            "question-occurrence",
            snapshot.snapshot_id,
            discovery_run.run_id,
            exam_occurrence.occurrence_id,
            item_boundary.boundary_id,
            derivation_version,
        ),
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery_run.run_id,
        exam_occurrence_id=exam_occurrence.occurrence_id,
        source_package_id=result.source_package_id,
        source_sha256=result.source_sha256,
        section=result.assigned_section,
        source_location=location,
        features=features,
        derivation_version=derivation_version,
        section_review_decision_id=section_review_decision_id,
        occurrence_review_decision_id=occurrence_review_decision_id,
    )


def _validate_exam_asset(
    snapshot: CorpusSnapshot,
    evidence: SourceAssetEvidence,
) -> tuple[QuestionOccurrenceFindingCode, str] | None:
    asset = _asset_by_path(snapshot, evidence.relative_path)
    if asset is None or asset.status is not InventoryStatus.ELIGIBLE:
        return (
            QuestionOccurrenceFindingCode.DISCOVERY_ASSET_MISSING,
            "accepted Exam Occurrence evidence references no eligible snapshot asset",
        )
    if asset.source_package_id != evidence.source_package_id:
        return (
            QuestionOccurrenceFindingCode.SOURCE_PACKAGE_MISMATCH,
            "accepted Exam Occurrence source package differs from the frozen asset",
        )
    if asset.sha256 != evidence.sha256:
        return (
            QuestionOccurrenceFindingCode.SOURCE_DIGEST_MISMATCH,
            "accepted Exam Occurrence source digest differs from the frozen asset",
        )
    return None


def derive_question_occurrences(
    snapshot: CorpusSnapshot,
    discovery_run: DiscoveryRun,
    *,
    accepted_exam_occurrences: Iterable[ExamOccurrence] = (),
    accepted_raw_duplicate_groups: Iterable[RawDuplicateGroup] = (),
    review_decisions: Iterable[OccurrenceReviewDecision] = (),
    section_review_decisions: Iterable[DiscoverySectionReviewDecision] = (),
    candidate_set: OccurrenceCandidateSet | None = None,
    derivation_version: str = QUESTION_OCCURRENCE_DERIVATION_VERSION,
) -> QuestionOccurrenceSet:
    """Derive source-bound original occurrences without accepting candidates."""

    if discovery_run.snapshot_id != snapshot.snapshot_id:
        raise QuestionOccurrenceDerivationConflict(
            "discovery run does not bind the supplied snapshot"
        )
    if candidate_set is not None and candidate_set.snapshot_id != snapshot.snapshot_id:
        raise QuestionOccurrenceDerivationConflict(
            "Exam Occurrence candidates do not bind the supplied snapshot"
        )
    accepted = tuple(sorted(accepted_exam_occurrences, key=lambda value: value.occurrence_id))
    if len({occurrence.occurrence_id for occurrence in accepted}) != len(accepted):
        raise QuestionOccurrenceDerivationConflict(
            "accepted Exam Occurrence identities are duplicated"
        )
    if any(occurrence.snapshot_id != snapshot.snapshot_id for occurrence in accepted):
        raise QuestionOccurrenceDerivationConflict(
            "accepted Exam Occurrences bind another snapshot"
        )

    duplicate_groups = tuple(
        sorted(accepted_raw_duplicate_groups, key=lambda value: value.group_id)
    )
    if len({group.group_id for group in duplicate_groups}) != len(duplicate_groups):
        raise QuestionOccurrenceDerivationConflict(
            "accepted Raw Duplicate Group identities are duplicated"
        )
    if any(group.snapshot_id != snapshot.snapshot_id for group in duplicate_groups):
        raise QuestionOccurrenceDerivationConflict(
            "accepted Raw Duplicate Groups bind another snapshot"
        )
    duplicate_member_paths = [
        evidence.relative_path for group in duplicate_groups for evidence in group.member_evidence
    ]
    if len(set(duplicate_member_paths)) != len(duplicate_member_paths):
        raise QuestionOccurrenceDerivationConflict(
            "accepted Raw Duplicate Group membership overlaps"
        )

    decisions = tuple(review_decisions)
    if any(decision.snapshot_id != snapshot.snapshot_id for decision in decisions):
        raise QuestionOccurrenceDerivationConflict("review decisions bind another snapshot")
    decisions_by_candidate = {decision.candidate_id: decision for decision in decisions}
    if len(decisions_by_candidate) != len(decisions):
        raise QuestionOccurrenceDerivationConflict(
            "review decisions contain duplicate candidate identities"
        )

    section_decisions = tuple(section_review_decisions)
    if any(
        decision.snapshot_id != snapshot.snapshot_id
        or decision.discovery_run_id != discovery_run.run_id
        for decision in section_decisions
    ):
        raise QuestionOccurrenceDerivationConflict(
            "section review decisions do not bind the discovery run"
        )
    section_decisions_by_path = {decision.relative_path: decision for decision in section_decisions}
    if len(section_decisions_by_path) != len(section_decisions):
        raise QuestionOccurrenceDerivationConflict(
            "section review decisions contain duplicate source paths"
        )

    results = {result.relative_path: result for result in discovery_run.results}
    if any(path not in results for path in section_decisions_by_path):
        raise QuestionOccurrenceDerivationConflict(
            "section review decision references an asset outside discovery output"
        )
    for path, reviewed_section_decision in section_decisions_by_path.items():
        reviewed_result = results[path]
        if any(
            evidence.source_package_id != reviewed_result.source_package_id
            or evidence.source_sha256 != reviewed_result.source_sha256
            for evidence in reviewed_section_decision.evidence
        ):
            raise QuestionOccurrenceDerivationConflict(
                "section review evidence does not match frozen discovery identity"
            )
    occurrences: list[QuestionOccurrence] = []
    findings: list[QuestionOccurrenceFinding] = []
    accepted_candidate_ids = {occurrence.candidate_id for occurrence in accepted}
    accepted_duplicate_candidate_ids = {group.candidate_id for group in duplicate_groups}
    accepted_asset_paths = {
        evidence.relative_path for occurrence in accepted for evidence in occurrence.asset_evidence
    }
    suppressed_duplicate_paths: set[str] = set()
    invalid_duplicate_paths: set[str] = set()
    for group in duplicate_groups:
        member_paths = {evidence.relative_path for evidence in group.member_evidence}
        for evidence in group.member_evidence:
            mismatch = _validate_exam_asset(snapshot, evidence)
            if mismatch is not None:
                code, message = mismatch
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=code,
                        message=message,
                        raw_duplicate_candidate_id=group.candidate_id,
                        relative_path=evidence.relative_path,
                        source_evidence=(evidence,),
                    )
                )
                invalid_duplicate_paths.update(member_paths)
        if (
            member_paths & accepted_asset_paths
            and group.primary_asset_path not in accepted_asset_paths
        ):
            findings.append(
                _finding(
                    snapshot,
                    discovery_run,
                    code=QuestionOccurrenceFindingCode.RAW_DUPLICATE_PRIMARY_UNAVAILABLE,
                    message=(
                        "accepted Raw Duplicate Group primary asset is absent from accepted "
                        "Exam Occurrences"
                    ),
                    raw_duplicate_candidate_id=group.candidate_id,
                    relative_path=group.primary_asset_path,
                    source_evidence=group.member_evidence,
                )
            )
            invalid_duplicate_paths.update(member_paths)
        else:
            suppressed_duplicate_paths.update(member_paths - {group.primary_asset_path})
    blocked_candidates = 0
    if candidate_set is not None:
        candidate_ids = {
            candidate.candidate_id for candidate in candidate_set.exam_occurrence_candidates
        } | {candidate.candidate_id for candidate in candidate_set.raw_duplicate_candidates}
        if any(decision.candidate_id not in candidate_ids for decision in decisions):
            raise QuestionOccurrenceDerivationConflict(
                "review decision references a candidate outside the supplied candidate set"
            )
        for candidate in candidate_set.exam_occurrence_candidates:
            if candidate.candidate_id in accepted_candidate_ids:
                candidate_decision = decisions_by_candidate.get(candidate.candidate_id)
                if candidate_decision is not None and (
                    candidate_decision.subject_type is not CandidateSubjectType.EXAM_OCCURRENCE
                    or candidate_decision.decision is not ReviewDecisionValue.ACCEPT
                ):
                    raise QuestionOccurrenceDerivationConflict(
                        "accepted Exam Occurrence conflicts with its review decision"
                    )
                continue
            candidate_decision = decisions_by_candidate.get(candidate.candidate_id)
            if (
                candidate_decision is not None
                and candidate_decision.subject_type is not CandidateSubjectType.EXAM_OCCURRENCE
            ):
                raise QuestionOccurrenceDerivationConflict(
                    "Exam Occurrence candidate has the wrong review subject type"
                )
            if (
                candidate_decision is not None
                and candidate_decision.decision is ReviewDecisionValue.ACCEPT
            ):
                raise QuestionOccurrenceDerivationConflict(
                    "accepted Exam Occurrence decision has no materialized occurrence"
                )
            if (
                candidate_decision is not None
                and candidate_decision.decision is ReviewDecisionValue.REJECT
            ):
                continue
            blocked_candidates += 1
            findings.append(
                _finding(
                    snapshot,
                    discovery_run,
                    code=(
                        QuestionOccurrenceFindingCode.AMBIGUOUS_EXAM_OCCURRENCE_CANDIDATE
                        if candidate_decision is not None
                        else QuestionOccurrenceFindingCode.UNREVIEWED_EXAM_OCCURRENCE_CANDIDATE
                    ),
                    message=(
                        "Exam Occurrence candidate remains ambiguous after human review"
                        if candidate_decision is not None
                        else "Exam Occurrence candidate has no explicit human decision"
                    ),
                    exam_occurrence_candidate_id=candidate.candidate_id,
                    source_evidence=candidate.asset_evidence,
                )
            )
        for raw_candidate in candidate_set.raw_duplicate_candidates:
            if raw_candidate.candidate_id in accepted_duplicate_candidate_ids:
                candidate_decision = decisions_by_candidate.get(raw_candidate.candidate_id)
                if candidate_decision is not None and (
                    candidate_decision.subject_type is not CandidateSubjectType.RAW_DUPLICATE
                    or candidate_decision.decision is not ReviewDecisionValue.ACCEPT
                ):
                    raise QuestionOccurrenceDerivationConflict(
                        "accepted Raw Duplicate Group conflicts with its review decision"
                    )
                continue
            candidate_decision = decisions_by_candidate.get(raw_candidate.candidate_id)
            if (
                candidate_decision is not None
                and candidate_decision.subject_type is not CandidateSubjectType.RAW_DUPLICATE
            ):
                raise QuestionOccurrenceDerivationConflict(
                    "Raw Duplicate candidate has the wrong review subject type"
                )
            if (
                candidate_decision is not None
                and candidate_decision.decision is ReviewDecisionValue.ACCEPT
            ):
                raise QuestionOccurrenceDerivationConflict(
                    "accepted Raw Duplicate decision has no materialized group"
                )
            if (
                candidate_decision is not None
                and candidate_decision.decision is ReviewDecisionValue.REJECT
            ):
                continue
            blocked_candidates += 1
            unresolved_paths = {
                evidence.relative_path for evidence in raw_candidate.member_evidence
            }
            invalid_duplicate_paths.update(unresolved_paths)
            findings.append(
                _finding(
                    snapshot,
                    discovery_run,
                    code=(
                        QuestionOccurrenceFindingCode.AMBIGUOUS_RAW_DUPLICATE_CANDIDATE
                        if candidate_decision is not None
                        else QuestionOccurrenceFindingCode.UNREVIEWED_RAW_DUPLICATE_CANDIDATE
                    ),
                    message=(
                        "Raw Duplicate candidate remains ambiguous after human review"
                        if candidate_decision is not None
                        else "Raw Duplicate candidate has no explicit human decision"
                    ),
                    raw_duplicate_candidate_id=raw_candidate.candidate_id,
                    source_evidence=raw_candidate.member_evidence,
                )
            )
        if not accepted and not candidate_set.exam_occurrence_candidates:
            findings.append(
                _finding(
                    snapshot,
                    discovery_run,
                    code=QuestionOccurrenceFindingCode.NO_ACCEPTED_EXAM_OCCURRENCES,
                    message="no human-approved Exam Occurrence is available for derivation",
                )
            )
    elif not accepted:
        findings.append(
            _finding(
                snapshot,
                discovery_run,
                code=QuestionOccurrenceFindingCode.NO_ACCEPTED_EXAM_OCCURRENCES,
                message="no human-approved Exam Occurrence is available for derivation",
            )
        )

    for exam_occurrence in accepted:
        for source in exam_occurrence.asset_evidence:
            if source.relative_path in suppressed_duplicate_paths:
                continue
            if source.relative_path in invalid_duplicate_paths:
                continue
            mismatch = _validate_exam_asset(snapshot, source)
            if mismatch is not None:
                code, message = mismatch
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=code,
                        message=message,
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                    )
                )
                continue
            result = results.get(source.relative_path)
            if result is None:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.DISCOVERY_ASSET_MISSING,
                        message="accepted Exam Occurrence asset is absent from discovery output",
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                    )
                )
                continue
            if result.source_package_id != source.source_package_id:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.SOURCE_PACKAGE_MISMATCH,
                        message="discovery result source package differs from accepted evidence",
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                    )
                )
                continue
            if result.source_sha256 != source.sha256:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.SOURCE_DIGEST_MISMATCH,
                        message="discovery result digest differs from accepted evidence",
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                    )
                )
                continue
            if result.status is DiscoveryAssetStatus.FAILED:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.DISCOVERY_FAILED,
                        message="discovery failed for the accepted Exam Occurrence asset",
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                    )
                )
                continue
            section_decision = section_decisions_by_path.get(source.relative_path)
            if section_decision is not None and section_decision.is_ambiguous:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.UNASSIGNED_SECTION,
                        message="section remains ambiguous after explicit human review",
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                        discovery_evidence=result.evidence,
                    )
                )
                continue
            effective_result = (
                result.model_copy(
                    update={
                        "assigned_section": section_decision.assigned_section,
                        "assignment_status": DiscoveryAssignmentStatus.PROPOSED,
                    }
                )
                if section_decision is not None
                else result
            )
            if effective_result.assignment_status is DiscoveryAssignmentStatus.UNASSIGNED:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.UNASSIGNED_SECTION,
                        message=(
                            "unassigned discovery section blocks Question Occurrence derivation"
                        ),
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                        discovery_evidence=result.evidence,
                    )
                )
                continue
            if effective_result.assignment_status is DiscoveryAssignmentStatus.CONFLICTING:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.CONFLICTING_SECTION,
                        message=(
                            "conflicting discovery sections block Question Occurrence derivation"
                        ),
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                        discovery_evidence=result.evidence,
                    )
                )
                continue
            if effective_result.assigned_section is None:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.UNASSIGNED_SECTION,
                        message=(
                            "missing reliable discovery section blocks "
                            "Question Occurrence derivation"
                        ),
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                    )
                )
                continue
            item_boundaries = tuple(
                boundary
                for boundary in effective_result.boundaries
                if boundary.kind is DiscoveryBoundaryKind.ITEM
            )
            if not item_boundaries:
                findings.append(
                    _finding(
                        snapshot,
                        discovery_run,
                        code=QuestionOccurrenceFindingCode.NO_ITEM_BOUNDARY,
                        message="no explicit item boundary is available for the accepted asset",
                        exam_occurrence_id=exam_occurrence.occurrence_id,
                        relative_path=source.relative_path,
                        source_evidence=(source,),
                        discovery_evidence=result.evidence,
                    )
                )
                continue
            stimuli = tuple(
                boundary
                for boundary in effective_result.boundaries
                if boundary.kind is DiscoveryBoundaryKind.STIMULUS
            )
            for item_boundary in item_boundaries:
                if (
                    item_boundary.start_offset >= effective_result.coarse_text_char_count
                    or item_boundary.end_offset > effective_result.coarse_text_char_count
                ):
                    findings.append(
                        _finding(
                            snapshot,
                            discovery_run,
                            code=QuestionOccurrenceFindingCode.BOUNDARY_INVALID,
                            message="discovery item boundary exceeds the source text extent",
                            exam_occurrence_id=exam_occurrence.occurrence_id,
                            relative_path=source.relative_path,
                            source_evidence=(source,),
                            discovery_evidence=(item_boundary.evidence,),
                        )
                    )
                    continue
                if item_boundary.evidence.source_sha256 != source.sha256:
                    findings.append(
                        _finding(
                            snapshot,
                            discovery_run,
                            code=QuestionOccurrenceFindingCode.SOURCE_DIGEST_MISMATCH,
                            message="discovery boundary digest differs from accepted evidence",
                            exam_occurrence_id=exam_occurrence.occurrence_id,
                            relative_path=source.relative_path,
                            source_evidence=(source,),
                            discovery_evidence=(item_boundary.evidence,),
                        )
                    )
                    continue
                stimulus = max(
                    (
                        boundary
                        for boundary in stimuli
                        if boundary.end_offset <= item_boundary.start_offset
                    ),
                    key=lambda boundary: boundary.start_offset,
                    default=None,
                )
                occurrences.append(
                    _build_occurrence(
                        snapshot,
                        discovery_run,
                        exam_occurrence,
                        effective_result,
                        item_boundary,
                        stimulus,
                        derivation_version,
                        (section_decision.decision_id if section_decision is not None else None),
                        exam_occurrence.decision_id,
                    )
                )

    return QuestionOccurrenceDerivation.create(
        snapshot_id=snapshot.snapshot_id,
        discovery_run_id=discovery_run.run_id,
        derivation_version=derivation_version,
        accepted_exam_occurrence_count=len(accepted),
        blocked_candidate_count=blocked_candidates,
        occurrences=tuple(sorted(occurrences, key=lambda value: value.occurrence_id)),
        findings=tuple(sorted(findings, key=lambda value: value.finding_id)),
    )


__all__ = [
    "QUESTION_OCCURRENCE_DERIVATION_VERSION",
    "QuestionOccurrenceDerivationConflict",
    "derive_question_occurrences",
]
