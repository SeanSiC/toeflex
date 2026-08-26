export type QueueKey = 'exam' | 'duplicate' | 'assignment' | 'cluster' | 'coverage';

export type Section = 'reading' | 'listening' | 'speaking' | 'writing';

export type DraftDecisionValue = 'accept' | 'reject' | 'ambiguous' | Section;

export interface SourceDocument {
  label: string;
  relativePath: string;
  sourcePackageId: string;
  digest: string;
  location: string;
  excerpt: string | null;
  evidenceKind: string;
  note: string;
}

export interface FeatureReason {
  kind: string;
  leftAvailability: string;
  rightAvailability: string;
  supportsMembership: boolean;
  reason: string;
}

export interface ReviewItem {
  id: string;
  queue: Exclude<QueueKey, 'coverage'>;
  section: Section | null;
  status: string;
  confidence: string | null;
  similarity: number | null;
  documents: SourceDocument[];
  reasons: FeatureReason[];
  context: Record<string, string>;
}

export interface SectionCoverage {
  section: Section;
  denominator: number;
  unresolved: number;
  plannedCount: number;
  plannedCoverage: number;
  publicationReadyCoverage: number;
  requiredCoverage: number;
  blockerCodes: string[];
}

export interface ReviewBundle {
  schemaVersion: 'toeflex.corpus-review-bundle.v1';
  sourceLabel: string;
  snapshotId: string;
  clusteringVersion: string;
  scope: string;
  queues: Record<Exclude<QueueKey, 'coverage'>, ReviewItem[]>;
  coverage: SectionCoverage[];
  unassignedCount: number;
  upstreamBlockerCount: number;
}

export interface DecisionDraft {
  itemId: string;
  queue: Exclude<QueueKey, 'coverage'>;
  decision: DraftDecisionValue | null;
  reason: string;
  reviewerUserId: string;
  occurredAt: string | null;
  evidence: SourceDocument[];
}

export interface ArtifactInput {
  name: string;
  payload: unknown;
}
