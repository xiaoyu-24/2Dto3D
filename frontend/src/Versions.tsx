import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import type { ItemReviewSummary } from './reviewLinkage';

type Artifact = { id: string; filename: string; sha256: string; byte_count: number };
export type VersionReviewSummary = {
  total: number;
  verified_pass: number;
  verified_fail: number;
  manual_required: number;
  unmatched: number;
  not_applicable: number;
  auto_pass_rate: number | null;
  review_status: string | null;
  conflict_count: number;
};

export type Version = {
  id: number;
  task_id?: number;
  batch_id: number;
  is_eval?: boolean;
  owner_user_id?: number;
  owner_login?: string;
  filename?: string;
  batch_created_at?: string | null;
  published_at?: string | null;
  part_number: string;
  version: string;
  geometry_revision: string;
  state: string;
  task_state?: string | null;
  library_entry_id?: number | null;
  review_summary?: VersionReviewSummary | null;
  item_review_summary?: ItemReviewSummary;
  has_notes?: boolean;
  geometry_sha256: string | null;
  files: Record<string, Artifact>;
};

type VersionReviewFilter = 'all' | 'pending' | 'issues' | 'approved';

function versionHasReviewIssues(v: Version): boolean {
  if (v.item_review_summary?.flagged) return true;
  const s = v.review_summary;
  if (!s) return false;
  return s.verified_fail > 0 || s.unmatched > 0 || s.review_status === 'disputed';
}

const FILE_ORDER = ['html', 'step', 'report'] as const;
const labels: Record<string, string> = { html: 'HTML', step: 'STEP', report: '验收报告' };
const states: Record<string, string> = {
  published: '已发布',
  partial: '部分完成',
  building: '等待/进行中',
  failed: '处理失败',
  rejected: '验收未通过',
};

export function parseUtcDate(raw?: string | null): Date | null {
  if (!raw) return null;
  let normalized = raw.trim().replace(' ', 'T');
  if (!/([zZ]|[+-]\d{2}:?\d{2})$/.test(normalized)) {
    normalized += 'Z';
  }
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatBatchTime(raw?: string | null): string {
  const date = parseUtcDate(raw);
  if (!date) return '未知时间';
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const targetStart = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const dayDiff = Math.round((todayStart - targetStart) / 86400000);
  const hhmm = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
  if (dayDiff === 0) return `今天 ${hhmm}`;
  if (dayDiff === 1) return `昨天 ${hhmm}`;
  if (date.getFullYear() === now.getFullYear()) {
    return `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${hhmm}`;
  }
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')} ${hhmm}`;
}

export function formatFullTime(raw?: string | null): string {
  const date = parseUtcDate(raw);
  return date ? date.toLocaleString('zh-CN', { hour12: false }) : '';
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export function VersionFiles({
  version,
  onPreview,
  compact = false,
}: {
  version: Version;
  onPreview?: (version: Version) => void;
  compact?: boolean;
}) {
  return (
    <div className="m2-actions">
      {onPreview && version.files.html && (
        <button type="button" className="secondary btn-sm" onClick={() => onPreview(version)}>
          预览 3D
        </button>
      )}
      {FILE_ORDER.map((kind) => {
        const file = version.files[kind];
        if (!file) return null;
        return (
          <a
            key={file.id}
            className="action-chip"
            href={`/api/artifacts/${file.id}/download`}
            title={`${file.filename} · ${formatBytes(file.byte_count)} · SHA-256 ${file.sha256}`}
          >
            {compact ? labels[kind] : `下载 ${labels[kind]}`}
            {version.state === 'partial' && '（部分）'}
          </a>
        );
      })}
    </div>
  );
}

function VersionRowMenu({
  version,
  isOpen,
  canWrite,
  busy,
  onToggle,
  onClose,
  onOpenTask,
  onDelete,
}: {
  version: Version;
  isOpen: boolean;
  canWrite: boolean;
  busy: boolean;
  onToggle: () => void;
  onClose: () => void;
  onOpenTask?: (taskId: number) => void;
  onDelete: () => void;
}) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [coords, setCoords] = useState<{ top: number; right: number; openUp: boolean }>({
    top: 0,
    right: 0,
    openUp: false,
  });

  useEffect(() => {
    if (!isOpen) return;
    const rect = triggerRef.current?.getBoundingClientRect();
    if (rect) {
      const openUp = window.innerHeight - rect.bottom < 180;
      setCoords({
        top: openUp ? rect.top - 4 : rect.bottom + 4,
        right: Math.max(8, window.innerWidth - rect.right),
        openUp,
      });
    }
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (
        menuRef.current &&
        !menuRef.current.contains(target) &&
        triggerRef.current &&
        !triggerRef.current.contains(target)
      ) {
        onClose();
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    const onScroll = () => onClose();
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [isOpen, onClose]);

  const hasFiles = FILE_ORDER.some((k) => Boolean(version.files[k]));
  const hasTaskLink = Boolean(onOpenTask && version.task_id);
  if (!hasFiles && !hasTaskLink && !canWrite) return null;

  return (
    <div className="row-menu-wrap">
      <button
        ref={triggerRef}
        type="button"
        className="icon-btn row-menu-trigger"
        aria-label={`${version.part_number} ${version.version} 更多操作`}
        aria-expanded={isOpen}
        aria-haspopup="menu"
        onClick={onToggle}
      >
        ⋯
      </button>
      {isOpen && (
        <div
          ref={menuRef}
          className={`row-menu ${coords.openUp ? 'is-up' : ''}`}
          role="menu"
          style={{
            position: 'fixed',
            top: coords.top,
            right: coords.right,
            transform: coords.openUp ? 'translateY(-100%)' : undefined,
          }}
        >
          {hasTaskLink && (
            <>
              <button
                type="button"
                role="menuitem"
                className="row-menu-item"
                data-testid={`version-open-task-${version.id}`}
                onClick={() => {
                  onClose();
                  onOpenTask!(version.task_id!);
                }}
              >
                查看任务详情 / 修改资料
              </button>
              {hasFiles && <div className="row-menu-sep" role="separator" />}
            </>
          )}
          {FILE_ORDER.map((kind) => {
            const file = version.files[kind];
            if (!file) return null;
            return (
              <a
                key={file.id}
                role="menuitem"
                className="row-menu-item"
                href={`/api/artifacts/${file.id}/download`}
                title={`${file.filename} · ${formatBytes(file.byte_count)} · SHA-256 ${file.sha256}`}
                onClick={onClose}
              >
                下载 {labels[kind]}
                {version.state === 'partial' && '（部分）'}
              </a>
            );
          })}
          {canWrite && (
            <>
              {(hasFiles || hasTaskLink) && <div className="row-menu-sep" role="separator" />}
              <button
                type="button"
                role="menuitem"
                className="row-menu-item is-danger"
                disabled={busy}
                onClick={() => {
                  onClose();
                  onDelete();
                }}
              >
                删除版本
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function Versions({
  canWrite,
  isAdmin = false,
  currentUserId,
  viewScope = 'all',
  refreshKey = 0,
  onReview,
  onPreview,
  onOpenTask,
  onDeleted,
}: {
  canWrite: boolean;
  isAdmin?: boolean;
  currentUserId?: number;
  viewScope?: 'all' | 'own';
  refreshKey?: number;
  onReview?: (version: Version, list: Version[]) => void;
  onPreview?: (version: Version, list?: Version[]) => void;
  onOpenTask?: (taskId: number) => void;
  onDeleted?: () => void;
}) {
  const [partFilter, setPartFilter] = useState('');
  const [versionFilter, setVersionFilter] = useState('');
  const [filters, setFilters] = useState('');
  const [reviewFilter, setReviewFilter] = useState<VersionReviewFilter>('all');
  const [includeEval, setIncludeEval] = useState(false);
  const [versions, setVersions] = useState<Version[]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [openMenuId, setOpenMenuId] = useState<number | null>(null);
  const [pendingDelete, setPendingDelete] = useState<Version | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams(filters);
    params.set('include_eval', includeEval ? 'true' : 'false');
    const qs = params.toString();
    const refresh = () =>
      api<Version[]>(`/versions?${qs}`)
        .then((items) => {
          if (active) setVersions(items);
        })
        .catch((failure: Error) => {
          if (active) setError(failure.message);
        });
    void refresh();
    const timer = window.setInterval(refresh, 3000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [filters, includeEval, refreshKey]);

  useEffect(() => {
    if (!pendingDelete) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault();
        setPendingDelete(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [pendingDelete, busy]);

  const reviewCounts = {
    all: versions.length,
    pending: versions.filter((v) => !v.library_entry_id).length,
    issues: versions.filter(versionHasReviewIssues).length,
    approved: versions.filter((v) => Boolean(v.library_entry_id)).length,
  };

  const visibleVersions = versions.filter((v) => {
    if (reviewFilter === 'pending') return !v.library_entry_id;
    if (reviewFilter === 'issues') return versionHasReviewIssues(v);
    if (reviewFilter === 'approved') return Boolean(v.library_entry_id);
    return true;
  });

  const selectableIds = visibleVersions.filter((v) => Object.keys(v.files).length > 0).map((v) => v.id);
  const allSelected = selectableIds.length > 0 && selectableIds.every((id) => selected.includes(id));

  function toggleAll(checked: boolean) {
    setSelected(checked ? selectableIds : []);
  }

  function applyFilters(event: React.FormEvent) {
    event.preventDefault();
    const params = new URLSearchParams();
    if (partFilter.trim()) params.set('part_number', partFilter.trim());
    if (versionFilter.trim()) params.set('version', versionFilter.trim());
    setError('');
    setNotice('');
    setSelected([]);
    setFilters(params.toString());
  }

  function resetFilters() {
    setPartFilter('');
    setVersionFilter('');
    setReviewFilter('all');
    setError('');
    setNotice('');
    setSelected([]);
    setFilters('');
  }

  async function download() {
    setBusy(true);
    setError('');
    try {
      const response = await fetch('/api/zip', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'drawing-web',
        },
        body: JSON.stringify({ version_ids: selected }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || '无法下载 ZIP');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = 'deliveries.zip';
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function confirmDeleteVersion() {
    if (!pendingDelete) return;
    const target = pendingDelete;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/versions/${target.id}`, { method: 'DELETE' });
      setVersions((prev) => prev.filter((item) => item.id !== target.id));
      setSelected((prev) => prev.filter((id) => id !== target.id));
      setPendingDelete(null);
      setNotice(`已删除成品「${target.part_number}（${target.version}）」。`);
      onDeleted?.();
    } catch (failure) {
      setError((failure as Error).message);
      setPendingDelete(null);
    } finally {
      setBusy(false);
    }
  }

  const hasFilters = Boolean(filters || partFilter.trim() || versionFilter.trim() || reviewFilter !== 'all');
  const reviewableList = visibleVersions.filter((v) => Boolean(v.files.html));

  return (
    <>
      <section className="card versions-card" data-testid="versions-view" aria-label="历史交付">
        <div className="versions-head">
          <div className="versions-head-title">
            <h2>3D 成品结果库</h2>
            <span className="count num">共 {visibleVersions.length} 条</span>
            {viewScope === 'own' && <span className="scope-chip">仅看本人上传</span>}
          </div>
          <form className="versions-inline-filter" onSubmit={applyFilters}>
            <input
              className="versions-filter-input"
              name="part_number"
              maxLength={160}
              value={partFilter}
              onChange={(e) => setPartFilter(e.target.value)}
              placeholder="料号关键字"
              aria-label="按料号筛选"
            />
            <input
              className="versions-filter-input"
              name="version"
              maxLength={192}
              value={versionFilter}
              onChange={(e) => setVersionFilter(e.target.value)}
              placeholder="版本 (如 DYN-7-R2)"
              aria-label="按版本筛选"
            />
            <button type="submit" className="btn-sm">
              查询
            </button>
            <button type="button" className="secondary btn-sm" onClick={resetFilters}>
              重置
            </button>
            <label className="versions-eval-toggle">
              <input
                type="checkbox"
                data-testid="versions-show-eval-toggle"
                checked={includeEval}
                onChange={(e) => {
                  setIncludeEval(e.target.checked);
                  setSelected([]);
                }}
              />
              <span>显示评测记录</span>
            </label>
          </form>
        </div>

        <div className="versions-review-bar" role="group" aria-label="审核状态筛选" data-testid="versions-review-filterbar">
          {(
            [
              { key: 'all', label: '全部', count: reviewCounts.all },
              { key: 'pending', label: '待审核', count: reviewCounts.pending },
              { key: 'issues', label: '有异常 / 存疑', count: reviewCounts.issues },
              { key: 'approved', label: '已入标准库', count: reviewCounts.approved },
            ] as const
          ).map((tab) => (
            <button
              key={tab.key}
              type="button"
              className={`versions-review-chip ${reviewFilter === tab.key ? 'is-active' : ''} ${
                tab.key === 'issues' && tab.count > 0 ? 'has-alert' : ''
              }`}
              data-testid={`versions-filter-${tab.key}`}
              onClick={() => {
                setReviewFilter(tab.key);
                setSelected([]);
              }}
            >
              <span>{tab.label}</span>
              <span className="num">{tab.count}</span>
            </button>
          ))}
        </div>

        {notice && (
          <p className="notice" role="status">
            {notice}
          </p>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}

        {visibleVersions.length ? (
          <div className="table-scroll versions-table-wrap">
            <table className="versions-table">
              <thead>
                <tr>
                  <th className="col-check">
                    <input
                      type="checkbox"
                      aria-label={`全选可打包版本（共 ${selectableIds.length} 项）`}
                      data-testid="versions-select-all"
                      checked={allSelected}
                      disabled={!selectableIds.length}
                      onChange={(e) => toggleAll(e.target.checked)}
                    />
                  </th>
                  <th>料号</th>
                  <th>版本 / 修订</th>
                  <th>提交时间</th>
                  <th>审核与校验</th>
                  <th>状态</th>
                  <th className="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {visibleVersions.map((item) => {
                  const timeStamp = item.batch_created_at || item.published_at;
                  const isChecked = selected.includes(item.id);
                  const summary = item.review_summary;
                  const progress = item.item_review_summary;
                  const issueCount = summary ? summary.verified_fail + summary.unmatched : 0;
                  const isRerunning = item.task_state === 'queued' || item.task_state === 'running';
                  const canOpenReview = Boolean(item.files.html && (onReview || onPreview));
                  const triggerReview = () => {
                    if (!item.files.html) return;
                    if (onReview) {
                      onReview(item, reviewableList);
                    } else if (onPreview) {
                      onPreview(item, reviewableList);
                    }
                  };
                  return (
                    <tr key={item.id} className={isChecked ? 'is-checked-row' : ''} data-testid={`version-row-${item.id}`}>
                      <td className="col-check">
                        <input
                          type="checkbox"
                          aria-label={`打包 ${item.part_number} ${item.version}`}
                          disabled={!Object.keys(item.files).length}
                          checked={isChecked}
                          onChange={(event) =>
                            setSelected(
                              event.target.checked
                                ? [...selected, item.id]
                                : selected.filter((id) => id !== item.id),
                            )
                          }
                        />
                      </td>
                      <td>
                        <div className="versions-part-cell">
                          {canOpenReview ? (
                            <button
                              type="button"
                              className="versions-part-link cell-ellipsis mono"
                              title={`点击进入审核：${item.part_number}`}
                              onClick={triggerReview}
                            >
                              {item.part_number}
                            </button>
                          ) : (
                            <strong className="cell-ellipsis mono" title={item.part_number}>
                              {item.part_number}
                            </strong>
                          )}
                          {item.is_eval && (
                            <span className="eval-badge" data-testid="eval-badge">
                              评测
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="mono num">
                        {item.version} / {item.geometry_revision}
                      </td>
                      <td className="num" title={formatFullTime(timeStamp)}>
                        {formatBatchTime(timeStamp)}
                      </td>
                      <td>
                        <div className="versions-review-cell" data-testid={`version-review-cell-${item.id}`}>
                          <div className="versions-review-badges">
                            {item.library_entry_id ? (
                              <span className="versions-audit-pill is-approved" data-testid={`version-approved-badge-${item.id}`}>
                                已入标准库 #{item.library_entry_id}
                              </span>
                            ) : isRerunning ? (
                              <span className="versions-audit-pill is-running">修改重跑中</span>
                            ) : (
                              <span className="versions-audit-pill is-pending">待审核</span>
                            )}
                            {item.has_notes && <span className="versions-audit-pill is-note">含修改说明</span>}
                          </div>
                          {summary && (
                            <div className="versions-review-metrics num">
                              <span className="is-pass">通过 {summary.verified_pass}</span>
                              {issueCount > 0 && <span className="is-issue">异常 {issueCount}</span>}
                              {summary.manual_required > 0 && (
                                <span className="is-manual">
                                  原始人工 {summary.manual_required}
                                  {progress && ` · 已确认 ${progress.manual_confirmed} · 未确认 ${progress.manual_pending + progress.manual_flagged}`}
                                </span>
                              )}
                              {progress && progress.flagged > 0 && <span className="is-issue">已标问题 {progress.flagged}</span>}
                              {summary.review_status === 'disputed' ? (
                                <span className="is-issue">双读存疑</span>
                              ) : summary.review_status === 'consistent' ? (
                                <span className="is-muted">双读一致</span>
                              ) : !summary.review_status ? <span className="is-muted">未执行二次盲读</span> : null}
                            </div>
                          )}
                        </div>
                      </td>
                      <td>
                        <span className={`status ${item.state}`}>{states[item.state] || item.state}</span>
                      </td>
                      <td className="col-actions">
                        <div className="task-actions-cell">
                          {canOpenReview && (
                            <button
                              type="button"
                              className="btn-sm versions-review-btn"
                              data-testid={`version-review-btn-${item.id}`}
                              onClick={triggerReview}
                            >
                              {item.library_entry_id ? '复审' : '审核'}
                            </button>
                          )}
                          {onPreview && item.files.html && (
                            <button
                              type="button"
                              className="secondary btn-sm"
                              data-testid={`version-preview-btn-${item.id}`}
                              onClick={() => onPreview(item, reviewableList)}
                            >
                              预览 3D
                            </button>
                          )}
                          <VersionRowMenu
                            version={item}
                            isOpen={openMenuId === item.id}
                            canWrite={canWrite && (isAdmin || !item.owner_user_id || item.owner_user_id === currentUserId)}
                            busy={busy}
                            onToggle={() => setOpenMenuId((prev) => (prev === item.id ? null : item.id))}
                            onClose={() => setOpenMenuId(null)}
                            onOpenTask={onOpenTask}
                            onDelete={() => setPendingDelete(item)}
                          />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="empty">
            <p style={{ marginBottom: hasFilters ? 10 : 0 }}>还没有符合条件的 3D 交付版本</p>
            {hasFilters && (
              <button type="button" className="secondary btn-sm" onClick={resetFilters}>
                清除筛选
              </button>
            )}
          </div>
        )}
      </section>

      {selected.length > 0 && (
        <div className="bulk-bar" role="region" aria-label="批量操作">
          <span className="num">
            已选 <strong>{selected.length}</strong> 项
          </span>
          <button type="button" className="btn-sm" disabled={busy} onClick={() => void download()}>
            {busy ? '正在打包…' : '打包下载 ZIP'}
          </button>
          <button type="button" className="secondary btn-sm" disabled={busy} onClick={() => setSelected([])}>
            取消选择
          </button>
        </div>
      )}

      {pendingDelete && canWrite && (
        <div
          className="confirm-dialog-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) setPendingDelete(null);
          }}
        >
          <div
            className="confirm-dialog"
            data-testid="confirm-version-delete-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-version-delete-title"
          >
            <h3 id="confirm-version-delete-title">确认删除 3D 成品</h3>
            <p className="muted" style={{ marginBottom: 0 }}>
              即将删除成品 <strong>{pendingDelete.part_number}</strong>（
              <code className="mono">
                {pendingDelete.version} / {pendingDelete.geometry_revision}
              </code>
              ）及其对应的离线 3D HTML、STEP 与验收报告，此操作不可撤销。
            </p>
            <div className="confirm-dialog-actions">
              <button type="button" className="secondary" disabled={busy} onClick={() => setPendingDelete(null)}>
                取消
              </button>
              <button
                type="button"
                className="danger"
                disabled={busy}
                onClick={() => void confirmDeleteVersion()}
              >
                {busy ? '正在删除…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
