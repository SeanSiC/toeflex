import { useEffect, useMemo, useRef, useState } from 'react';
import { buildDraftExport, readArtifactFiles } from './review/artifacts';
import {
  buildIdempotencyKey,
  buildReviewImportRequest,
  createTraceId,
  normalizeReviewImportError,
  submitReviewImport,
} from './review/imports';
import type { ReviewImportResult } from './review/imports';
import {
  AppHeader,
  CandidateHeader,
  ContextRail,
  CoverageFooter,
  CoverageOverview,
  DecisionBar,
  EmptyQueue,
  EvidenceComparison,
  QueueNavigation,
  queueOrder,
} from './review/components';
import { syntheticReviewBundle } from './review/fixtures';
import type {
  DecisionDraft,
  DraftDecisionValue,
  QueueKey,
  ReviewBundle,
  ReviewItem,
} from './review/types';
import './styles.css';

function firstNonEmptyQueue(bundle: ReviewBundle): QueueKey {
  return (
    queueOrder.find((queue) => queue === 'coverage' || bundle.queues[queue].length > 0) ??
    'coverage'
  );
}

function freshDraft(item: ReviewItem, reviewerUserId: string): DecisionDraft {
  return {
    itemId: item.id,
    queue: item.queue,
    decision: null,
    reason: '',
    reviewerUserId,
    occurredAt: null,
    evidence: item.documents,
  };
}

interface SubmissionAttempt {
  payloadKey: string;
  traceId: string;
}

interface SubmissionResult {
  payloadKey: string;
  result: ReviewImportResult;
}

export function App() {
  const [bundle, setBundle] = useState(syntheticReviewBundle);
  const [activeQueue, setActiveQueue] = useState<QueueKey>('cluster');
  const [positions, setPositions] = useState<Partial<Record<QueueKey, number>>>({});
  const [drafts, setDrafts] = useState<Record<string, DecisionDraft>>({});
  const [reviewerUserId, setReviewerUserId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('已载入合成演示数据；可选择本地 Slice 3 artifacts。');
  const [exportHref, setExportHref] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submissionError, setSubmissionError] = useState('');
  const [submissionAttempt, setSubmissionAttempt] = useState<SubmissionAttempt | null>(null);
  const [submissionResult, setSubmissionResult] = useState<SubmissionResult | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const activeItems = activeQueue === 'coverage' ? [] : bundle.queues[activeQueue];
  const activePosition = Math.min(positions[activeQueue] ?? 0, Math.max(0, activeItems.length - 1));
  const activeItem = activeItems[activePosition] ?? null;
  const activeDraft = activeItem
    ? (drafts[activeItem.id] ?? freshDraft(activeItem, reviewerUserId))
    : null;

  const savedDrafts = useMemo(
    () => Object.values(drafts).filter((draft) => draft.occurredAt !== null),
    [drafts],
  );
  const savedByQueue = useMemo(() => {
    const counts: Partial<Record<QueueKey, number>> = {};
    for (const draft of savedDrafts) counts[draft.queue] = (counts[draft.queue] ?? 0) + 1;
    return counts;
  }, [savedDrafts]);
  const exportPayload = useMemo(() => buildDraftExport(bundle, savedDrafts), [bundle, savedDrafts]);
  const exportPayloadKey = useMemo(() => buildIdempotencyKey(exportPayload), [exportPayload]);
  const visibleSubmissionResult =
    submissionResult?.payloadKey === exportPayloadKey ? submissionResult.result : null;
  const submitDisabledReason = useMemo(() => {
    const hasReviewer = reviewerUserId.trim().length > 0;
    const hasDrafts = savedDrafts.length > 0;
    if (!hasReviewer && !hasDrafts) {
      return '请先填写 Reviewer user ID，并至少保存一条草稿。';
    }
    if (!hasReviewer) return '请先填写 Reviewer user ID。';
    if (!hasDrafts) return '请先保存至少一条草稿。';
    return '';
  }, [reviewerUserId, savedDrafts.length]);
  const exportFilename = `toeflex-review-draft-${bundle.snapshotId.slice(0, 12)}.json`;

  useEffect(() => {
    if (savedDrafts.length === 0) {
      setExportHref(null);
      return;
    }
    const blob = new Blob([`${JSON.stringify(exportPayload, null, 2)}\n`], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    setExportHref(url);
    return () => URL.revokeObjectURL(url);
  }, [exportPayload, savedDrafts.length]);

  const updateDraft = (patch: Partial<DecisionDraft>) => {
    if (!activeItem) return;
    setDrafts((current) => {
      const existing = current[activeItem.id] ?? freshDraft(activeItem, reviewerUserId);
      return {
        ...current,
        [activeItem.id]: {
          ...existing,
          ...patch,
          reviewerUserId,
          occurredAt: null,
        },
      };
    });
    setError('');
    setSubmissionError('');
  };

  const chooseDecision = (value: DraftDecisionValue) => updateDraft({ decision: value });

  const moveTo = (delta: number) => {
    if (activeQueue === 'coverage') return;
    setPositions((current) => ({
      ...current,
      [activeQueue]: Math.max(0, Math.min(activeItems.length - 1, activePosition + delta)),
    }));
    setError('');
  };

  const saveAndNext = () => {
    if (!activeItem || !activeDraft) return;
    if (!reviewerUserId.trim()) {
      setError('请先填写 Reviewer user ID。');
      return;
    }
    if (activeDraft.decision === null) {
      setError('请选择一项人工判定。');
      return;
    }
    if (!activeDraft.reason.trim()) {
      setError('请填写审阅理由，说明已核对的证据。');
      return;
    }
    const occurredAt = new Date().toISOString();
    setDrafts((current) => ({
      ...current,
      [activeItem.id]: {
        ...activeDraft,
        reason: activeDraft.reason.trim(),
        reviewerUserId: reviewerUserId.trim(),
        occurredAt,
      },
    }));
    setNotice(`已保存 ${activeItem.id} 的本地草稿；未写回、未发布。`);
    if (activePosition < activeItems.length - 1) moveTo(1);
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target;
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) return;
      if (!activeItem) return;
      const standardValues: DraftDecisionValue[] = ['accept', 'reject', 'ambiguous'];
      const assignmentValues: DraftDecisionValue[] = [
        'reading',
        'listening',
        'speaking',
        'writing',
        'ambiguous',
      ];
      const values = activeItem.queue === 'assignment' ? assignmentValues : standardValues;
      const index = Number(event.key) - 1;
      const value = values[index];
      if (value) {
        event.preventDefault();
        chooseDecision(value);
      }
      if (event.key === '[') moveTo(-1);
      if (event.key === ']') moveTo(1);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  const handleFiles = async (files: File[]) => {
    if (files.length === 0) return;
    try {
      const loaded = await readArtifactFiles(files);
      setBundle(loaded);
      setDrafts({});
      setPositions({});
      setActiveQueue(firstNonEmptyQueue(loaded));
      setSubmissionAttempt(null);
      setSubmissionResult(null);
      setSubmissionError('');
      setError('');
      setNotice(`已在内存中载入 ${files.length} 个 artifacts；没有上传或缓存文件内容。`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法读取所选 artifacts。');
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const exportDrafts = () => {
    setNotice(`已导出 ${savedDrafts.length} 条本地草稿；文件不构成审批或发布。`);
  };

  const submitDrafts = async () => {
    if (submitDisabledReason) {
      setSubmissionError(submitDisabledReason);
      return;
    }

    const attempt =
      submissionAttempt?.payloadKey === exportPayloadKey
        ? submissionAttempt
        : { payloadKey: exportPayloadKey, traceId: createTraceId() };
    if (attempt !== submissionAttempt) setSubmissionAttempt(attempt);

    setIsSubmitting(true);
    setSubmissionError('');
    setNotice(
      `正在提交 ${savedDrafts.length} 条决定：服务端校验、写入审计并重跑 Gate S3；不会发布。`,
    );
    try {
      const request = buildReviewImportRequest({
        payload: exportPayload,
        reviewerUserId,
        traceId: attempt.traceId,
      });
      const result = await submitReviewImport(request);
      if (result.snapshot_id !== bundle.snapshotId) {
        throw new Error(
          `服务端返回的 Corpus Snapshot (${result.snapshot_id}) 与当前审阅快照不一致，结果未采纳。`,
        );
      }
      setSubmissionResult({ payloadKey: exportPayloadKey, result });
      setSubmissionAttempt(null);
      setNotice(
        `已完成 ${result.imported_decision_count} 条导入、${result.replayed_decision_count} 条幂等重放，并重跑 Gate S3；内容未发布。`,
      );
    } catch (caught) {
      const normalized = normalizeReviewImportError(caught);
      setSubmissionError(normalized.message);
      setNotice('提交失败；本地草稿仍保留，可以使用同一按钮重试。');
    } finally {
      setIsSubmitting(false);
    }
  };

  const goToFirstNonEmpty = () => setActiveQueue(firstNonEmptyQueue(bundle));

  return (
    <div className="app-shell">
      <AppHeader
        sourceLabel={bundle.sourceLabel}
        savedCount={savedDrafts.length}
        exportHref={exportHref}
        exportFilename={exportFilename}
        onOpen={() => fileInputRef.current?.click()}
        onExport={exportDrafts}
      />
      <input
        ref={fileInputRef}
        className="visually-hidden"
        type="file"
        accept="application/json,.json"
        multiple
        onChange={(event) => void handleFiles(Array.from(event.target.files ?? []))}
      />
      <QueueNavigation
        bundle={bundle}
        active={activeQueue}
        savedByQueue={savedByQueue}
        onChange={(queue) => {
          setActiveQueue(queue);
          setError('');
        }}
      />
      <main className="workspace" aria-live="off">
        {activeQueue === 'coverage' ? (
          <CoverageOverview bundle={bundle} />
        ) : activeItem && activeDraft ? (
          <>
            <CandidateHeader
              queue={activeQueue}
              item={activeItem}
              position={activePosition + 1}
              total={activeItems.length}
              saved={savedByQueue[activeQueue] ?? 0}
            />
            <div className="workspace-scroll">
              <EvidenceComparison item={activeItem} />
            </div>
            <DecisionBar
              item={activeItem}
              draft={activeDraft}
              error={error}
              canGoPrevious={activePosition > 0}
              onDecision={chooseDecision}
              onReason={(reason) => updateDraft({ reason })}
              onPrevious={() => moveTo(-1)}
              onSave={saveAndNext}
            />
          </>
        ) : (
          <EmptyQueue queue={activeQueue} onGoToFirst={goToFirstNonEmpty} />
        )}
      </main>
      <ContextRail
        bundle={bundle}
        item={activeItem}
        reviewerUserId={reviewerUserId}
        onReviewerChange={(value) => {
          setReviewerUserId(value);
          setError('');
          setSubmissionError('');
        }}
        savedCount={savedDrafts.length}
        isSubmitting={isSubmitting}
        submitDisabledReason={submitDisabledReason}
        submitError={submissionError}
        submitResult={visibleSubmissionResult}
        onSubmit={() => void submitDrafts()}
      />
      <CoverageFooter bundle={bundle} />
      <p className="live-notice" role="status" aria-live="polite">
        {notice}
      </p>
    </div>
  );
}
