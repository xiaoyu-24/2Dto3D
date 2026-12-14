import { useEffect, useMemo, useRef, useState } from 'react';
import { api, type ExternalResearchEvidenceItem, type ExternalResearchSummary, type LibraryEntry } from './api';
import { DrawingViewer, type DrawingHighlight, type DrawingImageItem } from './DrawingViewer';
import { ApproveLibraryModal, LibraryReuseBadge, type LibraryRefsSnapshot } from './LibraryPanel';
import {
  evaluateReviewerOption,
  resolveReviewerValidationError,
  type DefaultReviewerInfo,
  type ModelProfile,
} from './ModelConfigPanel';
import {
  formatNum,
  normalizeBbox,
  parseAttachmentRef,
  safeHttpsUrl,
  type IndependentVerification,
  type IndependentVerifyItem,
  type PreviewOpenOptions,
} from './reviewLinkage';
import { DetailVerifyItemsView } from './ManualItemGroups';
import type { ItemReviews } from './reviewLinkage';
import { VersionFiles, type Version } from './Versions';

type StepItem = {
  index: number;
  kind: string;
  summary: string;
  elapsed_ms: number;
  step?: number;
  model?: string;
  image_key?: string;
  label?: string;
  cad_ms?: number;
};

type ValidationCheck = {
  label: string;
  expected: number;
  measured: number;
  tolerance: number;
  origin?: string;
};

type ReviewConflict = {
  id: string;
  desc?: string;
  modeling_value?: unknown;
  reviewer_value?: unknown;
  detail?: string;
  note?: string;
  page?: number;
  crop_image_key?: string | null;
};

type AttachmentMeta = {
  id: number;
  filename: string;
  source_kind: string;
  byte_count?: number | null;
  note: string | null;
  sha256: string;
  created_at: string | null;
};

type ReviewDiffPartNumber = {
  modeling_value?: string | null;
  reviewer_value?: string | null;
  status?: string;
  note?: string;
  normalization?: {
    extracted_value?: string;
    removed_prefix?: string;
    removed_suffix?: string;
    detail?: string;
  };
};

type ReviewDiffItem = {
  id: string;
  desc?: string;
  modeling_value?: unknown;
  reviewer_value?: unknown;
  status?: string;
  note?: string;
  derived_from?: { formula?: string; inputs?: Record<string, unknown> };
  not_reviewable_reason?: string;
  auto_variant_selected?: string;
};

type DynamicDetailData = {
  task_id: number;
  filename: string;
  source_kind: string;
  source_sha256: string;
  state: string;
  stage_state: string;
  attempts: number;
  user_hint: string | null;
  user_notes: string | null;
  attachments: AttachmentMeta[];
  part_number: string | null;
  title: string | null;
  profile_id: number | null;
  provider_name: string | null;
  model_protocol: string | null;
  model_name: string | null;
  model_family?: string | null;
  reviewer_profile_id: number | null;
  reviewer_provider_name: string | null;
  reviewer_model_protocol: string | null;
  reviewer_model_name: string | null;
  reviewer_model_family?: string | null;
  error_text: string | null;
  pages: { number: number; width: number; height: number; rotation: number; image_key: string }[];
  image_keys: string[];
  steps: StepItem[];
  pending_question: {
    kind?: string;
    question: string;
    page: number;
    choices: string[];
    image_key: string;
    conflicts?: ReviewConflict[];
  } | null;
  answer_text: string | null;
  answered_by: string | null;
  answered_at: string | null;
  usage: { input_tokens?: number; output_tokens?: number; cache_read_input_tokens?: number } | null;
  reading_version?: number;
  reading_spec?: {
    version?: number;
    revision_reason?: string;
    variant_selection?: {
      mode?: string;
      selected?: string;
      candidates?: string[];
      basis?: string;
    };
    confirmation_history?: { round?: number; question?: string; answer?: string }[];
  } | null;
  review_diff?: {
    status: string;
    reviewer_model?: string;
    reviewer_family?: string;
    part_number_diff?: ReviewDiffPartNumber | null;
    item_diffs?: ReviewDiffItem[];
    conflicts?: ReviewConflict[];
    summary?: {
      consistent?: number;
      consistent_normalized?: number;
      not_reviewable?: number;
      disputed?: number;
    };
  } | null;
  library_mode?: 'l1' | 'l2' | 'l3' | null;
  library_refs?: LibraryRefsSnapshot | null;
  library_entry?: LibraryEntry | null;
  external_research?: ExternalResearchSummary | null;
  refresh_external?: boolean;
  validation: {
    solids: number;
    step_sha256: string;
    part_labels: Record<string, string>;
    triangles_by_part: Record<string, number>;
    checks: ValidationCheck[];
    independent_verification?: IndependentVerification;
    notes: string[];
  } | null;
  job_code: string | null;
  version: Version | null;
  item_reviews?: ItemReviews;
};

type DetailTab = 'images' | 'validation' | 'steps' | 'code';

const MAX_DETAIL_ATTACHMENTS = 5;
const MAX_DETAIL_ATTACHMENT_BYTES = 32 * 1024 * 1024;
const MAX_DETAIL_NOTES_LEN = 4000;
const MAX_DETAIL_ATT_NOTE_LEN = 200;
const ALLOWED_ATT_EXTS = new Set(['pdf', 'png', 'jpg', 'jpeg', 'webp']);
const ALLOWED_ATT_MIMES = new Set(['application/pdf', 'image/png', 'image/jpeg', 'image/webp']);

function formatBytesCompact(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(Number(bytes))) return '';
  const n = Number(bytes);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MiB`;
}

function isSupportedAttachmentFile(file: File): boolean {
  const idx = file.name.lastIndexOf('.');
  const ext = idx >= 0 ? file.name.slice(idx + 1).toLowerCase() : '';
  return ALLOWED_ATT_EXTS.has(ext) || ALLOWED_ATT_MIMES.has(file.type);
}

const stepLabels: Record<string, string> = {
  prepared: '预处理',
  attachment_skipped: '附件跳过',
  reading_started: '阶段 1·读图',
  reading_frozen: '读图规格冻结',
  reading_revised: '确认修订规格',
  reading_validation_error: '读图规格修正',
  review_crosscheck: '阶段 2·评审盲读',
  review_conflicts_unconfirmed: '未确认分歧·继续建模',
  library_l1_reused: '标准库直接复用',
  library_l2: '标准库改版复用',
  library_l3: '标准库同系列参考',
  external_research: '阶段 2.5·外部检索',
  external_research_cached: '外部资料缓存命中',
  external_research_skipped: '跳过外部检索',
  external_conflicts_unconfirmed: '外部冲突·继续建模',
  model_turn: '模型推理',
  tool_text: '矢量文字',
  tool_zoom: '局部放大',
  tool_zoom_capped: '进入建模',
  cad_running: '执行建模',
  cad_failed: '回读报错·自动修复',
  cad_succeeded: '回读校验通过',
  truncated_retry: '输出截断·自动重试',
  needs_confirmation: '待人工确认',
  model_error: '模型错误',
  failed: '转化失败',
};

function stepTone(kind: string): string {
  if (kind === 'cad_succeeded') return 'is-ok';
  if (kind === 'cad_failed' || kind === 'failed' || kind === 'model_error') return 'is-err';
  if (
    kind === 'needs_confirmation' ||
    kind === 'truncated_retry' ||
    kind === 'tool_zoom_capped' ||
    kind === 'review_conflicts_unconfirmed' ||
    kind === 'external_conflicts_unconfirmed' ||
    kind === 'external_research_skipped' ||
    kind === 'attachment_skipped'
  ) return 'is-warn';
  return '';
}

function imageTitle(key: string): string {
  if (key.startsWith('page-')) return `原图第 ${key.slice(5)} 页`;
  if (key.startsWith('att-')) {
    const m = /^att-(\d+)-p(\d+)$/.exec(key);
    return m ? `附件 ${m[1]} 第 ${m[2]} 页` : `附件 ${key}`;
  }
  return `局部放大 ${key}`;
}

function imageThumbLabel(key: string): string {
  if (key.startsWith('page-')) return `P${key.slice(5)}`;
  if (key.startsWith('att-')) {
    const m = /^att-(\d+)-p(\d+)$/.exec(key);
    return m ? `附${m[1]}-P${m[2]}` : key.slice(0, 8);
  }
  return key.replace(/^zoom-/, 'Z');
}

async function copyText(text: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return;
    }
    throw new Error('fallback');
  } catch {
    const el = document.createElement('textarea');
    el.value = text;
    el.setAttribute('readonly', '');
    el.style.position = 'fixed';
    el.style.opacity = '0';
    document.body.appendChild(el);
    el.select();
    document.execCommand('copy');
    document.body.removeChild(el);
  }
}

export function DynamicDetail({
  taskId,
  canWrite,
  profiles,
  defaultReviewer = null,
  defaultModelFamily = null,
  focusConfirm = false,
  onPreview,
}: {
  taskId: number;
  canWrite: boolean;
  profiles: ModelProfile[];
  defaultReviewer?: DefaultReviewerInfo | null;
  defaultModelFamily?: string | null;
  focusConfirm?: boolean;
  onPreview: (version: Version, options?: PreviewOpenOptions) => void;
}) {
  const [data, setData] = useState<DynamicDetailData | null>(null);
  const [activeTab, setActiveTab] = useState<DetailTab>('images');
  const [activeImage, setActiveImage] = useState<string>('page-1');
  const [activeHighlight, setActiveHighlight] = useState<DrawingHighlight | null>(null);
  const [answer, setAnswer] = useState('');
  const [rerunProfileId, setRerunProfileId] = useState<string>('');
  const [rerunReviewerValue, setRerunReviewerValue] = useState<string>('');
  const [rerunUserHint, setRerunUserHint] = useState<string>('');
  const [rerunOpen, setRerunOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [copiedSha, setCopiedSha] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [editingNotes, setEditingNotes] = useState(false);
  const [notesDraft, setNotesDraft] = useState('');
  const [attNewNote, setAttNewNote] = useState('');
  const [suppBusy, setSuppBusy] = useState(false);
  const [suppError, setSuppError] = useState('');
  const [approveModalOpen, setApproveModalOpen] = useState(false);
  const [focusedExtRef, setFocusedExtRef] = useState<string | null>(null);
  const extCardRef = useRef<HTMLElement | null>(null);
  const initializedTaskRef = useRef<number | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const shaTimerRef = useRef<number | null>(null);
  const copiedKeyTimerRef = useRef<number | null>(null);
  const confirmInputRef = useRef<HTMLInputElement | null>(null);
  const rerunPopoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setData(null);
    setActiveHighlight(null);
    setCopiedCode(false);
    setCopiedSha(false);
    setCopiedKey(null);
    setRerunProfileId('');
    setRerunReviewerValue('');
    setRerunUserHint('');
    setRerunOpen(false);
    setNotice('');
    setError('');
    setEditingNotes(false);
    setNotesDraft('');
    setAttNewNote('');
    setSuppBusy(false);
    setSuppError('');
    setFocusedExtRef(null);
    initializedTaskRef.current = null;

    let alive = true;
    const load = () =>
      api<DynamicDetailData>(`/tasks/${taskId}/dynamic`)
        .then((res) => {
          if (!alive) return;
          setData(res);
          if (initializedTaskRef.current !== res.task_id) {
            initializedTaskRef.current = res.task_id;
            if (res.pending_question?.image_key) {
              setActiveImage(res.pending_question.image_key);
              setActiveTab('images');
            } else if (res.image_keys.length > 0) {
              setActiveImage(res.image_keys[0]);
              setActiveTab('images');
            } else if (res.steps.length > 0) {
              setActiveTab('steps');
            } else if (res.validation) {
              setActiveTab('validation');
            } else if (res.job_code) {
              setActiveTab('code');
            }
          } else if (res.image_keys.length > 0) {
            setActiveImage((prev) => (res.image_keys.includes(prev) ? prev : res.image_keys[0]));
          }
        })
        .catch((err) => {
          if (alive) setError((err as Error).message);
        });
    void load();
    const timer = window.setInterval(load, 2000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [taskId]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      if (shaTimerRef.current !== null) window.clearTimeout(shaTimerRef.current);
      if (copiedKeyTimerRef.current !== null) window.clearTimeout(copiedKeyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (focusConfirm && data?.pending_question && canWrite) {
      const id = window.requestAnimationFrame(() => confirmInputRef.current?.focus());
      return () => window.cancelAnimationFrame(id);
    }
  }, [focusConfirm, data?.pending_question, canWrite]);

  useEffect(() => {
    if (!rerunOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rerunPopoverRef.current && !rerunPopoverRef.current.contains(event.target as Node)) {
        setRerunOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setRerunOpen(false);
      }
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown, true);
    };
  }, [rerunOpen]);

  async function submitAnswerText(rawText: string) {
    const trimmed = rawText.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      await api(`/tasks/${taskId}/dynamic/confirm`, {
        method: 'POST',
        body: JSON.stringify({ answer: trimmed }),
      });
      setAnswer('');
      setNotice('已提交确认，后台正在继续转化。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitAnswer(event: React.FormEvent) {
    event.preventDefault();
    await submitAnswerText(answer);
  }

  const enabledProfiles = useMemo(() => profiles.filter((p) => p.enabled), [profiles]);
  const selectedRerunModel = useMemo(
    () => enabledProfiles.find((p) => String(p.id) === rerunProfileId) || null,
    [enabledProfiles, rerunProfileId],
  );
  const effectiveRerunFamily = selectedRerunModel ? selectedRerunModel.model_family : defaultModelFamily;
  const rerunConflict = useMemo(
    () => resolveReviewerValidationError(effectiveRerunFamily, rerunReviewerValue, profiles, defaultReviewer),
    [effectiveRerunFamily, rerunReviewerValue, profiles, defaultReviewer],
  );

  function openRerunPopover() {
    setRerunUserHint(data?.user_hint ?? '');
    setRerunOpen(true);
  }

  function toggleRerunPopover() {
    if (!rerunOpen) {
      openRerunPopover();
    } else {
      setRerunOpen(false);
    }
  }

  async function rerunWithModel() {
    if (profiles.length > 0 && rerunConflict) {
      setError(rerunConflict);
      return;
    }
    setBusy(true);
    setNotice('');
    setError('');
    try {
      const payload: {
        profile_id?: number;
        reviewer_profile_id?: number;
        clear_reviewer?: boolean;
        user_hint?: string;
      } = {
        user_hint: rerunUserHint.trim(),
      };
      if (profiles.length > 0) {
        if (rerunProfileId) payload.profile_id = Number(rerunProfileId);
        if (rerunReviewerValue === 'none') {
          payload.clear_reviewer = true;
        } else if (rerunReviewerValue) {
          payload.reviewer_profile_id = Number(rerunReviewerValue);
        }
      }
      await api(`/tasks/${taskId}/dynamic/rerun`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      setRerunOpen(false);
      setNotice('已重新加入转化队列。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleCopyKey(key: string, text: string) {
    await copyText(text);
    setCopiedKey(key);
    if (copiedKeyTimerRef.current !== null) window.clearTimeout(copiedKeyTimerRef.current);
    copiedKeyTimerRef.current = window.setTimeout(() => setCopiedKey(null), 2000);
  }

  async function handleCopyCode(code: string) {
    await copyText(code);
    setCopiedCode(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopiedCode(false), 2000);
  }

  async function handleCopySha(sha: string) {
    await copyText(sha);
    setCopiedSha(true);
    if (shaTimerRef.current !== null) window.clearTimeout(shaTimerRef.current);
    shaTimerRef.current = window.setTimeout(() => setCopiedSha(false), 2000);
  }

  async function saveNotesOnly() {
    if (suppBusy || !data || data.stage_state === 'running') return;
    setSuppBusy(true);
    setSuppError('');
    setNotice('');
    try {
      await api(`/tasks/${taskId}/dynamic/notes`, {
        method: 'PUT',
        body: JSON.stringify({ user_notes: notesDraft }),
      });
      setEditingNotes(false);
      setNotice('补充描述已保存，将在下次运行生效。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setSuppError((err as Error).message);
    } finally {
      setSuppBusy(false);
    }
  }

  async function handleUploadAttachment(file: File | null) {
    if (!file || suppBusy || !data || data.stage_state === 'running') return;
    setSuppError('');
    setNotice('');
    const currentCount = data.attachments?.length ?? 0;
    if (currentCount >= MAX_DETAIL_ATTACHMENTS) {
      setSuppError(`单份图纸最多上传 ${MAX_DETAIL_ATTACHMENTS} 个补充附件`);
      return;
    }
    if (!isSupportedAttachmentFile(file)) {
      setSuppError(`不支持的附件格式：${file.name}（仅支持 PDF / PNG / JPG / WEBP）`);
      return;
    }
    if (file.size > MAX_DETAIL_ATTACHMENT_BYTES) {
      setSuppError(`单个补充附件不能超过 32 MiB：${file.name}`);
      return;
    }
    setSuppBusy(true);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (attNewNote.trim()) fd.append('note', attNewNote.trim());
      await api(`/tasks/${taskId}/attachments`, {
        method: 'POST',
        body: fd,
      });
      setAttNewNote('');
      setNotice('补充附件已保存，将在下次运行生效。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setSuppError((err as Error).message);
    } finally {
      setSuppBusy(false);
    }
  }

  async function handleDeleteAttachment(attId: number) {
    if (suppBusy || !data || data.stage_state === 'running') return;
    setSuppBusy(true);
    setSuppError('');
    setNotice('');
    try {
      await api(`/tasks/${taskId}/attachments/${attId}`, { method: 'DELETE' });
      setNotice('补充附件已移除，将在下次运行生效。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setSuppError((err as Error).message);
    } finally {
      setSuppBusy(false);
    }
  }

  async function saveAndRerunWithSupplements() {
    if (suppBusy || !data || data.stage_state === 'running') return;
    setSuppBusy(true);
    setSuppError('');
    setError('');
    setNotice('');
    try {
      const nextNotes = editingNotes ? notesDraft : (data.user_notes ?? '');
      await api(`/tasks/${taskId}/dynamic/rerun`, {
        method: 'POST',
        body: JSON.stringify({ user_notes: nextNotes }),
      });
      setEditingNotes(false);
      setNotice('已保存新补充资料并重新加入转化队列。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setSuppError((err as Error).message);
    } finally {
      setSuppBusy(false);
    }
  }

  async function refreshExternalAndRerun() {
    if (busy || !data || data.stage_state === 'running') return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/tasks/${taskId}/dynamic/rerun?refresh_external=1`, {
        method: 'POST',
        body: JSON.stringify({ refresh_external: true }),
      });
      setNotice('已提交刷新外部资料并重跑任务（本次将跳过缓存重新联网检索）。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setError((err as Error).message || '刷新外部资料并重跑失败');
    } finally {
      setBusy(false);
    }
  }

  const drawingItems: DrawingImageItem[] = useMemo(
    () =>
      (data?.image_keys ?? []).map((key) => ({
        key,
        label: imageTitle(key),
        shortLabel: imageThumbLabel(key),
        kind: key.startsWith('page-') ? 'page' : key.startsWith('att-') ? 'attachment' : 'zoom',
        url: `/api/tasks/${taskId}/dynamic/images/${key}`,
      })),
    [data?.image_keys, taskId],
  );

  if (!data) return <p className="muted detail-loading">正在加载转化详情…</p>;

  const hasImages = data.image_keys.length > 0;
  const hasValidation = Boolean(data.validation);
  const hasSteps = data.steps.length > 0;
  const hasCode = Boolean(data.job_code);
  const codeLines = data.job_code ? data.job_code.split('\n') : [];

  const validationRows = data.validation
    ? data.validation.checks
        .map((c, idx) => {
          const diff = Math.abs(Number(c.measured) - Number(c.expected));
          const tol = Number(c.tolerance);
          const ok = diff <= tol + 1e-9;
          const ratio = tol > 0 ? diff / tol : diff > 0 ? 2 : 0;
          return { c, idx, diff, tol, ok, ratio };
        })
        .sort((a, b) => Number(a.ok) - Number(b.ok))
    : [];
  const valPassCount = validationRows.filter((r) => r.ok).length;
  const valFailCount = validationRows.length - valPassCount;
  const totalTriangles = data.validation
    ? Object.values(data.validation.triangles_by_part).reduce((sum, n) => sum + Number(n || 0), 0)
    : 0;
  const totalElapsedMs = Math.max(
    1,
    data.steps.reduce((sum, s) => sum + (Number(s.elapsed_ms) || 0), 0),
  );

  const canRerunModels = canWrite && data.stage_state !== 'running' && profiles.length > 0;
  const canRerunHint = canWrite && data.stage_state !== 'running';
  const variantSelection = data.reading_spec?.variant_selection;
  const isAutoVariant = variantSelection?.mode === 'auto';
  const autoSelectedPn = (variantSelection?.selected || data.part_number || '').trim();
  const autoCandidates = (variantSelection?.candidates || []).filter(Boolean);
  const autoVariantTitle = [
    variantSelection?.basis ? `依据：${variantSelection.basis}` : '',
    autoCandidates.length > 0 ? `候选：${autoCandidates.join(' / ')}` : '',
  ]
    .filter(Boolean)
    .join('；') || '系列图自动选型';
  const hasUnconfirmedConflicts = data.steps.some((s) => s.kind === 'review_conflicts_unconfirmed');
  const pnDiff = data.review_diff?.part_number_diff ?? null;
  const pnNormalizedDetail =
    pnDiff?.status === 'consistent_normalized'
      ? (pnDiff.normalization?.detail || pnDiff.note || '已归一')
      : null;
  const notReviewableItems = (data.review_diff?.item_diffs ?? []).filter(
    (it) => it.status === 'not_reviewable',
  );
  const l2RenamedItems =
    data.library_mode === 'l2' ? (data.library_refs?.diff?.renamed ?? []) : [];
  const l3InjectedParts =
    data.library_mode === 'l3' ? (data.library_refs?.injected_parts ?? []) : [];
  const hasReviewOrLibraryNotices = Boolean(
    pnNormalizedDetail || notReviewableItems.length > 0 || l2RenamedItems.length > 0 || l3InjectedParts.length > 0,
  );

  return (
    <div className="dynamic-detail">
      {/* 1. 处理条：确认条在上，错误条在下 */}
      {data.pending_question && (
        <section className="confirm-box" aria-label="人工确认">
          <div className="confirm-box-head">
            <div className="confirm-box-title">需要人工确认</div>
            <p className="confirm-budget-hint">本任务仅需确认这一次，提交后系统将自动完成后续步骤</p>
          </div>
          <div className="confirm-question-row">
            <p className="confirm-box-question">{data.pending_question.question}</p>
            <button
              type="button"
              className="secondary btn-sm confirm-copy-btn"
              data-testid="copy-confirm-question"
              onClick={() => void handleCopyKey('question', data.pending_question!.question)}
            >
              {copiedKey === 'question' ? '已复制' : '复制问题'}
            </button>
          </div>
          {data.pending_question.conflicts && data.pending_question.conflicts.length > 0 && (
            <div className="table-scroll" style={{ marginBottom: 10 }}>
              <table className="val-table confirm-conflicts-table">
                <thead>
                  <tr>
                    <th>冲突项</th>
                    <th>建模读数</th>
                    <th>评审读数</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {data.pending_question.conflicts.map((c, idx) => {
                    const modText =
                      c.modeling_value !== undefined && c.modeling_value !== null ? String(c.modeling_value) : '—';
                    const hasRevVal = c.reviewer_value !== undefined && c.reviewer_value !== null;
                    const revText = hasRevVal ? String(c.reviewer_value) : '—';
                    return (
                      <tr key={`${c.id}-${idx}`}>
                        <td>
                          <code className="mono">{c.id}</code> {c.desc || ''}
                        </td>
                        <td className="mono confirm-selectable">{modText}</td>
                        <td className="mono confirm-selectable">
                          <span className="confirm-cell-val">
                            <span>{revText}</span>
                            {hasRevVal && (
                              <button
                                type="button"
                                className="text-button sha-copy-btn"
                                data-testid={`copy-conflict-rev-${idx}`}
                                title="复制评审读数"
                                aria-label={`复制 ${c.id} 评审读数`}
                                onClick={() => void handleCopyKey(`conflict-rev-${idx}`, revText)}
                              >
                                {copiedKey === `conflict-rev-${idx}` ? '已复制' : '复制'}
                              </button>
                            )}
                          </span>
                        </td>
                        <td>{c.note || c.detail || '—'}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {data.pending_question.choices.length > 0 && (
            <div className="confirm-choices-list" role="list" aria-label="快捷选项">
              {data.pending_question.choices.map((choice, idx) => (
                <div
                  key={`${choice}-${idx}`}
                  className={`confirm-choice-row${answer === choice ? ' is-selected' : ''}`}
                  role="listitem"
                >
                  <span
                    className="confirm-choice-text"
                    title={canWrite ? '点击填入下方输入框，也可拖选复制' : '可拖选复制'}
                    onClick={() => {
                      if (!canWrite) return;
                      if (window.getSelection()?.toString()) return;
                      setAnswer(choice);
                    }}
                  >
                    {choice}
                  </span>
                  <div className="confirm-choice-actions">
                    <button
                      type="button"
                      className="secondary btn-sm"
                      data-testid={`confirm-choice-copy-${idx}`}
                      onClick={() => void handleCopyKey(`choice-${idx}`, choice)}
                    >
                      {copiedKey === `choice-${idx}` ? '已复制' : '复制'}
                    </button>
                    {canWrite && (
                      <button
                        type="button"
                        className="btn-sm"
                        data-testid={`confirm-choice-submit-${idx}`}
                        disabled={busy}
                        onClick={() => void submitAnswerText(choice)}
                      >
                        {busy ? '正在提交…' : '按此续跑'}
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
          {canWrite && (
            <form className="confirm-form" onSubmit={submitAnswer}>
              <input
                ref={confirmInputRef}
                value={answer}
                onChange={(e) => setAnswer(e.target.value)}
                placeholder="选择上方选项或输入精确尺寸/型号说明"
                required
                maxLength={2000}
              />
              <button type="submit" className="btn-sm" disabled={busy}>
                {busy ? '正在提交…' : '提交并续跑'}
              </button>
            </form>
          )}
        </section>
      )}

      {data.error_text && (
        <p className="error detail-banner" role="alert">
          {data.error_text}
        </p>
      )}
      {error && (
        <p className="error detail-banner" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="notice detail-banner" role="status">
          {notice}
        </p>
      )}

      {/* 2. 摘要头 + 重跑弹出层 */}
      <div className="detail-hero">
        <div className="detail-hero-info">
          <h3 className="detail-hero-title" title={`${data.part_number || data.filename}${data.title && data.title !== data.part_number ? ` · ${data.title}` : ''}`}>
            {data.part_number || data.filename}
            {data.title && data.title !== data.part_number ? ` · ${data.title}` : ''}
          </h3>
          <div className="detail-meta-row">
            <span>格式 <b>{data.source_kind.toUpperCase()}</b></span>
            <span>
              建模模型 <b>{data.provider_name || '默认'}</b>{' '}
              <code className="mono">{data.model_name || '等待分配'}</code>
              {data.model_family && <span className="detail-family-pill mono">{data.model_family}</span>}
            </span>
            <span>
              评审模型{' '}
              {data.reviewer_model_name || data.reviewer_provider_name ? (
                <>
                  <b>{data.reviewer_provider_name || '默认评审'}</b>{' '}
                  <code className="mono">{data.reviewer_model_name || '待解析'}</code>
                  {data.reviewer_model_family && (
                    <span className="detail-family-pill mono">{data.reviewer_model_family}</span>
                  )}
                </>
              ) : (
                <b className="muted">未指定</b>
              )}
            </span>
            {Number(data.reading_version || 0) > 0 && (
              <span className="detail-read-wrap">
                <span className="detail-read-pill">读图 v{data.reading_version}</span>
                {data.review_diff ? (
                  data.review_diff.status === 'consistent' ? (
                    notReviewableItems.length > 0 ? (
                      <span
                        className="detail-read-pill is-info"
                        data-testid="review-not-reviewable-pill"
                        title="存在公式推算值未经二次盲读（不计入一致项）"
                      >
                        双读通过（含 {notReviewableItems.length} 项未盲读）
                      </span>
                    ) : (
                      <span className="reviewer-badge">双读一致</span>
                    )
                  ) : (
                    <span className="detail-read-pill is-warn">
                      双读存疑 {data.review_diff.conflicts?.length || 1} 项
                      {hasUnconfirmedConflicts ? '（未经人工确认，按建模读数执行）' : ''}
                    </span>
                  )
                ) : (
                  <span className="detail-family-pill">未执行双读</span>
                )}
                {pnNormalizedDetail && (
                  <span
                    className="detail-read-pill is-normalized"
                    data-testid="review-pn-normalized-pill"
                    title={pnNormalizedDetail}
                  >
                    {pnNormalizedDetail}
                  </span>
                )}
              </span>
            )}
            {data.usage && (
              <span className="num">
                Token <b>{data.usage.input_tokens ?? 0}</b>/<b>{data.usage.output_tokens ?? 0}</b>
              </span>
            )}
            <span className="detail-sha-item">
              SHA <code className="mono" title={data.source_sha256}>{data.source_sha256.slice(0, 12)}…</code>
              <button
                type="button"
                className="text-button sha-copy-btn"
                onClick={() => void handleCopySha(data.source_sha256)}
              >
                {copiedSha ? '已复制' : '复制'}
              </button>
            </span>
            {data.user_hint && (
              <span title={data.user_hint}>
                提示 <b>{data.user_hint}</b>
              </span>
            )}
            <LibraryReuseBadge libraryMode={data.library_mode} libraryRefs={data.library_refs} />
            {data.library_entry && (
              <span className="library-reuse-pill is-approved" data-testid="task-in-library-badge">
                已入标准库 #{data.library_entry.id}
              </span>
            )}
            {isAutoVariant && autoSelectedPn && (
              <span className="detail-auto-variant-wrap" title={autoVariantTitle}>
                <span className="detail-auto-variant-badge" data-testid="auto-variant-badge">
                  自动选型 <b>{autoSelectedPn}</b>
                </span>
                {canRerunHint && (
                  <button
                    type="button"
                    className="text-button sha-copy-btn"
                    data-testid="rerun-change-variant-btn"
                    onClick={() => openRerunPopover()}
                  >
                    改选型号重跑
                  </button>
                )}
              </span>
            )}
          </div>
        </div>

        <div className="detail-hero-actions">
          {data.version && (
            <>
              {data.version.files.html && (
                <button type="button" className="btn-sm" onClick={() => onPreview(data.version!)}>
                  预览 3D
                </button>
              )}
              <VersionFiles version={data.version} compact />
            </>
          )}
          {canWrite && data.state === 'published' && (
            <button
              type="button"
              className="btn-sm library-approve-btn"
              data-testid="approve-library-btn"
              onClick={() => setApproveModalOpen(true)}
            >
              {data.library_entry ? '更新标准库' : '审核通过，纳入标准库'}
            </button>
          )}
          {canWrite && data.library_mode === 'l1' && data.stage_state !== 'running' && (
            <button
              type="button"
              className="secondary btn-sm"
              data-testid="force-remodel-btn"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                setError('');
                setNotice('');
                try {
                  await api(`/tasks/${taskId}/dynamic/rerun?bypass_library=1`, {
                    method: 'POST',
                    body: JSON.stringify({}),
                  });
                  setNotice('已提交强制重新建模任务（本次将跳过标准库直接复用）。');
                  const updated = await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`);
                  setData(updated);
                } catch (err) {
                  setError((err as Error).message || '强制重新建模失败');
                } finally {
                  setBusy(false);
                }
              }}
            >
              强制重新建模
            </button>
          )}
          {(canRerunModels || (canRerunHint && (isAutoVariant || rerunOpen))) && (
            <div className="rerun-popover-wrap" ref={rerunPopoverRef}>
              {canRerunModels && (
                <button
                  type="button"
                  className="secondary btn-sm"
                  aria-expanded={rerunOpen}
                  onClick={() => toggleRerunPopover()}
                >
                  换模型重跑 ▾
                </button>
              )}
              {rerunOpen && (
                <div className="rerun-popover" role="dialog" aria-label="换模型重跑">
                  {canRerunModels && (
                    <>
                      <label>
                        建模模型
                        <select value={rerunProfileId} onChange={(e) => setRerunProfileId(e.target.value)} disabled={busy}>
                          <option value="">使用当前默认供应商</option>
                          {enabledProfiles.map((p) => (
                            <option key={p.id} value={String(p.id)}>
                              {p.name}（{p.model_name} · {p.model_family}）{p.is_default ? ' · 默认' : ''}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        评审模型（须与建模不同源）
                        <select
                          aria-label="重跑评审模型"
                          value={rerunReviewerValue}
                          onChange={(e) => setRerunReviewerValue(e.target.value)}
                          disabled={busy}
                        >
                          <option value="">
                            {defaultReviewer
                              ? `跟随默认评审（${defaultReviewer.provider_name} · ${defaultReviewer.model_family}）`
                              : '不使用评审模型（未设默认）'}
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
                    </>
                  )}
                  <label>
                    目标型号提示（可选）
                    <input
                      type="text"
                      data-testid="rerun-user-hint-input"
                      value={rerunUserHint}
                      onChange={(e) => setRerunUserHint(e.target.value)}
                      placeholder="例如：WLU3F0-1811G1190（留空则自动选型）"
                      maxLength={1000}
                      disabled={busy}
                    />
                  </label>
                  {canRerunModels && rerunConflict && (
                    <p className="rerun-error" role="alert">
                      {rerunConflict}
                    </p>
                  )}
                  <button
                    type="button"
                    className="btn-sm"
                    data-testid="rerun-submit-btn"
                    disabled={busy || Boolean(canRerunModels && rerunConflict)}
                    onClick={() => void rerunWithModel()}
                  >
                    {busy ? '正在提交…' : '确认重跑'}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* 2.2 盲读说明与标准库参考摘要 */}
      {hasReviewOrLibraryNotices && (
        <section className="review-meta-card" aria-label="盲读与标准库参考说明" data-testid="review-meta-card">
          {pnNormalizedDetail && pnDiff && (
            <div className="review-meta-row" data-testid="review-pn-normalized-note">
              <span className="review-meta-tag is-normalized">料号归一</span>
              <span>
                建模 <code className="mono">{pnDiff.modeling_value}</code> vs 评审{' '}
                <code className="mono">{pnDiff.reviewer_value}</code>：{pnNormalizedDetail}
              </span>
            </div>
          )}
          {notReviewableItems.length > 0 && (
            <div className="review-meta-block" data-testid="review-not-reviewable-list">
              <div className="review-meta-row">
                <span className="review-meta-tag is-info">公式推算</span>
                <span>
                  以下 {notReviewableItems.length} 项为公式推算值，未经二次盲读（不计入一致项）：
                </span>
              </div>
              <ul className="review-meta-sublist">
                {notReviewableItems.map((it) => {
                  const inputsTxt = it.derived_from?.inputs
                    ? Object.entries(it.derived_from.inputs)
                        .map(([k, v]) => `${k}=${String(v)}`)
                        .join('，')
                    : '';
                  const fallbackReason = it.derived_from?.formula
                    ? `未经二次盲读（公式推算值：${it.derived_from.formula}${inputsTxt ? `，${inputsTxt}` : ''}）`
                    : '未经二次盲读（公式推算值）';
                  const reasonText = it.not_reviewable_reason || it.note || fallbackReason;
                  return (
                    <li key={it.id} data-testid={`review-not-reviewable-item-${it.id}`}>
                      <code className="mono">{it.id}</code> {it.desc || ''}：{reasonText}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {l2RenamedItems.length > 0 && (
            <div className="review-meta-block" data-testid="l2-renamed-list">
              <div className="review-meta-row">
                <span className="review-meta-tag is-l2">改版改名</span>
                <span>以下尺寸项仅 ID 命名变化（数值与公差一致，不计为新增或移除）：</span>
              </div>
              <ul className="review-meta-sublist">
                {l2RenamedItems.map((rn) => (
                  <li key={`${rn.old_id}-${rn.new_id}`} data-testid={`l2-renamed-item-${rn.old_id}`}>
                    {rn.label || `改名：${rn.old_id} → ${rn.new_id}`}
                    {rn.desc ? `（${rn.desc}）` : ''}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {l3InjectedParts.length > 0 && (
            <div className="review-meta-block" data-testid="l3-reference-list">
              <div className="review-meta-row">
                <span className="review-meta-tag is-l3">同系列参考</span>
                <span>
                  已参考同系列已审核内部件（均标 <code className="mono">source=inferred</code>，不含图纸标注尺寸）：
                </span>
              </div>
              <ul className="review-meta-sublist">
                {l3InjectedParts.map((p) => (
                  <li key={p.part_id} data-testid={`l3-injected-part-${p.part_id}`}>
                    <code className="mono">{p.part_id}</code> {p.label || ''}
                    {p.basis ? `（${p.basis}）` : ''}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {/* 2.5 补充资料卡片 */}
      <section className="supplements-card" aria-label="补充资料" data-testid="supplements-card">
        <div className="supplements-card-head">
          <div className="supplements-card-title-row">
            <strong>补充资料</strong>
            <span className="muted num">
              附件 {data.attachments?.length ?? 0}/{MAX_DETAIL_ATTACHMENTS}
            </span>
          </div>
          {canWrite && (
            <div className="supplements-card-actions">
              {!editingNotes && (
                <button
                  type="button"
                  className="secondary btn-sm"
                  data-testid="supplements-edit-notes-btn"
                  disabled={data.stage_state === 'running' || suppBusy}
                  onClick={() => {
                    setNotesDraft(data.user_notes ?? '');
                    setEditingNotes(true);
                    setSuppError('');
                  }}
                >
                  编辑描述
                </button>
              )}
              <button
                type="button"
                className="btn-sm"
                data-testid="supplements-save-rerun-btn"
                disabled={data.stage_state === 'running' || suppBusy}
                onClick={() => void saveAndRerunWithSupplements()}
              >
                {suppBusy ? '正在提交…' : '保存并按新资料重跑'}
              </button>
            </div>
          )}
        </div>

        {canWrite && data.stage_state === 'running' && (
          <p className="supplements-running-notice" data-testid="supplements-running-notice" role="status">
            任务执行中，修改将在下次运行生效，请等待本轮结束
          </p>
        )}

        {suppError && (
          <p className="error detail-banner" data-testid="supplements-error" role="alert">
            {suppError}
          </p>
        )}

        <div className="supplements-notes-block">
          <div className="supplements-sub-label">用户描述</div>
          {editingNotes && canWrite ? (
            <div className="supplements-notes-editor">
              <textarea
                rows={3}
                data-testid="supplements-notes-textarea"
                value={notesDraft}
                onChange={(e) => setNotesDraft(e.target.value)}
                maxLength={MAX_DETAIL_NOTES_LEN}
                placeholder="例如：法兰宽度以 12.5 为准；外被为黑色 PVC；只生成 4 针版……"
                disabled={data.stage_state === 'running' || suppBusy}
              />
              <div className="supplements-notes-editor-foot">
                <span className="draft-char-count num">
                  {notesDraft.length} / {MAX_DETAIL_NOTES_LEN}
                </span>
                <div className="supplements-card-actions">
                  <button
                    type="button"
                    className="secondary btn-sm"
                    disabled={suppBusy}
                    onClick={() => {
                      setEditingNotes(false);
                      setSuppError('');
                    }}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    className="secondary btn-sm"
                    data-testid="supplements-save-notes-btn"
                    disabled={data.stage_state === 'running' || suppBusy}
                    onClick={() => void saveNotesOnly()}
                  >
                    {suppBusy ? '正在保存…' : '保存描述'}
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <p
              className={`supplements-notes-text ${data.user_notes ? '' : 'muted'}`}
              data-testid="supplements-notes-display"
            >
              {data.user_notes || '暂无补充描述'}
            </p>
          )}
        </div>

        <div className="supplements-att-block">
          <div className="supplements-sub-label">补充附件</div>
          {data.attachments && data.attachments.length > 0 ? (
            <ul className="supplements-att-list" data-testid="detail-att-list">
              {data.attachments.map((att) => {
                const contentUrl = `/api/tasks/${taskId}/attachments/${att.id}/content`;
                const isPdf = att.source_kind === 'pdf';
                return (
                  <li key={att.id} className="supplements-att-item" data-testid={`detail-att-item-${att.id}`}>
                    {isPdf ? (
                      <span className="att-pdf-badge">PDF</span>
                    ) : (
                      <img className="att-thumb" src={contentUrl} alt={att.filename} loading="lazy" />
                    )}
                    <div className="supplements-att-info">
                      <div className="supplements-att-name-row">
                        <span className="draft-att-name" title={att.filename}>
                          {att.filename}
                        </span>
                        {att.byte_count != null && (
                          <span className="file-queue-size">{formatBytesCompact(att.byte_count)}</span>
                        )}
                      </div>
                      <div className={`supplements-att-note ${att.note ? '' : 'muted'}`}>
                        {att.note || '无说明'}
                      </div>
                    </div>
                    <div className="supplements-att-actions">
                      <a
                        className="action-chip"
                        href={contentUrl}
                        target="_blank"
                        rel="noreferrer"
                        data-testid={`detail-att-preview-${att.id}`}
                      >
                        预览
                      </a>
                      {canWrite && (
                        <button
                          type="button"
                          className="secondary btn-sm"
                          data-testid={`detail-att-delete-${att.id}`}
                          disabled={data.stage_state === 'running' || suppBusy}
                          onClick={() => void handleDeleteAttachment(att.id)}
                        >
                          删除
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="supplements-notes-text muted">暂无补充附件</p>
          )}

          {canWrite && (
            <div className="supplements-add-att-row">
              <input
                type="text"
                className="draft-att-note-input"
                data-testid="detail-att-new-note"
                value={attNewNote}
                onChange={(e) => setAttNewNote(e.target.value)}
                placeholder="新增附件说明（可选，≤200 字）"
                maxLength={MAX_DETAIL_ATT_NOTE_LEN}
                disabled={
                  data.stage_state === 'running' ||
                  suppBusy ||
                  (data.attachments?.length ?? 0) >= MAX_DETAIL_ATTACHMENTS
                }
              />
              <label
                className={`secondary btn-sm supplements-add-att-btn ${
                  data.stage_state === 'running' ||
                  suppBusy ||
                  (data.attachments?.length ?? 0) >= MAX_DETAIL_ATTACHMENTS
                    ? 'is-disabled'
                    : ''
                }`}
              >
                <span>添加附件</span>
                <input
                  className="sr-only"
                  type="file"
                  data-testid="detail-att-file-input"
                  accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
                  disabled={
                    data.stage_state === 'running' ||
                    suppBusy ||
                    (data.attachments?.length ?? 0) >= MAX_DETAIL_ATTACHMENTS
                  }
                  onChange={(e) => {
                    const picked = e.target.files?.[0] ?? null;
                    e.target.value = '';
                    void handleUploadAttachment(picked);
                  }}
                />
              </label>
            </div>
          )}
        </div>
      </section>

      {/* 2.6 外部资料卡片 */}
      {data.external_research && (
        <section
          ref={extCardRef}
          className="external-research-card"
          aria-label="外部资料"
          data-testid="external-research-card"
        >
          <div className="supplements-card-head">
            <div className="supplements-card-title-row">
              <strong>外部资料</strong>
              <span className="detail-source-badge is-external" data-source-kind="external">
                外部资料
              </span>
              {data.external_research.cached && (
                <span className="ext-meta-pill is-cached" data-testid="ext-cache-hit-badge">
                  命中缓存
                </span>
              )}
              {data.external_research.model_name && (
                <span className="muted mono" style={{ fontSize: '0.82rem' }}>
                  {data.external_research.model_name}
                  {data.external_research.web_search_mode ? ` · ${data.external_research.web_search_mode}` : ''}
                </span>
              )}
              {data.external_research.retrieved_at && (
                <span className="muted num" style={{ fontSize: '0.82rem' }}>
                  检索时间 {data.external_research.retrieved_at.replace('T', ' ').replace('Z', ' UTC')}
                </span>
              )}
            </div>
            {canWrite && (
              <div className="supplements-card-actions">
                <button
                  type="button"
                  className="secondary btn-sm"
                  data-testid="refresh-external-rerun-btn"
                  disabled={data.stage_state === 'running' || busy}
                  onClick={() => void refreshExternalAndRerun()}
                >
                  {busy ? '正在提交…' : '刷新外部资料并重跑'}
                </button>
              </div>
            )}
          </div>

          {data.external_research.status === 'unsupported' || data.external_research.status === 'skipped' ? (
            <p className="muted" style={{ margin: '6px 0 0' }}>
              {data.external_research.reason || '未执行外部检索'}
            </p>
          ) : (
            <>
              <p className="muted" style={{ margin: '6px 0 8px', fontSize: '0.86rem' }}>
                已采纳 {data.external_research.accepted_items?.length ?? 0} 项（均未参与盲读、初期不阻塞发布）
                {' · '}丢弃 {data.external_research.discarded_items?.length ?? 0} 项
                {' · '}与图纸冲突 {data.external_research.conflicts?.length ?? 0} 项
              </p>

              {(data.external_research.accepted_items?.length ?? 0) > 0 && (
                <div className="ext-evidence-list" data-testid="detail-ext-evidence-list">
                  {data.external_research.accepted_items!.map((ev: ExternalResearchEvidenceItem, idx: number) => {
                    const refKey = ev.ext_ref || `ext:${idx + 1}`;
                    const isFocused = focusedExtRef === refKey;
                    const valText =
                      ev.value !== null && ev.value !== undefined
                        ? `${ev.value}${ev.unit ? ` ${ev.unit}` : ''}`
                        : '';
                    return (
                      <article
                        key={refKey}
                        data-testid={`detail-ext-item-${refKey}`}
                        className={`ext-evidence-item ${isFocused ? 'is-focused' : ''}`}
                      >
                        <div className="ext-evidence-head">
                          <code className="mono">{refKey}</code>
                          <strong>{ev.description || ev.field || '外部资料项'}</strong>
                          {valText && <span className="mono">{valText}</span>}
                          {ev.doc_version && <span className="muted mono">{ev.doc_version}</span>}
                        </div>
                        <div className="ext-evidence-source">
                          <span>文档：{ev.doc_title || '公开规格书'}</span>
                          {ev.url &&
                            (safeHttpsUrl(ev.url) ? (
                              <a
                                href={safeHttpsUrl(ev.url)!}
                                target="_blank"
                                rel="noopener noreferrer"
                                data-testid={`detail-ext-link-${refKey}`}
                              >
                                {ev.url}
                              </a>
                            ) : (
                              <span className="mono">{ev.url}</span>
                            ))}
                        </div>
                        {ev.cited_text && (
                          <blockquote className="ext-evidence-quote">{ev.cited_text}</blockquote>
                        )}
                      </article>
                    );
                  })}
                </div>
              )}

              {((data.external_research.discarded_items?.length ?? 0) > 0 ||
                (data.external_research.conflicts?.length ?? 0) > 0) && (
                <details className="ext-discard-details" data-testid="detail-ext-discarded">
                  <summary>
                    查看核验丢弃与冲突明细（丢弃 {data.external_research.discarded_items?.length ?? 0} / 冲突{' '}
                    {data.external_research.conflicts?.length ?? 0}）
                  </summary>
                  <ul className="review-meta-sublist">
                    {(data.external_research.discarded_items || []).map((d, i) => (
                      <li key={`disc-${i}`}>
                        <code className="mono">{d.field || `项#${i + 1}`}</code>：{d.reason || d.reason_code || '核验未通过'}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </section>
      )}

      {/* 3. Sticky 页签栏 */}
      <div className="detail-tabs" role="tablist" aria-label="任务详情分区">
        <button
          type="button"
          role="tab"
          className="detail-tab"
          aria-selected={activeTab === 'images'}
          disabled={!hasImages}
          onClick={() => setActiveTab('images')}
        >
          图纸对照
          <span className="tab-count">{data.image_keys.length}</span>
        </button>
        <button
          type="button"
          role="tab"
          className="detail-tab"
          aria-selected={activeTab === 'validation'}
          disabled={!hasValidation}
          onClick={() => setActiveTab('validation')}
        >
          STEP 校验
          <span className="tab-count">{data.validation ? data.validation.checks.length : 0}</span>
        </button>
        <button
          type="button"
          role="tab"
          className="detail-tab"
          aria-selected={activeTab === 'steps'}
          disabled={!hasSteps}
          onClick={() => setActiveTab('steps')}
        >
          转化轨迹
          <span className="tab-count">{data.steps.length}</span>
        </button>
        <button
          type="button"
          role="tab"
          className="detail-tab"
          aria-selected={activeTab === 'code'}
          disabled={!hasCode}
          onClick={() => setActiveTab('code')}
        >
          CadQuery 源码
          <span className="tab-count">{codeLines.length}</span>
        </button>
      </div>

      {/* 4. 页签内容 */}
      {activeTab === 'images' && (
        hasImages ? (
          <DrawingViewer
            items={drawingItems}
            activeKey={activeImage}
            onSelect={setActiveImage}
            activeHighlight={activeHighlight}
          />
        ) : (
          <p className="empty">暂无图纸或局部放大图像。</p>
        )
      )}

      {activeTab === 'validation' && (
        data.validation ? (
          <div>
            {data.validation.independent_verification && (() => {
              const iv = data.validation.independent_verification;
              const cnt = iv.counts;
              const checkedPct = (iv.auto_checked_rate * 100).toFixed(1);
              const passPct = iv.auto_pass_rate !== null ? `${(iv.auto_pass_rate * 100).toFixed(1)}%` : 'N/A';
              const handleLocateOnDrawing = (it: IndependentVerifyItem) => {
                if (String(it.source || '').trim().toLowerCase() === 'external') {
                  setActiveHighlight(null);
                  setFocusedExtRef(it.ext_ref || 'ext:1');
                  setNotice('该项来自外部资料，无原图坐标框，已定位到上方「外部资料」引用面板');
                  extCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                  return;
                }
                if (String(it.source || '').trim().toLowerCase() === 'user_supplied') {
                  setActiveHighlight(null);
                  const attNo = parseAttachmentRef(it.ref);
                  if (attNo !== null) {
                    const attKey = `att-${attNo}-p1`;
                    const targetKey = data.image_keys.includes(attKey)
                      ? attKey
                      : data.image_keys.find((k) => k.startsWith(`att-${attNo}-`));
                    if (targetKey) {
                      setNotice('');
                      setActiveImage(targetKey);
                      setActiveTab('images');
                      return;
                    }
                  }
                  setNotice('该项来自用户描述，无原图位置');
                  return;
                }
                const pageNum = it.page || 1;
                const pageKey = `page-${pageNum}`;
                if (data.image_keys.includes(pageKey)) {
                  setActiveImage(pageKey);
                }
                const normBox = normalizeBbox(it.bbox);
                if (normBox) {
                  setActiveHighlight({
                    id: it.id,
                    page: pageNum,
                    bbox: normBox,
                    confidence: it.bbox_confidence || 'low_confidence_vision',
                    label: `${it.id} ${it.desc || ''}`.trim().slice(0, 44),
                  });
                } else {
                  setActiveHighlight(null);
                }
                setActiveTab('images');
              };
              return (
                <section className="iv-section" aria-label="平台独立校验">
                  <div className={`validation-summary-bar ${cnt.verified_fail > 0 ? 'is-err' : 'is-ok'}`}>
                    <span className="num">
                      平台独立校验（v{iv.reading_version} · {iv.mode}）：通过 <strong>{cnt.verified_pass}</strong> /
                      未通过 <strong>{cnt.verified_fail}</strong> / 人工确认 <strong>{cnt.manual_required}</strong> /
                      未匹配 <strong>{cnt.unmatched}</strong> / 不适用 <strong>{cnt.not_applicable}</strong>
                    </span>
                    <span className="num mono">
                      自动覆盖 {checkedPct}% · 自动通过率 {passPct}
                    </span>
                  </div>
                  <p className="iv-disclaimer">{iv.disclaimer}</p>
                  <DetailVerifyItemsView
                    reviews={data.item_reviews}
                    items={iv.items}
                    hasImages={hasImages}
                    hasHtml={Boolean(data.version?.files.html)}
                    changedItemIds={
                      data.library_mode === 'l2' ? (data.library_refs?.changed_item_ids ?? []) : undefined
                    }
                    onLocate={handleLocateOnDrawing}
                    onLink3D={(it) =>
                      onPreview(data.version!, {
                        initialCompareOpen: true,
                        initialChecksOpen: true,
                        initialFocusItemId: it.id,
                      })
                    }
                  />
                  <h4 className="val-section-title">建模脚本补充校验（model_extra）</h4>
                </section>
              );
            })()}
            <div className={`validation-summary-bar ${valFailCount > 0 ? 'is-err' : 'is-ok'}`}>
              <span className="num">
                通过 <strong>{valPassCount}</strong> / 超差 <strong>{valFailCount}</strong> · 封闭实体{' '}
                <strong>{data.validation.solids}</strong> · 三角面合计{' '}
                <strong>{totalTriangles.toLocaleString()}</strong>
              </span>
              <span className="mono val-sha" title={data.validation.step_sha256}>
                STEP {data.validation.step_sha256.slice(0, 12)}…
              </span>
            </div>

            <div className="table-scroll">
              <table className="val-table">
                <thead>
                  <tr>
                    <th>校验项目</th>
                    <th className="num-col">目标</th>
                    <th className="num-col">实测</th>
                    <th className="num-col">偏差 / 容差</th>
                    <th>结果</th>
                  </tr>
                </thead>
                <tbody>
                  {validationRows.map(({ c, idx, diff, tol, ok, ratio }) => (
                    <tr key={idx} className={ok ? '' : 'is-fail'}>
                      <td>
                        <strong>{c.label}</strong>
                      </td>
                      <td className="num-col mono">{formatNum(c.expected)}</td>
                      <td className="num-col mono">{formatNum(c.measured)}</td>
                      <td className="num-col mono">
                        <div className="val-diff-cell">
                          <span>
                            {formatNum(diff)} / ±{formatNum(tol)}
                          </span>
                          <span className="val-ratio-track" aria-hidden="true">
                            <span
                              className={`val-ratio-fill ${ok ? 'is-ok' : 'is-err'}`}
                              style={{ width: `${Math.min(100, Math.max(4, Math.round(ratio * 100)))}%` }}
                            />
                          </span>
                        </div>
                      </td>
                      <td>
                        <span className={`status ${ok ? 'published' : 'failed'}`}>
                          {ok ? '通过' : '超差'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {data.validation.notes?.length > 0 && (
              <blockquote className="validation-notes-quote">
                {data.validation.notes.map((n, idx) => (
                  <p key={idx}>{n}</p>
                ))}
              </blockquote>
            )}
          </div>
        ) : (
          <p className="empty">等待生成 STEP 并完成几何回读校验。</p>
        )
      )}

      {activeTab === 'steps' && (
        <div>
          {data.answer_text && (
            <div className="history-confirm-note">
              <strong>历史人工确认：</strong>
              <span>{data.answer_text}</span>
              <span className="muted num">
                （{data.answered_by || '操作员'}
                {data.answered_at ? ` · ${new Date(data.answered_at).toLocaleString()}` : ''}）
              </span>
            </div>
          )}
          {hasSteps ? (
            <ol className="timeline">
              {data.steps.map((step, i) => {
                const pct = Math.max(2, Math.round(((Number(step.elapsed_ms) || 0) / totalElapsedMs) * 100));
                return (
                  <li key={step.index} className={`timeline-item ${stepTone(step.kind)}`}>
                    <span className="muted num timeline-seq">#{String(i + 1).padStart(2, '0')}</span>
                    <span className="tag">{stepLabels[step.kind] || step.kind}</span>
                    <span className="timeline-summary">{step.summary}</span>
                    <span className="timeline-time num">{(step.elapsed_ms / 1000).toFixed(1)}s</span>
                    <span className="timeline-bar-track" aria-hidden="true">
                      <span className="timeline-bar-fill" style={{ width: `${pct}%` }} />
                    </span>
                  </li>
                );
              })}
            </ol>
          ) : (
            <p className="empty">尚无转化步骤记录。</p>
          )}
        </div>
      )}

      {activeTab === 'code' && (
        data.job_code ? (
          <div className="code-panel">
            <div className="code-panel-head">
              <span className="mono">
                job.py · <span className="muted num">{codeLines.length} 行</span>
              </span>
              <button
                type="button"
                className="secondary btn-sm"
                data-testid="copy-job-code"
                onClick={() => void handleCopyCode(data.job_code!)}
              >
                {copiedCode ? '已复制' : '复制源码'}
              </button>
            </div>
            <pre className="code-pre">
              <code className="code-lines">
                {codeLines.map((line, i) => (
                  <span key={i} className="code-line">
                    {line || ' '}
                  </span>
                ))}
              </code>
            </pre>
          </div>
        ) : (
          <p className="empty">尚未生成 CadQuery 建模脚本。</p>
        )
      )}
      {approveModalOpen && (
        <ApproveLibraryModal
          taskId={taskId}
          onClose={() => setApproveModalOpen(false)}
          onApproved={(entry) => {
            setApproveModalOpen(false);
            setNotice(`已审核通过并纳入标准库 #${entry.id}（${entry.part_number}）。`);
            setData((prev) => (prev ? { ...prev, library_entry: entry } : prev));
          }}
        />
      )}
    </div>
  );
}
