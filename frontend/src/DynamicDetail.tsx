import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api';
import type { ModelProfile } from './ModelConfigPanel';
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
  part_number: string | null;
  title: string | null;
  profile_id: number | null;
  provider_name: string | null;
  model_protocol: string | null;
  model_name: string | null;
  error_text: string | null;
  pages: { number: number; width: number; height: number; rotation: number; image_key: string }[];
  image_keys: string[];
  steps: StepItem[];
  pending_question: { question: string; page: number; choices: string[]; image_key: string } | null;
  answer_text: string | null;
  answered_by: string | null;
  answered_at: string | null;
  usage: { input_tokens?: number; output_tokens?: number; cache_read_input_tokens?: number } | null;
  validation: {
    solids: number;
    step_sha256: string;
    part_labels: Record<string, string>;
    triangles_by_part: Record<string, number>;
    checks: ValidationCheck[];
    notes: string[];
  } | null;
  job_code: string | null;
  version: Version | null;
};

type DetailTab = 'images' | 'validation' | 'steps' | 'code';

const stepLabels: Record<string, string> = {
  prepared: '预处理',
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

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 8;

function clampZoom(z: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z));
}

function stepTone(kind: string): string {
  if (kind === 'cad_succeeded') return 'is-ok';
  if (kind === 'cad_failed' || kind === 'failed' || kind === 'model_error') return 'is-err';
  if (kind === 'needs_confirmation' || kind === 'truncated_retry' || kind === 'tool_zoom_capped') return 'is-warn';
  return '';
}

function formatNum(value: number): string {
  return Number(value).toFixed(4).replace(/\.?0+$/, '') || '0';
}

function imageTitle(key: string): string {
  return key.startsWith('page-') ? `原图第 ${key.slice(5)} 页` : `局部放大 ${key}`;
}

function imageThumbLabel(key: string): string {
  return key.startsWith('page-') ? `P${key.slice(5)}` : key.replace(/^zoom-/, 'Z');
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

function DrawingViewer({
  taskId,
  imageKeys,
  activeImage,
  onSelectImage,
}: {
  taskId: number;
  imageKeys: string[];
  activeImage: string;
  onSelectImage: (key: string) => void;
}) {
  const canvasRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const dragRef = useRef<{ active: boolean; startX: number; startY: number; origTx: number; origTy: number }>({
    active: false,
    startX: 0,
    startY: 0,
    origTx: 0,
    origTy: 0,
  });
  const [scale, setScale] = useState(1);
  const [tx, setTx] = useState(0);
  const [ty, setTy] = useState(0);
  const [isFitMode, setIsFitMode] = useState(true);
  const [dragging, setDragging] = useState(false);

  const imgSrc = `/api/tasks/${taskId}/dynamic/images/${activeImage}`;

  const fitToWindow = useCallback(() => {
    const box = canvasRef.current;
    const img = imgRef.current;
    if (!box || !img || !img.naturalWidth || !img.naturalHeight) return;
    const cw = box.clientWidth;
    const ch = box.clientHeight;
    if (!cw || !ch) return;
    const nextScale = clampZoom(Math.min((cw - 16) / img.naturalWidth, (ch - 16) / img.naturalHeight));
    const nextTx = (cw - img.naturalWidth * nextScale) / 2;
    const nextTy = (ch - img.naturalHeight * nextScale) / 2;
    setScale(nextScale);
    setTx(nextTx);
    setTy(nextTy);
    setIsFitMode(true);
  }, []);

  const zoomToOne = useCallback((anchorX?: number, anchorY?: number) => {
    const box = canvasRef.current;
    const img = imgRef.current;
    if (!box || !img || !img.naturalWidth || !img.naturalHeight) {
      setScale(1);
      setTx(0);
      setTy(0);
      setIsFitMode(false);
      return;
    }
    const cw = box.clientWidth;
    const ch = box.clientHeight;
    if (anchorX !== undefined && anchorY !== undefined && scale > 0) {
      const ratio = 1 / scale;
      setTx(anchorX - (anchorX - tx) * ratio);
      setTy(anchorY - (anchorY - ty) * ratio);
    } else {
      setTx((cw - img.naturalWidth) / 2);
      setTy((ch - img.naturalHeight) / 2);
    }
    setScale(1);
    setIsFitMode(false);
  }, [scale, tx, ty]);

  const zoomBy = useCallback((factor: number, anchorX?: number, anchorY?: number) => {
    const box = canvasRef.current;
    if (!box) return;
    const rect = box.getBoundingClientRect();
    const mx = anchorX ?? rect.width / 2;
    const my = anchorY ?? rect.height / 2;
    setScale((prev) => {
      const next = clampZoom(prev * factor);
      if (next === prev) return prev;
      const ratio = next / prev;
      setTx((curTx) => mx - (mx - curTx) * ratio);
      setTy((curTy) => my - (my - curTy) * ratio);
      setIsFitMode(false);
      return next;
    });
  }, []);

  useEffect(() => {
    setIsFitMode(true);
  }, [taskId, activeImage]);

  useEffect(() => {
    const el = canvasRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      zoomBy(factor, mx, my);
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [zoomBy]);

  return (
    <div className="drawing-viewer">
      <div className="dv-thumbs" aria-label="图纸页面与局部图">
        {imageKeys.map((key) => (
          <button
            key={key}
            type="button"
            className={`dv-thumb ${activeImage === key ? 'is-active' : ''}`}
            title={imageTitle(key)}
            aria-pressed={activeImage === key}
            onClick={() => onSelectImage(key)}
          >
            <img src={`/api/tasks/${taskId}/dynamic/images/${key}`} alt={imageTitle(key)} loading="lazy" />
            <span className="dv-thumb-label mono">{imageThumbLabel(key)}</span>
          </button>
        ))}
      </div>

      <div className="dv-stage">
        <div className="dv-toolbar">
          <div className="dv-toolbar-group">
            <button type="button" className={`secondary btn-sm ${isFitMode ? 'is-active-tool' : ''}`} onClick={fitToWindow}>
              适应
            </button>
            <button type="button" className={`secondary btn-sm ${!isFitMode && Math.abs(scale - 1) < 0.01 ? 'is-active-tool' : ''}`} onClick={() => zoomToOne()}>
              1:1
            </button>
            <button type="button" className="secondary btn-sm" aria-label="缩小" onClick={() => zoomBy(0.8)}>
              −
            </button>
            <button type="button" className="secondary btn-sm" aria-label="放大" onClick={() => zoomBy(1.25)}>
              +
            </button>
          </div>
          <a className="action-chip" href={imgSrc} target="_blank" rel="noreferrer">
            新标签打开
          </a>
        </div>

        <div
          ref={canvasRef}
          className={`dv-canvas ${dragging ? 'is-dragging' : ''}`}
          onPointerDown={(e) => {
            if (e.button !== 0) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            dragRef.current = {
              active: true,
              startX: e.clientX,
              startY: e.clientY,
              origTx: tx,
              origTy: ty,
            };
            setDragging(true);
          }}
          onPointerMove={(e) => {
            if (!dragRef.current.active) return;
            const dx = e.clientX - dragRef.current.startX;
            const dy = e.clientY - dragRef.current.startY;
            setTx(dragRef.current.origTx + dx);
            setTy(dragRef.current.origTy + dy);
          }}
          onPointerUp={(e) => {
            if (!dragRef.current.active) return;
            dragRef.current.active = false;
            setDragging(false);
            if (e.currentTarget.hasPointerCapture(e.pointerId)) {
              e.currentTarget.releasePointerCapture(e.pointerId);
            }
          }}
          onPointerCancel={() => {
            dragRef.current.active = false;
            setDragging(false);
          }}
          onDoubleClick={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            if (isFitMode) {
              zoomToOne(e.clientX - rect.left, e.clientY - rect.top);
            } else {
              fitToWindow();
            }
          }}
        >
          <img
            ref={imgRef}
            className="dv-img"
            src={imgSrc}
            alt={imageTitle(activeImage)}
            draggable={false}
            onLoad={fitToWindow}
            style={{
              transform: `translate(${tx}px, ${ty}px) scale(${scale})`,
              transformOrigin: '0 0',
            }}
          />
        </div>

        <div className="dv-foot">
          <span className="num mono">{Math.round(scale * 100)}%</span>
          <span>{imageTitle(activeImage)} · 滚轮缩放 / 拖拽平移 / 双击切换</span>
        </div>
      </div>
    </div>
  );
}

export function DynamicDetail({
  taskId,
  canWrite,
  profiles,
  focusConfirm = false,
  onPreview,
}: {
  taskId: number;
  canWrite: boolean;
  profiles: ModelProfile[];
  focusConfirm?: boolean;
  onPreview: (version: Version) => void;
}) {
  const [data, setData] = useState<DynamicDetailData | null>(null);
  const [activeTab, setActiveTab] = useState<DetailTab>('images');
  const [activeImage, setActiveImage] = useState<string>('page-1');
  const [answer, setAnswer] = useState('');
  const [rerunProfileId, setRerunProfileId] = useState<string>('');
  const [rerunOpen, setRerunOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [copiedSha, setCopiedSha] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const initializedTaskRef = useRef<number | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const shaTimerRef = useRef<number | null>(null);
  const confirmInputRef = useRef<HTMLInputElement | null>(null);
  const rerunPopoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setData(null);
    setCopiedCode(false);
    setCopiedSha(false);
    setRerunOpen(false);
    setNotice('');
    setError('');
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

  async function submitAnswer(event: React.FormEvent) {
    event.preventDefault();
    if (!answer.trim()) return;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      await api(`/tasks/${taskId}/dynamic/confirm`, {
        method: 'POST',
        body: JSON.stringify({ answer: answer.trim() }),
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

  async function rerunWithModel() {
    setBusy(true);
    setNotice('');
    setError('');
    try {
      const payload = rerunProfileId ? { profile_id: Number(rerunProfileId) } : {};
      await api(`/tasks/${taskId}/dynamic/rerun`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      setRerunOpen(false);
      setNotice('已切换模型并重新加入转化队列。');
      setData(await api<DynamicDetailData>(`/tasks/${taskId}/dynamic`));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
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

  const canRerun = canWrite && data.stage_state !== 'running' && profiles.length > 0;

  return (
    <div className="dynamic-detail">
      {/* 1. 处理条：确认条在上，错误条在下 */}
      {data.pending_question && (
        <section className="confirm-box" aria-label="人工确认">
          <div className="confirm-box-title">需要人工确认</div>
          <p className="confirm-box-question">{data.pending_question.question}</p>
          {data.pending_question.choices.length > 0 && (
            <div className="m1-regions">
              {data.pending_question.choices.map((choice) => (
                <button
                  key={choice}
                  type="button"
                  className="secondary btn-sm"
                  aria-pressed={answer === choice}
                  onClick={() => setAnswer(choice)}
                >
                  {choice}
                </button>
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
            <span>供应商 <b>{data.provider_name || '默认'}</b></span>
            <span>
              模型 <code className="mono">{data.model_name || '等待分配'}</code>
            </span>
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
          {canRerun && (
            <div className="rerun-popover-wrap" ref={rerunPopoverRef}>
              <button
                type="button"
                className="secondary btn-sm"
                aria-expanded={rerunOpen}
                onClick={() => setRerunOpen((v) => !v)}
              >
                换模型重跑 ▾
              </button>
              {rerunOpen && (
                <div className="rerun-popover" role="dialog" aria-label="换模型重跑">
                  <label>
                    选择模型供应商
                    <select value={rerunProfileId} onChange={(e) => setRerunProfileId(e.target.value)} disabled={busy}>
                      <option value="">使用项目当前默认供应商</option>
                      {profiles
                        .filter((p) => p.enabled)
                        .map((p) => (
                          <option key={p.id} value={String(p.id)}>
                            {p.name}（{p.model_name}）{p.is_default ? ' · 默认' : ''}
                          </option>
                        ))}
                    </select>
                  </label>
                  <button type="button" className="btn-sm" disabled={busy} onClick={() => void rerunWithModel()}>
                    {busy ? '正在提交…' : '确认重跑'}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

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
            taskId={taskId}
            imageKeys={data.image_keys}
            activeImage={activeImage}
            onSelectImage={setActiveImage}
          />
        ) : (
          <p className="empty">暂无图纸或局部放大图像。</p>
        )
      )}

      {activeTab === 'validation' && (
        data.validation ? (
          <div>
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
    </div>
  );
}
