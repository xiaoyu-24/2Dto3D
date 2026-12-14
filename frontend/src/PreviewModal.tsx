import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  api,
  ApiError,
  changeItemReview,
  getLibraryPreview,
  type ExternalResearchEvidenceItem,
  type ExternalResearchSummary,
  type LibraryEntry,
} from './api';
import { DrawingViewer, type DrawingHighlight, type DrawingImageItem } from './DrawingViewer';
import { ApproveLibraryModal } from './LibraryPanel';
import {
  evaluateReviewerOption,
  resolveReviewerValidationError,
  type DefaultReviewerInfo,
  type ModelProfile,
} from './ModelConfigPanel';
import {
  formatExpectedWithTol,
  formatNum,
  filterReviewItems,
  issueLine,
  removeIssueLine,
  restoreReviewDraft,
  reviewOverview,
  reviewGuidance,
  REVIEW_FILTERS,
  type ItemReview,
  type ItemReviews,
  type ReviewDiffSummary,
  type ReviewFilterMode,
  normalizeBbox,
  parseAttachmentRef,
  resolveItemPartIds,
  safeHttpsUrl,
  type IndependentVerification,
  type IndependentVerifyItem,
  type PartResolveResult,
} from './reviewLinkage';
import { PreviewGroupedRows } from './ManualItemGroups';
import type { Version } from './Versions';

type PreviewAttachmentMeta = {
  id: number;
  filename: string;
  source_kind: string;
  byte_count?: number | null;
  note: string | null;
  sha256: string;
  created_at: string | null;
};

const MAX_REVIEW_ATTACHMENTS = 5;
const MAX_REVIEW_ATTACHMENT_BYTES = 32 * 1024 * 1024;
const MAX_REVIEW_NOTES_LEN = 4000;
const MAX_REVIEW_ATT_NOTE_LEN = 200;
const ALLOWED_REVIEW_ATT_EXTS = new Set(['pdf', 'png', 'jpg', 'jpeg', 'webp']);
const ALLOWED_REVIEW_ATT_MIMES = new Set(['application/pdf', 'image/png', 'image/jpeg', 'image/webp']);

function isSupportedReviewAttachment(file: File): boolean {
  const idx = file.name.lastIndexOf('.');
  const ext = idx >= 0 ? file.name.slice(idx + 1).toLowerCase() : '';
  return ALLOWED_REVIEW_ATT_EXTS.has(ext) || ALLOWED_REVIEW_ATT_MIMES.has(file.type);
}

function formatAttSize(bytes?: number | null): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(Number(bytes))) return '';
  const n = Number(bytes);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MiB`;
}

type DrawingCheck = {
  label: string;
  expected: number;
  measured: number;
  tolerance: number;
  origin?: string;
};

type VersionDrawingResponse = {
  version_id: number;
  revision_token: string;
  item_reviews: ItemReviews;
  task_id: number;
  part_number?: string | null;
  title?: string | null;
  filename: string;
  source_sha256: string;
  task_state?: string | null;
  stage_state?: string | null;
  user_hint?: string | null;
  user_notes?: string | null;
  attachments?: PreviewAttachmentMeta[];
  library_entry?: LibraryEntry | null;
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
const HEIGHT_KEY = 'drawing-preview-checks-height';

function readHeightPref() {
  try {
    const value = Number(window.localStorage.getItem(HEIGHT_KEY));
    if (value >= 24 && value <= 75) return value;
  } catch {
    // Storage may be disabled.
  }
  return 40;
}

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
  isAdmin = false,
  profiles = [],
  defaultReviewer = null,
  defaultModelFamily = null,
  versionList = [],
  onSelectVersion,
  onOpenTaskDetail,
  onVersionMutated,
  onClose,
  initialCompareOpen,
  initialChecksOpen,
  initialFocusItemId = null,
}: {
  version: Version;
  canWrite?: boolean;
  isAdmin?: boolean;
  profiles?: ModelProfile[];
  defaultReviewer?: DefaultReviewerInfo | null;
  defaultModelFamily?: string | null;
  versionList?: Version[];
  onSelectVersion?: (version: Version) => void;
  onOpenTaskDetail?: (taskId: number) => void;
  onVersionMutated?: () => void;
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
  const [approvedEntryId, setApprovedEntryId] = useState<number | null>(() => version.library_entry_id ?? null);
  const [drawingLoading, setDrawingLoading] = useState(false);
  const [drawingError, setDrawingError] = useState('');
  const [activeImageKey, setActiveImageKey] = useState('');
  const [pagesOnly, setPagesOnly] = useState(false);
  const [checksOpen, setChecksOpen] = useState(() => Boolean(initialChecksOpen || initialFocusItemId));
  const [checkFilter, setCheckFilter] = useState<CheckFilter>('all');
  const [checksHeight, setChecksHeight] = useState(readHeightPref);
  const [largeList, setLargeList] = useState(false);
  const [statsOpen, setStatsOpen] = useState(false);
  const [draggingChecks, setDraggingChecks] = useState(false);
  const [reviewError, setReviewError] = useState('');
  const [busyItems, setBusyItems] = useState<Set<string>>(new Set());
  const [approvalHint, setApprovalHint] = useState('');

  const [downloadMenuOpen, setDownloadMenuOpen] = useState(false);
  const [reviseOpen, setReviseOpen] = useState(false);
  const [reviews, setReviews] = useState<ItemReviews>({});
  const [noteEdits, setNoteEdits] = useState<Record<string, string>>({});
  const autoLines = useRef(new Map<string, string>());
  const [notesDraft, setNotesDraft] = useState('');
  const [hintDraft, setHintDraft] = useState('');
  const [attNewNote, setAttNewNote] = useState('');
  const [refreshExternal, setRefreshExternal] = useState(false);
  const [rerunProfileId, setRerunProfileId] = useState('');
  const [rerunReviewerValue, setRerunReviewerValue] = useState('');
  const [reviseBusy, setReviseBusy] = useState(false);
  const [reviseNotice, setReviseNotice] = useState('');
  const [reviseError, setReviseError] = useState('');
  const [rerunSubmitted, setRerunSubmitted] = useState(false);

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
  const downloadMenuRef = useRef<HTMLDivElement | null>(null);
  const notesTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const reviseDialogRef = useRef<HTMLDialogElement | null>(null);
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
      setApprovedEntryId(res.library_entry?.id ?? null);
      const saved = res.item_reviews ?? {};
      setReviews(saved);
      const restored = restoreReviewDraft(
        res.validation?.independent_verification?.items ?? [], saved, res.user_notes ?? '', version.version,
      );
      autoLines.current = restored.autoLines;
      setNotesDraft(restored.draft);
      setHintDraft(res.user_hint ?? '');
      setActiveImageKey((prev) =>
        res.images.some((img) => img.key === prev) ? prev : (res.images[0]?.key ?? ''),
      );
    } catch (err) {
      setDrawingError((err as Error).message || '加载原图纸失败');
    } finally {
      setDrawingLoading(false);
    }
  }, [version.id, version.version]);

  useEffect(() => {
    setDrawingData(null);
    setDrawingError('');
    setApprovedEntryId(version.library_entry_id ?? null);
    setActiveImageKey('');
    setPagesOnly(false);
    setChecksOpen(Boolean(initialChecksOpen || initialFocusItemId));
    setCheckFilter('all');
    setDownloadMenuOpen(false);
    setReviseOpen(false);
    setReviews({});
    setNoteEdits({});
    setNotesDraft('');
    setHintDraft('');
    setAttNewNote('');
    setRefreshExternal(false);
    setRerunProfileId('');
    setRerunReviewerValue('');
    setReviseNotice('');
    setReviseError('');
    setRerunSubmitted(false);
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
    const dialog = reviseDialogRef.current;
    if (!reviseOpen || !dialog) return;
    dialog.showModal();
    notesTextareaRef.current?.focus();
    return () => dialog.close();
  }, [reviseOpen]);

  useEffect(() => {
    if (draggingChecks) return;
    try {
      window.localStorage.setItem(HEIGHT_KEY, String(checksHeight));
    } catch {
      // Storage may be disabled.
    }
  }, [checksHeight, draggingChecks]);

  useEffect(() => {
    if (!downloadMenuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (downloadMenuRef.current && !downloadMenuRef.current.contains(event.target as Node)) {
        setDownloadMenuOpen(false);
      }
    };
    window.addEventListener('mousedown', onPointerDown);
    return () => window.removeEventListener('mousedown', onPointerDown);
  }, [downloadMenuOpen]);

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
      if (reviseOpen) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        if (downloadMenuOpen) {
          setDownloadMenuOpen(false);
        } else if (approveModalOpen) {
          setApproveModalOpen(false);
        } else if (checksOpen) {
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
  }, [checksOpen, reviseOpen, approveModalOpen, downloadMenuOpen]);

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

  const filteredIvItems = filterReviewItems(ivItems, checkFilter, reviews);
  const flaggedItems = filterReviewItems(ivItems, 'flagged', reviews);
  const confirmedCount = filterReviewItems(ivItems, 'confirmed', reviews).length;
  const judgmentCount = filterReviewItems(ivItems, 'judgment', reviews).length;
  const displayHeight = largeList ? 70 : checksHeight;
  const progress = `待判断 ${judgmentCount} 项 · 已确认 ${confirmedCount} 项 · 已标问题 ${flaggedItems.length} 项`;

  function resizeChecks(height: number) {
    setLargeList(false);
    setChecksHeight(Math.min(75, Math.max(24, Math.round(height * 10) / 10)));
  }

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
  const taskId = version.task_id ?? drawingData?.task_id ?? null;
  const isTaskRunning =
    drawingData?.stage_state === 'running' ||
    drawingData?.task_state === 'running' ||
    version.task_state === 'running';
  const isTaskQueued =
    rerunSubmitted ||
    drawingData?.task_state === 'queued' ||
    version.task_state === 'queued';

  useEffect(() => {
    let active = true;
    setApprovalHint('');
    const counts = independentVerification?.counts;
    if (taskId && canWrite && !approvedEntryId && !isTaskRunning && !isTaskQueued && !flaggedItems.length &&
        counts?.verified_pass && !counts.verified_fail && !counts.unmatched && !reviewDiff?.conflicts?.length &&
        (!reviewDiff || reviewDiff.status === 'consistent')) {
      void getLibraryPreview(taskId).then((result) => {
        if (!active) return;
        if (!result.can_approve) setApprovalHint(result.block_reason || '当前无法入库');
        else if (!result.unconfirmed_conflict_count) setApprovalHint('完成人工复核后即可入库');
      }).catch(() => { /* The approval modal handles detailed load errors. */ });
    }
    return () => { active = false; };
  }, [taskId, canWrite, approvedEntryId, isTaskRunning, isTaskQueued, flaggedItems.length, independentVerification, reviewDiff]);

  const currentIdx = useMemo(
    () => versionList.findIndex((v) => v.id === version.id),
    [versionList, version.id],
  );
  const hasPrevVersion = Boolean(onSelectVersion && currentIdx > 0);
  const hasNextVersion = Boolean(onSelectVersion && currentIdx >= 0 && currentIdx < versionList.length - 1);

  const enabledProfiles = useMemo(
    () => (isAdmin ? profiles.filter((p) => p.enabled) : []),
    [isAdmin, profiles],
  );
  const selectedRerunModel = useMemo(
    () => enabledProfiles.find((p) => String(p.id) === rerunProfileId) || null,
    [enabledProfiles, rerunProfileId],
  );
  const effectiveRerunFamily = selectedRerunModel ? selectedRerunModel.model_family : defaultModelFamily;
  const rerunConflict = useMemo(
    () =>
      isAdmin && enabledProfiles.length > 0
        ? resolveReviewerValidationError(effectiveRerunFamily, rerunReviewerValue, profiles, defaultReviewer)
        : null,
    [isAdmin, enabledProfiles.length, effectiveRerunFamily, rerunReviewerValue, profiles, defaultReviewer],
  );

  function editItemNote(item: IndependentVerifyItem, value: string) {
    setNoteEdits((prev) => ({ ...prev, [item.id]: value }));
    const previous = autoLines.current.get(item.id);
    const next = issueLine(item, value, version.version);
    autoLines.current.set(item.id, next);
    setNotesDraft((prev) => {
      const lines = prev.split('\n');
      const index = previous ? lines.lastIndexOf(previous) : -1;
      if (index >= 0) lines[index] = next;
      else lines.push(next);
      return lines.join('\n');
    });
  }

  async function updateReview(item: IndependentVerifyItem, decision: ItemReview['decision'] | null, note?: string) {
    if (!canWrite || !drawingData?.revision_token || busyItems.has(item.id)) return false;
    const current = reviews[item.id];
    setBusyItems((prev) => new Set(prev).add(item.id));
    setReviewError('');
    setReviseNotice('');
    try {
      const { review } = await changeItemReview(version.id, item.id, drawingData.revision_token, current, decision, note);
      setReviews((prev) => {
        const next = { ...prev };
        if (review) next[item.id] = review;
        else delete next[item.id];
        return next;
      });
      if (decision === 'flagged' && current?.decision !== 'flagged') {
        const line = issueLine(item, null, version.version);
        autoLines.current.set(item.id, line);
        setNotesDraft((prev) => prev.split('\n').includes(line) ? prev : [prev, line].filter(Boolean).join('\n'));
      } else if (decision !== 'flagged' && current?.decision === 'flagged') {
        const line = autoLines.current.get(item.id);
        if (line && !(noteEdits[item.id] ?? current.note)) setNotesDraft((prev) => removeIssueLine(prev, line));
        autoLines.current.delete(item.id);
      }
      setNoteEdits((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      onVersionMutated?.();
      return true;
    } catch (error) {
      setReviewError((error as Error).message);
      if (error instanceof ApiError && error.status === 409) {
        const latest = await api<VersionDrawingResponse>(`/versions/${version.id}/drawing`).catch(() => null);
        if (latest?.revision_token === drawingData.revision_token) setReviews(latest.item_reviews);
      }
      return false;
    } finally {
      setBusyItems((prev) => {
        const next = new Set(prev);
        next.delete(item.id);
        return next;
      });
    }
  }

  async function saveItemNotes() {
    for (const item of flaggedItems) {
      const note = noteEdits[item.id];
      if (note !== undefined && !(await updateReview(item, 'flagged', note))) return false;
    }
    return true;
  }

  async function refreshAttachments() {
    const attachments = await api<PreviewAttachmentMeta[]>(`/tasks/${taskId}/attachments`);
    setDrawingData((prev) => prev && { ...prev, attachments });
  }

  const cannotSubmit = reviseBusy || isTaskRunning || isTaskQueued || busyItems.size > 0 || notesDraft.length > MAX_REVIEW_NOTES_LEN;

  async function handleSaveReviewNotesOnly() {
    if (!taskId || cannotSubmit) return;
    setReviseBusy(true);
    setReviseError('');
    setReviseNotice('');
    try {
      if (!(await saveItemNotes())) return;
      await api(`/tasks/${taskId}/dynamic/notes`, {
        method: 'PUT',
        body: JSON.stringify({ user_notes: notesDraft }),
      });
      setReviseNotice('修改意见已保存，将在下次运行生效。');
      onVersionMutated?.();
    } catch (err) {
      setReviseError((err as Error).message || '保存修改意见失败');
    } finally {
      setReviseBusy(false);
    }
  }

  async function handleUploadReviewAttachment(file: File | null) {
    if (!file || !taskId || reviseBusy || isTaskRunning) return;
    setReviseError('');
    setReviseNotice('');
    const currentCount = drawingData?.attachments?.length ?? 0;
    if (currentCount >= MAX_REVIEW_ATTACHMENTS) {
      setReviseError(`单份图纸最多上传 ${MAX_REVIEW_ATTACHMENTS} 个补充附件`);
      return;
    }
    if (!isSupportedReviewAttachment(file)) {
      setReviseError(`不支持的附件格式：${file.name}（仅支持 PDF / PNG / JPG / WEBP）`);
      return;
    }
    if (file.size > MAX_REVIEW_ATTACHMENT_BYTES) {
      setReviseError(`单个补充附件不能超过 32 MiB：${file.name}`);
      return;
    }
    setReviseBusy(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (attNewNote.trim()) fd.append('note', attNewNote.trim());
      await api(`/tasks/${taskId}/attachments`, { method: 'POST', body: fd });
      setAttNewNote('');
      setReviseNotice('补充附件已上传，点击「保存修改并立即重跑」后将纳入建模参考。');
      await refreshAttachments();
      onVersionMutated?.();
    } catch (err) {
      setReviseError((err as Error).message || '上传补充附件失败');
    } finally {
      setReviseBusy(false);
    }
  }

  async function handleDeleteReviewAttachment(attId: number) {
    if (!taskId || reviseBusy || isTaskRunning) return;
    setReviseBusy(true);
    setReviseError('');
    setReviseNotice('');
    try {
      await api(`/tasks/${taskId}/attachments/${attId}`, { method: 'DELETE' });
      setReviseNotice('已移除补充附件。');
      await refreshAttachments();
      onVersionMutated?.();
    } catch (err) {
      setReviseError((err as Error).message || '删除附件失败');
    } finally {
      setReviseBusy(false);
    }
  }

  async function handleSaveAndRerun() {
    if (!taskId || cannotSubmit) return;
    if (isAdmin && enabledProfiles.length > 0 && rerunConflict) {
      setReviseError(rerunConflict);
      return;
    }
    setReviseBusy(true);
    setReviseError('');
    setReviseNotice('');
    try {
      if (!(await saveItemNotes())) return;
      const payload: {
        user_notes: string;
        user_hint: string;
        refresh_external?: boolean;
        profile_id?: number;
        reviewer_profile_id?: number;
        clear_reviewer?: boolean;
      } = {
        user_notes: notesDraft,
        user_hint: hintDraft.trim(),
      };
      if (refreshExternal) payload.refresh_external = true;
      if (isAdmin && enabledProfiles.length > 0) {
        if (rerunProfileId) payload.profile_id = Number(rerunProfileId);
        if (rerunReviewerValue === 'none') {
          payload.clear_reviewer = true;
        } else if (rerunReviewerValue) {
          payload.reviewer_profile_id = Number(rerunReviewerValue);
        }
      }
      const qs = refreshExternal ? '?refresh_external=1' : '';
      await api(`/tasks/${taskId}/dynamic/rerun${qs}`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      setRerunSubmitted(true);
      setReviseNotice('修改意见已保存，任务已重新加入建模队列，完成后将生成新修订版本。');
      onVersionMutated?.();
    } catch (err) {
      setReviseError((err as Error).message || '提交修改并重跑失败');
    } finally {
      setReviseBusy(false);
    }
  }

  const renderChecksPanel = () => {
    if (!checksOpen || !hasAnyChecks) return null;
    if (hasIndependentChecks && independentVerification) {
      const cnt = independentVerification.counts;
      const overview = reviewOverview(ivItems, reviewDiff, cnt);
      return (
        <div className="preview-checks-drawer is-linkage" data-testid="preview-checks-drawer">
          <div className="review-overview" data-testid="review-overview">
            <strong>审核原因</strong>
            <span>{approvedEntryId ? `已入标准库 #${approvedEntryId}` : '尚未纳入标准库'} · {overview}{approvalHint && ` · ${approvalHint}`}</span>
            <div className="review-panel-tools">
              <button type="button" className="preview-action-btn" aria-expanded={statsOpen}
                onClick={() => setStatsOpen((open) => !open)}>校验统计</button>
              <button type="button" className="preview-action-btn" aria-pressed={largeList}
                onClick={() => setLargeList((prev) => !prev)}>{largeList ? '还原列表' : '展开大列表'}</button>
              <button type="button" className="preview-action-btn" onClick={() => setChecksOpen(false)}>收起</button>
            </div>
          </div>
          <div className="preview-checks-head">
            <div className="preview-compare-filter" role="group" aria-label="审核项筛选">
              {REVIEW_FILTERS.map(([mode, label]) => (
                <button key={mode} type="button" className={`preview-filter-chip ${checkFilter === mode ? 'is-active' : ''}`}
                  data-testid={`preview-filter-${mode}`} aria-pressed={checkFilter === mode} onClick={() => setCheckFilter(mode)}>
                  {label} ({filterReviewItems(ivItems, mode, reviews).length})
                </button>
              ))}
            </div>
            <span className="review-progress num" role="status" data-testid="review-progress">{progress}</span>
            {canWrite && taskId && flaggedItems.length > 0 && (
              <button type="button" className="review-write-now" onClick={() => setReviseOpen(true)}>立即去填写修改意见</button>
            )}
          </div>
          {reviewError && <div className="preview-revise-banner is-err" role="alert">{reviewError}</div>}
          {(statsOpen || (selectedItem && linkageResolution)) && <div className="preview-checks-subbar">
            {statsOpen && <span className="preview-iv-counts num">
              读图 v{independentVerification.reading_version} · 通过 {cnt.verified_pass} / 未通过 {cnt.verified_fail} / 原始人工 {cnt.manual_required} / 未匹配 {cnt.unmatched} / 不适用 {cnt.not_applicable}
              {' · '}{independentVerification.disclaimer}
            </span>}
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
          </div>}

          <div className="preview-checks-scroll" key={checkFilter}>
          {reviewDiff?.conflicts?.length ? (
            <details className="review-diff-detail">
              <summary>查看双读分歧 ({reviewDiff.conflicts.length})</summary>
              {reviewDiff.conflicts.map((conflict) => (
                <p key={conflict.id}>{conflict.id} {conflict.desc} · 建模读数 {String(conflict.modeling_value ?? '未读出')} · 评审读数 {String(conflict.reviewer_value ?? '未读出')}</p>
              ))}
            </details>
          ) : null}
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

            <table className="preview-checks-table" data-testid="review-checks-table">
              <thead>
                <tr>
                  <th>编号 / 检查项</th>
                  <th>出处</th>
                  <th>对应零件</th>
                  <th>期望与公差</th>
                  <th>实测</th>
                  <th>原始结论</th>
                  <th>审核原因 / 复核要点</th>
                  <th>人工复核{canWrite && '与操作'}</th>
                </tr>
              </thead>
              <tbody>
                <PreviewGroupedRows
                  items={filteredIvItems}
                  availablePartIds={availablePartIds}
                  selectedItemId={selectedItemId}
                  onSelect={handleSelectReviewItem}
                  canWrite={canWrite && Boolean(taskId && drawingData?.revision_token)}
                  reviews={reviews}
                  expandAll={['judgment', 'confirmed', 'flagged'].includes(checkFilter)}
                  busyItems={busyItems}
                  onDecision={updateReview}
                />
              </tbody>
            </table>
          </div>
        </div>
      );
    }

    // Older deliveries only contain STEP checks.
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
            {approvedEntryId ? (
              <span className="preview-audit-state is-approved" data-testid="preview-audit-state">
                已入标准库 #{approvedEntryId}
              </span>
            ) : isTaskRunning || isTaskQueued ? (
              <span className="preview-audit-state is-running" data-testid="preview-audit-state">
                修改重跑中
              </span>
            ) : (
              <span className="preview-audit-state is-pending" data-testid="preview-audit-state">
                待审核
              </span>
            )}
            {versionList.length > 1 && currentIdx >= 0 && onSelectVersion && (
              <div className="preview-nav-group" role="group" aria-label="连续审核切换">
                <button
                  type="button"
                  className="preview-nav-btn"
                  data-testid="preview-prev-version"
                  disabled={!hasPrevVersion}
                  title="审核上一条成品"
                  onClick={() => hasPrevVersion && onSelectVersion(versionList[currentIdx - 1])}
                >
                  ←
                </button>
                <span className="preview-nav-pos mono num">
                  {currentIdx + 1} / {versionList.length}
                </span>
                <button
                  type="button"
                  className="preview-nav-btn"
                  data-testid="preview-next-version"
                  disabled={!hasNextVersion}
                  title="审核下一条成品"
                  onClick={() => hasNextVersion && onSelectVersion(versionList[currentIdx + 1])}
                >
                  →
                </button>
              </div>
            )}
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
            <div className="preview-dropdown-wrap" ref={downloadMenuRef}>
              <button
                type="button"
                className={`preview-action-btn ${downloadMenuOpen ? 'is-active' : ''}`}
                data-testid="preview-more-menu-btn"
                aria-expanded={downloadMenuOpen}
                aria-haspopup="menu"
                onClick={() => setDownloadMenuOpen((prev) => !prev)}
              >
                下载 / 更多 ▾
              </button>
              {downloadMenuOpen && (
                <div className="preview-dropdown-menu" role="menu" data-testid="preview-more-menu">
                  <a
                    role="menuitem"
                    className="preview-dropdown-item"
                    href={previewUrl}
                    target="_blank"
                    rel="noreferrer"
                    onClick={() => setDownloadMenuOpen(false)}
                  >
                    新标签打开 3D
                  </a>
                  {version.files.html && (
                    <a
                      role="menuitem"
                      className="preview-dropdown-item"
                      href={`/api/artifacts/${version.files.html.id}/download`}
                      onClick={() => setDownloadMenuOpen(false)}
                    >
                      下载 离线 HTML
                    </a>
                  )}
                  {version.files.step && (
                    <a
                      role="menuitem"
                      className="preview-dropdown-item"
                      href={`/api/artifacts/${version.files.step.id}/download`}
                      onClick={() => setDownloadMenuOpen(false)}
                    >
                      下载 STEP 模型
                    </a>
                  )}
                  {version.files.report && (
                    <a
                      role="menuitem"
                      className="preview-dropdown-item"
                      href={`/api/artifacts/${version.files.report.id}/download`}
                      onClick={() => setDownloadMenuOpen(false)}
                    >
                      下载 验收报告
                    </a>
                  )}
                  {onOpenTaskDetail && taskId && (
                    <>
                      <div className="preview-dropdown-sep" role="separator" />
                      <button
                        type="button"
                        role="menuitem"
                        className="preview-dropdown-item"
                        data-testid="preview-goto-task-detail"
                        onClick={() => {
                          setDownloadMenuOpen(false);
                          onOpenTaskDetail(taskId);
                        }}
                      >
                        打开完整任务详情
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>
            {canWrite && taskId && (
              <>
                <button
                  type="button"
                  className={`preview-revise-trigger ${reviseOpen ? 'is-active' : ''}`}
                  data-testid="preview-open-revise-btn"
                  aria-haspopup="dialog"
                  disabled={!drawingData}
                  onClick={() => setReviseOpen(true)}
                >
                  填写修改意见并重跑 ({flaggedItems.length})
                </button>
                <button
                  type="button"
                  className="preview-approve-trigger"
                  data-testid="preview-approve-library-btn"
                  disabled={busyItems.size > 0 || isTaskRunning || isTaskQueued}
                  onClick={() => setApproveModalOpen(true)}
                >
                  {approvedEntryId ? `已入标准库 #${approvedEntryId} · 更新` : '审核通过 · 纳入标准库'}
                </button>
              </>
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
          className={`preview-stage ${compareOpen ? 'is-comparing' : ''} ${swapped ? 'is-swapped' : ''} ${resizing || draggingChecks ? 'is-resizing' : ''}`}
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
            {showHint && !reviseOpen && !checksOpen && (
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
          </div>
        </div>

        {hasAnyChecks && checksOpen && (
          <>
            <div role="separator" aria-orientation="horizontal" aria-label="调整审核清单高度" tabIndex={0}
              className="review-height-handle" data-testid="review-height-handle"
              aria-valuemin={24} aria-valuemax={75} aria-valuenow={displayHeight}
              title="上下拖动调整清单高度，双击复位"
              onPointerDown={(e) => {
                if (e.button !== 0) return;
                e.currentTarget.setPointerCapture(e.pointerId);
                setDraggingChecks(true);
              }}
              onPointerMove={(e) => {
                if (e.currentTarget.hasPointerCapture(e.pointerId)) resizeChecks((1 - e.clientY / window.innerHeight) * 100);
              }}
              onLostPointerCapture={() => setDraggingChecks(false)}
              onDoubleClick={() => resizeChecks(40)}
              onKeyDown={(e) => {
                if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
                e.preventDefault();
                resizeChecks(displayHeight + (e.key === 'ArrowUp' ? 4 : -4));
              }} />
            <section className="review-panel" style={{ height: `${displayHeight}vh` }} aria-label="审核清单">
              {renderChecksPanel()}
            </section>
          </>
        )}
        {hasAnyChecks && !checksOpen && initialChecksOpen && (
          <button className="review-restore" type="button" onClick={() => setChecksOpen(true)}>
            展开审核清单 {hasIndependentChecks && ` · ${progress}`}
          </button>
        )}

          {reviseOpen && canWrite && taskId && (
            <dialog ref={reviseDialogRef} className="preview-revise-modal" data-testid="preview-revise-modal" aria-label="审核修改与重跑"
              onCancel={(event) => { event.preventDefault(); setReviseOpen(false); }}>
              <div className="preview-revise-head">
                <div>
                  <strong>审核修订 · {version.part_number}</strong>
                  <span className="preview-revise-sub">
                    {version.version} / {version.geometry_revision}
                  </span>
                </div>
                <button
                  type="button"
                  className="preview-hint-hide"
                  aria-label="关闭审核修订"
                  onClick={() => setReviseOpen(false)}
                >
                  ×
                </button>
              </div>

              <div className="review-revision-columns">
                <section className="review-issue-list" aria-label="已标记问题">
                  <h3>已标记问题 ({flaggedItems.length})</h3>
                  {flaggedItems.length === 0 && <p className="preview-revise-empty">暂无标记问题</p>}
                  {flaggedItems.map((item) => (
                    <article key={item.id} data-testid={`revision-item-${item.id}`}>
                      <div className="revision-item-title">
                        <strong>{item.id} · {item.desc}</strong>
                        <button type="button" className="preview-revise-att-del" disabled={reviseBusy || busyItems.has(item.id)}
                          aria-label={`取消标记 ${item.id}`} onClick={() => void updateReview(item, null)}>移除</button>
                      </div>
                      <p className="num">{item.source === 'external' ? '外部资料' : item.source === 'user_supplied' ? '用户资料' : `原图 P${item.page || 1}`} · 期望 {formatExpectedWithTol(item.expected, item.tol)} · 实测 {item.measured == null ? '未测出' : formatNum(item.measured)}</p>
                      <p>{reviewGuidance(item)}</p>
                      <input type="text" aria-label={`${item.id} 单项说明`} placeholder="补写单项说明" maxLength={4000}
                        disabled={reviseBusy || busyItems.has(item.id) || isTaskRunning || isTaskQueued}
                        value={noteEdits[item.id] ?? reviews[item.id]?.note ?? ''}
                        onChange={(e) => editItemNote(item, e.target.value)} />
                    </article>
                  ))}
                </section>
                <div className="preview-revise-body">
                {reviewError && <div className="preview-revise-banner is-err" role="alert">{reviewError}</div>}
                {isTaskRunning && (
                  <p className="preview-revise-banner is-warn" role="status">
                    当前任务正在建模执行中，请等待本轮完成后再提交新的修改。
                  </p>
                )}
                {reviseError && (
                  <p className="preview-revise-banner is-err" role="alert" data-testid="preview-revise-error">
                    {reviseError}
                  </p>
                )}
                {reviseNotice && (
                  <div className="preview-revise-banner is-ok" role="status" data-testid="preview-revise-notice">
                    <p>{reviseNotice}</p>
                    {rerunSubmitted && (
                      <div className="preview-revise-next-actions">
                        {onOpenTaskDetail && (
                          <button
                            type="button"
                            className="preview-action-btn is-active"
                            data-testid="preview-revise-view-progress"
                            onClick={() => onOpenTaskDetail(taskId)}
                          >
                            查看实时进度
                          </button>
                        )}
                        {hasNextVersion && onSelectVersion && (
                          <button
                            type="button"
                            className="preview-action-btn"
                            data-testid="preview-revise-next-item"
                            onClick={() => onSelectVersion(versionList[currentIdx + 1])}
                          >
                            审核下一条 →
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )}

                <label className="preview-revise-field">
                  <span className="preview-revise-label">
                    修改意见 / 补充描述
                  </span>
                  <textarea
                    ref={notesTextareaRef}
                    rows={9}
                    data-testid="preview-revise-notes"
                    value={notesDraft}
                    onChange={(e) => setNotesDraft(e.target.value)}
                    disabled={reviseBusy || isTaskRunning || isTaskQueued}
                    placeholder="例如：1. 同排相邻孔距按 2.77mm 错排 8+7 生成；2. 外壳前端倒角 C0.5；3. 忽略旧版标注，以总长 39.14mm 为准……"
                  />
                  <span className="preview-revise-counter num">
                    {notesDraft.length > MAX_REVIEW_NOTES_LEN && <strong role="alert">请精简修改意见后再提交 · </strong>}
                    {notesDraft.length} / {MAX_REVIEW_NOTES_LEN}
                  </span>
                </label>

                <label className="preview-revise-field">
                  <span className="preview-revise-label">目标型号提示（可选，多规格系列图改选型号）</span>
                  <input
                    type="text"
                    data-testid="preview-revise-hint"
                    value={hintDraft}
                    onChange={(e) => setHintDraft(e.target.value)}
                    maxLength={1000}
                    disabled={reviseBusy || isTaskRunning}
                    placeholder="例如：M08A04-08-009（留空保持原识别结果）"
                  />
                </label>

                <div className="preview-revise-section">
                  <div className="preview-revise-label">
                    补充参考附件（{drawingData?.attachments?.length ?? 0}/{MAX_REVIEW_ATTACHMENTS}）
                  </div>
                  {drawingData?.attachments && drawingData.attachments.length > 0 ? (
                    <ul className="preview-revise-att-list" data-testid="preview-revise-att-list">
                      {drawingData.attachments.map((att) => (
                        <li key={att.id} className="preview-revise-att-item">
                          <div className="preview-revise-att-meta">
                            <a
                              href={`/api/tasks/${taskId}/attachments/${att.id}/content`}
                              target="_blank"
                              rel="noreferrer"
                              title={att.filename}
                            >
                              {att.filename}
                            </a>
                            <span className="mono">
                              {formatAttSize(att.byte_count)}
                              {att.note ? ` · ${att.note}` : ''}
                            </span>
                          </div>
                          <button
                            type="button"
                            className="preview-revise-att-del"
                            disabled={reviseBusy || isTaskRunning}
                            onClick={() => void handleDeleteReviewAttachment(att.id)}
                          >
                            删除
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="preview-revise-empty">暂无补充附件，可上传局部放大图、规格书或实物截图</p>
                  )}
                  <div className="preview-revise-att-upload">
                    <input
                      type="text"
                      value={attNewNote}
                      onChange={(e) => setAttNewNote(e.target.value)}
                      maxLength={MAX_REVIEW_ATT_NOTE_LEN}
                      placeholder="附件说明（可选）"
                      disabled={
                        reviseBusy ||
                        isTaskRunning ||
                        (drawingData?.attachments?.length ?? 0) >= MAX_REVIEW_ATTACHMENTS
                      }
                    />
                    <label
                      className={`preview-action-btn ${
                        reviseBusy ||
                        isTaskRunning ||
                        (drawingData?.attachments?.length ?? 0) >= MAX_REVIEW_ATTACHMENTS
                          ? 'is-disabled'
                          : ''
                      }`}
                    >
                      <span>上传附件</span>
                      <input
                        className="sr-only"
                        type="file"
                        data-testid="preview-revise-att-input"
                        accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
                        disabled={
                          reviseBusy ||
                          isTaskRunning ||
                          (drawingData?.attachments?.length ?? 0) >= MAX_REVIEW_ATTACHMENTS
                        }
                        onChange={(e) => {
                          const picked = e.target.files?.[0] ?? null;
                          e.target.value = '';
                          void handleUploadReviewAttachment(picked);
                        }}
                      />
                    </label>
                  </div>
                </div>

                <details className="preview-revise-section">
                  <summary>高级重跑选项</summary>
                  <label className="preview-revise-checkbox">
                    <input
                      type="checkbox"
                      checked={refreshExternal}
                      disabled={reviseBusy || isTaskRunning}
                      onChange={(e) => setRefreshExternal(e.target.checked)}
                    />
                    <span>重跑时刷新外部资料（跳过缓存重新检索）</span>
                  </label>

                  {isAdmin && enabledProfiles.length > 0 && (
                    <div className="preview-revise-models" data-testid="preview-revise-admin-models">
                      <label className="preview-revise-field">
                        <span className="preview-revise-label">建模模型（仅管理员可见）</span>
                        <select
                          value={rerunProfileId}
                          disabled={reviseBusy || isTaskRunning}
                          onChange={(e) => setRerunProfileId(e.target.value)}
                        >
                          <option value="">保持默认建模模型</option>
                          {enabledProfiles.map((p) => (
                            <option key={p.id} value={String(p.id)}>
                              {p.name}（{p.model_name} · {p.model_family}）{p.is_default ? ' · 默认' : ''}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="preview-revise-field">
                        <span className="preview-revise-label">评审模型（须与建模不同源）</span>
                        <select
                          value={rerunReviewerValue}
                          disabled={reviseBusy || isTaskRunning}
                          onChange={(e) => setRerunReviewerValue(e.target.value)}
                        >
                          <option value="">
                            {defaultReviewer
                              ? `跟随默认评审（${defaultReviewer.provider_name} · ${defaultReviewer.model_family}）`
                              : '不使用评审模型'}
                          </option>
                          <option value="none">本次不指定评审模型</option>
                          {enabledProfiles.map((p) => {
                            const opt = evaluateReviewerOption(p, effectiveRerunFamily);
                            return (
                              <option key={p.id} value={String(p.id)} disabled={opt.disabled}>
                                {p.name}（{p.model_name} · {p.model_family}）{opt.suffix}
                              </option>
                            );
                          })}
                        </select>
                      </label>
                      {rerunConflict && (
                        <p className="preview-revise-banner is-err" role="alert">
                          {rerunConflict}
                        </p>
                      )}
                    </div>
                  )}
                </details>
                </div>
              </div>

              <div className="preview-revise-foot">
                <button
                  type="button"
                  className="preview-revise-submit"
                  data-testid="preview-revise-rerun-btn"
                  disabled={cannotSubmit || Boolean(rerunConflict)}
                  onClick={() => void handleSaveAndRerun()}
                >
                  {reviseBusy ? '正在提交…' : '保存修改并立即重跑'}
                </button>
                <div className="preview-revise-foot-secondary">
                  <button type="button" className="preview-action-btn" onClick={() => setReviseOpen(false)}>返回审核</button>
                  <button
                    type="button"
                    className="preview-action-btn"
                    data-testid="preview-revise-save-btn"
                    disabled={cannotSubmit}
                    onClick={() => void handleSaveReviewNotesOnly()}
                  >
                    仅保存意见
                  </button>
                  {onOpenTaskDetail && (
                    <button
                      type="button"
                      className="preview-action-btn"
                      data-testid="preview-revise-open-detail"
                      onClick={() => onOpenTaskDetail(taskId)}
                    >
                      完整任务详情
                    </button>
                  )}
                </div>
              </div>
            </dialog>
          )}
      </div>
      {approveModalOpen && canWrite && taskId && (
        <ApproveLibraryModal
          taskId={taskId}
          onClose={() => setApproveModalOpen(false)}
          onApproved={(entry) => {
            setApprovedEntryId(entry.id);
            setApproveModalOpen(false);
            onVersionMutated?.();
          }}
        />
      )}
    </div>
  );
}
