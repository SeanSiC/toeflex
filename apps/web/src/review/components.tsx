import type {
  DecisionDraft,
  DraftDecisionValue,
  QueueKey,
  ReviewBundle,
  ReviewItem,
  Section,
  SourceDocument,
} from './types';
import type { ReviewImportResult } from './imports';

const queueMeta: Record<QueueKey, { label: string; description: string }> = {
  exam: { label: 'Exam Occurrence', description: '独立考试场次' },
  duplicate: { label: 'Raw Duplicate', description: '原始文件重复' },
  assignment: { label: 'Section Assignment', description: '分区归属' },
  cluster: { label: 'Cluster Membership', description: '同题关系' },
  coverage: { label: 'Blueprint Coverage', description: '下游只读结果' },
};

export const queueOrder: QueueKey[] = ['exam', 'duplicate', 'assignment', 'cluster', 'coverage'];

export const sectionLabels: Record<Section, string> = {
  reading: 'Reading',
  listening: 'Listening',
  speaking: 'Speaking',
  writing: 'Writing',
};

function Icon({ name }: { name: QueueKey | 'upload' | 'download' | 'lock' | 'check' }) {
  const paths: Record<typeof name, React.ReactNode> = {
    exam: <path d="M6 3.75h8l4 4V20.25H6zM14 3.75v4h4M9 12h6M9 15.5h5" />,
    duplicate: <path d="M7 7h11v12H7zM4 4h11v3M4 4v12h3" />,
    assignment: <path d="M5 8h14M15 4l4 4-4 4M19 16H5M9 12l-4 4 4 4" />,
    cluster: (
      <>
        <circle cx="12" cy="5" r="2.25" />
        <circle cx="5" cy="18" r="2.25" />
        <circle cx="19" cy="18" r="2.25" />
        <path d="M10.9 7 6.1 16M13.1 7l4.8 9M7.3 18h9.4" />
      </>
    ),
    coverage: <path d="M5 19V12h3v7zm5 0V5h3v14zm5 0V9h3v10" />,
    upload: <path d="M12 16V4m0 0L8 8m4-4 4 4M5 14v5h14v-5" />,
    download: <path d="M12 4v12m0 0 4-4m-4 4-4-4M5 19h14" />,
    lock: <path d="M7 10h10v10H7zM9 10V7a3 3 0 016 0v3" />,
    check: <path d="M5 12.5 10 17l9-10" />,
  };
  return (
    <svg aria-hidden="true" className="icon" viewBox="0 0 24 24" fill="none">
      {paths[name]}
    </svg>
  );
}

export function AppHeader({
  sourceLabel,
  savedCount,
  exportHref,
  exportFilename,
  onOpen,
  onExport,
}: {
  sourceLabel: string;
  savedCount: number;
  exportHref: string | null;
  exportFilename: string;
  onOpen: () => void;
  onExport: () => void;
}) {
  return (
    <header className="app-header">
      <div className="brand-lockup" aria-label="TOEFLex Corpus Review">
        <strong>TOEFLex</strong>
        <span aria-hidden="true" />
        <p>Corpus Review</p>
      </div>
      <div className="header-source" title={sourceLabel}>
        {sourceLabel}
      </div>
      <div className="header-actions">
        <p className="safety-status">
          <span aria-hidden="true" />
          本地审阅草稿 · 未发布
        </p>
        <button className="quiet-button" type="button" onClick={onOpen}>
          <Icon name="upload" />
          载入 artifacts
        </button>
        {exportHref ? (
          <a
            className="quiet-button"
            href={exportHref}
            download={exportFilename}
            onClick={onExport}
          >
            <Icon name="download" />
            导出草稿 ({savedCount})
          </a>
        ) : (
          <button className="quiet-button" type="button" disabled>
            <Icon name="download" />
            导出草稿
          </button>
        )}
      </div>
    </header>
  );
}

export function QueueNavigation({
  bundle,
  active,
  savedByQueue,
  onChange,
}: {
  bundle: ReviewBundle;
  active: QueueKey;
  savedByQueue: Partial<Record<QueueKey, number>>;
  onChange: (queue: QueueKey) => void;
}) {
  const countFor = (queue: QueueKey) =>
    queue === 'coverage' ? bundle.coverage.length : bundle.queues[queue].length;
  return (
    <nav className="queue-nav" aria-label="审阅队列">
      <div className="queue-heading">
        <h2>审阅队列</h2>
        <p>按依赖顺序处理</p>
      </div>
      <ol>
        {queueOrder.map((queue, index) => {
          const meta = queueMeta[queue];
          const count = countFor(queue);
          const saved = savedByQueue[queue] ?? 0;
          return (
            <li key={queue}>
              <button
                type="button"
                className={active === queue ? 'queue-link is-active' : 'queue-link'}
                aria-current={active === queue ? 'page' : undefined}
                onClick={() => onChange(queue)}
              >
                <span className="queue-order">{index + 1}</span>
                <span className="queue-icon">
                  <Icon name={queue} />
                </span>
                <span className="queue-copy">
                  <strong>{meta.label}</strong>
                  <small>{meta.description}</small>
                </span>
                <span className="queue-count" aria-label={`${count} 条`}>
                  {count}
                  {saved > 0 ? <small>{saved} 已存</small> : null}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
      <div className="queue-privacy">
        <Icon name="lock" />
        <p>
          选定 artifacts 与草稿默认只在当前浏览器内存中处理；显式提交后，草稿才会发送到配置的
          API。刷新页面会清空当前页面草稿。
        </p>
      </div>
    </nav>
  );
}

export function CandidateHeader({
  queue,
  item,
  position,
  total,
  saved,
}: {
  queue: Exclude<QueueKey, 'coverage'>;
  item: ReviewItem;
  position: number;
  total: number;
  saved: number;
}) {
  const percent = total === 0 ? 0 : Math.round((saved / total) * 100);
  return (
    <header className="candidate-header">
      <div>
        <p className="queue-name">{queueMeta[queue].label}</p>
        <h1>{item.id}</h1>
      </div>
      <dl className="candidate-facts">
        {item.section ? (
          <div>
            <dt>Section</dt>
            <dd>{sectionLabels[item.section]}</dd>
          </div>
        ) : null}
        {item.similarity !== null && Number.isFinite(item.similarity) ? (
          <div>
            <dt>Similarity</dt>
            <dd>{item.similarity.toFixed(2)}</dd>
          </div>
        ) : null}
        {item.confidence ? (
          <div>
            <dt>Confidence</dt>
            <dd>{item.confidence}</dd>
          </div>
        ) : null}
        <div>
          <dt>Status</dt>
          <dd>{item.status.replaceAll('_', ' ')}</dd>
        </div>
      </dl>
      <div className="review-progress" aria-label={`当前第 ${position} 条，共 ${total} 条`}>
        <div>
          <span style={{ width: `${percent}%` }} />
        </div>
        <p>
          {position} / {total} <small>· 已存 {saved}</small>
        </p>
      </div>
    </header>
  );
}

function digestLabel(value: string) {
  return value.length > 18 ? `${value.slice(0, 10)}…${value.slice(-6)}` : value;
}

function SourceEvidence({ document }: { document: SourceDocument }) {
  const copyPath = () => {
    void navigator.clipboard?.writeText(document.relativePath);
  };
  return (
    <article className="evidence-document">
      <header>
        <h3>{document.label}</h3>
        <button type="button" onClick={copyPath} title="复制 source path">
          复制路径
        </button>
      </header>
      <p className="source-path" title={document.relativePath}>
        {document.relativePath}
      </p>
      <div className={document.excerpt ? 'source-excerpt' : 'source-excerpt is-empty'}>
        <p>
          {document.excerpt ??
            '此 artifact 未嵌入原文。请依据下方不可变 source location 打开原始证据。'}
        </p>
      </div>
      <dl className="source-metadata">
        <div>
          <dt>Source package</dt>
          <dd>{document.sourcePackageId}</dd>
        </div>
        <div>
          <dt>Source digest</dt>
          <dd title={document.digest}>{digestLabel(document.digest)}</dd>
        </div>
        <div>
          <dt>Source location</dt>
          <dd>{document.location}</dd>
        </div>
        <div>
          <dt>Evidence</dt>
          <dd>{document.evidenceKind.replaceAll('_', ' ')}</dd>
        </div>
      </dl>
      <p className="evidence-note">{document.note}</p>
    </article>
  );
}

export function EvidenceComparison({ item }: { item: ReviewItem }) {
  return (
    <div className="evidence-region">
      <section className="source-comparison" aria-label="Source Evidence 对照">
        {item.documents.map((document, index) => (
          <SourceEvidence key={`${document.relativePath}-${index}`} document={document} />
        ))}
      </section>
      {item.reasons.length > 0 ? (
        <section className="reason-section" aria-labelledby="reason-table-title">
          <div className="section-title-row">
            <div>
              <h2 id="reason-table-title">
                {item.queue === 'cluster' ? '为什么可能是同一道题' : '审阅依据'}
              </h2>
              <p>逐项核对可用证据；绿色标记不等于自动接受。</p>
            </div>
          </div>
          <div className="reason-table-wrap">
            <table className="reason-table">
              <thead>
                <tr>
                  <th>要素</th>
                  <th>Occurrence A</th>
                  <th>Occurrence B</th>
                  <th>是否支持</th>
                  <th>原因说明</th>
                </tr>
              </thead>
              <tbody>
                {item.reasons.map((reason) => (
                  <tr key={`${reason.kind}-${reason.reason}`}>
                    <th scope="row">{reason.kind.replaceAll('_', ' ')}</th>
                    <td>{reason.leftAvailability.replaceAll('_', ' ')}</td>
                    <td>{reason.rightAvailability.replaceAll('_', ' ')}</td>
                    <td>
                      <span className={reason.supportsMembership ? 'support yes' : 'support no'}>
                        {reason.supportsMembership ? '✓ 支持' : '— 不支持'}
                      </span>
                    </td>
                    <td>{reason.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : (
        <section className="review-prompt">
          <h2>本条要审核什么</h2>
          <p>
            判断这些 Source Assets 是否构成一个独立 Exam
            Occurrence。只依据冻结快照中的证据；不要根据文件名猜测。
          </p>
        </section>
      )}
    </div>
  );
}

const standardDecisionLabels: Record<
  Exclude<ReviewItem['queue'], 'assignment'>,
  Record<'accept' | 'reject' | 'ambiguous', string>
> = {
  exam: {
    accept: '确认为独立 Exam',
    reject: '不是独立 Exam',
    ambiguous: '暂无法判断',
  },
  duplicate: {
    accept: '确认是 Raw Duplicate',
    reject: '不是 Raw Duplicate',
    ambiguous: '暂无法判断',
  },
  cluster: {
    accept: '接受为同题',
    reject: '不是同题',
    ambiguous: '暂无法判断',
  },
};

export function DecisionBar({
  item,
  draft,
  error,
  canGoPrevious,
  onDecision,
  onReason,
  onPrevious,
  onSave,
}: {
  item: ReviewItem;
  draft: DecisionDraft;
  error: string;
  canGoPrevious: boolean;
  onDecision: (value: DraftDecisionValue) => void;
  onReason: (value: string) => void;
  onPrevious: () => void;
  onSave: () => void;
}) {
  const standardQueue = item.queue as Exclude<ReviewItem['queue'], 'assignment'>;
  const options: Array<{ value: DraftDecisionValue; label: string; tone: string; key: string }> =
    item.queue === 'assignment'
      ? [
          ...Object.entries(sectionLabels).map(([value, label], index) => ({
            value: value as Section,
            label,
            tone: 'neutral',
            key: String(index + 1),
          })),
          { value: 'ambiguous', label: '暂无法判断', tone: 'ambiguous', key: '5' },
        ]
      : (['accept', 'reject', 'ambiguous'] as const).map((value, index) => ({
          value,
          label: standardDecisionLabels[standardQueue][value],
          tone: value,
          key: String(index + 1),
        }));
  return (
    <section className="decision-bar" aria-labelledby="decision-title">
      <div className="decision-heading">
        <div>
          <h2 id="decision-title">
            {item.queue === 'assignment' ? '确认 Section（必选）' : '人工判定（必选）'}
          </h2>
          <p>快捷键 {options.map((option) => option.key).join(' / ')}</p>
        </div>
        <div className="decision-options" role="radiogroup" aria-label="人工判定">
          {options.map((option) => (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={draft.decision === option.value}
              className={`decision-option ${option.tone} ${
                draft.decision === option.value ? 'is-selected' : ''
              }`}
              onClick={() => onDecision(option.value)}
            >
              <span>{option.label}</span>
              <kbd>{option.key}</kbd>
            </button>
          ))}
        </div>
      </div>
      <div className="decision-compose">
        <label>
          <span>审阅理由（必填）</span>
          <textarea
            value={draft.reason}
            onChange={(event) => onReason(event.target.value)}
            placeholder="说明你核对了哪些证据，以及它们如何支持当前判定。"
            maxLength={500}
            rows={2}
          />
          <small>{draft.reason.length} / 500</small>
        </label>
        <div className="decision-actions">
          <button
            className="secondary-action"
            type="button"
            onClick={onPrevious}
            disabled={!canGoPrevious}
          >
            ← 上一条
          </button>
          <button className="primary-action" type="button" onClick={onSave}>
            保存草稿并下一条 →
          </button>
        </div>
      </div>
      <p className="decision-error" role="alert">
        {error}
      </p>
    </section>
  );
}

export function ContextRail({
  bundle,
  item,
  reviewerUserId,
  onReviewerChange,
  savedCount,
  isSubmitting,
  submitDisabledReason,
  submitError,
  submitResult,
  onSubmit,
}: {
  bundle: ReviewBundle;
  item: ReviewItem | null;
  reviewerUserId: string;
  onReviewerChange: (value: string) => void;
  savedCount: number;
  isSubmitting: boolean;
  submitDisabledReason: string;
  submitError: string;
  submitResult: ReviewImportResult | null;
  onSubmit: () => void;
}) {
  const snapshot = digestLabel(bundle.snapshotId);
  return (
    <aside className="context-rail" aria-labelledby="context-title">
      <h2 id="context-title">审阅上下文</h2>
      <section>
        <h3>Immutable binding</h3>
        <dl>
          <div>
            <dt>Snapshot</dt>
            <dd title={bundle.snapshotId}>{snapshot}</dd>
          </div>
          <div>
            <dt>Clustering</dt>
            <dd>{bundle.clusteringVersion}</dd>
          </div>
          <div>
            <dt>Scope</dt>
            <dd>{bundle.scope}</dd>
          </div>
          {item
            ? Object.entries(item.context).map(([key, value]) => (
                <div key={key}>
                  <dt>{key}</dt>
                  <dd>{value}</dd>
                </div>
              ))
            : null}
        </dl>
      </section>
      <section className="reviewer-section">
        <label htmlFor="reviewer-user-id">Reviewer user ID</label>
        <input
          id="reviewer-user-id"
          value={reviewerUserId}
          onChange={(event) => onReviewerChange(event.target.value)}
          placeholder="例如 reviewer-sean"
          autoComplete="off"
        />
        <p>保存时写入当前页面内存；不会持久化到浏览器。</p>
      </section>
      <section className="submit-section" aria-labelledby="submit-title">
        <h3 id="submit-title">提交审核结果</h3>
        <p className="submit-confirmation">
          提交前确认：已保存的 {savedCount} 条决定将被服务端审计并用于重跑 Gate S3；不会发布内容。
        </p>
        <button
          className="primary-action submit-action"
          type="button"
          onClick={onSubmit}
          disabled={isSubmitting || Boolean(submitDisabledReason)}
          aria-describedby="submit-help"
          aria-busy={isSubmitting}
        >
          {isSubmitting ? '正在校验、导入并重跑 Gate S3…' : '校验、导入并重跑 Gate S3'}
        </button>
        <p id="submit-help" className="submit-help">
          {isSubmitting
            ? '正在等待配置的 API 返回导入和 Gate 结果，请不要关闭页面。'
            : submitDisabledReason || '点击后才会将草稿发送到配置的 API。'}
        </p>
        {submitError ? (
          <p className="submit-error" role="alert">
            {submitError} 草稿仍保留，可以使用同一按钮重试。
          </p>
        ) : null}
        {submitResult ? <ReviewImportResultPanel result={submitResult} /> : null}
      </section>
      <section className="no-publish-note">
        <Icon name="lock" />
        <div>
          <h3>不执行发布</h3>
          <p>显式提交后只执行校验、审计写入和 Gate S3 重跑；不会发布内容。</p>
        </div>
      </section>
    </aside>
  );
}

function importStatusLabel(status: ReviewImportResult['status']): string {
  return {
    gate_passed: 'Gate S3 已通过',
    review_required: '仍需人工审核',
    gate_failed: 'Gate S3 失败',
  }[status];
}

function gateStatusLabel(status: string): string {
  return (
    {
      passed: '已通过',
      gate_passed: '已通过',
      review_required: '仍需人工审核',
      failed: '失败',
      gate_failed: '失败',
    }[status] ?? status
  );
}

function ReviewImportResultPanel({ result }: { result: ReviewImportResult }) {
  return (
    <section className={`import-result is-${result.status}`} aria-labelledby="import-result-title">
      <div className="import-result-heading">
        <h4 id="import-result-title">最近一次服务端结果</h4>
        <strong>{importStatusLabel(result.status)}</strong>
      </div>
      <dl>
        <div>
          <dt>已导入决定</dt>
          <dd>{result.imported_decision_count}</dd>
        </div>
        <div>
          <dt>幂等重放</dt>
          <dd>{result.replayed_decision_count}</dd>
        </div>
        <div>
          <dt>Gate S3</dt>
          <dd>{gateStatusLabel(result.gate.status)}</dd>
        </div>
        <div>
          <dt>Exit code</dt>
          <dd>{result.gate.exit_code ?? '—'}</dd>
        </div>
        <div className="import-result-path">
          <dt>新 artifact 路径</dt>
          <dd title={result.gate.output_root}>{result.gate.output_root}</dd>
        </div>
        <div className="import-result-path">
          <dt>Review bundle</dt>
          <dd title={result.gate.review_bundle_root}>{result.gate.review_bundle_root}</dd>
        </div>
      </dl>
      <p className="import-result-note">
        Import {result.import_id} 已记录；决定已审计，Gate 已重跑，内容仍未发布。
      </p>
    </section>
  );
}

export function CoverageOverview({ bundle }: { bundle: ReviewBundle }) {
  return (
    <section className="coverage-overview" aria-labelledby="coverage-title">
      <header>
        <div>
          <p className="queue-name">Blueprint Coverage</p>
          <h1 id="coverage-title">覆盖率是审阅结果，不是操作按钮</h1>
        </div>
        <p>
          未解决项始终保留在分母中。Slice 3 只报告 planned coverage，不得声称 publication-ready。
        </p>
      </header>
      <div className="coverage-table-wrap">
        <table className="coverage-table">
          <thead>
            <tr>
              <th>Section</th>
              <th>Planned</th>
              <th>Publication-ready</th>
              <th>Denominator</th>
              <th>Unresolved</th>
              <th>Gate</th>
            </tr>
          </thead>
          <tbody>
            {bundle.coverage.map((entry) => (
              <tr key={entry.section}>
                <th scope="row">{sectionLabels[entry.section]}</th>
                <td>{Math.round(entry.plannedCoverage * 100)}%</td>
                <td>{Math.round(entry.publicationReadyCoverage * 100)}%</td>
                <td>{entry.denominator}</td>
                <td>{entry.unresolved}</td>
                <td>
                  {entry.plannedCoverage >= entry.requiredCoverage &&
                  entry.blockerCodes.length === 0
                    ? '满足'
                    : '阻塞'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="coverage-blockers">
        <div>
          <strong>{bundle.unassignedCount}</strong>
          <span>Unassigned denominator</span>
        </div>
        <div>
          <strong>{bundle.upstreamBlockerCount}</strong>
          <span>Upstream blockers</span>
        </div>
        <p>
          先回到左侧队列解决 Exam Occurrence、Raw Duplicate、Section Assignment 和 Cluster
          Membership。
        </p>
      </div>
    </section>
  );
}

export function CoverageFooter({ bundle }: { bundle: ReviewBundle }) {
  return (
    <footer className="coverage-footer" aria-label="只读下游覆盖率">
      <div className="coverage-footer-label">
        <strong>覆盖度</strong>
        <span>只读 · 下游结果</span>
      </div>
      {bundle.coverage.map((entry) => (
        <div className="coverage-mini" key={entry.section}>
          <div>
            <strong>{sectionLabels[entry.section]}</strong>
            <span>{Math.round(entry.plannedCoverage * 100)}%</span>
          </div>
          <div className="mini-bar">
            <span style={{ width: `${Math.min(100, entry.plannedCoverage * 100)}%` }} />
          </div>
          <small>
            分母 {entry.denominator} · 未解决 {entry.unresolved}
          </small>
        </div>
      ))}
    </footer>
  );
}

export function EmptyQueue({ queue, onGoToFirst }: { queue: QueueKey; onGoToFirst: () => void }) {
  return (
    <section className="empty-queue">
      <div className="empty-check">
        <Icon name="check" />
      </div>
      <h1>{queueMeta[queue].label} 当前没有可审条目</h1>
      <p>
        这通常意味着上游审阅尚未形成候选，或所载入的 artifact
        没有此类数据。空队列不会被解释为自动通过。
      </p>
      <button type="button" className="secondary-action" onClick={onGoToFirst}>
        返回第一个非空队列
      </button>
    </section>
  );
}
