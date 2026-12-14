import { useMemo, useState } from 'react';
import {
  formatExpectedWithTol,
  formatNum,
  getSourceBadgeMeta,
  MANUAL_CATEGORY_META,
  needsHumanJudgment,
  partitionReviewItems,
  reviewGuidance,
  filterReviewItems,
  REVIEW_FILTERS,
  type ItemReview,
  type ItemReviews,
  type ReviewFilterMode,
  resolveItemPartIds,
  resolveManualCategory,
  VERIFY_STATUS_META,
  type IndependentVerifyItem,
} from './reviewLinkage';

type DetailVerifyItemsViewProps = {
  items: IndependentVerifyItem[];
  reviews?: ItemReviews;
  hasImages: boolean;
  hasHtml: boolean;
  changedItemIds?: string[];
  onLocate: (item: IndependentVerifyItem) => void;
  onLink3D: (item: IndependentVerifyItem) => void;
};

function renderDetailRows(
  rows: IndependentVerifyItem[],
  opts: {
    hasImages: boolean;
    hasHtml: boolean;
    showCategoryTag?: boolean;
    changedItemIdSet?: Set<string>;
    reviews: ItemReviews;
    onLocate: (item: IndependentVerifyItem) => void;
    onLink3D: (item: IndependentVerifyItem) => void;
  },
) {
  return rows.map((it) => {
    const st = VERIFY_STATUS_META[it.status] || { label: it.status, pillCls: 'is-muted', statusCls: '' };
    const srcMeta = getSourceBadgeMeta(it.source, it.rule_version);
    const isL2Changed = Boolean(opts.changedItemIdSet?.has(it.id));
    const targetTxt = Array.isArray(it.of) ? it.of.join(', ') : (it.of || '无可靠零件对应');
    const reasonText = reviewGuidance(it);
    const review = opts.reviews[it.id];
    const confLabel =
      srcMeta.kind === 'user_supplied'
        ? it.ref === 'notes'
          ? '用户描述'
          : it.ref?.startsWith('attachment:')
            ? `附件 ${it.ref.slice('attachment:'.length)}`
            : '用户资料'
        : srcMeta.kind === 'external'
          ? `外部引用 · ${it.ext_ref || 'ext'}`
          : `P${it.page || 1} · ${it.bbox_confidence === 'vector_calibrated' ? '矢量精准' : '视觉估测'}`;
    const catMeta = it.status === 'manual_required' ? MANUAL_CATEGORY_META[resolveManualCategory(it)] : null;
    return (
      <tr
        key={it.id}
        data-testid={`detail-iv-row-${it.id}`}
        className={`${it.status === 'verified_fail' || it.status === 'unmatched' ? 'is-fail' : ''}${isL2Changed ? ' is-library-diff' : ''}`}
      >
        <td>
          <code className="mono">{it.id}</code> <strong>{it.desc}</strong>
          {isL2Changed && <span className="library-diff-tag">改版变化</span>}
          {it.shadow && <span className="manual-shadow-pill">观测</span>}
          {opts.showCategoryTag && catMeta && (
            <span className={`manual-cat-pill ${catMeta.cls}`}>{catMeta.label}</span>
          )}
        </td>
        <td>
          <span className={`detail-source-badge ${srcMeta.cls}`} data-source-kind={srcMeta.kind}>
            {srcMeta.label}
          </span>
        </td>
        <td className="mono">{confLabel}</td>
        <td className={it.of ? 'mono' : 'muted'}>{targetTxt}</td>
        <td className="num-col mono">{formatExpectedWithTol(it.expected, it.tol)}</td>
        <td className="num-col mono">
          {it.measured !== null && it.measured !== undefined ? formatNum(it.measured) : '—'}
        </td>
        <td>
          <div className="detail-iv-status">
            <span className={`status ${st.statusCls}`}>{st.label}</span>
            {review?.decision && <strong>{review.decision === 'confirmed' ? '已人工确认' : '已标问题'} · {review.reviewed_by_login}</strong>}
            {reasonText && <span className="detail-iv-reason">{reasonText}</span>}
          </div>
        </td>
        <td>
          <div className="detail-iv-actions">
            <button
              type="button"
              className="secondary btn-sm"
              data-testid={`detail-locate-${it.id}`}
              disabled={!opts.hasImages && srcMeta.kind !== 'user_supplied' && srcMeta.kind !== 'external'}
              onClick={() => opts.onLocate(it)}
            >
              {srcMeta.kind === 'external' ? '查看引用' : '定位原图'}
            </button>
            {opts.hasHtml && (
              <button
                type="button"
                className="secondary btn-sm"
                data-testid={`detail-link3d-${it.id}`}
                onClick={() => opts.onLink3D(it)}
              >
                3D 联动
              </button>
            )}
          </div>
        </td>
      </tr>
    );
  });
}

function DetailTable({
  rows,
  reviews,
  hasImages,
  hasHtml,
  showCategoryTag,
  changedItemIdSet,
  onLocate,
  onLink3D,
}: {
  rows: IndependentVerifyItem[];
  reviews: ItemReviews;
  hasImages: boolean;
  hasHtml: boolean;
  showCategoryTag?: boolean;
  changedItemIdSet?: Set<string>;
  onLocate: (item: IndependentVerifyItem) => void;
  onLink3D: (item: IndependentVerifyItem) => void;
}) {
  return (
    <div className="table-scroll">
      <table className="val-table">
        <thead>
          <tr>
            <th>检查项</th>
            <th>出处</th>
            <th>页码 / 置信度</th>
            <th>目标零件</th>
            <th className="num-col">期望与公差</th>
            <th className="num-col">实测</th>
            <th>结论与原因</th>
            <th>联动</th>
          </tr>
        </thead>
        <tbody>
          {renderDetailRows(rows, { reviews, hasImages, hasHtml, showCategoryTag, changedItemIdSet, onLocate, onLink3D })}
        </tbody>
      </table>
    </div>
  );
}

export function DetailVerifyItemsView({
  items,
  reviews = {},
  hasImages,
  hasHtml,
  changedItemIds,
  onLocate,
  onLink3D,
}: DetailVerifyItemsViewProps) {
  const [filter, setFilter] = useState<ReviewFilterMode>('all');
  const [geometryOpen, setGeometryOpen] = useState(true);
  const [wiringOtherOpen, setWiringOtherOpen] = useState(true);
  const [pcbRefOpen, setPcbRefOpen] = useState(false);
  const [nonGeometryOpen, setNonGeometryOpen] = useState(false);
  const changedItemIdSet = useMemo(() => new Set(changedItemIds || []), [changedItemIds]);

  const filtered = filterReviewItems(items, filter, reviews);

  const groups = useMemo(() => partitionReviewItems(filtered), [filtered]);
  const hasManualGroups =
    groups.geometryManual.length > 0 ||
    groups.wiringOtherManual.length > 0 ||
    groups.pcbReferenceManual.length > 0 ||
    groups.nonGeometryManual.length > 0;

  return (
    <div className="detail-iv-grouped" data-testid="detail-iv-grouped">
      <div className="detail-iv-filterbar" role="group" aria-label="校验项筛选">
        {REVIEW_FILTERS.map(([mode, label]) => (
          <button key={mode} type="button" className={`detail-filter-chip ${filter === mode ? 'is-active' : ''}`}
            data-testid={`detail-filter-${mode}`} aria-pressed={filter === mode}
            onClick={() => {
              setFilter(mode);
              const expand = ['judgment', 'confirmed', 'flagged'].includes(mode);
              setGeometryOpen(true);
              setWiringOtherOpen(true);
              setPcbRefOpen(expand);
              setNonGeometryOpen(expand);
            }}>
            {label} ({filterReviewItems(items, mode, reviews).length})
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <p className="muted" style={{ padding: '12px 0' }}>
          当前筛选条件下无检查项。
        </p>
      ) : (
        <div className="manual-groups-stack">
          {groups.autoItems.length > 0 && (
            <div className="manual-group-block" data-testid="detail-group-auto">
              {hasManualGroups && (
                <div className="manual-group-static-head">
                  <span>自动校验项（{groups.autoItems.length} 项）</span>
                </div>
              )}
              <DetailTable
                rows={groups.autoItems}
                reviews={reviews}
                hasImages={hasImages}
                hasHtml={hasHtml}
                changedItemIdSet={changedItemIdSet}
                onLocate={onLocate}
                onLink3D={onLink3D}
              />
            </div>
          )}

          {groups.geometryManual.length > 0 && (
            <div className="manual-group-block is-geometry" data-testid="manual-group-geometry">
              <button
                type="button"
                className="manual-group-toggle"
                aria-expanded={geometryOpen}
                data-testid="manual-group-geometry-toggle"
                onClick={() => setGeometryOpen((v) => !v)}
              >
                <span className="manual-group-caret">{geometryOpen ? '▾' : '▸'}</span>
                <strong>几何疑点（{groups.geometryManual.length} 项）</strong>
                <span className="manual-group-hint">需优先核对的局部几何与标注</span>
              </button>
              {geometryOpen && (
                <div data-testid="manual-group-geometry-body">
                  <DetailTable
                    rows={groups.geometryManual}
                    reviews={reviews}
                    hasImages={hasImages}
                    hasHtml={hasHtml}
                    changedItemIdSet={changedItemIdSet}
                    onLocate={onLocate}
                    onLink3D={onLink3D}
                  />
                </div>
              )}
            </div>
          )}

          {groups.wiringOtherManual.length > 0 && (
            <div className="manual-group-block" data-testid="manual-group-wiring-other">
              <button
                type="button"
                className="manual-group-toggle"
                aria-expanded={wiringOtherOpen}
                data-testid="manual-group-wiring-other-toggle"
                onClick={() => setWiringOtherOpen((v) => !v)}
              >
                <span className="manual-group-caret">{wiringOtherOpen ? '▾' : '▸'}</span>
                <strong>接线与针位 / 其他人工项（{groups.wiringOtherManual.length} 项）</strong>
              </button>
              {wiringOtherOpen && (
                <div data-testid="manual-group-wiring-other-body">
                  <DetailTable
                    rows={groups.wiringOtherManual}
                    reviews={reviews}
                    hasImages={hasImages}
                    hasHtml={hasHtml}
                    showCategoryTag
                    changedItemIdSet={changedItemIdSet}
                    onLocate={onLocate}
                    onLink3D={onLink3D}
                  />
                </div>
              )}
            </div>
          )}

          {groups.pcbReferenceManual.length > 0 && (
            <div className="manual-group-block is-non-geometry" data-testid="manual-group-pcb-reference">
              <button
                type="button"
                className="manual-group-toggle"
                aria-expanded={pcbRefOpen}
                data-testid="manual-group-pcb-reference-toggle"
                onClick={() => setPcbRefOpen((v) => !v)}
              >
                <span className="manual-group-caret">{pcbRefOpen ? '▾' : '▸'}</span>
                <strong>推荐 PCB 布局 / 焊盘（非模型实体）（{groups.pcbReferenceManual.length} 项）</strong>
                <span className="manual-group-hint">
                  非模型实体参考尺寸（仍保持 manual_required，不计入自动通过率分母）
                </span>
              </button>
              {pcbRefOpen && (
                <div data-testid="manual-group-pcb-reference-body">
                  <DetailTable
                    rows={groups.pcbReferenceManual}
                    reviews={reviews}
                    hasImages={hasImages}
                    hasHtml={hasHtml}
                    changedItemIdSet={changedItemIdSet}
                    onLocate={onLocate}
                    onLink3D={onLink3D}
                  />
                </div>
              )}
            </div>
          )}

          {groups.nonGeometryManual.length > 0 && (
            <div className="manual-group-block is-non-geometry" data-testid="manual-group-non-geometry">
              <button
                type="button"
                className="manual-group-toggle"
                aria-expanded={nonGeometryOpen}
                data-testid="manual-group-non-geometry-toggle"
                onClick={() => setNonGeometryOpen((v) => !v)}
              >
                <span className="manual-group-caret">{nonGeometryOpen ? '▾' : '▸'}</span>
                <strong>非 3D 几何范畴（{groups.nonGeometryManual.length} 项）</strong>
                <span className="manual-group-hint">
                  试验 / 合规 / 版本类人工项（仍保持 manual_required，不计入自动通过率分母）
                </span>
              </button>
              {nonGeometryOpen && (
                <div data-testid="manual-group-non-geometry-body">
                  <DetailTable
                    rows={groups.nonGeometryManual}
                    reviews={reviews}
                    hasImages={hasImages}
                    hasHtml={hasHtml}
                    showCategoryTag
                    changedItemIdSet={changedItemIdSet}
                    onLocate={onLocate}
                    onLink3D={onLink3D}
                  />
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

type PreviewGroupedRowsProps = {
  items: IndependentVerifyItem[];
  availablePartIds: string[];
  selectedItemId: string | null;
  onSelect: (item: IndependentVerifyItem) => void;
  canWrite?: boolean;
  reviews: ItemReviews;
  busyItems: Set<string>;
  expandAll: boolean;
  onDecision: (item: IndependentVerifyItem, decision: ItemReview['decision'] | null) => void;
};

export function PreviewGroupedRows({
  items,
  availablePartIds,
  selectedItemId,
  onSelect,
  canWrite = false,
  reviews,
  busyItems,
  expandAll,
  onDecision,
}: PreviewGroupedRowsProps) {
  const [geometryOpen, setGeometryOpen] = useState(true);
  const [wiringOtherOpen, setWiringOtherOpen] = useState(true);
  const [pcbRefOpen, setPcbRefOpen] = useState(expandAll);
  const [nonGeometryOpen, setNonGeometryOpen] = useState(expandAll);

  const groups = useMemo(() => partitionReviewItems(items), [items]);

  const renderRow = (it: IndependentVerifyItem, showCatTag: boolean) => {
    const st = VERIFY_STATUS_META[it.status] || {
      label: it.status,
      pillCls: 'is-muted',
      statusCls: '',
    };
    const srcMeta = getSourceBadgeMeta(it.source, it.rule_version);
    const resolved = resolveItemPartIds(it, availablePartIds);
    const isSelected = selectedItemId === it.id;
    const reasonText = reviewGuidance(it);
    const review = reviews[it.id];
    const flagged = review?.decision === 'flagged';
    const confirmed = review?.decision === 'confirmed';
    const busy = busyItems.has(it.id);
    const requiresReview = needsHumanJudgment(it);
    const partDisplay =
      resolved.kind === 'parts'
        ? resolved.partIds.join(', ')
        : resolved.kind === 'whole'
          ? '整机 (*)'
          : '无可靠零件对应';
    const catMeta = showCatTag && it.status === 'manual_required'
      ? MANUAL_CATEGORY_META[resolveManualCategory(it)]
      : null;

    return (
      <tr
        key={it.id}
        data-testid={`review-item-row-${it.id}`}
        tabIndex={0}
        className={`preview-review-row ${isSelected ? 'is-selected' : ''} ${flagged ? 'is-flagged' : ''} ${
          it.status === 'verified_fail' || it.status === 'unmatched' ? 'is-issue' : ''
        }`}
        onClick={() => onSelect(it)}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onSelect(it);
          }
        }}
      >
        <td>
          <div className="preview-item-cell">
            <code className="mono">{it.id}</code>
            <span>{it.desc}</span>
            {it.shadow && <span className="manual-shadow-pill is-dark">观测</span>}
            {catMeta && <span className={`manual-cat-pill is-dark ${catMeta.cls}`}>{catMeta.label}</span>}
            <span className="preview-page-tag mono">
              {srcMeta.kind === 'user_supplied'
                ? it.ref === 'notes'
                  ? '用户描述'
                  : it.ref?.startsWith('attachment:')
                    ? `附件${it.ref.slice('attachment:'.length)}`
                    : '用户资料'
                : srcMeta.kind === 'external'
                  ? (it.ext_ref || '外部资料')
                  : `P${it.page || 1}`}
            </span>
          </div>
        </td>
        <td>
          <span className={`detail-source-badge ${srcMeta.cls}`} data-source-kind={srcMeta.kind}>
            {srcMeta.label}
          </span>
        </td>
        <td className={resolved.kind === 'none' ? 'preview-unmapped-part' : 'mono'}>
          {partDisplay}
        </td>
        <td className="mono num">{formatExpectedWithTol(it.expected, it.tol)}</td>
        <td className="mono num">{it.measured == null ? '—' : formatNum(it.measured)}</td>
        <td><span className={`preview-check-pill ${st.pillCls}`}>{it.status === 'manual_required' ? '需人工核对' : st.label}</span></td>
        <td className={`preview-reason-text ${requiresReview ? 'needs-review' : ''}`}>{reasonText || '—'}</td>
        <td>
          <div className="preview-status-cell" aria-busy={busy}>
            {review?.decision ? (
              <span className={confirmed ? 'review-confirmed' : 'review-flagged'} title={`${new Date(review.reviewed_at).toLocaleString('zh-CN')} ${review.note || ''}`}>
                {confirmed ? '已人工确认' : '已标问题'} · {review.reviewed_by_login}
              </span>
            ) : requiresReview && <span className="review-pending">待确认</span>}
            {canWrite && it.id && (
              <div className="preview-status-row" onClick={(e) => e.stopPropagation()}>
                {requiresReview && <button type="button" disabled={busy} className="preview-confirm-btn"
                  data-testid={`review-confirm-item-${it.id}`} aria-pressed={confirmed}
                  onClick={() => onDecision(it, confirmed ? null : 'confirmed')}>
                  {confirmed ? '撤销确认' : '确认无误'}
                </button>}
                <button type="button" disabled={busy} aria-pressed={flagged}
                  className={`preview-flag-btn ${flagged ? 'is-flagged' : ''}`}
                  data-testid={`review-flag-item-${it.id}`} title={flagged ? '取消标记' : '加入修改意见'}
                  onClick={() => onDecision(it, flagged ? null : 'flagged')}>
                  {flagged ? '已标问题' : '标为问题'}
                </button>
              </div>
            )}
          </div>
        </td>
      </tr>
    );
  };

  if (items.length === 0) {
    return (
      <tr>
        <td colSpan={8} style={{ textAlign: 'center', color: '#9fb0c7', padding: '12px' }}>
          当前筛选条件下无检查项。
        </td>
      </tr>
    );
  }

  return (
    <>
      {groups.autoItems.map((it) => renderRow(it, false))}

      {groups.geometryManual.length > 0 && (
        <>
          <tr className="preview-group-row is-geometry">
            <td colSpan={8}>
              <button
                type="button"
                className="preview-group-toggle"
                aria-expanded={geometryOpen}
                data-testid="preview-group-geometry-toggle"
                onClick={() => setGeometryOpen((v) => !v)}
              >
                <span>{geometryOpen ? '▾' : '▸'}</span>
                <strong>几何疑点（{groups.geometryManual.length} 项）</strong>
              </button>
            </td>
          </tr>
          {geometryOpen && groups.geometryManual.map((it) => renderRow(it, false))}
        </>
      )}

      {groups.wiringOtherManual.length > 0 && (
        <>
          <tr className="preview-group-row">
            <td colSpan={8}>
              <button
                type="button"
                className="preview-group-toggle"
                aria-expanded={wiringOtherOpen}
                data-testid="preview-group-wiring-other-toggle"
                onClick={() => setWiringOtherOpen((v) => !v)}
              >
                <span>{wiringOtherOpen ? '▾' : '▸'}</span>
                <strong>接线与针位 / 其他人工项（{groups.wiringOtherManual.length} 项）</strong>
              </button>
            </td>
          </tr>
          {wiringOtherOpen && groups.wiringOtherManual.map((it) => renderRow(it, true))}
        </>
      )}

      {groups.pcbReferenceManual.length > 0 && (
        <>
          <tr className="preview-group-row is-non-geometry">
            <td colSpan={8}>
              <button
                type="button"
                className="preview-group-toggle"
                aria-expanded={pcbRefOpen}
                data-testid="preview-group-pcb-reference-toggle"
                onClick={() => setPcbRefOpen((v) => !v)}
              >
                <span>{pcbRefOpen ? '▾' : '▸'}</span>
                <strong>推荐 PCB 布局 / 焊盘（非模型实体）（{groups.pcbReferenceManual.length} 项）</strong>
                <span className="preview-group-hint">非模型实体参考</span>
              </button>
            </td>
          </tr>
          {pcbRefOpen && groups.pcbReferenceManual.map((it) => renderRow(it, false))}
        </>
      )}

      {groups.nonGeometryManual.length > 0 && (
        <>
          <tr className="preview-group-row is-non-geometry">
            <td colSpan={8}>
              <button
                type="button"
                className="preview-group-toggle"
                aria-expanded={nonGeometryOpen}
                data-testid="preview-group-non-geometry-toggle"
                onClick={() => setNonGeometryOpen((v) => !v)}
              >
                <span>{nonGeometryOpen ? '▾' : '▸'}</span>
                <strong>非 3D 几何范畴（{groups.nonGeometryManual.length} 项）</strong>
                <span className="preview-group-hint">试验 / 合规 / 版本</span>
              </button>
            </td>
          </tr>
          {nonGeometryOpen && groups.nonGeometryManual.map((it) => renderRow(it, true))}
        </>
      )}
    </>
  );
}
