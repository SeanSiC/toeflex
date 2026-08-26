import type { ReviewBundle, ReviewItem, SectionCoverage } from './types';

const digest = (suffix: string) => `${suffix.padEnd(64, '0')}`;

const examItems: ReviewItem[] = [
  {
    id: 'exam-candidate-001',
    queue: 'exam',
    section: null,
    status: 'review_required',
    confidence: null,
    similarity: null,
    documents: [
      {
        label: 'Source asset',
        relativePath: 'synthetic/practice-set-07/complete-test.pdf',
        sourcePackageId: 'synthetic-package-07',
        digest: digest('a7'),
        location: 'complete-test.pdf · pages 1–42',
        excerpt:
          'Complete practice test containing Reading, Listening, Speaking, and Writing sections.',
        evidenceKind: 'package_structure',
        note: 'A complete section sequence suggests one independent examination sitting.',
      },
    ],
    reasons: [],
    context: { derivation: 'occurrence-v1', 'source assets': '1' },
  },
  {
    id: 'exam-candidate-002',
    queue: 'exam',
    section: null,
    status: 'review_required',
    confidence: null,
    similarity: null,
    documents: [
      {
        label: 'Source asset',
        relativePath: 'synthetic/test-form-b/booklet.pdf',
        sourcePackageId: 'synthetic-package-b',
        digest: digest('b2'),
        location: 'booklet.pdf · pages 1–38',
        excerpt: 'Practice form B. Timing and section order are listed on the cover page.',
        evidenceKind: 'package_structure',
        note: 'The source package contains a distinct cover and independent timing metadata.',
      },
    ],
    reasons: [],
    context: { derivation: 'occurrence-v1', 'source assets': '1' },
  },
];

const duplicateItems: ReviewItem[] = [
  {
    id: 'duplicate-candidate-001',
    queue: 'duplicate',
    section: null,
    status: 'review_required',
    confidence: 'high',
    similarity: 1,
    documents: [
      {
        label: 'Candidate primary',
        relativePath: 'synthetic/practice-set-07/reading.pdf',
        sourcePackageId: 'synthetic-package-07',
        digest: digest('c3'),
        location: 'reading.pdf',
        excerpt: 'Reading section extracted from the complete practice test.',
        evidenceKind: 'exact_bytes',
        note: 'Exact SHA-256 match.',
      },
      {
        label: 'Possible copy',
        relativePath: 'synthetic/copies/practice-set-07-reading.pdf',
        sourcePackageId: 'synthetic-package-copy',
        digest: digest('c3'),
        location: 'practice-set-07-reading.pdf',
        excerpt: 'Reading section extracted from the complete practice test.',
        evidenceKind: 'exact_bytes',
        note: 'Exact SHA-256 match; preserve both Source Assets.',
      },
    ],
    reasons: [
      {
        kind: 'Source digest',
        leftAvailability: 'available',
        rightAvailability: 'available',
        supportsMembership: true,
        reason: 'The immutable source digests are identical.',
      },
    ],
    context: { kind: 'exact_bytes', derivation: 'occurrence-v1' },
  },
];

const assignmentItems: ReviewItem[] = [
  {
    id: 'assignment-synthetic-001',
    queue: 'assignment',
    section: null,
    status: 'unassigned',
    confidence: null,
    similarity: null,
    documents: [
      {
        label: 'Discovery result',
        relativePath: 'synthetic/audio/task-01.m4a',
        sourcePackageId: 'synthetic-audio-package',
        digest: digest('d4'),
        location: 'task-01.m4a · 00:00–03:12',
        excerpt:
          'Listen to a conversation between a student and a university employee, then answer the questions.',
        evidenceKind: 'coarse_text',
        note: 'Speech text is available, but the filename carries no reliable section marker.',
      },
    ],
    reasons: [
      {
        kind: 'Speech text',
        leftAvailability: 'available',
        rightAvailability: 'not_applicable',
        supportsMembership: false,
        reason:
          'Human review must determine whether this is Listening or Speaking source material.',
      },
    ],
    context: { media: 'audio/mp4', status: 'unassigned' },
  },
  {
    id: 'assignment-synthetic-002',
    queue: 'assignment',
    section: null,
    status: 'conflicting',
    confidence: null,
    similarity: null,
    documents: [
      {
        label: 'Discovery result',
        relativePath: 'synthetic/mixed/task-card.pdf',
        sourcePackageId: 'synthetic-mixed-package',
        digest: digest('e5'),
        location: 'task-card.pdf · page 2',
        excerpt:
          'Read the passage, listen to the lecture, and explain how the professor challenges the theory.',
        evidenceKind: 'section_keyword',
        note: 'Both reading and speaking cues are present in the same task card.',
      },
    ],
    reasons: [
      {
        kind: 'Section cues',
        leftAvailability: 'available',
        rightAvailability: 'not_applicable',
        supportsMembership: false,
        reason:
          'Conflicting section cues require a reviewer to use task intent, not filename guessing.',
      },
    ],
    context: { media: 'application/pdf', status: 'conflicting' },
  },
];

const clusterItems: ReviewItem[] = [
  {
    id: 'cluster-candidate-0012',
    queue: 'cluster',
    section: 'reading',
    status: 'review_required',
    confidence: 'high',
    similarity: 0.91,
    documents: [
      {
        label: 'Occurrence A',
        relativePath: 'synthetic/practice-set-07/reading.pdf',
        sourcePackageId: 'synthetic-package-07',
        digest: digest('f6'),
        location: 'reading.pdf · page 14 · question 3',
        excerpt:
          'According to paragraph 3, what is the main reason the early settlement was abandoned?\n\nA. The soil became too saline for farming.\nB. The nearby river changed its course.\nC. Conflicts with neighboring groups increased.\nD. A prolonged drought reduced water supply.',
        evidenceKind: 'question_source_location',
        note: 'Original source occurrence retained independently.',
      },
      {
        label: 'Occurrence B',
        relativePath: 'synthetic/test-form-b/reading.pdf',
        sourcePackageId: 'synthetic-package-b',
        digest: digest('09'),
        location: 'reading.pdf · page 22 · question 7',
        excerpt:
          'According to paragraph 3, what is the main reason the early settlement was abandoned?\n\nA. The soil became too saline for farming.\nB. The nearby river changed its course.\nC. Conflicts with neighboring groups increased.\nD. A prolonged drought reduced water supply.',
        evidenceKind: 'question_source_location',
        note: 'Original source occurrence retained independently.',
      },
    ],
    reasons: [
      {
        kind: 'Stimulus',
        leftAvailability: 'available',
        rightAvailability: 'available',
        supportsMembership: true,
        reason: 'Passage topic and key facts align; both cite paragraph 3.',
      },
      {
        kind: 'Question',
        leftAvailability: 'available',
        rightAvailability: 'available',
        supportsMembership: true,
        reason: 'Question wording is materially identical.',
      },
      {
        kind: 'Response',
        leftAvailability: 'available',
        rightAvailability: 'available',
        supportsMembership: true,
        reason: 'All four response options match in the same order.',
      },
      {
        kind: 'Answer',
        leftAvailability: 'available',
        rightAvailability: 'available',
        supportsMembership: true,
        reason: 'Both answer sources identify option B.',
      },
    ],
    context: {
      'clustering version': 'cluster-v0.7.3',
      threshold: '0.85',
      scope: 'public',
    },
  },
];

const coverage: SectionCoverage[] = [
  ['reading', 1200, 186],
  ['listening', 1100, 242],
  ['speaking', 600, 138],
  ['writing', 600, 96],
].map(([section, denominator, unresolved]) => ({
  section: section as SectionCoverage['section'],
  denominator: denominator as number,
  unresolved: unresolved as number,
  plannedCount: Math.round((denominator as number) * 0.48),
  plannedCoverage: 0.48,
  publicationReadyCoverage: 0,
  requiredCoverage: 0.8,
  blockerCodes: ['synthetic_demo_only'],
}));

export const syntheticReviewBundle: ReviewBundle = {
  schemaVersion: 'toeflex.corpus-review-bundle.v1',
  sourceLabel: '合成演示数据',
  snapshotId: digest('demo'),
  clusteringVersion: 'cluster-v0.7.3',
  scope: 'public · synthetic',
  queues: {
    exam: examItems,
    duplicate: duplicateItems,
    assignment: assignmentItems,
    cluster: clusterItems,
  },
  coverage,
  unassignedCount: assignmentItems.length,
  upstreamBlockerCount: examItems.length + duplicateItems.length,
};
