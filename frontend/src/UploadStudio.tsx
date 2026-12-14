import { useEffect, useRef, useState } from 'react';
import { fileExt, MAX_ATTACHMENTS, MAX_FILE_BYTES, useAttachmentPaste } from './attachments';
import {
  evaluateReviewerOption,
  resolveReviewerValidationError,
  type ModelConfigState,
  type ModelProfile,
} from './ModelConfigPanel';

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
  previewUrl?: string;
  attachmentError?: string;
  uploadError?: string;
};

export { fileExt, MAX_ATTACHMENTS, MAX_FILE_BYTES } from './attachments';
export const MAX_USER_NOTES_LEN = 4000;
export const MAX_ATTACHMENT_NOTE_LEN = 200;

const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'webp']);

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export function isImageFile(file: File): boolean {
  return file.type.startsWith('image/') || IMAGE_EXTS.has(fileExt(file.name));
}

export function UploadStudio({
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
  dragDepthRef,
  onSetDragging,
  onAddFiles,
  onRemoveFile,
  onClearFiles,
  onUpdateDraft,
  onAddDraftAttachments,
  onUpdateDraftAttachmentNote,
  onRemoveDraftAttachment,
  onChangeCommonNotes,
  onApplyCommonNotes,
  onChangeProfile,
  onChangeReviewer,
  onSubmit,
}: {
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
  dragDepthRef: React.MutableRefObject<number>;
  onSetDragging: (dragging: boolean) => void;
  onAddFiles: (files: File[]) => void;
  onRemoveFile: (index: number) => void;
  onClearFiles: () => void;
  onUpdateDraft: (index: number, patch: Partial<Pick<DraftFile, 'targetModel' | 'notes'>>) => void;
  onAddDraftAttachments: (index: number, files: File[]) => void;
  onUpdateDraftAttachmentNote: (index: number, attIndex: number, note: string) => void;
  onRemoveDraftAttachment: (index: number, attIndex: number) => void;
  onChangeCommonNotes: (notes: string) => void;
  onApplyCommonNotes: (mode: 'all' | 'empty') => void;
  onChangeProfile: (id: string) => void;
  onChangeReviewer: (value: string) => void;
  onSubmit: (event: React.FormEvent) => void;
}) {
  const [activeIndex, setActiveIndex] = useState(0);
  const [commonBarOpen, setCommonBarOpen] = useState(false);
  const [attDragging, setAttDragging] = useState(false);
  const prevDraftCountRef = useRef(drafts.length);
  const editorPaneRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (drafts.length === 0) {
      setActiveIndex(0);
      setCommonBarOpen(false);
    } else if (prevDraftCountRef.current === 0 && drafts.length > 0) {
      setActiveIndex(0);
    } else if (activeIndex >= drafts.length) {
      setActiveIndex(drafts.length - 1);
    }
    prevDraftCountRef.current = drafts.length;
  }, [drafts.length, activeIndex]);

  useEffect(() => {
    if (editorPaneRef.current) {
      editorPaneRef.current.scrollTop = 0;
    }
  }, [activeIndex]);

  const safeIndex = drafts.length > 0 ? Math.min(activeIndex, drafts.length - 1) : 0;
  const activeDraft = drafts[safeIndex] ?? null;
  const attachmentInputRef = useAttachmentPaste(
    canWrite && activeDraft && !uploadBusy ? (files) => onAddDraftAttachments(safeIndex, files) : null,
  );

  if (!canWrite) return null;

  const oversizeCount = drafts.filter((d) => d.file.size > MAX_FILE_BYTES).length;
  const failedCount = drafts.filter((d) => Boolean(d.uploadError)).length;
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

  function renderModelSelects() {
    if (!isAdmin) return null;
    return (
      <div className="studio-model-selects">
        <label className="studio-inline-select">
          <span>建模模型</span>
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
        <label className="studio-inline-select">
          <span>评审模型</span>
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
      </div>
    );
  }

  return (
    <div
      className={`upload-studio ${drafts.length > 0 ? 'has-drafts' : 'is-empty'}`}
      data-testid="upload-studio"
      onDragEnter={(e) => {
        if (pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        dragDepthRef.current += 1;
        onSetDragging(true);
      }}
      onDragOver={(e) => {
        if (pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
      }}
      onDragLeave={(e) => {
        if (pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
        if (dragDepthRef.current === 0) onSetDragging(false);
      }}
      onDrop={(e) => {
        if (pickerDisabled) return;
        if (!e.dataTransfer?.types?.includes('Files')) return;
        e.preventDefault();
        dragDepthRef.current = 0;
        onSetDragging(false);
        const dropped = Array.from(e.dataTransfer.files || []);
        if (dropped.length) onAddFiles(dropped);
      }}
    >
      {isDragging && !pickerDisabled && (
        <div className="workbench-drop-overlay" aria-hidden="true">
          <div className="workbench-drop-box">
            <strong>松开鼠标添加到待上传清单</strong>
            <span>支持 PDF / PNG / JPG / WEBP，单文件最大 32 MiB · 自动去重</span>
          </div>
        </div>
      )}

      {drafts.length === 0 ? (
        <section className="studio-empty-shell" aria-label="上传机械图纸">
          <div className="studio-empty-card">
            <div className="studio-empty-head">
              <h2>上传图纸并逐份配置转化参数</h2>
              <p className="muted">
                支持一次选择多份图纸，随后在宽敞的分栏视图中为每份图纸分别填写目标型号、补充描述与最多 5 个参考附件。
              </p>
            </div>

            <label
              className={`dropzone studio-hero-dropzone ${isDragging ? 'is-dragging' : ''} ${pickerDisabled ? 'is-disabled' : ''}`}
              data-testid="dropzone"
            >
              <span className="dropzone-icon studio-hero-icon" aria-hidden="true">
                <svg width="26" height="26" viewBox="0 0 24 24" fill="none">
                  <path
                    d="M12 16V4M12 4L7.5 8.5M12 4l4.5 4.5"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  <path
                    d="M4 17v1.5A1.5 1.5 0 005.5 20h13a1.5 1.5 0 001.5-1.5V17"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                  />
                </svg>
              </span>
              <span className="dropzone-title">
                {isDragging ? '松开鼠标添加图纸文件' : '拖拽机械图纸到此处，或点击选择文件'}
              </span>
              <span className="dropzone-sub">
                支持 PDF / PNG / JPG / WEBP，单文件最大 32 MiB · 可一次选择多份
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

            {isAdmin && (
              <div className="studio-empty-models">
                {renderModelSelects()}
              </div>
            )}

            {visibleUploadError && (
              <p role="alert" className="error" style={{ marginTop: 12, marginBottom: 0 }}>
                {visibleUploadError}
              </p>
            )}

            <div className="studio-tips-strip">
              <div className="studio-tip-item">
                <strong>逐图补充描述</strong>
                <span>可直接纠偏图纸笔误、指定颜色/材质或限定生成型号，优先级高于主图与附件。</span>
              </div>
              <div className="studio-tip-item">
                <strong>补充参考附件</strong>
                <span>每份图纸支持最多 5 个规格表、编码表、实物照或局部放大图（PDF 渲染前 4 页）。</span>
              </div>
              <div className="studio-tip-item">
                <strong>切页不丢草稿</strong>
                <span>配置期间可随时切换查看「任务与批次」或「成品库」，返回后草稿完整保留。</span>
              </div>
            </div>
          </div>
        </section>
      ) : (
        <form className="studio-workspace" onSubmit={onSubmit}>
          <header className="studio-topbar">
            <div className="studio-topbar-left">
              <span className="studio-count-title num">
                已选 <strong>{drafts.length}</strong> 份图纸
              </span>
              <label
                className={`secondary btn-sm studio-add-more-btn ${pickerDisabled ? 'is-disabled' : ''}`}
                data-testid="studio-add-more"
              >
                <span>＋ 添加图纸</span>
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
              <button
                type="button"
                className={`secondary btn-sm ${commonBarOpen ? 'is-active-tool' : ''}`}
                data-testid="toggle-common-notes-btn"
                aria-expanded={commonBarOpen}
                disabled={uploadBusy}
                onClick={() => setCommonBarOpen((v) => !v)}
              >
                统一描述 {commonBarOpen ? '▴' : '▾'}
              </button>
              <button
                type="button"
                className="text-button"
                data-testid="clear-selected-files"
                disabled={uploadBusy}
                onClick={onClearFiles}
              >
                清空
              </button>
              {oversizeCount > 0 && (
                <span className="file-queue-warn num">{oversizeCount} 份超 32 MiB 将跳过</span>
              )}
              {failedCount > 0 && (
                <span className="file-queue-warn num">{failedCount} 份提交失败已保留</span>
              )}
            </div>

            <div className="studio-topbar-right">
              {renderModelSelects()}
              <button
                type="submit"
                className="upload-submit studio-submit-btn"
                disabled={uploadBusy || batchesLoading || !drafts.length || Boolean(reviewerConflict)}
              >
                {uploadBusy ? '正在上传并入队…' : `上传 ${drafts.length} 份并启动转化`}
              </button>
            </div>
          </header>

          {commonBarOpen && (
            <div className="studio-common-bar" data-testid="batch-common-notes-panel">
              <input
                type="text"
                aria-label="统一描述"
                data-testid="batch-common-notes"
                value={commonNotes}
                onChange={(e) => onChangeCommonNotes(e.target.value)}
                placeholder="统一描述（可选）：点击右侧按钮批量填入各文件描述，不覆盖各自的目标型号"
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
          )}

          {visibleUploadError && (
            <p role="alert" className="error studio-inline-error">
              {visibleUploadError}
            </p>
          )}

          <div className="studio-body">
            {/* Left pane: selectable draft file list */}
            <aside className="studio-list-pane" aria-label="待上传图纸清单">
              <div
                className="studio-file-list"
                data-testid="selected-files"
                role="listbox"
                aria-label="待上传图纸"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    setActiveIndex((prev) => Math.min(drafts.length - 1, prev + 1));
                  } else if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    setActiveIndex((prev) => Math.max(0, prev - 1));
                  }
                }}
              >
                {drafts.map((draft, idx) => {
                  const { file } = draft;
                  const oversize = file.size > MAX_FILE_BYTES;
                  const ext = (fileExt(file.name) || 'FILE').toUpperCase();
                  const hasModel = Boolean(draft.targetModel.trim());
                  const hasNotes = Boolean(draft.notes.trim());
                  const attCount = draft.attachments.length;
                  const isActive = idx === safeIndex;
                  return (
                    <div
                      key={`${file.name}:${file.size}:${file.lastModified}`}
                      role="option"
                      aria-selected={isActive}
                      tabIndex={-1}
                      data-testid="selected-file-item"
                      data-draft-index={idx}
                      className={`studio-file-card ${isActive ? 'is-active' : ''} ${
                        oversize || draft.uploadError ? 'is-error' : ''
                      }`}
                      onClick={() => setActiveIndex(idx)}
                    >
                      <div className="studio-file-card-top">
                        <span className="file-ext-badge">{ext}</span>
                        <span className="studio-file-card-name" title={file.name}>
                          {file.name}
                        </span>
                        <button
                          type="button"
                          className="icon-btn studio-file-remove"
                          data-testid="remove-selected-file"
                          aria-label={`移除 ${file.name}`}
                          disabled={uploadBusy}
                          onClick={(e) => {
                            e.stopPropagation();
                            onRemoveFile(idx);
                          }}
                        >
                          ×
                        </button>
                      </div>
                      <div className="studio-file-card-meta">
                        <span className="file-queue-size">{formatFileSize(file.size)}</span>
                        <div className="studio-file-pills">
                          {oversize && <span className="file-queue-warn">超限</span>}
                          {draft.uploadError && <span className="file-queue-warn">失败</span>}
                          {hasModel && <span className="draft-summary-pill is-model">型号 ✓</span>}
                          {hasNotes && <span className="draft-summary-pill is-notes">描述 ✓</span>}
                          {attCount > 0 && <span className="draft-summary-pill is-att">附件 {attCount}</span>}
                          {!oversize && !draft.uploadError && !hasModel && !hasNotes && attCount === 0 && (
                            <span className="studio-pill-muted">默认识别</span>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>

              <label
                className={`studio-list-drop-footer ${pickerDisabled ? 'is-disabled' : ''}`}
                data-testid="dropzone"
              >
                <span>＋ 拖拽或点击继续追加图纸</span>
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
            </aside>

            {/* Right pane: full spacious per-file configuration canvas */}
            {activeDraft && (
              <section
                ref={editorPaneRef}
                className="studio-editor-pane"
                aria-label="当前图纸配置"
                data-testid={`studio-editor-${safeIndex}`}
              >
                <div className="studio-editor-head">
                  <div className="studio-editor-file-info">
                    {activeDraft.previewUrl ? (
                      <a
                        href={activeDraft.previewUrl}
                        target="_blank"
                        rel="noreferrer"
                        className="studio-main-thumb-link"
                        title="新标签查看原图"
                      >
                        <img
                          className="studio-main-thumb"
                          src={activeDraft.previewUrl}
                          alt={activeDraft.file.name}
                        />
                      </a>
                    ) : (
                      <span className="studio-main-pdf-badge">
                        {(fileExt(activeDraft.file.name) || 'FILE').toUpperCase()}
                      </span>
                    )}
                    <div className="studio-editor-title-wrap">
                      <h3 className="studio-editor-filename" title={activeDraft.file.name}>
                        {activeDraft.file.name}
                      </h3>
                      <div className="studio-editor-submeta num">
                        <span>{formatFileSize(activeDraft.file.size)}</span>
                        <span>·</span>
                        <span>
                          第 {safeIndex + 1} / {drafts.length} 份
                        </span>
                        {activeDraft.file.size > MAX_FILE_BYTES && (
                          <span className="file-queue-warn">· 超过 32 MiB 上限，提交时将被跳过</span>
                        )}
                      </div>
                    </div>
                  </div>

                  {drafts.length > 1 && (
                    <div className="studio-editor-pager">
                      <button
                        type="button"
                        className="secondary btn-sm"
                        data-testid="studio-prev-file"
                        disabled={safeIndex <= 0}
                        onClick={() => setActiveIndex((i) => Math.max(0, i - 1))}
                      >
                        ← 上一份
                      </button>
                      <button
                        type="button"
                        className="secondary btn-sm"
                        data-testid="studio-next-file"
                        disabled={safeIndex >= drafts.length - 1}
                        onClick={() => setActiveIndex((i) => Math.min(drafts.length - 1, i + 1))}
                      >
                        下一份 →
                      </button>
                    </div>
                  )}
                </div>

                {activeDraft.uploadError && (
                  <p role="alert" className="error studio-draft-err" data-testid="draft-upload-error">
                    上次提交失败：{activeDraft.uploadError}（您的描述与附件已保留，修正后可重新提交）
                  </p>
                )}

                <div className="studio-editor-fields">
                  <label className="studio-field">
                    <div className="draft-field-label-row">
                      <span className="studio-field-label">目标型号（可选）</span>
                      <span className="studio-field-hint">多型号系列图可指定具体料号，留空则自动选型</span>
                    </div>
                    <input
                      type="text"
                      data-testid="studio-target-model"
                      value={activeDraft.targetModel}
                      onChange={(e) => onUpdateDraft(safeIndex, { targetModel: e.target.value })}
                      placeholder="例如：WLDBF0-1561G1208；或留空自动识别"
                      maxLength={1000}
                      disabled={uploadBusy}
                    />
                  </label>

                  <label className="studio-field">
                    <div className="draft-field-label-row">
                      <span className="studio-field-label">补充描述（可选）</span>
                      <span className="draft-char-count num">
                        {activeDraft.notes.length} / {MAX_USER_NOTES_LEN}
                      </span>
                    </div>
                    <textarea
                      rows={5}
                      data-testid="studio-notes"
                      value={activeDraft.notes}
                      onChange={(e) => onUpdateDraft(safeIndex, { notes: e.target.value })}
                      placeholder="例如：安装法兰短边总宽按 12.5 mm 建模（图纸 1.25 为笔误）；外被为黑色 PVC；只生成 4 针版……"
                      maxLength={MAX_USER_NOTES_LEN}
                      disabled={uploadBusy}
                    />
                  </label>

                  <div className="studio-field">
                    <div className="draft-field-label-row">
                      <span className="studio-field-label">
                        补充附件（{activeDraft.attachments.length}/{MAX_ATTACHMENTS}）
                      </span>
                      <span className="studio-field-hint">
                        支持 PDF / PNG / JPG / WEBP，单个 ≤32 MiB（PDF 渲染前 4 页，仅辅助建模不进入成品包）
                      </span>
                    </div>

                    <label
                      className={`studio-att-dropzone ${attDragging ? 'is-dragging' : ''} ${
                        uploadBusy || activeDraft.attachments.length >= MAX_ATTACHMENTS ? 'is-disabled' : ''
                      }`}
                      data-testid="studio-att-dropzone"
                      onDragEnter={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (!uploadBusy && activeDraft.attachments.length < MAX_ATTACHMENTS) {
                          setAttDragging(true);
                        }
                      }}
                      onDragOver={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (!uploadBusy && activeDraft.attachments.length < MAX_ATTACHMENTS) {
                          e.dataTransfer.dropEffect = 'copy';
                        }
                      }}
                      onDragLeave={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (e.currentTarget === e.target) setAttDragging(false);
                      }}
                      onDrop={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setAttDragging(false);
                        if (!uploadBusy) {
                          onAddDraftAttachments(safeIndex, Array.from(e.dataTransfer.files || []));
                        }
                      }}
                    >
                      <span>
                        {activeDraft.attachments.length >= MAX_ATTACHMENTS
                          ? `已达上限 ${MAX_ATTACHMENTS} 个补充附件`
                          : '＋ 粘贴、拖拽或点击选择附件（订购编码表、规格书、实物照、局部放大图等）'}
                      </span>
                      <input
                        className="sr-only"
                        type="file"
                        ref={attachmentInputRef}
                        data-testid="studio-att-input"
                        accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
                        multiple
                        disabled={uploadBusy}
                        onChange={(e) => {
                          onAddDraftAttachments(safeIndex, Array.from(e.target.files || []));
                          e.target.value = '';
                        }}
                      />
                    </label>

                    {activeDraft.attachmentError && (
                      <p role="alert" className="draft-att-error" data-testid="studio-att-error">
                        {activeDraft.attachmentError}
                      </p>
                    )}

                    {activeDraft.attachments.length > 0 && (
                      <ul className="studio-att-list" data-testid="studio-att-list">
                        {activeDraft.attachments.map((att, attIdx) => (
                          <li
                            key={`${att.file.name}:${att.file.size}:${att.file.lastModified}:${attIdx}`}
                            className="studio-att-card"
                            data-testid={`studio-att-item-${attIdx}`}
                          >
                            {att.previewUrl ? (
                              <a href={att.previewUrl} target="_blank" rel="noreferrer" title="点击查看大图">
                                <img className="studio-att-thumb" src={att.previewUrl} alt={att.file.name} />
                              </a>
                            ) : (
                              <span className="studio-att-pdf-badge">PDF</span>
                            )}
                            <div className="studio-att-meta">
                              <div className="draft-att-name-row">
                                <span className="draft-att-name" title={att.file.name}>
                                  {att.file.name}
                                </span>
                                <span className="file-queue-size">{formatFileSize(att.file.size)}</span>
                              </div>
                              <input
                                type="text"
                                className="studio-att-note-input"
                                data-testid={`studio-att-note-${attIdx}`}
                                value={att.note}
                                onChange={(e) => onUpdateDraftAttachmentNote(safeIndex, attIdx, e.target.value)}
                                placeholder="附件说明（可选，≤200 字，如：订购编码表、实物背面视图）"
                                maxLength={MAX_ATTACHMENT_NOTE_LEN}
                                disabled={uploadBusy}
                              />
                            </div>
                            <button
                              type="button"
                              className="secondary btn-sm"
                              data-testid={`studio-att-remove-${attIdx}`}
                              aria-label={`删除附件 ${att.file.name}`}
                              disabled={uploadBusy}
                              onClick={() => onRemoveDraftAttachment(safeIndex, attIdx)}
                            >
                              移除
                            </button>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              </section>
            )}
          </div>
        </form>
      )}
    </div>
  );
}
