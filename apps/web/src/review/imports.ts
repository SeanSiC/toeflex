import type { buildDraftExport } from './artifacts';

export type DraftExportPayload = ReturnType<typeof buildDraftExport>;

export const reviewImportArtifactSchema = 'toeflex.review-import-result.v1';
export const reviewImportPath = '/api/corpus-intelligence/review-imports';

export type ReviewImportStatus = 'gate_passed' | 'review_required' | 'gate_failed';

export interface ReviewImportGateResult {
  status: string;
  output_root: string;
  review_bundle_root: string;
  exit_code: number | null;
}

export interface ReviewImportResult {
  artifact_schema_version: typeof reviewImportArtifactSchema;
  import_id: string;
  snapshot_id: string;
  status: ReviewImportStatus;
  imported_decision_count: number;
  replayed_decision_count: number;
  gate: ReviewImportGateResult;
}

export interface ReviewImportRequest {
  url: string;
  body: DraftExportPayload;
  headers: Readonly<Record<string, string>>;
  idempotencyKey: string;
  traceId: string;
}

export interface BuildReviewImportRequestOptions {
  payload: DraftExportPayload;
  reviewerUserId: string;
  traceId: string;
  apiBaseUrl?: string;
}

export interface NormalizedReviewImportError {
  code: string;
  message: string;
  status: number | null;
  retryable: true;
}

/**
 * Errors from an explicit import attempt remain typed so the UI can show a
 * useful message without losing the fact that the local draft is retryable.
 */
export class ReviewImportClientError extends Error {
  readonly code: string;
  readonly status: number | null;
  readonly retryable = true;

  constructor(error: NormalizedReviewImportError) {
    super(error.message);
    this.name = 'ReviewImportClientError';
    this.code = error.code;
    this.status = error.status;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function nonNegativeInteger(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

function canonicalize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonicalize);
  if (!isRecord(value)) return value;
  return Object.keys(value)
    .sort()
    .reduce<Record<string, unknown>>((result, key) => {
      result[key] = canonicalize(value[key]);
      return result;
    }, {});
}

/** Serialize JSON-like values with stable object-key ordering. */
export function stableJson(value: unknown): string {
  const serialized = JSON.stringify(canonicalize(value));
  return serialized ?? 'null';
}

function hash64(value: string, seed: bigint): string {
  let hash = seed;
  const prime = 1099511628211n;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= BigInt(value.charCodeAt(index));
    hash = BigInt.asUintN(64, hash * prime);
  }
  return hash.toString(16).padStart(16, '0');
}

/**
 * Build an opaque, deterministic idempotency key from the exact JSON payload.
 * The payload is canonicalized first so equivalent object-key ordering does
 * not create a new import operation. The key is not an authorization token.
 */
export function buildIdempotencyKey(payload: unknown): string {
  const canonicalPayload = stableJson(payload);
  return `toeflex-review-v1-${hash64(canonicalPayload, 14695981039346656037n)}${hash64(canonicalPayload, 1099511628211n)}`;
}

export function createTraceId(): string {
  const randomUuid = globalThis.crypto?.randomUUID;
  if (randomUuid) return randomUuid.call(globalThis.crypto);
  return `trace-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

function configuredApiBaseUrl(): string {
  return import.meta.env.VITE_TOEFLEX_API_BASE_URL ?? '';
}

function endpointFor(apiBaseUrl: string): string {
  const base = apiBaseUrl.trim().replace(/\/+$/, '');
  return `${base}${reviewImportPath}`;
}

export function buildReviewImportRequest({
  payload,
  reviewerUserId,
  traceId,
  apiBaseUrl = configuredApiBaseUrl(),
}: BuildReviewImportRequestOptions): ReviewImportRequest {
  const reviewer = reviewerUserId.trim();
  const trace = traceId.trim();
  if (!reviewer) throw new Error('Reviewer user ID is required before submitting a draft.');
  if (!trace) throw new Error('A trace ID is required for an import attempt.');

  const idempotencyKey = buildIdempotencyKey(payload);
  return {
    url: endpointFor(apiBaseUrl),
    body: payload,
    headers: {
      'Content-Type': 'application/json',
      'X-TOEFLex-Reviewer-User-Id': reviewer,
      'X-TOEFLex-Trace-Id': trace,
      'Idempotency-Key': idempotencyKey,
    },
    idempotencyKey,
    traceId: trace,
  };
}

function normalizedStatus(value: unknown): ReviewImportStatus | null {
  return value === 'gate_passed' || value === 'review_required' || value === 'gate_failed'
    ? value
    : null;
}

/** Validate and normalize the server's review-import result envelope. */
export function normalizeReviewImportResult(value: unknown): ReviewImportResult {
  if (!isRecord(value)) {
    throw new Error('服务端返回的审阅导入结果不是 JSON 对象。');
  }
  if (value.artifact_schema_version !== reviewImportArtifactSchema) {
    throw new Error('服务端返回的审阅导入结果版本不受支持。');
  }
  const importId = text(value.import_id);
  const snapshotId = text(value.snapshot_id);
  const status = normalizedStatus(value.status);
  const importedCount = nonNegativeInteger(value.imported_decision_count);
  const replayedCount = nonNegativeInteger(value.replayed_decision_count);
  const gate = isRecord(value.gate) ? value.gate : null;
  const gateStatus = gate ? text(gate.status) : '';
  const outputRoot = gate ? text(gate.output_root) : '';
  const reviewBundleRoot = gate ? text(gate.review_bundle_root) : '';
  const rawExitCode = gate?.exit_code;
  const exitCode = rawExitCode === null ? null : nonNegativeInteger(rawExitCode);

  if (!importId || !snapshotId || !status) {
    throw new Error('服务端返回的审阅导入结果缺少 import、snapshot 或 status。');
  }
  if (importedCount === null || replayedCount === null) {
    throw new Error('服务端返回的审阅决定计数无效。');
  }
  if (
    !gate ||
    !gateStatus ||
    !outputRoot ||
    !reviewBundleRoot ||
    (exitCode === null && rawExitCode !== null)
  ) {
    throw new Error('服务端返回的 Gate S3 结果不完整。');
  }

  return {
    artifact_schema_version: reviewImportArtifactSchema,
    import_id: importId,
    snapshot_id: snapshotId,
    status,
    imported_decision_count: importedCount,
    replayed_decision_count: replayedCount,
    gate: {
      status: gateStatus,
      output_root: outputRoot,
      review_bundle_root: reviewBundleRoot,
      exit_code: exitCode,
    },
  };
}

/** Normalize FastAPI envelopes, network errors, and malformed responses. */
export function normalizeReviewImportError(
  value: unknown,
  status: number | null = null,
): NormalizedReviewImportError {
  if (value instanceof ReviewImportClientError) {
    return {
      code: value.code,
      message: value.message,
      status: value.status,
      retryable: true,
    };
  }

  const envelope = isRecord(value) ? value : null;
  const detail = envelope?.detail;
  const detailRecord = isRecord(detail) ? detail : null;
  const code = text(detailRecord?.code ?? envelope?.code) || 'review_import_failed';
  const message =
    text(detailRecord?.message) ||
    text(typeof detail === 'string' ? detail : '') ||
    text(envelope?.message) ||
    (value instanceof Error ? value.message.trim() : '') ||
    (status === null ? '审阅导入请求失败。' : `审阅导入请求失败（HTTP ${status}）。`);

  return { code, message, status, retryable: true };
}

async function responsePayload(response: Response): Promise<unknown> {
  try {
    return (await response.json()) as unknown;
  } catch {
    return null;
  }
}

export async function submitReviewImport(
  request: ReviewImportRequest,
  fetcher: typeof fetch = fetch,
): Promise<ReviewImportResult> {
  let response: Response;
  try {
    response = await fetcher(request.url, {
      method: 'POST',
      headers: request.headers,
      body: JSON.stringify(request.body),
    });
  } catch (error) {
    throw new ReviewImportClientError(normalizeReviewImportError(error));
  }

  const payload = await responsePayload(response);
  if (!response.ok) {
    throw new ReviewImportClientError(normalizeReviewImportError(payload, response.status));
  }

  try {
    return normalizeReviewImportResult(payload);
  } catch (error) {
    throw new ReviewImportClientError(normalizeReviewImportError(error, response.status));
  }
}
