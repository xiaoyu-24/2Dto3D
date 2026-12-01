import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from './api';
import { DrawingViewer, type DrawingImageItem } from './DrawingViewer';
import type { Version } from './Versions';

type DrawingCheck = {
  label: string;
  expected: number;
  measured: number;
  tolerance: number;
};

type VersionDrawingResponse = {
  version_id: number;
  task_id: number;
  filename: string;
  source_sha256: string;
  workflow: string;
  images: {
    key: string;
    label: string;
    short_label: string;
    kind: 'page' | 'zoom';
    url: string;
  }[];
  validation: {
    solids?: number | null;
    checks: DrawingCheck[];
    notes: string[];
  } | null;
};

const COMPARE_KEY = 'drawing-preview-compare';
const SPLIT_KEY = 'drawing-preview-split';
const SWAP_KEY = 'drawing-preview-swapped';

function readBoolPref(key: string, fallback: boolean): boolean {
  try {
    const raw = window.localStorage.getItem(key);
    if (raw === '1') return true;
    if (raw === '0') return false;
  } catch {
    // ignore storage errors
  }
  return fallback;
}

function readSplitPref(): number {
  try {
    const raw = Number(window.localStorage.getItem(SPLIT_KEY));
    if (Number.isFinite(raw) && raw >= 25 && raw <= 75) return raw;
  } catch {
    // ignore storage errors
  }
  return 46;
}

function formatNum(value: number): string {
  return Number(value).toFixed(4).replace(/\.?0+$/, '') || '0';
}

export function PreviewModal({ version, onClose }: { version: Version; onClose: () => void }) {
  const previewUrl = `/api/artifacts/${version.id}-html/preview`;
  const [showHint, setShowHint] = useState(true);
  const [compareOpen, setCompareOpen] = useState(() => readBoolPref(COMPARE_KEY, false));
  const [swapped, setSwapped] = useState(() => readBoolPref(SWAP_KEY, false));
  const [splitPct, setSplitPct] = useState(() => readSplitPref());
  const [resizing, setResizing] = useState(false);

  const [drawingData, setDrawingData] = useState<VersionDrawingResponse | null>(null);
  const [drawingLoading, setDrawingLoading] = useState(false);
  const [drawingError, setDrawingError] = useState('');
  const [activeImageKey, setActiveImageKey] = useState('');
  const [pagesOnly, setPagesOnly] = useState(false);
  const [checksOpen, setChecksOpen] = useState(false);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const loadDrawing = useCallback(async () => {
    setDrawingLoading(true);
    setDrawingError('');
    try {
      const res = await api<VersionDrawingResponse>(`/versions/${version.id}/drawing`);
      setDrawingData(res);
      setActiveImageKey((prev) =>
        res.images.some((img) => img.key === prev) ? prev : (res.images[0]?.key ?? ''),
      );
    } catch (err) {
      setDrawingError((err as Error).message || '加载原图纸失败');
    } finally {
      setDrawingLoading(false);
    }
  }, [version.id]);

  useEffect(() => {
    setDrawingData(null);
    setDrawingError('');
    setActiveImageKey('');
    setPagesOnly(false);
    setChecksOpen(false);
  }, [version.id]);

  useEffect(() => {
    if (compareOpen && !drawingData && !drawingLoading && !drawingError) {
      void loadDrawing();
    }
  }, [compareOpen, drawingData, drawingLoading, drawingError, loadDrawing]);

  useEffect(() => {
    try {
      window.localStorage.setItem(COMPARE_KEY, compareOpen ? '1' : '0');
    } catch {
      // ignore
    }
  }, [compareOpen]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SWAP_KEY, swapped ? '1' : '0');
    } catch {
      // ignore
    }
  }, [swapped]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SPLIT_KEY, String(Math.round(splitPct * 10) / 10));
    } catch {
      // ignore
    }
  }, [splitPct]);

  useEffect(() => {
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        if (checksOpen) {
          setChecksOpen(false);
        } else {
          onCloseRef.current();
        }
        return;
      }
      if (
        (event.key === 'c' || event.key === 'C') &&
        !event.ctrlKey &&
        !event.metaKey &&
        !event.altKey
      ) {
        const tag = (event.target as HTMLElement | null)?.tagName?.toLowerCase();
        if (tag !== 'input' && tag !== 'textarea' && tag !== 'select') {
          event.preventDefault();
          setCompareOpen((prev) => !prev);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.removeEventListener('keydown', onKeyDown, true);
      document.body.style.overflow = prevOverflow;
    };
  }, [checksOpen]);

  const allItems: DrawingImageItem[] = useMemo(
    () =>
      (drawingData?.images ?? []).map((img) => ({
        key: img.key,
        label: img.label,
        shortLabel: img.short_label,
        kind: img.kind,
        url: img.url,
      })),
    [drawingData],
  );

  const hasZoomItems = useMemo(() => allItems.some((item) => item.kind === 'zoom'), [allItems]);
  const visibleItems = useMemo(
    () => (pagesOnly ? allItems.filter((item) => item.kind === 'page') : allItems),
    [allItems, pagesOnly],
  );

  useEffect(() => {
    if (visibleItems.length > 0 && !visibleItems.some((item) => item.key === activeImageKey)) {
      setActiveImageKey(visibleItems[0].key);
    }
  }, [visibleItems, activeImageKey]);

  const checks = drawingData?.validation?.checks ?? [];
  const hasChecks = checks.length > 0;

  const updateSplitFromClientX = useCallback(
    (clientX: number) => {
      const stage = stageRef.current;
      if (!stage) return;
      const rect = stage.getBoundingClientRect();
      if (rect.width <= 0) return;
      const rawPct = swapped
        ? ((rect.right - clientX) / rect.width) * 100
        : ((clientX - rect.left) / rect.width) * 100;
      setSplitPct(Math.min(75, Math.max(25, rawPct)));
    },
    [swapped],
  );

  const handleSplitterPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    setResizing(true);
    updateSplitFromClientX(event.clientX);
  };

  const handleSplitterPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!resizing) return;
    updateSplitFromClientX(event.clientX);
  };

  const handleSplitterPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!resizing) return;
    setResizing(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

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
            <button
              type="button"
              className={`preview-compare-btn ${compareOpen ? 'is-active' : ''}`}
              data-testid="toggle-drawing-compare"
              aria-pressed={compareOpen}
              title="切换 3D 模型与原图纸分屏对比（快捷键 C）"
              onClick={() => setCompareOpen((prev) => !prev)}
            >
              <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <rect x="1.5" y="2.5" width="13" height="11" rx="1.5" stroke="currentColor" strokeWidth="1.4" />
                <path d="M8 2.5v11" stroke="currentColor" strokeWidth="1.4" />
              </svg>
              {compareOpen ? '退出对比' : '对比图纸'}
            </button>
            {compareOpen && (
              <button
                type="button"
                className="preview-action-btn"
                data-testid="swap-compare-sides"
                title="互换图纸与 3D 模型的左右位置"
                onClick={() => setSwapped((prev) => !prev)}
              >
                左右互换
              </button>
            )}
            {compareOpen && hasChecks && (
              <button
                type="button"
                className={`preview-action-btn ${checksOpen ? 'is-active' : ''}`}
                data-testid="toggle-checks-drawer"
                aria-pressed={checksOpen}
                onClick={() => setChecksOpen((prev) => !prev)}
              >
                尺寸校验 ({checks.length})
              </button>
            )}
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

        <div
          ref={stageRef}
          className={`preview-stage ${compareOpen ? 'is-comparing' : ''} ${swapped ? 'is-swapped' : ''} ${resizing ? 'is-resizing' : ''}`}
        >
          {compareOpen && (
            <>
              <section
                className="preview-compare-pane"
                data-testid="drawing-compare-pane"
                aria-label="原图纸对比"
                style={{ flexBasis: `${splitPct}%` }}
              >
                <div className="preview-compare-head">
                  <div className="preview-compare-file" title={drawingData?.filename || version.filename || '原图纸'}>
                    <span className="preview-compare-badge">原图纸</span>
                    <span className="mono">{drawingData?.filename || version.filename || '加载中…'}</span>
                  </div>
                  {hasZoomItems && (
                    <div className="preview-compare-filter" role="group" aria-label="图纸视图筛选">
                      <button
                        type="button"
                        className={`preview-filter-chip ${!pagesOnly ? 'is-active' : ''}`}
                        onClick={() => setPagesOnly(false)}
                      >
                        全部 ({allItems.length})
                      </button>
                      <button
                        type="button"
                        className={`preview-filter-chip ${pagesOnly ? 'is-active' : ''}`}
                        onClick={() => setPagesOnly(true)}
                      >
                        仅原图 ({allItems.filter((item) => item.kind === 'page').length})
                      </button>
                    </div>
                  )}
                </div>

                <div className="preview-compare-body">
                  {drawingLoading && <div className="preview-compare-state">正在加载原图纸…</div>}
                  {!drawingLoading && drawingError && (
                    <div className="preview-compare-state is-error" role="alert">
                      <p>{drawingError}</p>
                      <button type="button" className="preview-action-btn" onClick={() => void loadDrawing()}>
                        重新加载
                      </button>
                    </div>
                  )}
                  {!drawingLoading && !drawingError && drawingData && visibleItems.length === 0 && (
                    <div className="preview-compare-state">
                      <p>当前成品暂无可对比的渲染图纸图像。</p>
                    </div>
                  )}
                  {!drawingLoading && !drawingError && visibleItems.length > 0 && (
                    <DrawingViewer
                      items={visibleItems}
                      activeKey={activeImageKey}
                      onSelect={setActiveImageKey}
                      theme="dark"
                      className="preview-drawing-viewer"
                    />
                  )}
                </div>

                {checksOpen && hasChecks && (
                  <div className="preview-checks-drawer" data-testid="preview-checks-drawer">
                    <div className="preview-checks-head">
                      <span>STEP 回读尺寸校验（{checks.length} 项）</span>
                      <button
                        type="button"
                        className="preview-hint-hide"
                        aria-label="收起尺寸校验"
                        onClick={() => setChecksOpen(false)}
                      >
                        ×
                      </button>
                    </div>
                    <div className="preview-checks-scroll">
                      <table className="preview-checks-table">
                        <thead>
                          <tr>
                            <th>校验项目</th>
                            <th>目标</th>
                            <th>实测</th>
                            <th>容差</th>
                            <th>结果</th>
                          </tr>
                        </thead>
                        <tbody>
                          {checks.map((c, idx) => {
                            const ok = Math.abs(Number(c.measured) - Number(c.expected)) <= Number(c.tolerance) + 1e-9;
                            return (
                              <tr key={idx}>
                                <td>{c.label}</td>
                                <td className="mono num">{formatNum(c.expected)}</td>
                                <td className="mono num">{formatNum(c.measured)}</td>
                                <td className="mono num">±{formatNum(c.tolerance)}</td>
                                <td>
                                  <span className={`preview-check-pill ${ok ? 'is-ok' : 'is-err'}`}>
                                    {ok ? '通过' : '超差'}
                                  </span>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </section>

              <div
                className="preview-splitter"
                data-testid="preview-splitter"
                role="separator"
                aria-orientation="vertical"
                aria-label="拖动调整图纸与 3D 预览宽度比例（双击恢复 50/50）"
                aria-valuenow={Math.round(splitPct)}
                aria-valuemin={25}
                aria-valuemax={75}
                tabIndex={0}
                title="左右拖动调整分屏比例，双击复位 50/50"
                onPointerDown={handleSplitterPointerDown}
                onPointerMove={handleSplitterPointerMove}
                onPointerUp={handleSplitterPointerUp}
                onPointerCancel={handleSplitterPointerUp}
                onDoubleClick={() => setSplitPct(50)}
                onKeyDown={(e) => {
                  const delta = swapped ? -4 : 4;
                  if (e.key === 'ArrowLeft') {
                    e.preventDefault();
                    setSplitPct((v) => Math.min(75, Math.max(25, v - delta)));
                  } else if (e.key === 'ArrowRight') {
                    e.preventDefault();
                    setSplitPct((v) => Math.min(75, Math.max(25, v + delta)));
                  }
                }}
              />
            </>
          )}

          <div className="preview-3d-pane">
            <iframe
              className="preview-frame"
              title={`3D 模型预览 ${version.part_number}`}
              src={previewUrl}
              sandbox="allow-scripts"
            />
            {showHint && (
              <div className="preview-hint-pill">
                <span>
                  {compareOpen
                    ? '拖拽中间分割线调比例 · 按 C 切换对比 · ESC 关闭'
                    : '鼠标拖拽旋转 · 滚轮缩放 · 按 C 对比图纸 · ESC 关闭'}
                </span>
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
    </div>
  );
}
