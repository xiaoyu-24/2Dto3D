import { useEffect, useRef, useState } from 'react';
import type { Version } from './Versions';

export function PreviewModal({ version, onClose }: { version: Version; onClose: () => void }) {
  const previewUrl = `/api/artifacts/${version.id}-html/preview`;
  const [showHint, setShowHint] = useState(true);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.removeEventListener('keydown', onKeyDown, true);
      document.body.style.overflow = prevOverflow;
    };
  }, []);

  return (
    <div
      className="modal-backdrop preview-dark-backdrop"
      data-testid="preview-modal"
      role="dialog"
      aria-modal="true"
      aria-label={`3D 预览 ${version.part_number}`}
    >
      <div className="preview-shell">
        <header className="preview-topbar">
          <div className="preview-title">
            <strong className="mono">{version.part_number}</strong>
            <span className="preview-rev-tag mono num">
              {version.version} / {version.geometry_revision}
            </span>
          </div>
          <div className="preview-actions">
            <a className="preview-action-link" href={previewUrl} target="_blank" rel="noreferrer">
              新标签打开
            </a>
            {version.files.html && (
              <a className="preview-action-link" href={`/api/artifacts/${version.files.html.id}/download`}>
                HTML
              </a>
            )}
            {version.files.step && (
              <a className="preview-action-link" href={`/api/artifacts/${version.files.step.id}/download`}>
                STEP
              </a>
            )}
            {version.files.report && (
              <a className="preview-action-link" href={`/api/artifacts/${version.files.report.id}/download`}>
                报告
              </a>
            )}
            <button type="button" className="preview-close-btn" onClick={onClose} aria-label="关闭">
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              </svg>
              关闭
            </button>
          </div>
        </header>

        <div className="preview-stage">
          <iframe
            className="preview-frame"
            title={`3D 模型预览 ${version.part_number}`}
            src={previewUrl}
            sandbox="allow-scripts"
          />
          {showHint && (
            <div className="preview-hint-pill">
              <span>鼠标拖拽旋转 · 滚轮缩放 · 双击复位 · ESC 关闭</span>
              <button
                type="button"
                className="preview-hint-hide"
                aria-label="隐藏操作提示"
                onClick={() => setShowHint(false)}
              >
                ×
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
