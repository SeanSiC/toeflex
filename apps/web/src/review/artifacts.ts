import type {
  ArtifactInput,
  DecisionDraft,
  FeatureReason,
  ReviewBundle,
  ReviewItem,
  Section,
  SectionCoverage,
  SourceDocument,
} from './types';

type UnknownRecord = Record<string, unknown>;

const sections: Section[] = ['reading', 'listening', 'speaking', 'writing'];

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function record(value: unknown): UnknownRecord {
  return isRecord(value) ? value : {};
}

function array(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function number(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function boolean(value: unknown): boolean {
  return value === true;
}

function section(value: unknown): Section | null {
  return typeof value === 'string' && sections.includes(value as Section)
    ? (value as Section)
    : null;
}

function locationLabel(value: unknown, path: string): string {
  const location = record(value);
  const parts = [path];
  const page = location.page_number ?? location.page_index;
  const start = location.start_seconds ?? location.start_time_seconds;
  const end = location.end_seconds ?? location.end_time_seconds;
  const ordinal = location.ordinal;
  const startOffset = location.start_offset;
  const endOffset = location.end_offset;
  if (typeof page === 'number') parts.push(`page ${page}`);
  if (typeof start === 'number') {
    parts.push(
      typeof end === 'number' ? `${start.toFixed(1)}–${end.toFixed(1)}s` : `${start.toFixed(1)}s`,
    );
  }
  if (typeof ordinal === 'number') parts.push(`item ${ordinal}`);
  if (typeof startOffset === 'number' && typeof endOffset === 'number') {
    parts.push(`chars ${startOffset}–${endOffset}`);
  }
  return parts.join(' · ');
}

function sourceAssetDocument(value: unknown, label: string): SourceDocument {
  const evidence = record(value);
  const relativePath = text(evidence.relative_path, 'unknown-source');
  return {
    label,
    relativePath,
    sourcePackageId: text(evidence.source_package_id, 'unknown-package'),
    digest: text(evidence.sha256 ?? evidence.source_sha256, 'digest-unavailable'),
    location: locationLabel(evidence.source_location, relativePath),
    excerpt: null,
    evidenceKind: text(evidence.evidence_kind ?? evidence.kind, 'source_evidence'),
    note: text(evidence.note ?? evidence.value, 'Source-bound evidence from the review artifact.'),
  };
}

function clusterDocument(value: unknown, label: string): SourceDocument {
  const evidence = record(value);
  const relativePath = text(evidence.source_relative_path, 'unknown-source');
  return {
    label,
    relativePath,
    sourcePackageId: text(evidence.source_package_id, 'unknown-package'),
    digest: text(evidence.source_sha256, 'digest-unavailable'),
    location: locationLabel(evidence.source_location, relativePath),
    excerpt: null,
    evidenceKind: 'question_source_location',
    note: 'This candidate artifact preserves feature digests; open the bound source location for raw content.',
  };
}

function featureReason(value: unknown): FeatureReason {
  const reason = record(value);
  return {
    kind: text(reason.kind, 'evidence'),
    leftAvailability: text(reason.left_availability, 'unknown'),
    rightAvailability: text(reason.right_availability, 'unknown'),
    supportsMembership: boolean(reason.supports_membership),
    reason: text(reason.reason, 'No human-readable reason was included.'),
  };
}

function examItem(value: unknown): ReviewItem | null {
  const candidate = record(value);
  const id = text(candidate.candidate_id);
  if (!id) return null;
  return {
    id,
    queue: 'exam',
    section: null,
    status: text(candidate.status, 'review_required'),
    confidence: null,
    similarity: null,
    documents: array(candidate.asset_evidence).map((item, index) =>
      sourceAssetDocument(item, index === 0 ? 'Source asset' : `Source asset ${index + 1}`),
    ),
    reasons: [],
    context: {
      derivation: text(candidate.derivation_version, 'unknown'),
      'source package': text(candidate.source_package_id, 'unknown'),
    },
  };
}

function duplicateItem(value: unknown): ReviewItem | null {
  const candidate = record(value);
  const id = text(candidate.candidate_id);
  if (!id) return null;
  return {
    id,
    queue: 'duplicate',
    section: null,
    status: text(candidate.status, 'review_required'),
    confidence: null,
    similarity: text(candidate.candidate_kind) === 'exact_bytes' ? 1 : null,
    documents: array(candidate.member_evidence).map((item, index) =>
      sourceAssetDocument(item, index === 0 ? 'Candidate primary' : `Possible copy ${index}`),
    ),
    reasons: [],
    context: {
      kind: text(candidate.candidate_kind, 'unknown'),
      derivation: text(candidate.derivation_version, 'unknown'),
    },
  };
}

function assignmentItem(value: unknown): ReviewItem | null {
  const result = record(value);
  const relativePath = text(result.relative_path);
  const assignmentStatus = text(result.assignment_status);
  if (!relativePath || assignmentStatus === 'proposed') return null;
  const evidence = array(result.evidence);
  const source = sourceAssetDocument(
    {
      ...result,
      evidence_kind: evidence.length ? record(evidence[0]).kind : 'discovery_evidence',
      note: evidence.length ? record(evidence[0]).value : 'No evidence note was included.',
    },
    'Discovery result',
  );
  source.excerpt = text(result.coarse_text_excerpt) || null;
  return {
    id: `assignment:${relativePath}`,
    queue: 'assignment',
    section: section(result.assigned_section),
    status: assignmentStatus || 'unassigned',
    confidence: text(result.assignment_confidence) || null,
    similarity: null,
    documents: [source],
    reasons: evidence.map((item) => {
      const entry = record(item);
      return {
        kind: text(entry.kind, 'discovery_evidence'),
        leftAvailability: 'available',
        rightAvailability: 'not_applicable',
        supportsMembership: false,
        reason: text(entry.value, 'Review the source-bound discovery evidence.'),
      };
    }),
    context: {
      media: text(result.media_type, 'unknown'),
      status: assignmentStatus || 'unassigned',
      'discovery run': text(result.run_id, 'unknown'),
    },
  };
}

function clusterItem(value: unknown): ReviewItem | null {
  const candidate = record(value);
  const id = text(candidate.candidate_id);
  if (!id) return null;
  const documents = [candidate.left, candidate.right, ...array(candidate.additional_members)].map(
    (item, index) => clusterDocument(item, `Occurrence ${String.fromCharCode(65 + index)}`),
  );
  const scope = record(candidate.scope);
  return {
    id,
    queue: 'cluster',
    section: section(candidate.section),
    status: text(candidate.status, 'review_required'),
    confidence: text(candidate.confidence) || null,
    similarity: number(candidate.similarity_score, Number.NaN),
    documents,
    reasons: array(candidate.feature_reasons).map(featureReason),
    context: {
      'clustering version': text(candidate.clustering_version, 'unknown'),
      threshold: String(number(candidate.similarity_threshold)),
      scope: text(scope.kind, 'unknown'),
    },
  };
}

function coverageEntry(value: unknown): SectionCoverage | null {
  const entry = record(value);
  const entrySection = section(entry.section);
  if (!entrySection) return null;
  return {
    section: entrySection,
    denominator: number(entry.denominator),
    unresolved: number(entry.unresolved_occurrence_count),
    plannedCount: number(entry.planned_occurrence_count),
    plannedCoverage: number(entry.planned_coverage),
    publicationReadyCoverage: number(entry.publication_ready_coverage),
    requiredCoverage: number(entry.required_coverage, 0.8),
    blockerCodes: array(entry.blocker_codes)
      .map((code) => text(code))
      .filter(Boolean),
  };
}

function emptyCoverage(): SectionCoverage[] {
  return sections.map((entrySection) => ({
    section: entrySection,
    denominator: 0,
    unresolved: 0,
    plannedCount: 0,
    plannedCoverage: 0,
    publicationReadyCoverage: 0,
    requiredCoverage: 0.8,
    blockerCodes: ['coverage_artifact_not_loaded'],
  }));
}

export function buildReviewBundle(inputs: ArtifactInput[]): ReviewBundle {
  const queues: ReviewBundle['queues'] = {
    exam: [],
    duplicate: [],
    assignment: [],
    cluster: [],
  };
  const snapshotIds = new Set<string>();
  let sourceLabel = '本地 Slice 3 artifacts';
  let clusteringVersion = 'not-loaded';
  let scope = 'not-loaded';
  let coverage = emptyCoverage();
  let unassignedCount = 0;
  let upstreamBlockerCount = 0;
  let supportedArtifacts = 0;

  for (const input of inputs) {
    const payload = record(input.payload);
    const snapshotId = text(payload.snapshot_id);
    if (snapshotId) snapshotIds.add(snapshotId);

    const candidateSet = record(payload.candidate_set);
    if (Array.isArray(candidateSet.exam_occurrence_candidates)) {
      queues.exam.push(
        ...candidateSet.exam_occurrence_candidates
          .map(examItem)
          .filter((item): item is ReviewItem => item !== null),
      );
      queues.duplicate.push(
        ...array(candidateSet.raw_duplicate_candidates)
          .map(duplicateItem)
          .filter((item): item is ReviewItem => item !== null),
      );
      supportedArtifacts += 1;
    } else if (Array.isArray(candidateSet.candidates)) {
      queues.cluster.push(
        ...candidateSet.candidates
          .map(clusterItem)
          .filter((item): item is ReviewItem => item !== null),
      );
      clusteringVersion = text(candidateSet.clustering_version, clusteringVersion);
      upstreamBlockerCount = number(candidateSet.upstream_blocker_count);
      supportedArtifacts += 1;
    }

    const discoveryRun = record(payload.discovery_run);
    if (Array.isArray(discoveryRun.results)) {
      queues.assignment.push(
        ...discoveryRun.results
          .map(assignmentItem)
          .filter((item): item is ReviewItem => item !== null),
      );
      unassignedCount = queues.assignment.length;
      supportedArtifacts += 1;
    }

    const report = record(payload.coverage_report);
    if (Array.isArray(report.sections)) {
      const loadedCoverage = report.sections
        .map(coverageEntry)
        .filter((item): item is SectionCoverage => item !== null);
      if (loadedCoverage.length === sections.length) coverage = loadedCoverage;
      clusteringVersion = text(report.clustering_version, clusteringVersion);
      scope = text(record(report.scope).kind, scope);
      unassignedCount = number(report.unassigned_occurrence_count, unassignedCount);
      upstreamBlockerCount = number(report.upstream_blocker_count, upstreamBlockerCount);
      supportedArtifacts += 1;
    }

    if (input.name) sourceLabel = `本地 artifacts · ${inputs.length} files`;
  }

  if (supportedArtifacts === 0) {
    throw new Error(
      '没有识别到 Slice 3 candidate_manifest、discovery_manifest 或 coverage_report。',
    );
  }
  if (snapshotIds.size > 1) {
    throw new Error('所选 artifacts 属于不同 Corpus Snapshot，已拒绝混合审阅。');
  }

  return {
    schemaVersion: 'toeflex.corpus-review-bundle.v1',
    sourceLabel,
    snapshotId: [...snapshotIds][0] ?? 'snapshot-not-loaded',
    clusteringVersion,
    scope,
    queues,
    coverage,
    unassignedCount,
    upstreamBlockerCount,
  };
}

export async function readArtifactFiles(files: File[]): Promise<ReviewBundle> {
  const inputs = await Promise.all(
    files.map(async (file) => {
      try {
        return { name: file.name, payload: JSON.parse(await file.text()) as unknown };
      } catch {
        throw new Error(`${file.name} 不是有效的 JSON artifact。`);
      }
    }),
  );
  return buildReviewBundle(inputs);
}

export function buildDraftExport(bundle: ReviewBundle, drafts: DecisionDraft[]) {
  const saved = drafts
    .filter((draft) => draft.decision !== null && draft.occurredAt !== null)
    .slice()
    .sort((left, right) => left.itemId.localeCompare(right.itemId));
  return {
    artifact_schema_version: 'toeflex.local-review-draft.v1',
    draft_only: true,
    human_review_required: true,
    message:
      'Local human-review drafts only. Validate and ingest through an audited server-side workflow; this file does not approve or publish content.',
    published: false,
    snapshot_id: bundle.snapshotId,
    clustering_version: bundle.clusteringVersion,
    source_bundle_schema_version: bundle.schemaVersion,
    decisions: saved.map((draft) => ({
      candidate_id: draft.itemId,
      subject_type: `${draft.queue}_review`,
      decision: draft.decision,
      reviewer_user_id: draft.reviewerUserId,
      occurred_at: draft.occurredAt,
      reason: draft.reason,
      evidence: draft.evidence.map((item) => ({
        relative_path: item.relativePath,
        source_package_id: item.sourcePackageId,
        sha256: item.digest,
        location: item.location,
        evidence_kind: item.evidenceKind,
      })),
    })),
  };
}
