import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, type ExternalResearchEvidenceItem, type ExternalResearchSummary } from './api';
import { DrawingViewer, type DrawingHighlight, type DrawingImageItem } from './DrawingViewer';
import { ApproveLibraryModal } from './LibraryPanel';
import {
  formatNum,
  needsHumanJudgment,
  normalizeBbox,
  parseAttachmentRef,
  resolveItemPartIds,
  safeHttpsUrl,
  type IndependentVerification,
  type IndependentVerifyItem,
  type PartResolveResult,
} from './reviewLinkage';
import { PreviewGroupedRows, type ReviewFilterMode } from './ManualItemGroups';
import type { Version } from './Versions';

type DrawingCheck = {
  label: string;
  expected: number;
  measured: number;
  tolerance: number;
  origin?: string;
};

type ReviewDiffSummary = {
  status: string;
  reviewer_model?: string;
  reviewer_family?: string;
  conflicts?: { id: string; desc?: string }[];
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
    kind: 'page' | 'zoom' | 'attachment';
    url: string;
  }[];
  reading_version?: number;
  reading_spec?: Record<string, unknown> | null;
  review_diff?: ReviewDiffSummary | null;
  external_research?: ExternalResearchSummary | null;
  validation: {
    solids?: number | null;
    checks: DrawingCheck[];
    notes: string[];
    part_manifest?: Record<string, { label?: string; role?: string; expected_solids?: number }> | null;
    part_labels?: Record<string, string>;
    independent_verification?: IndependentVerification | null;
    internal_audit?: { status?: string } | null;
  } | null;
};

type CheckFilter = ReviewFilterMode;

type HighlightResultState = {
  requestId?: string;
  requested: string[];
  matched: string[];
  unmatched: string[];
};

type InternalViewState = {
  enabled: boolean;
  mode: 'hide_outer' | 'clip' | 'appearance';
  hiddenPartIds: string[];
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

export function PreviewModal({
  version,
  canWrite = false,
  onClose,
  initialCompareOpen,
  initialChecksOpen,
  initialFocusItemId = null,
}: {
  version: Version;
  canWrite?: boolean;
  onClose: () => void;
  initialCompareOpen?: boolean;
  initialChecksOpen?: boolean;
  initialFocusItemId?: string | null;
}) {
  const previewUrl = `/api/artifacts/${version.id}-html/preview`;
  const [showHint, setShowHint] = useState(true);
  const [compareOpen, setCompareOpen] = useState(() =>
    initialCompareOpen !== undefined ? initialCompareOpen : readBoolPref(COMPARE_KEY, false),
  );
  const [swapped, setSwapped] = useState(() => readBoolPref(SWAP_KEY, false));
  const [splitPct, setSplitPct] = useState(() => readSplitPref());
  const [resizing, setResizing] = useState(false);

  const [drawingData, setDrawingData] = useState<VersionDrawingResponse | null>(null);
  const [approveModalOpen, setApproveModalOpen] = useState(false);
  const [approvedEntryId, setApprovedEntryId] = useState<number | null>(null);
  const [drawingLoading, setDrawingLoading] = useState(false);
  const [drawingError, setDrawingError] = useState('');
  const [activeImageKey, setActiveImageKey] = useState('');
  const [pagesOnly, setPagesOnly] = useState(false);
  const [checksOpen, setChecksOpen] = useState(() => Boolean(initialChecksOpen || initialFocusItemId));
  const [checkFilter, setCheckFilter] = useState<CheckFilter>('all');

  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  const [activeHighlight, setActiveHighlight] = useState<DrawingHighlight | null>(null);
  const [linkageResolution, setLinkageResolution] = useState<PartResolveResult | null>(null);
  const [linkageNotice, setLinkageNotice] = useState('');
  const [activeExternalEvidence, setActiveExternalEvidence] = useState<ExternalResearchEvidenceItem | null>(null);

  const [viewerReady, setViewerReady] = useState(false);
  const [legacyViewer, setLegacyViewer] = useState(false);
  const [viewerPartIds, setViewerPartIds] = useState<string[]>([]);
  const [lastHighlightResult, setLastHighlightResult] = useState<HighlightResultState | null>(null);
  const [internalView, setInternalView] = useState<InternalViewState>({
    enabled: false,
    mode: 'appearance',
    hiddenPartIds: [],
  });

  const stageRef = useRef<HTMLDivElement | null>(null);
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const onCloseRef = useRef(onClose);
  const reqSeqRef = useRef(0);
  const legacyTimerRef = useRef<number | null>(null);
  const appliedInitialFocusRef = useRef<string | null>(null);
  const viewerReadyRef = useRef(false);
  onCloseRef.current = onClose;
  viewerReadyRef.current = viewerReady;

  const postToViewer = useCallback((message: Record<string, unknown>): string | null => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return null;
    reqSeqRef.current += 1;
    const requestId = `req-${reqSeqRef.current}`;
    try {
      win.postMessage({ ...message, requestId }, '*');
      return requestId;
    } catch {
      return null;
    }
  }, []);

  const pingViewer = useCallback(() => {
    postToViewer({ type: 'cad3d:ping' });
    if (legacyTimerRef.current !== null) {
      window.clearTimeout(legacyTimerRef.current);
    }
    legacyTimerRef.current = window.setTimeout(() => {
      if (!viewerReadyRef.current) {
        setLegacyViewer(true);
      }
    }, 1800);
  }, [postToViewer]);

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
    setChecksOpen(Boolean(initialChecksOpen || initialFocusItemId));
    setCheckFilter('all');
    setSelectedItemId(null);
    setActiveHighlight(null);
    setLinkageResolution(null);
    setLinkageNotice('');
    setActiveExternalEvidence(null);
    setViewerReady(false);
    setLegacyViewer(false);
    setViewerPartIds([]);
    setLastHighlightResult(null);
    setInternalView({ enabled: false, mode: 'appearance', hiddenPartIds: [] });
    appliedInitialFocusRef.current = null;
    if (initialCompareOpen !== undefined) {
      setCompareOpen(initialCompareOpen);
    }
  }, [version.id, initialCompareOpen, initialChecksOpen, initialFocusItemId]);

  useEffect(() => {
    if (!drawingData && !drawingLoading && !drawingError) {
      void loadDrawing();
    }
  }, [drawingData, drawingLoading, drawingError, loadDrawing]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const targetWin = iframeRef.current?.contentWindow;
      if (!targetWin || event.source !== targetWin) return;
      const msg = event.data;
      if (!msg || typeof msg !== 'object' || typeof msg.type !== 'string' || !msg.type.startsWith('cad3d:')) {
        return;
      }
      if (msg.type === 'cad3d:ready') {
        if (legacyTimerRef.current !== null) {
          window.clearTimeout(legacyTimerRef.current);
          legacyTimerRef.current = null;
        }
        setViewerReady(true);
        setLegacyViewer(false);
        setViewerPartIds(Array.isArray(msg.partIds) ? msg.partIds.map((id: unknown) => String(id)) : []);
      } else if (msg.type === 'cad3d:highlightResult') {
        setLastHighlightResult({
          requestId: typeof msg.requestId === 'string' ? msg.requestId : undefined,
          requested: Array.isArray(msg.requested) ? msg.requested.map((x: unknown) => String(x)) : [],
          matched: Array.isArray(msg.matched) ? msg.matched.map((x: unknown) => String(x)) : [],
          unmatched: Array.isArray(msg.unmatched) ? msg.unmatched.map((x: unknown) => String(x)) : [],
        });
      } else if (msg.type === 'cad3d:internalViewResult') {
        const mode = msg.mode === 'hide_outer' || msg.mode === 'clip' ? msg.mode : 'appearance';
        setInternalView({
          enabled: Boolean(msg.enabled),
          mode,
          hiddenPartIds: Array.isArray(msg.hiddenPartIds) ? msg.hiddenPartIds.map((x: unknown) => String(x)) : [],
        });
      } else if (msg.type === 'cad3d:resetResult') {
        setInternalView({ enabled: false, mode: 'appearance', hiddenPartIds: [] });
        setLastHighlightResult(null);
      }
    };
    window.addEventListener('message', onMessage);
    pingViewer();
    return () => {
      window.removeEventListener('message', onMessage);
      if (legacyTimerRef.current !== null) {
        window.clearTimeout(legacyTimerRef.current);
        legacyTimerRef.current = null;
      }
    };
  }, [pingViewer, version.id]);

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

  const independentVerification = drawingData?.validation?.independent_verification ?? null;
  const ivItems = independentVerification?.items ?? [];
  const legacyChecks = drawingData?.validation?.checks ?? [];
  const hasIndependentChecks = ivItems.length > 0;
  const hasAnyChecks = hasIndependentChecks || legacyChecks.length > 0;
  const totalCheckCount = hasIndependentChecks ? ivItems.length : legacyChecks.length;

  const availablePartIds = useMemo(() => {
    if (viewerReady) return viewerPartIds;
    const manifest = drawingData?.validation?.part_manifest;
    if (manifest && Object.keys(manifest).length > 0) return Object.keys(manifest);
    const labels = drawingData?.validation?.part_labels;
    if (labels && Object.keys(labels).length > 0) return Object.keys(labels);
    return [];
  }, [viewerReady, viewerPartIds, drawingData]);

  const judgmentCount = useMemo(() => ivItems.filter(needsHumanJudgment).length, [ivItems]);

  const filteredIvItems = useMemo(() => {
    if (checkFilter === 'all') return ivItems;
    if (checkFilter === 'judgment') return ivItems.filter(needsHumanJudgment);
    if (checkFilter === 'issues') {
      return ivItems.filter((it) => it.status === 'verified_fail' || it.status === 'unmatched');
    }
    if (checkFilter === 'manual') {
      return ivItems.filter((it) => it.status === 'manual_required');
    }
    return ivItems.filter((it) => it.status === 'verified_pass');
  }, [ivItems, checkFilter]);

  const handleSelectReviewItem = useCallback(
    (item: IndependentVerifyItem) => {
      setSelectedItemId(item.id);
      setCompareOpen(true);
      const normSrc = String(item.source || '').trim().toLowerCase();
      if (normSrc === 'external') {
        setActiveHighlight(null);
        const acceptedList = drawingData?.external_research?.accepted_items || [];
        const matchedEv =
          (item.ext_ref ? acceptedList.find((ev) => ev.ext_ref === item.ext_ref) : null) ||
          acceptedList.find((ev) => ev.description && ev.description === item.desc) ||
          acceptedList[0] ||
          null;
        setActiveExternalEvidence(matchedEv);
        setLinkageNotice('该项来自外部资料，无原图坐标框，已展示外部引用证据');
        const resolved: PartResolveResult = { kind: 'none', partIds: [] };
        setLinkageResolution(resolved);
        if (viewerReady) {
          postToViewer({ type: 'cad3d:highlight', partIds: [], focus: false });
        }
        return;
      }
      setActiveExternalEvidence(null);
      if (normSrc === 'user_supplied') {
        setActiveHighlight(null);
        const attNo = parseAttachmentRef(item.ref);
        if (attNo !== null) {
          const attKey = `att-${attNo}-p1`;
          const target =
            allItems.find((img) => img.key === attKey) ||
            allItems.find((img) => img.key.startsWith(`att-${attNo}-`));
          if (target) {
            setPagesOnly(false);
            setActiveImageKey(target.key);
            setLinkageNotice(`已切换至附件 ${attNo}（无原图坐标框）`);
          } else {
            setLinkageNotice('该项来自用户描述，无原图位置');
          }
        } else {
          setLinkageNotice('该项来自用户描述，无原图位置');
        }
      } else {
        setLinkageNotice('');
        const targetPageKey = `page-${item.page || 1}`;
        if (allItems.some((img) => img.key === targetPageKey)) {
          setActiveImageKey(targetPageKey);
        }
        const normBox = normalizeBbox(item.bbox);
        if (normBox) {
          const shortLabel = `${item.id} ${item.desc || ''}`.trim().slice(0, 44);
          setActiveHighlight({
            id: item.id,
            page: item.page || 1,
            bbox: normBox,
            confidence: item.bbox_confidence || 'low_confidence_vision',
            label: shortLabel,
          });
        } else {
          setActiveHighlight(null);
        }
      }
      const resolved = resolveItemPartIds(item, availablePartIds);
      setLinkageResolution(resolved);
      if (viewerReady) {
        if (resolved.kind === 'parts') {
          postToViewer({ type: 'cad3d:highlight', partIds: resolved.partIds, focus: true });
        } else {
          postToViewer({ type: 'cad3d:highlight', partIds: [], focus: false });
        }
      }
    },
    [allItems, availablePartIds, viewerReady, postToViewer, drawingData],
  );

  // Sync 3D highlight once iframe handshake finishes if user already selected an item
  useEffect(() => {
    if (!viewerReady || !selectedItemId) return;
    const target = ivItems.find((it) => it.id === selectedItemId);
    if (!target) return;
    const resolved = resolveItemPartIds(target, viewerPartIds);
    setLinkageResolution(resolved);
    if (resolved.kind === 'parts') {
      postToViewer({ type: 'cad3d:highlight', partIds: resolved.partIds, focus: true });
    } else {
      postToViewer({ type: 'cad3d:highlight', partIds: [], focus: false });
    }
  }, [viewerReady, viewerPartIds, selectedItemId, ivItems, postToViewer]);

  // Apply initial focus item from DynamicDetail once drawing data loads
  useEffect(() => {
    if (!initialFocusItemId || !drawingData || appliedInitialFocusRef.current === initialFocusItemId) return;
    const target = ivItems.find((it) => it.id === initialFocusItemId);
    appliedInitialFocusRef.current = initialFocusItemId;
    if (target) {
      handleSelectReviewItem(target);
    }
  }, [initialFocusItemId, drawingData, ivItems, handleSelectReviewItem]);

  const handleToggleInternalView = () => {
    if (!viewerReady) return;
    postToViewer({ type: 'cad3d:internalView', enabled: !internalView.enabled });
  };

  const handleResetLinkage = () => {
    setSelectedItemId(null);
    setActiveHighlight(null);
    setLinkageResolution(null);
    setLinkageNotice('');
    setActiveExternalEvidence(null);
    setLastHighlightResult(null);
    if (viewerReady) {
      postToViewer({ type: 'cad3d:reset' });
    } else {
      setInternalView({ enabled: false, mode: 'appearance', hiddenPartIds: [] });
    }
  };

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

  const selectedItem = selectedItemId ? ivItems.find((it) => it.id === selectedItemId) ?? null : null;
  const reviewDiff = drawingData?.review_diff ?? null;

  const renderChecksDrawer = () => {
    if (!checksOpen || !hasAnyChecks) return null;
    if (hasIndependentChecks && independentVerification) {
      const cnt = independentVerification.counts;
      const issueCount = cnt.verified_fail + cnt.unmatched;
      return (
        <div className="preview-checks-drawer is-linkage" data-testid="preview-checks-drawer">
          <div className="preview-checks-head">
            <div className="preview-checks-head-main">
              <span>
                审核校验（v{independentVerification.reading_version} · {ivItems.length} 项）
              </span>
              <span className="preview-iv-counts mono num">
                通过 {cnt.verified_pass} / 未通过 {cnt.verified_fail} / 人工 {cnt.manual_required} / 未匹配{' '}
                {cnt.unmatched} / 不适用 {cnt.not_applicable}
              </span>
              {reviewDiff ? (
                reviewDiff.status === 'consistent' ? (
                  <span className="preview-check-pill is-ok">双读一致</span>
                ) : (
                  <span className="preview-check-pill is-warn">
                    双读存疑 {reviewDiff.conflicts?.length || 1} 项
                  </span>
                )
              ) : (
                <span className="preview-check-pill is-muted">未执行双读</span>
              )}
            </div>
            <div className="preview-checks-head-right">
              <div className="preview-compare-filter" role="group" aria-label="审核项筛选">
                <button
                  type="button"
                  className={`preview-filter-chip ${checkFilter === 'all' ? 'is-active' : ''}`}
                  data-testid="preview-filter-all"
                  onClick={() => setCheckFilter('all')}
                >
                  全部 ({ivItems.length})
                </button>
                <button
                  type="button"
                  className={`preview-filter-chip ${checkFilter === 'judgment' ? 'is-active' : ''}`}
                  data-testid="preview-filter-judgment"
                  onClick={() => setCheckFilter('judgment')}
                >
                  只看需要我判断的 ({judgmentCount})
                </button>
                <button
                  type="button"
                  className={`preview-filter-chip ${checkFilter === 'issues' ? 'is-active' : ''}`}
                  onClick={() => setCheckFilter('issues')}
                >
                  异常 ({issueCount})
                </button>
                <button
                  type="button"
                  className={`preview-filter-chip ${checkFilter === 'manual' ? 'is-active' : ''}`}
                  onClick={() => setCheckFilter('manual')}
                >
                  人工 ({cnt.manual_required})
                </button>
                <button
                  type="button"
                  className={`preview-filter-chip ${checkFilter === 'pass' ? 'is-active' : ''}`}
                  onClick={() => setCheckFilter('pass')}
                >
                  通过 ({cnt.verified_pass})
                </button>
              </div>
              <button
                type="button"
                className="preview-hint-hide"
                aria-label="收起审核校验"
                onClick={() => setChecksOpen(false)}
              >
                ×
              </button>
            </div>
          </div>

          <div className="preview-checks-subbar">
            <span className="preview-iv-disclaimer">{independentVerification.disclaimer}</span>
            {selectedItem && linkageResolution && (
              <div className="preview-linkage-status" data-testid="linkage-status-bar">
                {linkageNotice && (
                  <span className="preview-linkage-info" data-testid="preview-linkage-user-notice">
                    {linkageNotice}
                  </span>
                )}
                {linkageResolution.kind === 'none' ? (
                  <span className="preview-linkage-warn" data-testid="linkage-no-part-notice">
                    无可靠零件对应，未猜测高亮 3D 零件
                  </span>
                ) : linkageResolution.kind === 'whole' ? (
                  <span className="preview-linkage-info">
                    整机整体尺寸（P{selectedItem.page}）：已展示全模型外包络
                  </span>
                ) : legacyViewer && !viewerReady ? (
                  <span className="preview-linkage-warn">
                    原图 P{selectedItem.page} 已定位；历史旧版 3D HTML 暂不支持零件高亮联动
                  </span>
                ) : (
                  <span className="preview-linkage-ok">
                    {linkageNotice ? '3D 高亮 ' : `已联动 P${selectedItem.page} · 3D 高亮 `}
                    <code className="mono">
                      {(lastHighlightResult?.matched?.length
                        ? lastHighlightResult.matched
                        : linkageResolution.partIds
                      ).join(', ')}
                    </code>
                  </span>
                )}
              </div>
            )}
          </div>

          {selectedItem && String(selectedItem.source || '').trim().toLowerCase() === 'external' && (
            <div className="preview-external-evidence-panel" data-testid="preview-external-evidence-panel">
              <div className="preview-external-evidence-head">
                <span className="detail-source-badge is-external" data-source-kind="external">
                  外部资料
                </span>
                <strong>
                  {activeExternalEvidence?.doc_title || selectedItem.desc || '外部参考规格书'}
                </strong>
                {activeExternalEvidence?.doc_version && (
                  <span className="mono">{activeExternalEvidence.doc_version}</span>
                )}
                {drawingData?.external_research?.retrieved_at && (
                  <span className="mono preview-ext-time">
                    检索时间 {drawingData.external_research.retrieved_at.replace('T', ' ').replace('Z', ' UTC')}
                  </span>
                )}
              </div>
              {activeExternalEvidence?.url && (
                <div className="preview-external-evidence-url">
                  来源链接：
                  {safeHttpsUrl(activeExternalEvidence.url) ? (
                    <a
                      href={safeHttpsUrl(activeExternalEvidence.url)!}
                      target="_blank"
                      rel="noopener noreferrer"
                      data-testid="preview-ext-evidence-link"
                    >
                      {activeExternalEvidence.url}
                    </a>
                  ) : (
                    <span className="mono">{activeExternalEvidence.url}</span>
                  )}
                </div>
              )}
              {activeExternalEvidence?.cited_text ? (
                <blockquote className="preview-external-evidence-quote" data-testid="preview-ext-evidence-quote">
                  {activeExternalEvidence.cited_text}
                </blockquote>
              ) : (
                <p className="preview-external-evidence-empty">暂无摘录文本（该项未参与盲读、无原图坐标框）。</p>
              )}
            </div>
          )}

          <div className="preview-checks-scroll">
            <table className="preview-checks-table" data-testid="review-checks-table">
              <thead>
                <tr>
                  <th>检查项</th>
                  <th>出处</th>
                  <th>期望与公差</th>
                  <th>实测</th>
                  <th>对应零件</th>
                  <th>结论与原因</th>
                </tr>
              </thead>
              <tbody>
                <PreviewGroupedRows
                  items={filteredIvItems}
                  availablePartIds={availablePartIds}
                  selectedItemId={selectedItemId}
                  onSelect={handleSelectReviewItem}
                />
              </tbody>
            </table>
          </div>
        </div>
      );
    }

    // Legacy fallback drawer
    return (
      <div className="preview-checks-drawer" data-testid="preview-checks-drawer">
        <div className="preview-checks-head">
          <span>STEP 回读尺寸校验（{legacyChecks.length} 项）</span>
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
              {legacyChecks.map((c, idx) => {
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
    );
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
            <button
              type="button"
              className={`preview-action-btn ${internalView.enabled ? 'is-active' : ''}`}
              data-testid="toggle-internal-view"
              aria-pressed={internalView.enabled}
              disabled={!viewerReady}
              title={
                viewerReady
                  ? '一键切换外观视图与内部结构视图（隐藏外包覆或开启剖切）'
                  : legacyViewer
                    ? '当前为历史离线 HTML，暂不支持一键切换内部视图'
                    : '正在连接 3D 查看器…'
              }
              onClick={handleToggleInternalView}
            >
              {internalView.enabled ? '内部视图' : '外观视图'}
            </button>
            {(selectedItemId || internalView.enabled) && (
              <button
                type="button"
                className="preview-action-btn"
                data-testid="reset-linkage"
                title="清空高亮、退出内部视图并恢复初始视角"
                onClick={handleResetLinkage}
              >
                清除联动
              </button>
            )}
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
            {hasAnyChecks && (
              <button
                type="button"
                className={`preview-action-btn ${checksOpen ? 'is-active' : ''}`}
                data-testid="toggle-checks-drawer"
                aria-pressed={checksOpen}
                onClick={() => setChecksOpen((prev) => !prev)}
              >
                {hasIndependentChecks ? `审核校验 (${totalCheckCount})` : `尺寸校验 (${totalCheckCount})`}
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
            {canWrite && (version.task_id ?? drawingData?.task_id) && (
              <button
                type="button"
                className="preview-action-btn is-active"
                data-testid="preview-approve-library-btn"
                onClick={() => setApproveModalOpen(true)}
              >
                {approvedEntryId ? `已入正式库 #${approvedEntryId}` : '审核通过，纳入正式库'}
              </button>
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
                      activeHighlight={activeHighlight}
                      theme="dark"
                      className="preview-drawing-viewer"
                    />
                  )}
                </div>

                {renderChecksDrawer()}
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
              ref={iframeRef}
              className="preview-frame"
              title={`3D 模型预览 ${version.part_number}`}
              src={previewUrl}
              sandbox="allow-scripts"
              onLoad={pingViewer}
            />
            {internalView.enabled && (
              <div className="preview-internal-badge" data-testid="internal-view-badge">
                {internalView.mode === 'hide_outer'
                  ? `内部视图 · 已隐藏外包覆 (${internalView.hiddenPartIds.join(', ')})`
                  : '内部视图 · 剖切透视'}
              </div>
            )}
            {showHint && (
              <div className="preview-hint-pill">
                <span>
                  {compareOpen
                    ? '点选审核校验行同步定位原图与 3D · 拖拽分割线调比例 · 按 C 切换对比 · ESC 关闭'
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
            {!compareOpen && renderChecksDrawer()}
          </div>
        </div>
      </div>
      {approveModalOpen && (version.task_id ?? drawingData?.task_id) && (
        <ApproveLibraryModal
          taskId={(version.task_id ?? drawingData?.task_id)!}
          onClose={() => setApproveModalOpen(false)}
          onApproved={(entry) => {
            setApprovedEntryId(entry.id);
            setApproveModalOpen(false);
          }}
        />
      )}
    </div>
  );
}
