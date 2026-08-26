import { describe, expect, it } from 'vitest';
import { buildDraftExport, buildReviewBundle } from './artifacts';
import type { DecisionDraft } from './types';

describe('buildReviewBundle', () => {
  it('normalizes occurrence candidates without changing source evidence', () => {
    const bundle = buildReviewBundle([
      {
        name: 'candidate_manifest.json',
        payload: {
          snapshot_id: 'a'.repeat(64),
          candidate_set: {
            exam_occurrence_candidates: [
              {
                candidate_id: 'exam-1',
                status: 'review_required',
                derivation_version: 'occurrence-v1',
                source_package_id: 'package-1',
                asset_evidence: [
                  {
                    relative_path: 'synthetic/test.pdf',
                    source_package_id: 'package-1',
                    sha256: 'b'.repeat(64),
                    evidence_kind: 'package_structure',
                    note: 'one exam',
                  },
                ],
              },
            ],
            raw_duplicate_candidates: [],
          },
        },
      },
    ]);

    expect(bundle.snapshotId).toBe('a'.repeat(64));
    expect(bundle.queues.exam).toHaveLength(1);
    expect(bundle.queues.exam[0]?.documents[0]?.relativePath).toBe('synthetic/test.pdf');
    expect(bundle.queues.exam[0]?.documents[0]?.digest).toBe('b'.repeat(64));
  });

  it('rejects artifacts from different snapshots', () => {
    expect(() =>
      buildReviewBundle([
        {
          name: 'candidate_manifest.json',
          payload: {
            snapshot_id: 'a'.repeat(64),
            candidate_set: { exam_occurrence_candidates: [], raw_duplicate_candidates: [] },
          },
        },
        {
          name: 'coverage_report.json',
          payload: {
            snapshot_id: 'b'.repeat(64),
            coverage_report: { sections: [] },
          },
        },
      ]),
    ).toThrow(/不同 Corpus Snapshot/);
  });

  it('retains exact human-readable cluster source ranges', () => {
    const evidence = (path: string, ordinal: number, start: number, end: number) => ({
      occurrence_id: `occurrence-${ordinal}`,
      source_relative_path: path,
      source_package_id: 'package-1',
      source_sha256: 'c'.repeat(64),
      source_location: {
        relative_path: path,
        ordinal,
        start_offset: start,
        end_offset: end,
      },
    });
    const bundle = buildReviewBundle([
      {
        name: 'candidate_manifest.json',
        payload: {
          snapshot_id: 'a'.repeat(64),
          candidate_set: {
            clustering_version: 'cluster-v1',
            upstream_blocker_count: 0,
            candidates: [
              {
                candidate_id: 'cluster-1',
                status: 'review_required',
                section: 'reading',
                left: evidence('reading.pdf', 3, 120, 180),
                right: evidence('reading.pdf', 7, 420, 500),
                additional_members: [],
                feature_reasons: [],
                scope: { kind: 'public' },
              },
            ],
          },
        },
      },
    ]);

    expect(bundle.queues.cluster[0]?.documents[0]?.location).toBe(
      'reading.pdf · item 3 · chars 120–180',
    );
  });
});

describe('buildDraftExport', () => {
  it('exports only saved drafts and never claims publication', () => {
    const bundle = buildReviewBundle([
      {
        name: 'candidate_manifest.json',
        payload: {
          snapshot_id: 'a'.repeat(64),
          candidate_set: { exam_occurrence_candidates: [], raw_duplicate_candidates: [] },
        },
      },
    ]);
    const drafts: DecisionDraft[] = [
      {
        itemId: 'exam-1',
        queue: 'exam',
        decision: 'accept',
        reason: 'Evidence reviewed by a human.',
        reviewerUserId: 'reviewer-1',
        occurredAt: '2026-08-25T00:00:00.000Z',
        evidence: [],
      },
      {
        itemId: 'exam-2',
        queue: 'exam',
        decision: null,
        reason: '',
        reviewerUserId: 'reviewer-1',
        occurredAt: null,
        evidence: [],
      },
    ];

    const exported = buildDraftExport(bundle, drafts);
    expect(exported.published).toBe(false);
    expect(exported.draft_only).toBe(true);
    expect(exported.decisions).toHaveLength(1);
  });
});
