import { Fragment, useEffect, useRef, useState } from 'react';
import { DynamicDetail } from './DynamicDetail';
import type { PreviewOpenOptions } from './reviewLinkage';
import { M1Evidence, m1States, m1Source } from './M1Evidence';
import { M2Evidence, m2States } from './M2Evidence';
import {
  evaluateReviewerOption,
  resolveReviewerValidationError,
  type ModelConfigState,
  type ModelProfile,
} from './ModelConfigPanel';
import { formatBatchTime, formatFullTime, type Version } from './Versions';

export type BatchRef = { id: number; created_at: string; is_eval?: boolean };
export type Progress = { task_id: number; state: string; stage_state: string; error_text: string | null };
export type Product = Progress & { part_number: string; version: string | null; version_id?: number | null };
export type TaskFile = Progress & {
  id: number;
  filename: string;
  sha256: string;
  workflow: string | null;
  source_kind: string | null;
  part_number: string | null;
  provider_name?: string | null;
  model_name?: string | null;
  version_id: number | null;
  version: string | null;
  products: Product[];
};
export type Batch = { id: number; created_at?: string | null; is_eval?: boolean; files: TaskFile[] };
export type DisplayTaskFile = TaskFile & { batch_id: number; batch_created_at: string | null; is_eval?: boolean };
export type Task = {
  id: number;
  sha256: string;
  state: string;
  workflow: string | null;
  part_number: string | null;
  attempts: number;
  checkpoint: { page_count: number; pages: { number: number; rotation: number; text: string }[] } | null;
};
export type StatusBucket = 'all' | 'active' | 'published' | 'confirm' | 'failed';
export type DeleteTarget = {
  task_id: number;
  label: string;
  part_number: string | null;
  has_version: boolean;
  stage_state: string;
};

export type DraftAttachment = {
  file: File;
  note: string;
  previewUrl?: string;
};

export type DraftFile = {
  file: File;
  targetModel: string;
  notes: string;
  attachments: DraftAttachment[];
  expanded: boolean;
  attachmentError?: string;
};

export const MAX_FILE_BYTES = 32 * 1024 * 1024;
export const MAX_ATTACHMENTS = 5;
export const MAX_USER_NOTES_LEN = 4000;
export const MAX_ATTACHMENT_NOTE_LEN = 200;

const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'webp']);

export function isImageFile(file: File): boolean {
  return file.type.startsWith('image/') || IMAGE_EXTS.has(fileExt(file.name));
}

export const states: Record<string, string> = {
  queued: '等待队列',
  processing: '正在预处理',
  modeling: 'AI 读图建模中',
  failed: '转化失败',
  version_deleted: '成品已删除',
  ...m1States,
  ...m2States,
};

export function fileExt(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : '';
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export function classifyJob(job: Progress): 'published' | 'failed' | 'confirm' | 'active' {
  if (job.state === 'published' || job.state === 'basis_frozen' || job.state === 'version_deleted') {
    return 'published';
  }
  if (
    job.state === 'failed' ||
    job.state === 'rejected' ||
    job.state === 'geometry_rejected' ||
    job.stage_state === 'failed'
  ) {
    return 'failed';
  }
  if (
    job.state === 'needs_confirmation' ||
    job.state === 'basis_recheck' ||
    job.state === 'selection_ready' ||
    job.state === 'awaiting_read' ||
    job.state === 'read_pending'
  ) {
    return 'confirm';
  }
  return 'active';
}

export function isRunningJob(job: Progress): boolean {
  return classifyJob(job) === 'active' && job.state !== 'partial';
}

function fileMatchesSearch(file: DisplayTaskFile, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  if (file.filename.toLowerCase().includes(q)) return true;
  if (file.part_number && file.part_number.toLowerCase().includes(q)) return true;
  return file.products.some((p) => p.part_number.toLowerCase().includes(q));
}

function summarizeBatch(batch: Batch) {
  const jobs = batch.files.flatMap((f) => [f, ...f.products]);
  let done = 0;
  let confirm = 0;
  let failed = 0;
  for (const job of jobs) {
    const bucket = classifyJob(job);
    if (bucket === 'published' || bucket === 'failed') done += 1;
    if (bucket === 'confirm') confirm += 1;
    if (bucket === 'failed') failed += 1;
  }
  return { total: jobs.length, done, confirm, failed };
}

export function BatchRail({
  canWrite,
  newBatchOpen,
  onToggleNewBatch,
  batches,
  batchesMap,
  progressScope,
  sidebarActiveCount,
  includeEval,
  onChangeIncludeEval,
  onSelectScope,
  railOpenMobile,
  onCloseMobile,
}: {
  canWrite: boolean;
  newBatchOpen: boolean;
  onToggleNewBatch: () => void;
  batches: BatchRef[];
  batchesMap: Record<number, Batch>;
  progressScope: 'active' | number;
  sidebarActiveCount: number;
  includeEval: boolean;
  onChangeIncludeEval: (next: boolean) => void;
  onSelectScope: (scope: 'active' | number) => void;
  railOpenMobile: boolean;
  onCloseMobile: () => void;
}) {
  const listRef = useRef<HTMLDivElement | null>(null);
  const scopeKeys: Array<'active' | number> = ['active', ...batches.map((b) => b.id)];

  function handleListKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
    event.preventDefault();
    event.stopPropagation();
    const idx = scopeKeys.findIndex((k) => k === progressScope);
    if (idx < 0) return;
    const nextIdx =
      event.key === 'ArrowDown'
        ? Math.min(scopeKeys.length - 1, idx + 1)
        : Math.max(0, idx - 1);
    if (nextIdx !== idx) {
      onSelectScope(scopeKeys[nextIdx]);
    }
  }

  return (
    <aside className={`batch-rail ${railOpenMobile ? 'is-mobile-open' : ''}`} aria-label="批次栏">
      <div className="batch-rail-top">
        {canWrite ? (
          <button
            type="button"
            className={`batch-new-btn ${newBatchOpen ? 'is-open' : ''}`}
            onClick={onToggleNewBatch}
            aria-expanded={newBatchOpen}
          >
            <span>＋ 新建批次</span>
            <kbd className="kbd-hint">N</kbd>
          </button>
        ) : (
          <div className="batch-readonly-note">只读权限 · 仅可查看与下载</div>
        )}

        <select
          aria-label="按提交时间筛选记录"
          className="sr-only progress-scope-select"
          data-testid="progress-scope-select"
          value={String(progressScope)}
          onChange={(e) => {
            const val = e.target.value;
            onSelectScope(val === 'active' ? 'active' : Number(val));
          }}
        >
          <option value="active">
            当前处理中{sidebarActiveCount > 0 ? `（${sidebarActiveCount}）` : ''}
          </option>
          {batches.map((b, idx) => (
            <option key={b.id} value={String(b.id)}>
              {formatBatchTime(b.created_at)} 提交{b.is_eval ? ' [评测]' : ''}{idx === 0 ? '（最新）' : ''}
            </option>
          ))}
        </select>

        <label className="batch-eval-toggle">
          <input
            type="checkbox"
            data-testid="workbench-show-eval-toggle"
            checked={includeEval}
            onChange={(e) => onChangeIncludeEval(e.target.checked)}
          />
          <span>显示评测记录</span>
        </label>
      </div>

      <div
        className="batch-rail-list"
        ref={listRef}
        tabIndex={0}
        role="listbox"
        aria-label="提交批次列表"
        onKeyDown={handleListKeyDown}
      >
        <button
          type="button"
          role="option"
          aria-selected={progressScope === 'active'}
          className={`batch-item ${progressScope === 'active' ? 'is-selected' : ''}`}
          onClick={() => {
            onSelectScope('active');
            onCloseMobile();
          }}
        >
          <div className="batch-item-row">
            <span className="batch-item-title">
              <span className="batch-active-dot" aria-hidden="true" />
              当前处理中
            </span>
            <span className="batch-count num">{sidebarActiveCount}</span>
          </div>
        </button>

        <div className="batch-rail-section">历史批次</div>

        {batches.length === 0 ? (
          <div className="batch-rail-empty">暂无提交记录</div>
        ) : (
          batches.map((ref) => {
            const detail = batchesMap[ref.id];
            const stats = detail ? summarizeBatch(detail) : null;
            const pct = stats && stats.total > 0 ? Math.round((stats.done / stats.total) * 100) : 0;
            const selected = progressScope === ref.id;
            return (
              <button
                key={ref.id}
                type="button"
                role="option"
                aria-selected={selected}
                className={`batch-item ${selected ? 'is-selected' : ''}`}
                title={formatFullTime(ref.created_at)}
                onClick={() => {
                  onSelectScope(ref.id);
                  onCloseMobile();
                }}
              >
                <div className="batch-item-row">
                  <span className="batch-item-time num">
                    {formatBatchTime(ref.created_at)}
                    {ref.is_eval && (
                      <span className="eval-badge" data-testid="eval-badge">
                        评测
                      </span>
                    )}
                  </span>
                  {stats && (
                    <span className="batch-item-frac num">
                      {stats.done}/{stats.total}
                    </span>
                  )}
                </div>
                {stats && (
                  <div className="batch-item-sub">
                    <span className="batch-mini-bar" aria-hidden="true">
                      <span className="batch-mini-fill" style={{ width: `${pct}%` }} />
                    </span>
                    <span className="batch-item-flags num">
                      {stats.confirm > 0 && <span className="flag-warn">▲{stats.confirm}</span>}
                      {stats.failed > 0 && <span className="flag-err">✕{stats.failed}</span>}
                    </span>
                  </div>
                )}
              </button>
            );
          })
        )}
      </div>
    </aside>
  );
}

export function NewBatchPanel({
  open,
  canWrite,
  isAdmin,
  pickerDisabled,
  isDragging,
  drafts,
  uploadBusy,
  batchesLoading,
  profiles,
  modelCfg,
  uploadProfileId,
  uploadReviewerValue,
  commonNotes,
  uploadError,
  onClose,
  onAddFiles,
  onRemoveFile,
  onClearFiles,
  onToggleDraftExpanded,
  onUpdateDraft,
  onAddDraftAttachments,
  onUpdateDraftAttachmentNote,
  onRemoveDraftAttachment,
  onChangeCommonNotes,
  onApplyCommonNotes,
  onChangeProfile,
  onChangeReviewer,
  onSubmit,
  onDragStateChange,
}: {
  open: boolean;
  canWrite: boolean;
  isAdmin: boolean;
  pickerDisabled: boolean;
  isDragging: boolean;
  drafts: DraftFile[];
  uploadBusy: boolean;
  batchesLoading: boolean;
  profiles: ModelProfile[];
  modelCfg: ModelConfigState | null;
  uploadProfileId: string;
  uploadReviewerValue: string;
  commonNotes: string;
  uploadError: string;
  onClose: () => void;
  onAddFiles: (files: File[]) => void;
  onRemoveFile: (index: number) => void;
  onClearFiles: () => void;
  onToggleDraftExpanded: (index: number) => void;
  onUpdateDraft: (index: number, patch: Partial<Pick<DraftFile, 'targetModel' | 'notes'>>) => void;
  onAddDraftAttachments: (index: number, files: File[]) => void;
  onUpdateDraftAttachmentNote: (index: number, attIndex: number, note: string) => void;
  onRemoveDraftAttachment: (index: number, attIndex: number) => void;
  onChangeCommonNotes: (notes: string) => void;
  onApplyCommonNotes: (mode: 'all' | 'empty') => void;
  onChangeProfile: (id: string) => void;
  onChangeReviewer: (value: string) => void;
  onSubmit: (event: React.FormEvent) => void;
  onDragStateChange: (dragging: boolean) => void;
}) {
  if (!open || !canWrite) return null;
  const oversizeCount = drafts.filter((d) => d.file.size > MAX_FILE_BYTES).length;
  const enabledProfiles = profiles.filter((p) => p.enabled);
  const selectedModeling = enabledProfiles.find((p) => String(p.id) === uploadProfileId) || null;
  const effectiveModelingFamily = selectedModeling ? selectedModeling.model_family : modelCfg?.model_family;
  const reviewerConflict = isAdmin
    ? resolveReviewerValidationError(
        effectiveModelingFamily,
        uploadReviewerValue,
        profiles,
        modelCfg?.default_reviewer,
      )
    : '';
  const visibleUploadError = reviewerConflict || uploadError;

  return (
    <section className="new-batch-panel" aria-label="新建上传批次">
      <div className="new-batch-head">
        <strong>新建转化批次</strong>
        <button type="button" className="secondary btn-sm" onClick={onClose} aria-label="收起新建批次面板">
          收起
        </button>
      </div>
      <form onSubmit={onSubmit}>
        <label
          className={`dropzone dropzone-compact ${isDragging ? 'is-dragging' : ''} ${pickerDisabled ? 'is-disabled' : ''}`}
          data-testid="dropzone"
          onDragEnter={(e) => {
            e.preventDefault();
            if (!pickerDisabled) onDragStateChange(true);
          }}
          onDragOver={(e) => {
            e.preventDefault();
            if (!pickerDisabled) e.dataTransfer.dropEffect = 'copy';
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            if (e.currentTarget === e.target) onDragStateChange(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            e.stopPropagation();
            onDragStateChange(false);
            if (!pickerDisabled) onAddFiles(Array.from(e.dataTransfer.files || []));
          }}
        >
          <span className="dropzone-icon" aria-hidden="true">
            <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
              <path d="M9 12V3M9 3L5.5 6.5M9 3l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M3 13.5v1a1 1 0 001 1h10a1 1 0 001-1v-1" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </span>
          <span className="dropzone-copy">
            <span className="dropzone-title">
              {isDragging ? '松开鼠标添加图纸文件' : '拖拽图纸到此处，或点击选择文件'}
            </span>
            <span className="dropzone-sub">支持 PDF / PNG / JPG / WEBP，单文件最大 32 MiB · 自动去重</span>
          </span>
          <input
            className="sr-only"
            type="file"
            accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
            multiple
            disabled={pickerDisabled}
            onChange={(e) => {
              onAddFiles(Array.from(e.target.files || []));
              e.target.value = '';
            }}
          />
        </label>

        {drafts.length > 0 && (
          <div className="file-queue" data-testid="selected-files">
            <div className="file-queue-head">
              <span className="num">已选 {drafts.length} 份图纸（可展开逐份填写目标型号、描述和补充附件）</span>
              <button
                type="button"
                className="text-button"
                data-testid="clear-selected-files"
                disabled={uploadBusy}
                onClick={onClearFiles}
              >
                清空
              </button>
            </div>
            <div className="batch-notes-bar">
              <input
                type="text"
                aria-label="统一描述"
                data-testid="batch-common-notes"
                value={commonNotes}
                onChange={(e) => onChangeCommonNotes(e.target.value)}
                placeholder="统一描述（可选）：点击右侧按钮批量填入各文件描述，不改目标型号"
                maxLength={MAX_USER_NOTES_LEN}
                disabled={uploadBusy}
              />
              <div className="batch-notes-actions">
                <button
                  type="button"
                  className="secondary btn-sm"
                  data-testid="apply-notes-all"
                  disabled={uploadBusy || !commonNotes.trim()}
                  onClick={() => onApplyCommonNotes('all')}
                >
                  应用到全部
                </button>
                <button
                  type="button"
                  className="secondary btn-sm"
                  data-testid="apply-notes-empty"
                  disabled={uploadBusy || !commonNotes.trim()}
                  onClick={() => onApplyCommonNotes('empty')}
                >
                  仅应用到空白
                </button>
              </div>
            </div>
            <ul className="file-queue-list">
              {drafts.map((draft, idx) => {
                const { file } = draft;
                const oversize = file.size > MAX_FILE_BYTES;
                const ext = (fileExt(file.name) || 'FILE').toUpperCase();
                const hasModel = Boolean(draft.targetModel.trim());
                const hasNotes = Boolean(draft.notes.trim());
                const attCount = draft.attachments.length;
                return (
                  <li
                    key={`${file.name}:${file.size}:${file.lastModified}`}
                    className={`file-queue-item ${oversize ? 'is-oversize' : ''} ${draft.expanded ? 'is-expanded' : ''}`}
                    data-testid="selected-file-item"
                  >
                    <div className="file-queue-row">
                      <span className="file-ext-badge">{ext}</span>
                      <span className="file-queue-name" title={file.name}>
                        {file.name}
                      </span>
                      <span className="file-queue-size">{formatFileSize(file.size)}</span>
                      {oversize && <span className="file-queue-warn">超限</span>}
                      {hasModel && <span className="draft-summary-pill is-model">型号 ✓</span>}
                      {hasNotes && <span className="draft-summary-pill is-notes">描述 ✓</span>}
                      {attCount > 0 && <span className="draft-summary-pill is-att">附件 {attCount}</span>}
                      <button
                        type="button"
                        className="secondary btn-sm draft-expand-btn"
                        data-testid={`draft-toggle-${idx}`}
                        aria-expanded={draft.expanded}
                        disabled={uploadBusy}
                        onClick={() => onToggleDraftExpanded(idx)}
                      >
                        {draft.expanded ? '收起' : '展开'}
                      </button>
                      <button
                        type="button"
                        className="icon-btn"
                        data-testid="remove-selected-file"
                        aria-label={`移除 ${file.name}`}
                        disabled={uploadBusy}
                        onClick={() => onRemoveFile(idx)}
                      >
                        ×
                      </button>
                    </div>

                    {draft.expanded && (
                      <div className="draft-editor" data-testid={`draft-editor-${idx}`}>
                        <label className="draft-field">
                          <span className="draft-field-label">目标型号（可选）</span>
                          <input
                            type="text"
                            data-testid={`draft-target-model-${idx}`}
                            value={draft.targetModel}
                            onChange={(e) => onUpdateDraft(idx, { targetModel: e.target.value })}
                            placeholder="例如：WLDBF0-1561G1208；或留空自动识别"
                            maxLength={1000}
                            disabled={uploadBusy}
                          />
                        </label>

                        <label className="draft-field">
                          <span className="draft-field-label-row">
                            <span className="draft-field-label">描述（可选）</span>
                            <span className="draft-char-count num">
                              {draft.notes.length} / {MAX_USER_NOTES_LEN}
                            </span>
                          </span>
                          <textarea
                            rows={3}
                            data-testid={`draft-notes-${idx}`}
                            value={draft.notes}
                            onChange={(e) => onUpdateDraft(idx, { notes: e.target.value })}
                            placeholder="例如：法兰宽度以 12.5 为准；外被为黑色 PVC；只生成 4 针版……"
                            maxLength={MAX_USER_NOTES_LEN}
                            disabled={uploadBusy}
                          />
                        </label>

                        <div className="draft-attachments">
                          <div className="draft-field-label-row">
                            <span className="draft-field-label">
                              补充附件（{attCount}/{MAX_ATTACHMENTS} · PDF / PNG / JPG / WEBP，单个 ≤32 MiB）
                            </span>
                          </div>
                          <label
                            className={`draft-att-dropzone ${uploadBusy || attCount >= MAX_ATTACHMENTS ? 'is-disabled' : ''}`}
                            onDragEnter={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                            }}
                            onDragOver={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              if (!uploadBusy && attCount < MAX_ATTACHMENTS) e.dataTransfer.dropEffect = 'copy';
                            }}
                            onDragLeave={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                            }}
                            onDrop={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              if (!uploadBusy) {
                                onAddDraftAttachments(idx, Array.from(e.dataTransfer.files || []));
                              }
                            }}
                          >
                            <span>
                              {attCount >= MAX_ATTACHMENTS
                                ? `已达上限 ${MAX_ATTACHMENTS} 个附件`
                                : '拖拽补充资料到此，或点击选择附件（规格表、实物照、局部放大图等）'}
                            </span>
                            <input
                              className="sr-only"
                              type="file"
                              data-testid={`draft-att-input-${idx}`}
                              accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
                              multiple
                              disabled={uploadBusy}
                              onChange={(e) => {
                                onAddDraftAttachments(idx, Array.from(e.target.files || []));
                                e.target.value = '';
                              }}
                            />
                          </label>

                          {draft.attachmentError && (
                            <p
                              role="alert"
                              className="draft-att-error"
                              data-testid={`draft-att-error-${idx}`}
                            >
                              {draft.attachmentError}
                            </p>
                          )}

                          {draft.attachments.length > 0 && (
                            <ul className="draft-att-list">
                              {draft.attachments.map((att, attIdx) => (
                                <li
                                  key={`${att.file.name}:${att.file.size}:${att.file.lastModified}:${attIdx}`}
                                  className="draft-att-item"
                                  data-testid={`draft-att-item-${idx}-${attIdx}`}
                                >
                                  {att.previewUrl ? (
                                    <img className="att-thumb" src={att.previewUrl} alt={att.file.name} />
                                  ) : (
                                    <span className="att-pdf-badge">PDF</span>
                                  )}
                                  <div className="draft-att-meta">
                                    <div className="draft-att-name-row">
                                      <span className="draft-att-name" title={att.file.name}>
                                        {att.file.name}
                                      </span>
                                      <span className="file-queue-size">{formatFileSize(att.file.size)}</span>
                                    </div>
                                    <input
                                      type="text"
                                      className="draft-att-note-input"
                                      data-testid={`draft-att-note-${idx}-${attIdx}`}
                                      value={att.note}
                                      onChange={(e) => onUpdateDraftAttachmentNote(idx, attIdx, e.target.value)}
                                      placeholder="说明（可选，≤200 字，如：订购编码表）"
                                      maxLength={MAX_ATTACHMENT_NOTE_LEN}
                                      disabled={uploadBusy}
                                    />
                                  </div>
                                  <button
                                    type="button"
                                    className="icon-btn"
                                    data-testid={`draft-att-remove-${idx}-${attIdx}`}
                                    aria-label={`删除附件 ${att.file.name}`}
                                    disabled={uploadBusy}
                                    onClick={() => onRemoveDraftAttachment(idx, attIdx)}
                                  >
                                    ×
                                  </button>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        <div className={`new-batch-controls ${isAdmin ? '' : 'is-no-profile'}`}>
          {isAdmin && (
            <>
              <label>
                建模模型
                <select
                  aria-label="建模模型"
                  value={uploadProfileId}
                  disabled={uploadBusy || batchesLoading}
                  onChange={(e) => onChangeProfile(e.target.value)}
                >
                  <option value="">
                    默认激活供应商{modelCfg?.configured ? `（${modelCfg.provider_name || modelCfg.model_name}）` : ''}
                  </option>
                  {enabledProfiles.map((p) => (
                    <option key={p.id} value={String(p.id)}>
                      {p.name}（{p.model_name} · {p.model_family}）{p.is_default ? ' · 默认' : ''}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                评审模型（不同源）
                <select
                  aria-label="评审模型"
                  value={uploadReviewerValue}
                  disabled={uploadBusy || batchesLoading}
                  onChange={(e) => onChangeReviewer(e.target.value)}
                >
                  <option value="">
                    {modelCfg?.default_reviewer
                      ? `跟随默认评审（${modelCfg.default_reviewer.provider_name} · ${modelCfg.default_reviewer.model_family}）`
                      : '不使用评审模型（未设默认评审）'}
                  </option>
                  <option value="none">本次不指定评审模型</option>
                  {enabledProfiles.map((p) => {
                    const opt = evaluateReviewerOption(p, effectiveModelingFamily);
                    return (
                      <option key={p.id} value={String(p.id)} disabled={opt.disabled}>
                        {p.name}（{p.model_name} · {p.model_family}）{opt.suffix}
                      </option>
                    );
                  })}
                </select>
              </label>
            </>
          )}
          <div className="new-batch-submit-wrap">
            {oversizeCount > 0 && (
              <span className="file-queue-warn num">{oversizeCount} 个文件超限将被跳过</span>
            )}
            <button
              type="submit"
              className="upload-submit"
              disabled={uploadBusy || batchesLoading || !drafts.length || Boolean(reviewerConflict)}
            >
              {uploadBusy
                ? '正在上传并入队…'
                : drafts.length
                  ? `上传 ${drafts.length} 份并启动转化`
                  : '上传并启动转化'}
            </button>
          </div>
        </div>
      </form>

      {visibleUploadError && (
        <p role="alert" className="error" style={{ marginTop: 10, marginBottom: 0 }}>
          {visibleUploadError}
        </p>
      )}
    </section>
  );
}

export function RowMenu({
  taskId,
  isTopLevel,
  isOpen,
  canWrite,
  stageState,
  version,
  onToggle,
  onClose,
  onViewDetail,
  onRetry,
  onDelete,
}: {
  taskId: number;
  isTopLevel: boolean;
  isOpen: boolean;
  canWrite: boolean;
  stageState: string;
  version?: Version;
  onToggle: () => void;
  onClose: () => void;
  onViewDetail: () => void;
  onRetry: () => void;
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
    const updatePosition = () => {
      const rect = triggerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const openUp = window.innerHeight - rect.bottom < 190;
      setCoords({
        top: openUp ? rect.top - 4 : rect.bottom + 4,
        right: Math.max(8, window.innerWidth - rect.right),
        openUp,
      });
    };
    updatePosition();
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

  return (
    <div className="row-menu-wrap" onClick={(e) => e.stopPropagation()}>
      <button
        ref={triggerRef}
        type="button"
        className="icon-btn row-menu-trigger"
        aria-label={`任务 #${taskId} 更多操作`}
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
          <button
            type="button"
            role="menuitem"
            className="row-menu-item"
            onClick={() => {
              onClose();
              onViewDetail();
            }}
          >
            查看详情
          </button>
          {version?.files.html && (
            <a
              role="menuitem"
              className="row-menu-item"
              data-testid={isTopLevel ? 'task-download-html' : undefined}
              href={`/api/artifacts/${version.files.html.id}/download`}
              title={version.files.html.filename}
              onClick={onClose}
            >
              下载 HTML
            </a>
          )}
          {version?.files.step && (
            <a
              role="menuitem"
              className="row-menu-item"
              data-testid={isTopLevel ? 'task-download-step' : undefined}
              href={`/api/artifacts/${version.files.step.id}/download`}
              title={version.files.step.filename}
              onClick={onClose}
            >
              下载 STEP
            </a>
          )}
          {canWrite && stageState === 'failed' && (
            <button
              type="button"
              role="menuitem"
              className="row-menu-item"
              onClick={() => {
                onClose();
                onRetry();
              }}
            >
              重试此项
            </button>
          )}
          {canWrite && (
            <>
              <div className="row-menu-sep" role="separator" />
              <button
                type="button"
                role="menuitem"
                className="row-menu-item is-danger"
                disabled={stageState === 'running'}
                title={stageState === 'running' ? '正在执行建模步骤，请稍后再删' : '删除任务'}
                onClick={() => {
                  onClose();
                  onDelete();
                }}
              >
                删除任务
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function TaskTable({
  files,
  showSubmittedCol,
  selectedTaskId,
  canWrite,
  versionCache,
  openMenuTaskId,
  expandedParents,
  onToggleExpand,
  onToggleMenu,
  onCloseMenu,
  onOpenTask,
  onFocusConfirm,
  onOpenPreview,
  onRetryTask,
  onRequestDelete,
}: {
  files: DisplayTaskFile[];
  showSubmittedCol: boolean;
  selectedTaskId: number | null;
  canWrite: boolean;
  versionCache: Record<number, Version>;
  openMenuTaskId: number | null;
  expandedParents: Record<number, boolean>;
  onToggleExpand: (taskId: number) => void;
  onToggleMenu: (taskId: number) => void;
  onCloseMenu: () => void;
  onOpenTask: (taskId: number) => void;
  onFocusConfirm: (taskId: number) => void;
  onOpenPreview: (versionId: number) => void;
  onRetryTask: (taskId: number) => void;
  onRequestDelete: (target: DeleteTarget) => void;
}) {
  function renderPrimaryAction(job: Progress, versionId: number | null | undefined) {
    const bucket = classifyJob(job);
    if (bucket === 'confirm') {
      return (
        <button
          type="button"
          className="btn-sm btn-confirm-outline"
          onClick={(e) => {
            e.stopPropagation();
            onFocusConfirm(job.task_id);
          }}
        >
          去确认
        </button>
      );
    }
    if (bucket === 'failed' && canWrite) {
      return (
        <button
          type="button"
          className="secondary btn-sm"
          onClick={(e) => {
            e.stopPropagation();
            onRetryTask(job.task_id);
          }}
        >
          重试
        </button>
      );
    }
    if (versionId && job.state === 'published') {
      return (
        <button
          type="button"
          className="secondary btn-sm"
          onClick={(e) => {
            e.stopPropagation();
            onOpenPreview(versionId);
          }}
        >
          预览 3D
        </button>
      );
    }
    return null;
  }

  return (
    <div className="table-scroll workbench-table-wrap">
      <table className="task-table">
        <thead>
          <tr>
            <th className="col-expand" aria-label="展开" />
            <th>文件 / 料号</th>
            <th>状态</th>
            <th className="col-model">模型</th>
            <th className="col-version">版本</th>
            {showSubmittedCol && <th className="col-submitted">提交</th>}
            <th className="col-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          {files.map((file) => {
            const hasProducts = file.products.length > 0;
            const isExpanded = hasProducts && (expandedParents[file.task_id] ?? true);
            const cachedVer = file.version_id ? versionCache[file.version_id] : undefined;
            const isSelected = selectedTaskId === file.task_id;
            const modelText = file.provider_name || file.model_name || '—';

            return (
              <Fragment key={file.task_id}>
              <tr
                className={`task-tr ${isSelected ? 'is-selected' : ''}`}
                tabIndex={0}
                onClick={() => onOpenTask(file.task_id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && e.target === e.currentTarget) {
                    e.preventDefault();
                    onOpenTask(file.task_id);
                  }
                }}
              >
                <td className="col-expand">
                  {hasProducts && (
                    <button
                      type="button"
                      className="expand-btn"
                      aria-expanded={isExpanded}
                      aria-label={isExpanded ? `收起 ${file.filename} 子产品` : `展开 ${file.filename} 子产品`}
                      onClick={(e) => {
                        e.stopPropagation();
                        onToggleExpand(file.task_id);
                      }}
                    >
                      {isExpanded ? '▾' : '▸'}
                    </button>
                  )}
                </td>
                <td className="col-file">
                  <div className="task-file-cell">
                    <div className="task-filename-row">
                      <span className="task-filename" title={file.filename}>
                        {file.filename}
                      </span>
                      {file.is_eval && (
                        <span className="eval-badge" data-testid="eval-badge">
                          评测
                        </span>
                      )}
                    </div>
                    {file.part_number && (
                      <span className="task-part-sub mono" title={file.part_number}>
                        {file.part_number}
                      </span>
                    )}
                    {file.error_text && (
                      <span className="task-err-sub" title={file.error_text}>
                        {file.error_text}
                      </span>
                    )}
                  </div>
                </td>
                <td className="col-status">
                  <div className="task-status-cell">
                    <span className={`status ${file.state}`}>{states[file.state] || file.state}</span>
                    {file.stage_state === 'running' && <div className="task-inline-progress" aria-hidden="true" />}
                  </div>
                </td>
                <td className="col-model">
                  <span className="cell-muted-ellipsis" title={modelText}>
                    {modelText}
                  </span>
                </td>
                <td className="col-version mono num">{file.version || '—'}</td>
                {showSubmittedCol && (
                  <td className="col-submitted num" title={formatFullTime(file.batch_created_at)}>
                    {formatBatchTime(file.batch_created_at)}
                  </td>
                )}
                <td className="col-actions">
                  <div className="task-actions-cell">
                    {renderPrimaryAction(file, file.version_id)}
                    <RowMenu
                      taskId={file.task_id}
                      isTopLevel
                      isOpen={openMenuTaskId === file.task_id}
                      canWrite={canWrite}
                      stageState={file.stage_state}
                      version={cachedVer}
                      onToggle={() => onToggleMenu(file.task_id)}
                      onClose={onCloseMenu}
                      onViewDetail={() => onOpenTask(file.task_id)}
                      onRetry={() => onRetryTask(file.task_id)}
                      onDelete={() =>
                        onRequestDelete({
                          task_id: file.task_id,
                          label: file.filename,
                          part_number: file.part_number,
                          has_version: Boolean(file.version_id),
                          stage_state: file.stage_state,
                        })
                      }
                    />
                  </div>
                </td>
              </tr>
              {isExpanded &&
                file.products.map((product) => {
                  const pVer = product.version_id ? versionCache[product.version_id] : undefined;
                  const pSelected = selectedTaskId === product.task_id;
                  return (
                    <tr
                      key={product.task_id}
                      className={`task-tr is-sub-row ${pSelected ? 'is-selected' : ''}`}
                      tabIndex={0}
                      onClick={() => onOpenTask(product.task_id)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && e.target === e.currentTarget) {
                          e.preventDefault();
                          onOpenTask(product.task_id);
                        }
                      }}
                    >
                      <td className="col-expand" />
                      <td className="col-file">
                        <div className="task-file-cell is-indented">
                          <span className="task-filename mono" title={product.part_number}>
                            └ {product.part_number}
                          </span>
                          {product.error_text && (
                            <span className="task-err-sub" title={product.error_text}>
                              {product.error_text}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="col-status">
                        <div className="task-status-cell">
                          <span className={`status ${product.state}`}>{states[product.state] || product.state}</span>
                          {product.stage_state === 'running' && <div className="task-inline-progress" aria-hidden="true" />}
                        </div>
                      </td>
                      <td className="col-model">—</td>
                      <td className="col-version mono num">{product.version || '—'}</td>
                      {showSubmittedCol && <td className="col-submitted">—</td>}
                      <td className="col-actions">
                        <div className="task-actions-cell">
                          {renderPrimaryAction(product, product.version_id)}
                          <RowMenu
                            taskId={product.task_id}
                            isTopLevel={false}
                            isOpen={openMenuTaskId === product.task_id}
                            canWrite={canWrite}
                            stageState={product.stage_state}
                            version={pVer}
                            onToggle={() => onToggleMenu(product.task_id)}
                            onClose={onCloseMenu}
                            onViewDetail={() => onOpenTask(product.task_id)}
                            onRetry={() => onRetryTask(product.task_id)}
                            onDelete={() =>
                              onRequestDelete({
                                task_id: product.task_id,
                                label: product.part_number,
                                part_number: product.part_number,
                                has_version: Boolean(product.version_id),
                                stage_state: product.stage_state,
                              })
                            }
                          />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function Inspector({
  detail,
  detailRecord,
  detailProgress,
  detailState,
  canWrite,
  profiles,
  modelCfg,
  focusConfirmTaskId,
  onClose,
  onPreview,
  onRequestDelete,
}: {
  detail: Task | null;
  detailRecord: DisplayTaskFile | undefined;
  detailProgress: Progress | null;
  detailState: string | undefined;
  canWrite: boolean;
  profiles: ModelProfile[];
  modelCfg: ModelConfigState | null;
  focusConfirmTaskId: number | null;
  onClose: () => void;
  onPreview: (version: Version, options?: PreviewOpenOptions) => void;
  onRequestDelete: (target: DeleteTarget) => void;
}) {
  if (!detail) return null;

  return (
    <div
      className="drawer-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        className="detail-drawer"
        data-testid="detail-drawer"
        role="dialog"
        aria-modal="true"
        aria-label={`任务 #${detail.id} 详情`}
      >
        <div className="drawer-head">
          <div className="drawer-head-title">
            <h2 className="num">#{detail.id}</h2>
            {detail.part_number && <span className="part-chip">{detail.part_number}</span>}
            <span className={`status ${detailState || detail.state}`}>
              {states[detailState || detail.state] || detailState || detail.state}
            </span>
          </div>
          <div className="m2-actions">
            {canWrite && detailProgress && (
              <button
                type="button"
                className="danger-ghost btn-sm"
                disabled={detailProgress.stage_state === 'running'}
                onClick={() =>
                  onRequestDelete({
                    task_id: detail.id,
                    label: detailRecord?.filename || detail.part_number || `任务 #${detail.id}`,
                    part_number: detail.part_number,
                    has_version: Boolean(detailRecord?.version_id),
                    stage_state: detailProgress.stage_state,
                  })
                }
              >
                删除任务
              </button>
            )}
            <button
              type="button"
              className="icon-btn"
              onClick={onClose}
              aria-label="关闭详情"
              title="关闭 (Esc)"
            >
              ×
            </button>
          </div>
        </div>

        <div className="drawer-body">
          {detail.workflow === 'dynamic' ? (
            <DynamicDetail
              key={detail.id}
              taskId={detail.id}
              canWrite={canWrite}
              profiles={profiles}
              defaultReviewer={modelCfg?.default_reviewer ?? null}
              defaultModelFamily={modelCfg?.model_family ?? null}
              focusConfirm={detail.id === focusConfirmTaskId}
              onPreview={onPreview}
            />
          ) : detail.workflow === 'm2' ? (
            <M2Evidence key={detail.id} taskId={detail.id} canWrite={canWrite} />
          ) : (
            detail.checkpoint && (
              <>
                <p>已解析 {detail.checkpoint.page_count} 页，原图与解析检查点已保存。</p>
                {detail.checkpoint.pages.map((page) => (
                  <details key={page.number}>
                    <summary>
                      第 {page.number} 页 · 旋转 {page.rotation}° · 提取文本
                    </summary>
                    <pre>{page.text || '此页没有可提取文字。'}</pre>
                  </details>
                ))}
                {detail.sha256 === m1Source && <M1Evidence key={detail.id} taskId={detail.id} canWrite={canWrite} />}
              </>
            )
          )}
        </div>
      </section>
    </div>
  );
}

export function Workbench({
  canWrite,
  isAdmin,
  batches,
  batchesMap,
  batchesLoading,
  progressScope,
  includeEval,
  statusFilter,
  searchText,
  newBatchOpen,
  scopedFiles,
  visibleFiles,
  showingFallbackLatest,
  summary,
  sidebarActiveCount,
  hasVisibleFailures,
  drafts,
  isDragging,
  uploadBusy,
  uploadError,
  uploadProfileId,
  uploadReviewerValue,
  commonNotes,
  profiles,
  modelCfg,
  progressNotice,
  progressError,
  detail,
  detailRecord,
  detailProgress,
  detailState,
  focusConfirmTaskId,
  versionCache,
  previewOpen,
  deleteDialogOpen,
  pickerDisabled,
  dragDepthRef,
  searchInputRef,
  onSelectScope,
  onChangeIncludeEval,
  onChangeStatusFilter,
  onChangeSearchText,
  onToggleNewBatch,
  onSetNewBatchOpen,
  onSetDragging,
  onAddFiles,
  onRemoveFile,
  onClearFiles,
  onToggleDraftExpanded,
  onUpdateDraft,
  onAddDraftAttachments,
  onUpdateDraftAttachmentNote,
  onRemoveDraftAttachment,
  onChangeCommonNotes,
  onApplyCommonNotes,
  onChangeProfile,
  onChangeReviewer,
  onSubmitUpload,
  onRetryTask,
  onRetryAllVisibleFailed,
  onOpenTask,
  onFocusConfirm,
  onCloseDetail,
  onOpenPreview,
  onOpenVersionPreview,
  onRequestDelete,
}: {
  canWrite: boolean;
  isAdmin: boolean;
  batches: BatchRef[];
  batchesMap: Record<number, Batch>;
  batchesLoading: boolean;
  progressScope: 'active' | number;
  includeEval: boolean;
  statusFilter: StatusBucket;
  searchText: string;
  newBatchOpen: boolean;
  scopedFiles: DisplayTaskFile[];
  visibleFiles: DisplayTaskFile[];
  showingFallbackLatest: boolean;
  summary: { all: number; active: number; published: number; confirm: number; failed: number };
  sidebarActiveCount: number;
  hasVisibleFailures: boolean;
  drafts: DraftFile[];
  isDragging: boolean;
  uploadBusy: boolean;
  uploadError: string;
  uploadProfileId: string;
  uploadReviewerValue: string;
  commonNotes: string;
  profiles: ModelProfile[];
  modelCfg: ModelConfigState | null;
  progressNotice: string;
  progressError: string;
  detail: Task | null;
  detailRecord: DisplayTaskFile | undefined;
  detailProgress: Progress | null;
  detailState: string | undefined;
  focusConfirmTaskId: number | null;
  versionCache: Record<number, Version>;
  previewOpen: boolean;
  deleteDialogOpen: boolean;
  pickerDisabled: boolean;
  dragDepthRef: React.MutableRefObject<number>;
  searchInputRef: React.RefObject<HTMLInputElement | null>;
  onSelectScope: (scope: 'active' | number) => void;
  onChangeIncludeEval: (next: boolean) => void;
  onChangeStatusFilter: (updater: StatusBucket | ((prev: StatusBucket) => StatusBucket)) => void;
  onChangeSearchText: (value: string) => void;
  onToggleNewBatch: () => void;
  onSetNewBatchOpen: (open: boolean) => void;
  onSetDragging: (dragging: boolean) => void;
  onAddFiles: (files: File[]) => void;
  onRemoveFile: (idx: number) => void;
  onClearFiles: () => void;
  onToggleDraftExpanded: (idx: number) => void;
  onUpdateDraft: (idx: number, patch: Partial<Pick<DraftFile, 'targetModel' | 'notes'>>) => void;
  onAddDraftAttachments: (idx: number, files: File[]) => void;
  onUpdateDraftAttachmentNote: (idx: number, attIdx: number, note: string) => void;
  onRemoveDraftAttachment: (idx: number, attIdx: number) => void;
  onChangeCommonNotes: (notes: string) => void;
  onApplyCommonNotes: (mode: 'all' | 'empty') => void;
  onChangeProfile: (id: string) => void;
  onChangeReviewer: (value: string) => void;
  onSubmitUpload: (event: React.FormEvent) => void;
  onRetryTask: (taskId: number) => void;
  onRetryAllVisibleFailed: () => void;
  onOpenTask: (taskId: number) => void;
  onFocusConfirm: (taskId: number) => void;
  onCloseDetail: () => void;
  onOpenPreview: (version: Version, options?: PreviewOpenOptions) => void;
  onOpenVersionPreview: (versionId: number) => void;
  onRequestDelete: (target: DeleteTarget) => void;
}) {
  const [openMenuTaskId, setOpenMenuTaskId] = useState<number | null>(null);
  const [expandedParents, setExpandedParents] = useState<Record<number, boolean>>({});
  const [railOpenMobile, setRailOpenMobile] = useState(false);

  const filteredFiles = visibleFiles.filter((file) => fileMatchesSearch(file, searchText));
  const currentBatch = typeof progressScope === 'number' ? batches.find((b) => b.id === progressScope) : null;

  useEffect(() => {
    if (!detail || previewOpen || deleteDialogOpen) return;
    const orderedTaskIds: number[] = [];
    for (const file of filteredFiles) {
      orderedTaskIds.push(file.task_id);
      if (file.products.length > 0 && (expandedParents[file.task_id] ?? true)) {
        for (const product of file.products) {
          orderedTaskIds.push(product.task_id);
        }
      }
    }
    if (!orderedTaskIds.length) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable ||
          target.closest('.batch-rail-list'))
      ) {
        return;
      }
      const idx = orderedTaskIds.indexOf(detail.id);
      if (idx < 0) return;
      event.preventDefault();
      const nextIdx =
        event.key === 'ArrowDown'
          ? Math.min(orderedTaskIds.length - 1, idx + 1)
          : Math.max(0, idx - 1);
      if (nextIdx !== idx) {
        onOpenTask(orderedTaskIds[nextIdx]);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [detail, previewOpen, deleteDialogOpen, filteredFiles, expandedParents, onOpenTask]);

  return (
    <div
      className="workbench"
      onDragEnter={(e) => {
        if (!canWrite || pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        dragDepthRef.current += 1;
        onSetDragging(true);
      }}
      onDragOver={(e) => {
        if (!canWrite || pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
      }}
      onDragLeave={(e) => {
        if (!canWrite || pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
        if (dragDepthRef.current === 0) onSetDragging(false);
      }}
      onDrop={(e) => {
        if (!canWrite || pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        dragDepthRef.current = 0;
        onSetDragging(false);
        const dropped = Array.from(e.dataTransfer.files || []);
        if (dropped.length) {
          onSetNewBatchOpen(true);
          onAddFiles(dropped);
        }
      }}
    >
      {isDragging && canWrite && !pickerDisabled && (
        <div className="workbench-drop-overlay" aria-hidden="true">
          <div className="workbench-drop-box">
            <strong>松开鼠标导入图纸</strong>
            <span>支持 PDF / PNG / JPG / WEBP，将自动展开新建批次面板</span>
          </div>
        </div>
      )}

      <BatchRail
        canWrite={canWrite}
        newBatchOpen={newBatchOpen}
        onToggleNewBatch={onToggleNewBatch}
        batches={batches}
        batchesMap={batchesMap}
        progressScope={progressScope}
        sidebarActiveCount={sidebarActiveCount}
        includeEval={includeEval}
        onChangeIncludeEval={onChangeIncludeEval}
        onSelectScope={onSelectScope}
        railOpenMobile={railOpenMobile}
        onCloseMobile={() => setRailOpenMobile(false)}
      />

      <section className="workbench-center" aria-label="任务工作区">
        <NewBatchPanel
          open={newBatchOpen}
          canWrite={canWrite}
          isAdmin={isAdmin}
          pickerDisabled={pickerDisabled}
          isDragging={isDragging}
          drafts={drafts}
          uploadBusy={uploadBusy}
          batchesLoading={batchesLoading}
          profiles={profiles}
          modelCfg={modelCfg}
          uploadProfileId={uploadProfileId}
          uploadReviewerValue={uploadReviewerValue}
          commonNotes={commonNotes}
          uploadError={uploadError}
          onClose={() => onSetNewBatchOpen(false)}
          onAddFiles={onAddFiles}
          onRemoveFile={onRemoveFile}
          onClearFiles={onClearFiles}
          onToggleDraftExpanded={onToggleDraftExpanded}
          onUpdateDraft={onUpdateDraft}
          onAddDraftAttachments={onAddDraftAttachments}
          onUpdateDraftAttachmentNote={onUpdateDraftAttachmentNote}
          onRemoveDraftAttachment={onRemoveDraftAttachment}
          onChangeCommonNotes={onChangeCommonNotes}
          onApplyCommonNotes={onApplyCommonNotes}
          onChangeProfile={onChangeProfile}
          onChangeReviewer={onChangeReviewer}
          onSubmit={onSubmitUpload}
          onDragStateChange={onSetDragging}
        />

        <div className="workbench-toolbar">
          <div className="workbench-toolbar-left">
            <button
              type="button"
              className="secondary btn-sm batch-rail-mobile-btn"
              onClick={() => setRailOpenMobile((v) => !v)}
              aria-expanded={railOpenMobile}
            >
              批次 ▾
            </button>
            <div className="segmented-filter" data-testid="batch-summary" role="group" aria-label="按状态筛选任务">
              <button
                type="button"
                className={`seg-btn ${statusFilter === 'all' ? 'is-active' : ''}`}
                onClick={() => onChangeStatusFilter('all')}
              >
                <span>全部</span>
                <strong className="num">{summary.all}</strong>
              </button>
              <button
                type="button"
                className={`seg-btn tone-info ${statusFilter === 'active' ? 'is-active' : ''}`}
                onClick={() => onChangeStatusFilter((prev) => (prev === 'active' ? 'all' : 'active'))}
              >
                <span className="seg-dot" aria-hidden="true" />
                <span>进行中</span>
                <strong className="num">{summary.active}</strong>
              </button>
              <button
                type="button"
                className={`seg-btn tone-ok ${statusFilter === 'published' ? 'is-active' : ''}`}
                onClick={() => onChangeStatusFilter((prev) => (prev === 'published' ? 'all' : 'published'))}
              >
                <span className="seg-dot" aria-hidden="true" />
                <span>已发布</span>
                <strong className="num">{summary.published}</strong>
              </button>
              <button
                type="button"
                className={`seg-btn tone-warn ${statusFilter === 'confirm' ? 'is-active' : ''}`}
                onClick={() => onChangeStatusFilter((prev) => (prev === 'confirm' ? 'all' : 'confirm'))}
              >
                <span className="seg-dot" aria-hidden="true" />
                <span>待确认</span>
                <strong className="num">{summary.confirm}</strong>
              </button>
              <button
                type="button"
                className={`seg-btn tone-err ${statusFilter === 'failed' ? 'is-active' : ''}`}
                onClick={() => onChangeStatusFilter((prev) => (prev === 'failed' ? 'all' : 'failed'))}
              >
                <span className="seg-dot" aria-hidden="true" />
                <span>失败</span>
                <strong className="num">{summary.failed}</strong>
              </button>
            </div>
          </div>

          <div className="workbench-toolbar-right">
            <div className="search-input-wrap">
              <input
                ref={searchInputRef}
                type="search"
                className="workbench-search"
                value={searchText}
                onChange={(e) => onChangeSearchText(e.target.value)}
                placeholder="筛选文件名 / 料号 (/)"
                aria-label="按文件名或料号搜索"
              />
            </div>
            {canWrite && hasVisibleFailures && (
              <button
                type="button"
                className="secondary btn-sm"
                onClick={onRetryAllVisibleFailed}
              >
                重试失败项
              </button>
            )}
          </div>
        </div>

        {progressNotice && (
          <p role="status" className="notice workbench-inline-alert">
            {progressNotice}
          </p>
        )}
        {progressError && (
          <p role="alert" className="error workbench-inline-alert">
            {progressError}
          </p>
        )}

        {progressScope === 'active' && showingFallbackLatest && batches[0] && (
          <div className="workbench-fallback-note">
            当前无进行中任务，正展示最近一次提交（
            <span className="num">{formatBatchTime(batches[0].created_at)}</span>）结果
          </div>
        )}
        {typeof progressScope === 'number' && currentBatch && (
          <div className="workbench-fallback-note">
            批次时间：<span className="num">{formatBatchTime(currentBatch.created_at)}</span>
            {' · '}共 <span className="num">{scopedFiles.length}</span> 份图纸
          </div>
        )}

        <div className="workbench-table-scroll">
          {batchesLoading ? (
            <div className="empty">正在加载任务队列…</div>
          ) : !filteredFiles.length ? (
            <div className="empty">
              {searchText.trim()
                ? '没有匹配当前关键字的任务，可清空搜索框查看全部。'
                : statusFilter !== 'all'
                  ? '当前筛选条件下没有任务，可点击「全部」恢复显示。'
                  : '暂无转化任务记录，点击左上角「＋ 新建批次」上传图纸即可开始。'}
            </div>
          ) : (
            <TaskTable
              files={filteredFiles}
              showSubmittedCol={progressScope === 'active'}
              selectedTaskId={detail?.id ?? null}
              canWrite={canWrite}
              versionCache={versionCache}
              openMenuTaskId={openMenuTaskId}
              expandedParents={expandedParents}
              onToggleExpand={(id) =>
                setExpandedParents((prev) => ({ ...prev, [id]: !(prev[id] ?? true) }))
              }
              onToggleMenu={(id) => setOpenMenuTaskId((prev) => (prev === id ? null : id))}
              onCloseMenu={() => setOpenMenuTaskId(null)}
              onOpenTask={onOpenTask}
              onFocusConfirm={onFocusConfirm}
              onOpenPreview={(vid) => void onOpenVersionPreview(vid)}
              onRetryTask={onRetryTask}
              onRequestDelete={onRequestDelete}
            />
          )}
        </div>
      </section>

      <Inspector
        detail={detail}
        detailRecord={detailRecord}
        detailProgress={detailProgress}
        detailState={detailState}
        canWrite={canWrite}
        profiles={profiles}
        modelCfg={modelCfg}
        focusConfirmTaskId={focusConfirmTaskId}
        onClose={onCloseDetail}
        onPreview={onOpenPreview}
        onRequestDelete={onRequestDelete}
      />
    </div>
  );
}
