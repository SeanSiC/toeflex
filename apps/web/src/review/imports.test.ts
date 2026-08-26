import { describe, expect, it } from 'vitest';
import { buildDraftExport } from './artifacts';
import {
  buildIdempotencyKey,
  buildReviewImportRequest,
  normalizeReviewImportError,
  normalizeReviewImportResult,
} from './imports';
import { syntheticReviewBundle } from './fixtures';

describe('review import helpers', () => {
  it('builds deterministic idempotency and trace headers for an exact payload', () => {
    const payload = buildDraftExport(syntheticReviewBundle, []);
    const reorderedPayload = Object.fromEntries(
      Object.entries(payload).reverse(),
    ) as typeof payload;
    const first = buildReviewImportRequest({
      payload,
      reviewerUserId: ' reviewer-1 ',
      traceId: ' trace-attempt-1 ',
      apiBaseUrl: 'https://api.example.test/',
    });
    const second = buildReviewImportRequest({
      payload: reorderedPayload,
      reviewerUserId: 'reviewer-1',
      traceId: 'trace-attempt-1',
      apiBaseUrl: 'https://api.example.test',
    });

    expect(first.url).toBe('https://api.example.test/api/corpus-intelligence/review-imports');
    expect(first.headers).toEqual({
      'Content-Type': 'application/json',
      'X-TOEFLex-Reviewer-User-Id': 'reviewer-1',
      'X-TOEFLex-Trace-Id': 'trace-attempt-1',
      'Idempotency-Key': first.idempotencyKey,
    });
    expect(first.idempotencyKey).toBe(second.idempotencyKey);
    expect(first.traceId).toBe(second.traceId);
    expect(buildIdempotencyKey(payload)).toBe(first.idempotencyKey);
  });

  it('normalizes the server result while preserving Gate S3 artifact paths', () => {
    const result = normalizeReviewImportResult({
      artifact_schema_version: 'toeflex.review-import-result.v1',
      import_id: 'import-123',
      snapshot_id: 'snapshot-123',
      status: 'gate_passed',
      imported_decision_count: 3,
      replayed_decision_count: 1,
      gate: {
        status: 'passed',
        output_root: '.local/gates/run-123',
        review_bundle_root: '.local/gates/run-123/review_bundle',
        exit_code: 0,
      },
    });

    expect(result.status).toBe('gate_passed');
    expect(result.imported_decision_count).toBe(3);
    expect(result.replayed_decision_count).toBe(1);
    expect(result.gate.output_root).toBe('.local/gates/run-123');
    expect(result.gate.review_bundle_root).toBe('.local/gates/run-123/review_bundle');
  });

  it('normalizes FastAPI object and string errors as retryable failures', () => {
    expect(
      normalizeReviewImportError(
        { detail: { code: 'snapshot_mismatch', message: 'Snapshot does not match.' } },
        409,
      ),
    ).toEqual({
      code: 'snapshot_mismatch',
      message: 'Snapshot does not match.',
      status: 409,
      retryable: true,
    });
    expect(normalizeReviewImportError({ detail: 'Import rejected.' }, 422)).toEqual({
      code: 'review_import_failed',
      message: 'Import rejected.',
      status: 422,
      retryable: true,
    });
  });
});
