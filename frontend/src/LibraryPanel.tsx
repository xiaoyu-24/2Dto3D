import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import {
  approveTaskToLibrary,
  createLibrarySeriesRule,
  deleteLibrarySeriesRule,
  getLibraryEntryDetail,
  getLibraryPreview,
  listLibraryEntries,
  listLibrarySeriesRules,
  revokeLibraryEntry,
  type LibraryApprovalPreview,
  type LibraryEntry,
  type LibraryEntryDetail,
  type LibrarySeriesRule,
} from './api';

export type LibraryRefsSnapshot = {
  mode?: 'l1' | 'l2' | 'l3';
  series_key?: string;
  entries?: { id: number; part_number?: string; drawing_version?: string | null; approved_by_login?: string; approved_at?: string }[];
  changed_item_ids?: string[];
  diff?: {
    items?: { field_path?: string; kind?: string; item_id?: string; desc?: string }[];
    renamed?: { old_id: string; new_id: string; desc?: string; label?: string }[];
    summary_lines?: string[];
  };
  injected_parts?: { part_id: string; label?: string; role?: string; expected_solids?: number; basis?: string; entry_id?: number }[];
  inferred_notes?: { entry_id: number; entry_part_number?: string; text: string }[];
  conflicts?: { part_id: string; detail?: string; entry_id?: number }[];
};

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  return iso.replace('T', ' ').replace('Z', '').slice(0, 16);
}

const REUSE_MODE_TEXT: Record<string, string> = {
  l1: '直接复用（同图同料号）',
  l2: '同料号改版复用',
  l3: '同系列结构参考',
};

export function LibraryReuseBadge({
  libraryMode,
  libraryRefs,
}: {
  libraryMode?: 'l1' | 'l2' | 'l3' | null;
  libraryRefs?: LibraryRefsSnapshot | null;
}) {
  if (!libraryMode) return null;
  const entries = libraryRefs?.entries || [];
  if (libraryMode === 'l1') {
    const first = entries[0];
    return (
      <span
        className="library-reuse-pill is-l1"
        data-testid="library-reuse-badge"
        data-library-mode="l1"
        title={first ? `同图同料号直接复用标准成品 #${first.id}（0 模型调用）` : '直接复用标准库成品'}
      >
        直接复用{first ? ` #${first.id}` : ''}
      </span>
    );
  }
  if (libraryMode === 'l2') {
    const first = entries[0];
    const diffCount = libraryRefs?.changed_item_ids?.length || 0;
    return (
      <span
        className="library-reuse-pill is-l2"
        data-testid="library-reuse-badge"
        data-library-mode="l2"
        title={first ? `基于标准库 #${first.id} 旧版改建（变化 ${diffCount} 项）` : '基于标准库旧版改建'}
      >
        基于 {first ? `#${first.id}` : '标准库'} 改版{diffCount > 0 ? ` (${diffCount}项变化)` : ''}
      </span>
    );
  }
  if (libraryMode === 'l3') {
    const ids = entries.map((e) => `#${e.id}`).join('、');
    return (
      <span
        className="library-reuse-pill is-l3"
        data-testid="library-reuse-badge"
        data-library-mode="l3"
        title={`参考同系列标准成品内部结构：${ids || '标准库'}`}
      >
        参考同系列 {ids || '结构'}
      </span>
    );
  }
  return null;
}

export function ApproveLibraryModal({
  taskId,
  onClose,
  onApproved,
}: {
  taskId: number;
  onClose: () => void;
  onApproved: (entry: LibraryEntry) => void;
}) {
  const [preview, setPreview] = useState<LibraryApprovalPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [drawingVersion, setDrawingVersion] = useState('');
  const [seriesKey, setSeriesKey] = useState('');
  const [approvalNote, setApprovalNote] = useState('');
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError('');
    getLibraryPreview(taskId)
      .then((res) => {
        if (!alive) return;
        setPreview(res);
        setDrawingVersion(res.suggested_drawing_version || '');
        setSeriesKey(res.suggested_series_key || '');
        setReplaceExisting(false);
      })
      .catch((err) => {
        if (alive) setError((err as Error).message || '加载入库信息失败');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [taskId]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!preview || !preview.can_approve) return;
    if (preview.existing_active_entry && !replaceExisting) {
      setError('请先勾选「确认更新旧版标准成品」');
      return;
    }
    setSubmitting(true);
    setError('');
    try {
      const entry = await approveTaskToLibrary(taskId, {
        drawing_version: drawingVersion.trim() || null,
        series_key: seriesKey.trim() || null,
        approval_note: approvalNote.trim() || null,
        replace_existing: replaceExisting,
      });
      onApproved(entry);
    } catch (err) {
      setError((err as Error).message || '纳入标准库失败');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="confirm-dialog-backdrop"
      style={{ zIndex: 1200 }}
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div
        className="confirm-dialog library-modal"
        data-testid="approve-library-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="approve-library-title"
      >
        <h3 id="approve-library-title">审核通过，纳入标准库</h3>
        {loading ? (
          <p className="muted">正在检查任务入库条件…</p>
        ) : !preview ? (
          <p className="error" role="alert">
            {error || '无法加载任务信息'}
          </p>
        ) : (
          <form onSubmit={(e) => void handleSubmit(e)} className="library-form">
            <div className="library-modal-meta">
              <span>
                料号 <code className="mono">{preview.part_number || '缺失'}</code>
              </span>
              <span title={`原图 SHA-256：${preview.drawing_sha256}`}>
                图纸编号 <code className="mono">{preview.drawing_sha256.slice(0, 12)}…</code>
              </span>
            </div>

            {!preview.can_approve && preview.block_reason ? (
              <p className="error" role="alert" data-testid="approve-block-reason">
                {preview.block_reason}
              </p>
            ) : (
              <>
                <div data-testid="approve-review-progress">
                  原始人工 {preview.manual_required_count} 项 · 已人工确认 {preview.item_review_summary?.manual_confirmed ?? 0} 项
                  {' · '}未确认 {preview.manual_required_count - (preview.item_review_summary?.manual_confirmed ?? 0)} 项
                </div>
                {Boolean((preview.item_review_summary?.pending ?? preview.manual_required_count) ||
                  preview.item_review_summary?.flagged || preview.unconfirmed_conflict_count) && (
                  <div className="library-warning-box" data-testid="approve-warning-box">
                    {[
                      (preview.item_review_summary?.pending ?? preview.manual_required_count) > 0 &&
                        `待判断 ${preview.item_review_summary?.pending ?? preview.manual_required_count} 项`,
                      Boolean(preview.item_review_summary?.flagged) && `已标问题 ${preview.item_review_summary?.flagged} 项`,
                      preview.unconfirmed_conflict_count > 0 && `未确认分歧 ${preview.unconfirmed_conflict_count} 项`,
                    ].filter(Boolean).join(' · ')}。请核对后再入库。
                  </div>
                )}

                {preview.existing_active_entry && (
                  <label className="delete-option-box is-danger" data-testid="approve-replace-box">
                    <input
                      type="checkbox"
                      checked={replaceExisting}
                      disabled={submitting}
                      onChange={(e) => setReplaceExisting(e.target.checked)}
                    />
                    <span>
                      该料号与图纸已有使用中的标准成品 #{preview.existing_active_entry.id}（审核人{' '}
                      {preview.existing_active_entry.approved_by_login}），确认用本次结果更新（旧版将自动停用）
                    </span>
                  </label>
                )}

                <label>
                  图纸版次（可修改）
                  <input
                    type="text"
                    data-testid="approve-drawing-version"
                    maxLength={64}
                    placeholder="例如 V1.0 / Rev A"
                    value={drawingVersion}
                    disabled={submitting}
                    onChange={(e) => setDrawingVersion(e.target.value)}
                  />
                </label>

                <label>
                  所属系列（自动识别，可修改；留空则仅匹配同料号）
                  <input
                    type="text"
                    data-testid="approve-series-key"
                    maxLength={160}
                    placeholder="例如 M8-CONNECTOR 或 WLDCF9-03"
                    value={seriesKey}
                    disabled={submitting}
                    onChange={(e) => setSeriesKey(e.target.value)}
                  />
                </label>

                <label>
                  审核备注（可选）
                  <textarea
                    rows={3}
                    data-testid="approve-note"
                    maxLength={2000}
                    placeholder="记录核对意见或关键修订说明"
                    value={approvalNote}
                    disabled={submitting}
                    onChange={(e) => setApprovalNote(e.target.value)}
                  />
                </label>
              </>
            )}

            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}

            <div className="confirm-dialog-actions">
              <button type="button" className="secondary" disabled={submitting} onClick={onClose}>
                取消
              </button>
              <button
                type="submit"
                data-testid="approve-library-submit"
                disabled={submitting || !preview.can_approve || (Boolean(preview.existing_active_entry) && !replaceExisting)}
              >
                {submitting ? '正在入库…' : preview.existing_active_entry ? '确认更新并入库' : '确认纳入标准库'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

export function SeriesRulesCard() {
  const [rules, setRules] = useState<LibrarySeriesRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [pattern, setPattern] = useState('');
  const [seriesKey, setSeriesKey] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadRules = useCallback(async () => {
    try {
      const list = await listLibrarySeriesRules();
      setRules(list);
      setError('');
    } catch (err) {
      setError((err as Error).message || '加载系列规则失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRules();
  }, [loadRules]);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!pattern.trim() || !seriesKey.trim()) {
      setError('请填写料号匹配规则与所属系列名称');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const created = await createLibrarySeriesRule({
        pattern: pattern.trim(),
        series_key: seriesKey.trim(),
        note: note.trim() || null,
      });
      setRules((prev) => [...prev, created]);
      setPattern('');
      setSeriesKey('');
      setNote('');
      setNotice(`已新增系列规则：${created.series_key}`);
    } catch (err) {
      setError((err as Error).message || '创建规则失败');
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(id: number) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await deleteLibrarySeriesRule(id);
      setRules((prev) => prev.filter((r) => r.id !== id));
      setNotice(`已删除规则 #${id}`);
    } catch (err) {
      setError((err as Error).message || '删除规则失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card library-series-card" data-testid="series-rules-card">
      <div className="section-title">
        <div>
          <h2>标准库 · 产品系列归类规则</h2>
        </div>
        <span className="count num">{rules.length} 条</span>
      </div>
      <p className="muted" style={{ marginTop: 0 }}>
        自动将同系列的不同料号归为一组，后续新图纸建模时可参考同系列已审核成品的内部结构。
      </p>

      {notice && (
        <p role="status" className="notice">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}

      <form className="series-rule-form" onSubmit={(e) => void handleCreate(e)}>
        <input
          type="text"
          data-testid="series-rule-pattern"
          placeholder="料号匹配规则（正则，如 ^WLDCF9-03）"
          value={pattern}
          disabled={busy}
          maxLength={160}
          onChange={(e) => setPattern(e.target.value)}
        />
        <input
          type="text"
          data-testid="series-rule-key"
          placeholder="归入系列名称（例如 WLDCF9-03）"
          value={seriesKey}
          disabled={busy}
          maxLength={160}
          onChange={(e) => setSeriesKey(e.target.value)}
        />
        <input
          type="text"
          data-testid="series-rule-note"
          placeholder="备注（可选）"
          value={note}
          disabled={busy}
          maxLength={255}
          onChange={(e) => setNote(e.target.value)}
        />
        <button type="submit" data-testid="series-rule-add" disabled={busy}>
          添加规则
        </button>
      </form>

      {loading ? (
        <p className="muted">正在加载系列规则…</p>
      ) : rules.length === 0 ? (
        <p className="muted">暂未配置自定义系列规则。</p>
      ) : (
        <div className="table-scroll">
          <table className="val-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>料号匹配规则</th>
                <th>所属系列</th>
                <th>备注</th>
                <th>创建人</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {rules.map((r) => (
                <tr key={r.id}>
                  <td className="mono">#{r.id}</td>
                  <td className="mono">{r.pattern}</td>
                  <td className="mono">{r.series_key}</td>
                  <td>{r.note || '—'}</td>
                  <td>{r.created_by_login || `#${r.created_by}`}</td>
                  <td>
                    <button
                      type="button"
                      className="secondary btn-sm"
                      disabled={busy}
                      data-testid={`series-rule-del-${r.id}`}
                      onClick={() => void handleDelete(r.id)}
                    >
                      删除
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function LibraryPanel({
  canWrite,
  onOpenTask,
}: {
  canWrite: boolean;
  onOpenTask?: (taskId: number) => void;
}) {
  const [entries, setEntries] = useState<LibraryEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [seriesFilter, setSeriesFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'active' | 'revoked'>('active');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<LibraryEntryDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const detailReqRef = useRef(0);
  const [revokeTarget, setRevokeTarget] = useState<LibraryEntry | null>(null);
  const [revokeReason, setRevokeReason] = useState('');
  const [revokeBusy, setRevokeBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const list = await listLibraryEntries({
        q: query.trim() || undefined,
        series: seriesFilter.trim() || undefined,
        status: statusFilter === 'all' ? undefined : statusFilter,
      });
      setEntries(list);
    } catch (err) {
      setError((err as Error).message || '加载标准库失败');
    } finally {
      setLoading(false);
    }
  }, [query, seriesFilter, statusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggleDetail(entryId: number) {
    if (expandedId === entryId) {
      detailReqRef.current += 1;
      setExpandedId(null);
      setDetail(null);
      setDetailLoading(false);
      return;
    }
    const reqId = ++detailReqRef.current;
    setExpandedId(entryId);
    setDetail(null);
    setDetailLoading(true);
    setError('');
    try {
      const d = await getLibraryEntryDetail(entryId);
      if (detailReqRef.current === reqId) {
        setDetail(d);
      }
    } catch (err) {
      if (detailReqRef.current === reqId) {
        setError((err as Error).message || '加载使用记录失败');
      }
    } finally {
      if (detailReqRef.current === reqId) {
        setDetailLoading(false);
      }
    }
  }

  async function confirmRevoke(e: React.FormEvent) {
    e.preventDefault();
    if (!revokeTarget) return;
    if (!revokeReason.trim()) {
      setError('请填写停用原因');
      return;
    }
    setRevokeBusy(true);
    setError('');
    try {
      const updated = await revokeLibraryEntry(revokeTarget.id, revokeReason.trim());
      setNotice(`已停用标准成品 #${updated.id}（${updated.part_number}）。`);
      setRevokeTarget(null);
      setRevokeReason('');
      if (detail?.id === updated.id) {
        setDetail({ ...detail, ...updated });
      }
      await load();
    } catch (err) {
      setError((err as Error).message || '停用失败');
    } finally {
      setRevokeBusy(false);
    }
  }

  return (
    <div className="library-page" data-testid="library-page">
      <section className="card">
        <div className="section-title">
          <div>
            <h2>标准库</h2>
            <p className="muted" style={{ margin: '4px 0 0' }}>
              存放已审核通过的标准成品；新上传相同或同系列图纸时，系统会自动复用或参考。
            </p>
          </div>
          <span className="count num">{entries.length} 条</span>
        </div>

        <div className="library-toolbar">
          <input
            type="search"
            data-testid="library-search"
            placeholder="搜索料号、所属系列或文件名"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <input
            type="text"
            data-testid="library-series-filter"
            placeholder="按所属系列筛选"
            value={seriesFilter}
            onChange={(e) => setSeriesFilter(e.target.value)}
          />
          <select
            aria-label="条目状态筛选"
            data-testid="library-status-filter"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as 'all' | 'active' | 'revoked')}
          >
            <option value="active">使用中</option>
            <option value="revoked">已停用</option>
            <option value="all">全部</option>
          </select>
          <button type="button" className="secondary btn-sm" onClick={() => void load()}>
            刷新
          </button>
        </div>

        {notice && (
          <p role="status" className="notice">
            {notice}
          </p>
        )}
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}

        {loading ? (
          <p className="muted">正在加载标准库成品…</p>
        ) : entries.length === 0 ? (
          <p className="muted" data-testid="library-empty">
            暂无符合条件的标准库成品。
          </p>
        ) : (
          <div className="table-scroll">
            <table className="val-table" data-testid="library-table">
              <thead>
                <tr>
                  <th>编号</th>
                  <th>料号</th>
                  <th>所属系列</th>
                  <th>版次</th>
                  <th>状态</th>
                  <th>审核人 / 时间</th>
                  <th>备注 / 停用原因</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => {
                  const isExpanded = expandedId === entry.id;
                  const entryDetail = detail?.id === entry.id ? detail : null;
                  return (
                    <Fragment key={entry.id}>
                      <tr
                        data-testid={`library-row-${entry.id}`}
                        className={isExpanded ? 'library-row-expanded' : ''}
                      >
                        <td className="mono">#{entry.id}</td>
                        <td>
                          <strong className="mono">{entry.part_number}</strong>
                          {entry.filename && <div className="muted small-text">{entry.filename}</div>}
                        </td>
                        <td className="mono">{entry.series_key || '—'}</td>
                        <td className="mono">{entry.drawing_version || '—'}</td>
                        <td>
                          <span className={`status ${entry.status === 'active' ? 'published' : 'failed'}`}>
                            {entry.status === 'active' ? '使用中' : '已停用'}
                          </span>
                        </td>
                        <td>
                          <div>{entry.approved_by_login || `#${entry.approved_by}`}</div>
                          <div className="muted small-text mono">{fmtTime(entry.approved_at)}</div>
                        </td>
                        <td>
                          {entry.status === 'revoked'
                            ? `停用：${entry.revoke_reason || '—'}`
                            : entry.approval_note || '—'}
                        </td>
                        <td>
                          <div className="library-row-actions">
                            <button
                              type="button"
                              className={`${isExpanded ? '' : 'secondary '}btn-sm`}
                              data-testid={`library-detail-btn-${entry.id}`}
                              aria-expanded={isExpanded}
                              title={isExpanded ? '点击收起使用记录' : '点击向下展开查看哪些新图纸用过这条标准成品'}
                              onClick={() => void toggleDetail(entry.id)}
                            >
                              {isExpanded ? '收起记录 ▴' : '使用记录 ▾'}
                            </button>
                            {canWrite && entry.status === 'active' && (
                              <button
                                type="button"
                                className="danger btn-sm"
                                data-testid={`library-revoke-btn-${entry.id}`}
                                title="停用后不再用于新图纸自动复用，不影响历史成品"
                                onClick={() => {
                                  setRevokeTarget(entry);
                                  setRevokeReason('');
                                }}
                              >
                                停用
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr className="library-detail-row" data-testid={`library-detail-row-${entry.id}`}>
                          <td colSpan={8}>
                            <div className="library-inline-detail" data-testid="library-detail-card">
                              {detailLoading && !entryDetail ? (
                                <p className="muted" style={{ margin: 0 }}>正在加载使用记录…</p>
                              ) : entryDetail ? (
                                <>
                                  <div className="library-inline-detail-head">
                                    <div className="library-modal-meta">
                                      <strong>标准成品 #{entryDetail.id} 的使用记录</strong>
                                      <span>来源任务 #{entryDetail.source_task_id}</span>
                                      <span
                                        className="muted"
                                        title={`管线签名：${entryDetail.pipeline_signature} · 原图 SHA-256：${entryDetail.drawing_sha256}`}
                                      >
                                        图纸编号 <code className="mono">{entryDetail.drawing_sha256.slice(0, 12)}…</code>
                                      </span>
                                    </div>
                                    <div className="library-row-actions">
                                      {onOpenTask && (
                                        <button
                                          type="button"
                                          className="secondary btn-sm"
                                          onClick={() => onOpenTask(entryDetail.source_task_id)}
                                        >
                                          查看来源任务
                                        </button>
                                      )}
                                      <button
                                        type="button"
                                        className="secondary btn-sm"
                                        onClick={() => void toggleDetail(entry.id)}
                                      >
                                        收起
                                      </button>
                                    </div>
                                  </div>
                                  {entryDetail.referencing_tasks.length === 0 ? (
                                    <p className="muted" style={{ margin: '8px 0 0' }}>
                                      尚无其他图纸复用或参考过这条标准成品。
                                    </p>
                                  ) : (
                                    <div className="table-scroll" style={{ marginTop: 10 }}>
                                      <table className="val-table">
                                        <thead>
                                          <tr>
                                            <th>任务编号</th>
                                            <th>复用方式</th>
                                            <th>料号</th>
                                            <th>文件名</th>
                                            <th>状态</th>
                                            <th>操作</th>
                                          </tr>
                                        </thead>
                                        <tbody>
                                          {entryDetail.referencing_tasks.map((rt) => (
                                            <tr key={rt.task_id}>
                                              <td className="mono">#{rt.task_id}</td>
                                              <td>
                                                <span className={`library-reuse-pill is-${rt.library_mode}`}>
                                                  {REUSE_MODE_TEXT[rt.library_mode] || rt.library_mode.toUpperCase()}
                                                </span>
                                              </td>
                                              <td className="mono">{rt.part_number || '—'}</td>
                                              <td>{rt.filename || '—'}</td>
                                              <td>{rt.state}</td>
                                              <td>
                                                {onOpenTask && (
                                                  <button
                                                    type="button"
                                                    className="secondary btn-sm"
                                                    onClick={() => onOpenTask(rt.task_id)}
                                                  >
                                                    查看任务
                                                  </button>
                                                )}
                                              </td>
                                            </tr>
                                          ))}
                                        </tbody>
                                      </table>
                                    </div>
                                  )}
                                </>
                              ) : (
                                <p className="muted" style={{ margin: 0 }}>未能加载使用记录，请重试。</p>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {revokeTarget && canWrite && (
        <div
          className="confirm-dialog-backdrop"
          style={{ zIndex: 1200 }}
          onClick={(e) => {
            if (e.target === e.currentTarget && !revokeBusy) setRevokeTarget(null);
          }}
        >
          <div className="confirm-dialog" data-testid="revoke-library-modal" role="dialog" aria-modal="true">
            <h3>停用标准成品 #{revokeTarget.id}</h3>
            <p className="muted">
              料号 <code className="mono">{revokeTarget.part_number}</code> 停用后，新上传的图纸将不再自动复用或参考它；历史已生成的 3D 成品不受影响。
            </p>
            <form onSubmit={(e) => void confirmRevoke(e)} className="library-form">
              <label>
                停用原因（必填）
                <textarea
                  rows={3}
                  required
                  data-testid="revoke-reason-input"
                  placeholder="请填写停用原因（例如：发现尺寸误差、已出新改版图纸等）"
                  value={revokeReason}
                  disabled={revokeBusy}
                  onChange={(e) => setRevokeReason(e.target.value)}
                />
              </label>
              <div className="confirm-dialog-actions">
                <button type="button" className="secondary" disabled={revokeBusy} onClick={() => setRevokeTarget(null)}>
                  取消
                </button>
                <button type="submit" className="danger" data-testid="confirm-revoke-btn" disabled={revokeBusy || !revokeReason.trim()}>
                  {revokeBusy ? '正在停用…' : '确认停用'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
