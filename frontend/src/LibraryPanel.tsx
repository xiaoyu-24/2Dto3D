import { useCallback, useEffect, useState } from 'react';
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
        title={first ? `L1 精确复用正式库条目 #${first.id}（0 模型调用）` : 'L1 精确复用正式库'}
      >
        L1 复用{first ? ` #${first.id}` : ''}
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
        title={first ? `L2 基于正式库 #${first.id} 旧脚本修改（变化 ${diffCount} 项）` : 'L2 基于正式库修改'}
      >
        L2 基于 {first ? `#${first.id}` : '正式库'} 修改{diffCount > 0 ? ` (${diffCount}项变化)` : ''}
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
        title={`L3 同系列参考：${ids || '正式库'}`}
      >
        L3 参考 {ids || '同系列'}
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
      setError('请先勾选「确认替换旧条目」');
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
      setError((err as Error).message || '纳入正式库失败');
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
        <h3 id="approve-library-title">审核通过，纳入正式库</h3>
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
              <span>
                原图 SHA <code className="mono">{preview.drawing_sha256.slice(0, 12)}…</code>
              </span>
            </div>

            {!preview.can_approve && preview.block_reason ? (
              <p className="error" role="alert" data-testid="approve-block-reason">
                {preview.block_reason}
              </p>
            ) : (
              <>
                <div className="library-warning-box" data-testid="approve-warning-box">
                  仍有 <strong>{preview.manual_required_count}</strong> 项需人工核对、
                  <strong>{preview.unconfirmed_conflict_count}</strong> 项未确认分歧，确认已核对？
                </div>

                {preview.existing_active_entry && (
                  <label className="delete-option-box is-danger" data-testid="approve-replace-box">
                    <input
                      type="checkbox"
                      checked={replaceExisting}
                      disabled={submitting}
                      onChange={(e) => setReplaceExisting(e.target.checked)}
                    />
                    <span>
                      同料号与同原图已存在生效条目 #{preview.existing_active_entry.id}（审核人{' '}
                      {preview.existing_active_entry.approved_by_login}），确认替换旧条目（旧条目将自动撤回）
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
                  系列键（自动推导，可修改；留空则仅参与 L1/L2）
                  <input
                    type="text"
                    data-testid="approve-series-key"
                    maxLength={160}
                    placeholder="例如 WLDCF9-03X110059"
                    value={seriesKey}
                    disabled={submitting}
                    onChange={(e) => setSeriesKey(e.target.value)}
                  />
                </label>

                <label>
                  审核备注（可选，写入纠正日志）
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
                {submitting ? '正在入库…' : preview.existing_active_entry ? '确认替换并入库' : '确认纳入正式库'}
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
      setError('请填写料号正则与系列键');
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
          <h2>正式库系列规则</h2>
        </div>
        <span className="count num">{rules.length} 条</span>
      </div>
      <p className="muted" style={{ marginTop: 0 }}>
        当图纸本身不含通配料号模板时，按顺序用下方正则表达式推导系列键，用于 L3 同系列结构参考。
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
          placeholder="料号正则（例如 ^WLDCF9-03）"
          value={pattern}
          disabled={busy}
          maxLength={160}
          onChange={(e) => setPattern(e.target.value)}
        />
        <input
          type="text"
          data-testid="series-rule-key"
          placeholder="系列键（例如 WLDCF9-03）"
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
                <th>料号正则</th>
                <th>系列键</th>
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
  const [detail, setDetail] = useState<LibraryEntryDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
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
      setError((err as Error).message || '加载正式库失败');
    } finally {
      setLoading(false);
    }
  }, [query, seriesFilter, statusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function openDetail(entryId: number) {
    setDetailLoading(true);
    setError('');
    try {
      const d = await getLibraryEntryDetail(entryId);
      setDetail(d);
    } catch (err) {
      setError((err as Error).message || '加载条目详情失败');
    } finally {
      setDetailLoading(false);
    }
  }

  async function confirmRevoke(e: React.FormEvent) {
    e.preventDefault();
    if (!revokeTarget) return;
    if (!revokeReason.trim()) {
      setError('请填写撤回原因');
      return;
    }
    setRevokeBusy(true);
    setError('');
    try {
      const updated = await revokeLibraryEntry(revokeTarget.id, revokeReason.trim());
      setNotice(`已撤回正式库条目 #${updated.id}（${updated.part_number}）。`);
      setRevokeTarget(null);
      setRevokeReason('');
      if (detail?.id === updated.id) {
        setDetail({ ...detail, ...updated });
      }
      await load();
    } catch (err) {
      setError((err as Error).message || '撤回失败');
    } finally {
      setRevokeBusy(false);
    }
  }

  return (
    <div className="library-page" data-testid="library-page">
      <section className="card">
        <div className="section-title">
          <div>
            <h2>经审核正式库</h2>
          </div>
          <span className="count num">{entries.length} 条</span>
        </div>

        <div className="library-toolbar">
          <input
            type="search"
            data-testid="library-search"
            placeholder="搜索料号、系列键或文件名"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <input
            type="text"
            data-testid="library-series-filter"
            placeholder="按系列键筛选"
            value={seriesFilter}
            onChange={(e) => setSeriesFilter(e.target.value)}
          />
          <select
            aria-label="条目状态筛选"
            data-testid="library-status-filter"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as 'all' | 'active' | 'revoked')}
          >
            <option value="active">仅生效中</option>
            <option value="revoked">已撤回</option>
            <option value="all">全部状态</option>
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
          <p className="muted">正在加载正式库条目…</p>
        ) : entries.length === 0 ? (
          <p className="muted" data-testid="library-empty">
            暂无符合条件的正式库条目。
          </p>
        ) : (
          <div className="table-scroll">
            <table className="val-table" data-testid="library-table">
              <thead>
                <tr>
                  <th>条目</th>
                  <th>料号</th>
                  <th>系列键</th>
                  <th>版次</th>
                  <th>状态</th>
                  <th>审核人 / 时间</th>
                  <th>备注 / 撤回原因</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => (
                  <tr key={entry.id} data-testid={`library-row-${entry.id}`}>
                    <td className="mono">#{entry.id}</td>
                    <td>
                      <strong className="mono">{entry.part_number}</strong>
                      {entry.filename && <div className="muted small-text">{entry.filename}</div>}
                    </td>
                    <td className="mono">{entry.series_key || '—'}</td>
                    <td className="mono">{entry.drawing_version || '—'}</td>
                    <td>
                      <span className={`status ${entry.status === 'active' ? 'published' : 'failed'}`}>
                        {entry.status === 'active' ? '生效中' : '已撤回'}
                      </span>
                    </td>
                    <td>
                      <div>{entry.approved_by_login || `#${entry.approved_by}`}</div>
                      <div className="muted small-text mono">{fmtTime(entry.approved_at)}</div>
                    </td>
                    <td>
                      {entry.status === 'revoked'
                        ? `撤回：${entry.revoke_reason || '—'}`
                        : entry.approval_note || '—'}
                    </td>
                    <td>
                      <div className="library-row-actions">
                        <button
                          type="button"
                          className="secondary btn-sm"
                          data-testid={`library-detail-btn-${entry.id}`}
                          onClick={() => void openDetail(entry.id)}
                        >
                          引用任务
                        </button>
                        {canWrite && entry.status === 'active' && (
                          <button
                            type="button"
                            className="danger btn-sm"
                            data-testid={`library-revoke-btn-${entry.id}`}
                            onClick={() => {
                              setRevokeTarget(entry);
                              setRevokeReason('');
                            }}
                          >
                            撤回
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {(detail || detailLoading) && (
        <section className="card" data-testid="library-detail-card">
          <div className="section-title">
            <div>
              <h2>{detail ? `条目 #${detail.id} · ${detail.part_number} 的引用记录` : '正在加载引用记录…'}</h2>
            </div>
            <button type="button" className="secondary btn-sm" onClick={() => setDetail(null)}>
              关闭
            </button>
          </div>
          {detail && (
            <>
              <div className="library-modal-meta" style={{ marginBottom: 12 }}>
                <span>源任务 #{detail.source_task_id}</span>
                <span>签名 <code className="mono">{detail.pipeline_signature}</code></span>
                <span>原图 SHA <code className="mono">{detail.drawing_sha256.slice(0, 12)}…</code></span>
                {onOpenTask && (
                  <button
                    type="button"
                    className="secondary btn-sm"
                    onClick={() => onOpenTask(detail.source_task_id)}
                  >
                    打开源任务
                  </button>
                )}
              </div>
              {detail.referencing_tasks.length === 0 ? (
                <p className="muted">尚无其他任务引用过此条目。</p>
              ) : (
                <div className="table-scroll">
                  <table className="val-table">
                    <thead>
                      <tr>
                        <th>任务 ID</th>
                        <th>复用档位</th>
                        <th>料号</th>
                        <th>文件名</th>
                        <th>状态</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.referencing_tasks.map((rt) => (
                        <tr key={rt.task_id}>
                          <td className="mono">#{rt.task_id}</td>
                          <td>
                            <span className={`library-reuse-pill is-${rt.library_mode}`}>
                              {rt.library_mode.toUpperCase()}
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
          )}
        </section>
      )}

      {revokeTarget && canWrite && (
        <div
          className="confirm-dialog-backdrop"
          style={{ zIndex: 1200 }}
          onClick={(e) => {
            if (e.target === e.currentTarget && !revokeBusy) setRevokeTarget(null);
          }}
        >
          <div className="confirm-dialog" data-testid="revoke-library-modal" role="dialog" aria-modal="true">
            <h3>撤回正式库条目 #{revokeTarget.id}</h3>
            <p className="muted">
              料号 <code className="mono">{revokeTarget.part_number}</code> 撤回后，新任务不再命中该条目；历史已交付任务不受影响。
            </p>
            <form onSubmit={(e) => void confirmRevoke(e)} className="library-form">
              <label>
                撤回原因（必填）
                <textarea
                  rows={3}
                  required
                  data-testid="revoke-reason-input"
                  placeholder="请填写撤回原因"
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
                  {revokeBusy ? '正在撤回…' : '确认撤回'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
