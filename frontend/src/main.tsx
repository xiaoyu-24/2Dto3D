import { StrictMode, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, ApiError } from './api';
import { DynamicDetail } from './DynamicDetail';
import { M1Evidence, m1States, m1Source } from './M1Evidence';
import { M2Evidence, m2States } from './M2Evidence';
import { ModelConfigPanel, type ModelConfigState, type ModelProfile } from './ModelConfigPanel';
import { PreviewModal } from './PreviewModal';
import { Versions, formatBatchTime, formatFullTime, type Version } from './Versions';
import './style.css';

type User = { id: number; login: string };
type Project = { id: number; name: string; role: string };
type BatchRef = { id: number; created_at: string };
type Progress = { task_id: number; state: string; stage_state: string; error_text: string | null };
type Product = Progress & { part_number: string; version: string | null; version_id?: number | null };
type TaskFile = Progress & {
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
type Batch = { id: number; created_at?: string | null; files: TaskFile[] };
type DisplayTaskFile = TaskFile & { batch_id: number; batch_created_at: string | null };
type Task = {
  id: number;
  sha256: string;
  state: string;
  workflow: string | null;
  part_number: string | null;
  attempts: number;
  checkpoint: { page_count: number; pages: { number: number; rotation: number; text: string }[] } | null;
};
type Receipt = { task_id: number; reused: boolean; message: string };
type WorkspaceTab = 'workbench' | 'versions' | 'model';
type StatusBucket = 'all' | 'active' | 'published' | 'confirm' | 'failed';
type DeleteTarget = {
  task_id: number;
  label: string;
  part_number: string | null;
  has_version: boolean;
  stage_state: string;
};

const states: Record<string, string> = {
  queued: '等待队列',
  processing: '正在预处理',
  modeling: 'AI 读图建模中',
  failed: '转化失败',
  version_deleted: '成品已删除',
  ...m1States,
  ...m2States,
};

const MAX_FILE_BYTES = 32 * 1024 * 1024;
const ALLOWED_EXTS = new Set(['pdf', 'png', 'jpg', 'jpeg', 'webp']);
const ALLOWED_MIMES = new Set(['application/pdf', 'image/png', 'image/jpeg', 'image/webp']);
const ACTIVE_BATCH_POLL_LIMIT = 8;

function fileExt(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : '';
}

function isSupportedDrawing(file: File): boolean {
  const ext = fileExt(file.name);
  return ALLOWED_EXTS.has(ext) || ALLOWED_MIMES.has(file.type);
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

function classifyJob(job: Progress): 'published' | 'failed' | 'confirm' | 'active' {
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

function isRunningJob(job: Progress): boolean {
  return classifyJob(job) === 'active' && job.state !== 'partial';
}

function fileMatchesFilter(file: TaskFile, filter: StatusBucket): boolean {
  if (filter === 'all') return true;
  const targets: Progress[] = [file, ...file.products];
  return targets.some((item) => classifyJob(item) === filter);
}

function fileNeedsAttention(file: TaskFile): boolean {
  const targets: Progress[] = [file, ...file.products];
  return targets.some((item) => {
    const bucket = classifyJob(item);
    return bucket === 'active' || bucket === 'confirm' || bucket === 'failed';
  });
}

function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<User>('/me')
      .then(setUser)
      .catch((e) => {
        if (!(e instanceof ApiError && e.status === 401)) setError(e.message);
      })
      .finally(() => setLoading(false));
  }, []);

  async function login(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      setUser(await api<User>('/login', { method: 'POST', body: JSON.stringify(Object.fromEntries(form)) }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <main className="loading">正在加载工作台…</main>;
  if (!user) {
    return (
      <main className="login-shell">
        <section className="intro">
          <div className="wordmark">
            2D <span>→</span> 3D
          </div>
          <div>
            <h1>
              机械图纸，
              <br />
              批量转 3D。
            </h1>
            <p className="intro-copy">
              上传 PDF 或图片机械图纸，切换多模态视觉模型自动生成封闭实体 STEP、离线 3D HTML 与独立尺寸验收报告。
            </p>
            <div className="spec-strip">
              <div className="spec-item">
                <strong>封闭实体 STEP</strong>
                <span>标准 CAD 几何，支持二次加工</span>
              </div>
              <div className="spec-item">
                <strong>离线 3D HTML</strong>
                <span>单文件交互看图与部件拆解</span>
              </div>
              <div className="spec-item">
                <strong>尺寸验收报告</strong>
                <span>STEP 独立回读核对尺寸容差</span>
              </div>
            </div>
          </div>
          <small>多模型供应商 · CadQuery · 离线 3D 批量转化工作台</small>
        </section>
        <section className="login-panel">
          <div className="login-card">
            <form onSubmit={login} className="login-form">
              <h2>登录工程账号</h2>
              <p className="muted">登录后上传图纸、跟踪转化进度并查看 3D 成品。</p>
              <label>
                账号
                <input name="login" autoComplete="username" required maxLength={160} placeholder="输入项目账号" />
              </label>
              <label>
                密码
                <input
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  required
                  maxLength={1024}
                  placeholder="输入登录密码"
                />
              </label>
              {error && (
                <p role="alert" className="error" style={{ marginTop: 16, marginBottom: 0 }}>
                  {error}
                </p>
              )}
              <button type="submit" disabled={busy}>
                {busy ? '正在登录…' : '登录工作台'}
              </button>
            </form>
          </div>
        </section>
      </main>
    );
  }
  return <Workspace user={user} onLogout={() => setUser(null)} />;
}

function Workspace({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState(0);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('workbench');
  const [railExpanded, setRailExpanded] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem('ui.railExpanded') === 'true';
    } catch {
      return false;
    }
  });
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [modelCfg, setModelCfg] = useState<ModelConfigState | null>(null);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [uploadProfileId, setUploadProfileId] = useState<string>('');

  const [batches, setBatches] = useState<BatchRef[]>([]);
  const [batchesMap, setBatchesMap] = useState<Record<number, Batch>>({});
  const [progressScope, setProgressScope] = useState<'active' | number>('active');
  const [statusFilter, setStatusFilter] = useState<StatusBucket>('all');
  const [batchesLoading, setBatchesLoading] = useState(true);

  const [detail, setDetail] = useState<Task | null>(null);
  const [previewVersion, setPreviewVersion] = useState<Version | null>(null);
  const [versionCache, setVersionCache] = useState<Record<number, Version>>({});

  const [userHint, setUserHint] = useState('');
  const [selected, setSelected] = useState<File[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [uploadNotice, setUploadNotice] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [lastSubmittedBatchId, setLastSubmittedBatchId] = useState<number | null>(null);

  const [progressNotice, setProgressNotice] = useState('');
  const [progressError, setProgressError] = useState('');
  const [pendingDeleteTask, setPendingDeleteTask] = useState<DeleteTarget | null>(null);
  const [deleteArtifacts, setDeleteArtifacts] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);

  const dragDepthRef = useRef(0);
  const fetchingVersionsRef = useRef<Set<number>>(new Set());
  const accountMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem('ui.railExpanded', String(railExpanded));
    } catch {
      // ignore storage errors
    }
  }, [railExpanded]);

  useEffect(() => {
    if (!accountMenuOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (accountMenuRef.current && !accountMenuRef.current.contains(event.target as Node)) {
        setAccountMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setAccountMenuOpen(false);
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [accountMenuOpen]);

  const project = projects.find((p) => p.id === projectId);
  const canWrite = Boolean(project && project.role !== 'reader');
  const isAdmin = Boolean(project && project.role === 'admin');

  const report = useCallback(
    (e: unknown, target: 'upload' | 'progress' = 'progress') => {
      if (e instanceof ApiError && e.status === 401) {
        onLogout();
        return;
      }
      const msg = (e as Error).message;
      if (target === 'upload') setUploadError(msg);
      else setProgressError(msg);
    },
    [onLogout],
  );

  useEffect(() => {
    api<Project[]>('/projects')
      .then((items) => {
        setProjects(items);
        setProjectId(items[0]?.id || 0);
      })
      .catch((e) => report(e));
  }, [report]);

  const refreshBatchesAndDetails = useCallback(
    async (pid: number, scope: 'active' | number) => {
      const list = await api<BatchRef[]>(`/projects/${pid}/batches`);
      setBatches(list);
      const idsToFetch = new Set<number>(list.slice(0, ACTIVE_BATCH_POLL_LIMIT).map((b) => b.id));
      if (typeof scope === 'number' && list.some((b) => b.id === scope)) {
        idsToFetch.add(scope);
      }
      if (!idsToFetch.size) {
        setBatchesMap({});
        return list;
      }
      const fetched = await Promise.all(
        Array.from(idsToFetch).map((id) =>
          api<Batch>(`/batches/${id}`)
            .then((data) => ({ id, data }))
            .catch(() => null),
        ),
      );
      const nextMap: Record<number, Batch> = {};
      for (const item of fetched) {
        if (item) nextMap[item.id] = item.data;
      }
      setBatchesMap(nextMap);
      return list;
    },
    [],
  );

  useEffect(() => {
    let active = true;
    setBatches([]);
    setBatchesMap({});
    setProgressScope('active');
    setStatusFilter('all');
    setDetail(null);
    setVersionCache({});
    fetchingVersionsRef.current.clear();
    setSelected([]);
    setUploadNotice('');
    setUploadError('');
    setLastSubmittedBatchId(null);
    setProgressNotice('');
    setProgressError('');
    setPendingDeleteTask(null);
    setModelCfg(null);
    setProfiles([]);
    setUploadProfileId('');
    if (!projectId) return;
    setBatchesLoading(true);
    Promise.all([
      api<ModelConfigState>(`/projects/${projectId}/model-config`),
      api<ModelProfile[]>(`/projects/${projectId}/model-profiles`),
    ])
      .then(([cfg, list]) => {
        if (!active) return;
        setModelCfg(cfg);
        setProfiles(list);
      })
      .catch(() => {});

    refreshBatchesAndDetails(projectId, 'active')
      .catch((e) => {
        if (active) report(e);
      })
      .finally(() => {
        if (active) setBatchesLoading(false);
      });
    return () => {
      active = false;
    };
  }, [projectId, refreshBatchesAndDetails, report]);

  useEffect(() => {
    if (!projectId) return;
    const intervalMs = activeTab === 'workbench' ? 2000 : 4000;
    const timer = window.setInterval(() => {
      void refreshBatchesAndDetails(projectId, progressScope).catch((e) => report(e));
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [projectId, activeTab, progressScope, refreshBatchesAndDetails, report]);

  // Keep version artifact cache populated for direct HTML/STEP downloads on progress cards.
  useEffect(() => {
    const versionIds = new Set<number>();
    for (const b of Object.values(batchesMap)) {
      for (const file of b.files) {
        if (file.version_id && file.state === 'published') versionIds.add(file.version_id);
        for (const product of file.products) {
          if (product.version_id && product.state === 'published') versionIds.add(product.version_id);
        }
      }
    }
    const missing = Array.from(versionIds).filter(
      (id) => !versionCache[id] && !fetchingVersionsRef.current.has(id),
    );
    if (!missing.length) return;
    let active = true;
    for (const id of missing) fetchingVersionsRef.current.add(id);
    Promise.all(
      missing.map((id) =>
        api<Version>(`/versions/${id}`)
          .then((v) => ({ id, v }))
          .catch(() => null),
      ),
    ).then((results) => {
      for (const id of missing) fetchingVersionsRef.current.delete(id);
      if (!active) return;
      const updates: Record<number, Version> = {};
      for (const item of results) {
        if (item) updates[item.id] = item.v;
      }
      if (Object.keys(updates).length) {
        setVersionCache((prev) => ({ ...prev, ...updates }));
      }
    });
    return () => {
      active = false;
    };
  }, [batchesMap, versionCache]);

  // Close detail drawer on ESC (only when PreviewModal and delete dialog are NOT open).
  useEffect(() => {
    if (!detail) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !previewVersion && !pendingDeleteTask) {
        event.preventDefault();
        setDetail(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = prevOverflow;
    };
  }, [detail, previewVersion, pendingDeleteTask]);

  useEffect(() => {
    if (!pendingDeleteTask) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !deleteBusy) {
        event.preventDefault();
        setPendingDeleteTask(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [pendingDeleteTask, deleteBusy]);

  // Build recent files flattened in reverse chronological submission order.
  const recentFiles: DisplayTaskFile[] = [];
  for (const ref of batches) {
    const b = batchesMap[ref.id];
    if (!b) continue;
    for (const file of b.files) {
      recentFiles.push({
        ...file,
        batch_id: ref.id,
        batch_created_at: b.created_at || ref.created_at,
      });
    }
  }

  const allRecentJobs = recentFiles.flatMap((file) => [file, ...file.products]);
  const globalActiveCount = allRecentJobs.filter((job) => classifyJob(job) === 'active').length;
  const globalConfirmCount = allRecentJobs.filter((job) => classifyJob(job) === 'confirm').length;
  const globalFailedCount = allRecentJobs.filter((job) => classifyJob(job) === 'failed').length;
  const sidebarActiveCount = globalActiveCount + globalConfirmCount;

  let scopedFiles: DisplayTaskFile[] = [];
  let showingFallbackLatest = false;
  if (progressScope === 'active') {
    const attentionFiles = recentFiles.filter(fileNeedsAttention);
    if (attentionFiles.length > 0) {
      scopedFiles = attentionFiles;
    } else if (batches.length > 0) {
      const latest = batches[0];
      scopedFiles = recentFiles.filter((f) => f.batch_id === latest.id);
      showingFallbackLatest = true;
    }
  } else {
    scopedFiles = recentFiles.filter((f) => f.batch_id === progressScope);
  }

  const scopedJobs = scopedFiles.flatMap((file) => [file, ...file.products]);
  const summary = scopedJobs.reduce(
    (acc, job) => {
      acc.all += 1;
      acc[classifyJob(job)] += 1;
      return acc;
    },
    { all: 0, active: 0, published: 0, confirm: 0, failed: 0 },
  );

  const visibleFiles = scopedFiles.filter((file) => fileMatchesFilter(file, statusFilter));
  const detailRecord = recentFiles.find((f) => f.task_id === detail?.id || f.products.some((p) => p.task_id === detail?.id));
  const detailProgress =
    recentFiles.flatMap((f) => [f, ...f.products]).find((job) => job.task_id === detail?.id) || null;
  const detailState = detailProgress?.state || detail?.state;

  function addFiles(incoming: File[]) {
    if (!incoming.length) return;
    const accepted: File[] = [];
    const rejected: string[] = [];
    for (const file of incoming) {
      if (isSupportedDrawing(file)) accepted.push(file);
      else rejected.push(file.name);
    }
    if (rejected.length) {
      setUploadError(`已忽略不支持的格式：${rejected.join('、')}（仅支持 PDF / PNG / JPG / WEBP）`);
    } else {
      setUploadError('');
    }
    if (accepted.length) {
      setSelected((prev) => {
        const seen = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
        const next = [...prev];
        for (const f of accepted) {
          const key = `${f.name}:${f.size}:${f.lastModified}`;
          if (!seen.has(key)) {
            seen.add(key);
            next.push(f);
          }
        }
        return next;
      });
    }
  }

  function removeSelectedFile(index: number) {
    setSelected((prev) => prev.filter((_, i) => i !== index));
  }

  async function upload(event: React.FormEvent) {
    event.preventDefault();
    if (!selected.length) return;
    setUploadBusy(true);
    setUploadError('');
    setUploadNotice('');
    try {
      const created = await api<{ id: number }>(`/projects/${projectId}/batches`, {
        method: 'POST',
        body: JSON.stringify({ request_key: crypto.randomUUID() }),
      });
      const receipts: string[] = [];
      const failures: string[] = [];
      for (const file of selected) {
        try {
          if (file.size > MAX_FILE_BYTES) throw new Error('单份图纸不能超过 32 MiB');
          const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
          const key = Array.from(new Uint8Array(hash), (n) => n.toString(16).padStart(2, '0')).join('');
          const data = new FormData();
          data.append('client_file_key', key);
          data.append('file', file);
          data.append('workflow', 'dynamic');
          if (userHint.trim()) data.append('user_hint', userHint.trim());
          if (uploadProfileId) data.append('profile_id', uploadProfileId);
          const receipt = await api<Receipt>(`/batches/${created.id}/files`, { method: 'POST', body: data });
          receipts.push(`${file.name}：${receipt.message} · 任务 #${receipt.task_id}`);
        } catch (e) {
          if (e instanceof ApiError && e.status === 401) {
            onLogout();
            return;
          }
          failures.push(`${file.name}：${(e as Error).message}`);
        }
      }
      if (receipts.length) {
        setLastSubmittedBatchId(created.id);
        setUploadNotice(`已提交 ${receipts.length} 份图纸进入后台转化队列：\n${receipts.join('\n')}`);
      }
      if (failures.length) setUploadError(failures.join('\n'));
      setSelected([]);
      await refreshBatchesAndDetails(projectId, 'active');
    } catch (e) {
      report(e, 'upload');
    } finally {
      setUploadBusy(false);
    }
  }

  async function logout() {
    try {
      await api('/logout', { method: 'POST' });
      onLogout();
    } catch (e) {
      report(e);
    }
  }

  function openTask(taskId: number) {
    void api<Task>(`/tasks/${taskId}`)
      .then(setDetail)
      .catch((e) => report(e));
  }

  async function openVersionPreview(versionId: number) {
    const cached = versionCache[versionId];
    if (cached) {
      setPreviewVersion(cached);
      return;
    }
    try {
      const v = await api<Version>(`/versions/${versionId}`);
      setVersionCache((prev) => ({ ...prev, [versionId]: v }));
      setPreviewVersion(v);
    } catch (e) {
      report(e);
    }
  }

  async function retryTask(taskId: number) {
    setProgressError('');
    setProgressNotice('');
    try {
      const result = await api<{ retried: number[] }>(`/tasks/${taskId}/retry`, { method: 'POST' });
      setProgressNotice(
        result.retried.length ? `已重新入队任务 ${result.retried.map((id) => `#${id}`).join('、')}` : '没有待重试的失败项',
      );
      await refreshBatchesAndDetails(projectId, progressScope);
    } catch (e) {
      report(e);
    }
  }

  async function retryAllVisibleFailed() {
    setProgressError('');
    setProgressNotice('');
    const failedBatchIds = Array.from(
      new Set(
        scopedFiles
          .filter((f) => f.stage_state === 'failed' || f.products.some((p) => p.stage_state === 'failed'))
          .map((f) => f.batch_id),
      ),
    );
    if (!failedBatchIds.length) return;
    try {
      const retriedIds: number[] = [];
      for (const bid of failedBatchIds) {
        const res = await api<{ retried: number[] }>(`/batches/${bid}/retry-failed`, { method: 'POST' });
        retriedIds.push(...res.retried);
      }
      setProgressNotice(
        retriedIds.length ? `已重新入队失败任务 ${retriedIds.map((id) => `#${id}`).join('、')}` : '没有待重试的失败项',
      );
      await refreshBatchesAndDetails(projectId, progressScope);
    } catch (e) {
      report(e);
    }
  }

  function openDeleteTaskDialog(target: DeleteTarget) {
    setDeleteArtifacts(false);
    setPendingDeleteTask(target);
  }

  async function confirmDeleteTask() {
    if (!pendingDeleteTask) return;
    const target = pendingDeleteTask;
    setDeleteBusy(true);
    setProgressError('');
    setProgressNotice('');
    try {
      await api(`/tasks/${target.task_id}?delete_artifacts=${deleteArtifacts ? 'true' : 'false'}`, {
        method: 'DELETE',
      });
      if (detail && detail.id === target.task_id) {
        setDetail(null);
      }
      if (deleteArtifacts) {
        setVersionCache({});
      }
      setPendingDeleteTask(null);
      setProgressNotice(
        deleteArtifacts
          ? `已删除任务「${target.label}」及其生成的 3D 模型与数据。`
          : `已移除任务「${target.label}」（已生成的 3D 成品仍保留在成品库）。`,
      );
      const nextList = await refreshBatchesAndDetails(projectId, progressScope);
      if (typeof progressScope === 'number' && !nextList.some((b) => b.id === progressScope)) {
        setProgressScope('active');
      }
    } catch (e) {
      report(e);
      setPendingDeleteTask(null);
    } finally {
      setDeleteBusy(false);
    }
  }

  function statusBadge(job: Progress) {
    return (
      <>
        <span className={`status ${job.state}`}>{states[job.state] || job.state}</span>
        {job.error_text && <small className="error-text">{job.error_text}</small>}
      </>
    );
  }

  const pageTitles: Record<WorkspaceTab, string> = {
    workbench: '批量工作台',
    versions: '3D 成品库',
    model: '模型供应商',
  };

  const pickerDisabled = uploadBusy || batchesLoading || !projectId;
  const hasVisibleFailures = scopedJobs.some((job) => job.stage_state === 'failed');

  function jumpToWorkbenchFilter(bucket: StatusBucket) {
    setActiveTab('workbench');
    setProgressScope('active');
    setStatusFilter(bucket);
  }

  return (
    <div className={`workspace ${railExpanded ? 'is-rail-expanded' : ''}`}>
      <aside className={`rail ${railExpanded ? 'is-expanded' : ''}`}>
        <div className="wordmark" title="2D → 3D 工作台">
          {railExpanded ? (
            <>
              2D <span>→</span> 3D
            </>
          ) : (
            <>
              2<span>→</span>3
            </>
          )}
        </div>
        <nav className="nav-list" aria-label="工作台主导航">
          <button
            type="button"
            className={`nav-button ${activeTab === 'workbench' ? 'active' : ''}`}
            data-tooltip="工作台"
            title={railExpanded ? undefined : '工作台'}
            aria-label="工作台"
            onClick={() => setActiveTab('workbench')}
          >
            <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <rect x="2" y="2.5" width="4.5" height="11" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="8" y="2.5" width="6" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="8" y="8.5" width="6" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
            </svg>
            <span className="nav-label">工作台</span>
            {sidebarActiveCount > 0 && (
              <span className={`rail-badge ${globalConfirmCount > 0 ? 'is-warn' : 'is-info'}`}>
                {sidebarActiveCount}
              </span>
            )}
          </button>
          <button
            type="button"
            className={`nav-button ${activeTab === 'versions' ? 'active' : ''}`}
            data-tooltip="成品库"
            title={railExpanded ? undefined : '成品库'}
            aria-label="成品库"
            onClick={() => setActiveTab('versions')}
          >
            <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <rect x="2" y="2.5" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="9" y="2.5" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="2" y="9.5" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="9" y="9.5" width="5" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
            </svg>
            <span className="nav-label">成品库</span>
          </button>
          <button
            type="button"
            className={`nav-button ${activeTab === 'model' ? 'active' : ''}`}
            data-tooltip="模型供应商"
            title={railExpanded ? undefined : '模型供应商'}
            aria-label="模型供应商"
            onClick={() => setActiveTab('model')}
          >
            <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
              <circle cx="5.5" cy="4.5" r="1.5" fill="currentColor" />
              <circle cx="10.5" cy="8" r="1.5" fill="currentColor" />
              <circle cx="6.5" cy="11.5" r="1.5" fill="currentColor" />
            </svg>
            <span className="nav-label">模型供应商</span>
          </button>
        </nav>

        <div className="rail-footer">
          <button
            type="button"
            className="rail-toggle"
            aria-label={railExpanded ? '收起导航栏' : '展开导航栏'}
            aria-expanded={railExpanded}
            title={railExpanded ? '收起导航栏' : '展开导航栏'}
            onClick={() => setRailExpanded((v) => !v)}
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              {railExpanded ? (
                <path d="M3 3v10M12.5 4.5L9 8l3.5 3.5M6 8h7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              ) : (
                <path d="M3 3v10M9.5 4.5L13 8l-3.5 3.5M6 8h7" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              )}
            </svg>
            <span className="nav-label">收起导航</span>
          </button>
        </div>
      </aside>

      <div className="workspace-main">
        <header className="topbar">
          <div className="topbar-left">
            <h1>{pageTitles[activeTab]}</h1>
            {projects.length > 1 && (
              <select
                aria-label="工作项目"
                className="topbar-project-select"
                value={projectId}
                disabled={uploadBusy}
                onChange={(e) => setProjectId(Number(e.target.value))}
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.role})
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="topbar-counts" aria-label="全局任务状态计数">
            <button
              type="button"
              className={`topbar-count tone-info ${activeTab === 'workbench' && progressScope === 'active' && statusFilter === 'active' ? 'is-active' : ''}`}
              onClick={() => jumpToWorkbenchFilter('active')}
            >
              <span className="count-glyph" aria-hidden="true">●</span>
              <span>进行中</span>
              <strong className="num">{globalActiveCount}</strong>
            </button>
            <button
              type="button"
              className={`topbar-count tone-warn ${activeTab === 'workbench' && progressScope === 'active' && statusFilter === 'confirm' ? 'is-active' : ''}`}
              onClick={() => jumpToWorkbenchFilter('confirm')}
            >
              <span className="count-glyph" aria-hidden="true">▲</span>
              <span>待确认</span>
              <strong className="num">{globalConfirmCount}</strong>
            </button>
            <button
              type="button"
              className={`topbar-count tone-err ${activeTab === 'workbench' && progressScope === 'active' && statusFilter === 'failed' ? 'is-active' : ''}`}
              onClick={() => jumpToWorkbenchFilter('failed')}
            >
              <span className="count-glyph" aria-hidden="true">✕</span>
              <span>失败</span>
              <strong className="num">{globalFailedCount}</strong>
            </button>
          </div>

          <div className="topbar-right">
            <div className="account-dropdown" ref={accountMenuRef}>
              <button
                type="button"
                className="account-trigger"
                aria-expanded={accountMenuOpen}
                aria-haspopup="menu"
                onClick={() => setAccountMenuOpen((v) => !v)}
              >
                <span className="account-login" title={user.login}>
                  {user.login}
                </span>
                <span className="role-chip">{project?.role || '—'}</span>
                <span aria-hidden="true">▾</span>
              </button>
              {accountMenuOpen && (
                <div className="account-menu" role="menu">
                  <div className="account-menu-meta">
                    <span className="mono">{user.login}</span>
                    <span>{project?.role || '—'}</span>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    className="account-menu-item"
                    onClick={() => {
                      setAccountMenuOpen(false);
                      void logout();
                    }}
                  >
                    退出登录
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        {modelCfg && !modelCfg.configured && (
          <div className="global-warn-banner" role="alert">
            <span>当前尚未配置模型供应商，提交后的图纸会在队列中等待模型配置完成。</span>
            {isAdmin && (
              <button type="button" className="btn-sm warn-link-btn" onClick={() => setActiveTab('model')}>
                前往配置
              </button>
            )}
          </div>
        )}

        <main className="content">
          {activeTab === 'model' ? (
            projectId > 0 && (
              <ModelConfigPanel
                projectId={projectId}
                onUpdated={(cfg, list) => {
                  setModelCfg(cfg);
                  setProfiles(list);
                }}
              />
            )
          ) : activeTab === 'versions' ? (
            projectId > 0 && (
              <Versions
                key={projectId}
                projectId={projectId}
                canWrite={canWrite}
                onPreview={setPreviewVersion}
                onDeleted={() => {
                  void refreshBatchesAndDetails(projectId, progressScope);
                }}
              />
            )
          ) : (
            <div className="workbench-temp-stack">
              <section className="card" id="workbench-upload-card">
                <div className="section-title">
                  <div>
                    <h2>批量上传机械图纸</h2>
                    <p className="muted">支持 PDF / PNG / JPG / WEBP，单文件最大 32 MiB · 提交后自动创建转化任务</p>
                  </div>
                  <span className="tag">PDF · 图片</span>
                </div>

                {!canWrite ? (
                  <div className="empty">
                    当前账号为只读权限，不可上传图纸；可在下方或「成品库」查看与下载成品。
                  </div>
                ) : (
                  <form onSubmit={upload}>
                  <label
                    className={`dropzone ${isDragging ? 'is-dragging' : ''} ${pickerDisabled ? 'is-disabled' : ''}`}
                    data-testid="dropzone"
                    onDragEnter={(e) => {
                      e.preventDefault();
                      if (pickerDisabled) return;
                      dragDepthRef.current += 1;
                      setIsDragging(true);
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      if (!pickerDisabled) e.dataTransfer.dropEffect = 'copy';
                    }}
                    onDragLeave={(e) => {
                      e.preventDefault();
                      dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
                      if (dragDepthRef.current === 0) setIsDragging(false);
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      dragDepthRef.current = 0;
                      setIsDragging(false);
                      if (!pickerDisabled) addFiles(Array.from(e.dataTransfer.files || []));
                    }}
                  >
                    <span className="dropzone-icon" aria-hidden="true">
                      <svg width="20" height="20" viewBox="0 0 18 18" fill="none">
                        <path d="M9 12V3M9 3L5.5 6.5M9 3l3.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                        <path d="M3 13.5v1a1 1 0 001 1h10a1 1 0 001-1v-1" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                      </svg>
                    </span>
                    <span className="dropzone-title">
                      {isDragging ? '松开鼠标添加图纸文件' : '拖拽图纸到此处，或点击选择文件'}
                    </span>
                    <span className="dropzone-sub">支持一次多选与多次追加去重 · 提交后后台持续执行</span>
                    <input
                      className="sr-only"
                      type="file"
                      accept="application/pdf,.pdf,image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
                      multiple
                      disabled={pickerDisabled}
                      onChange={(e) => {
                        addFiles(Array.from(e.target.files || []));
                        e.target.value = '';
                      }}
                    />
                  </label>

                  {selected.length > 0 && (
                    <div className="file-queue" data-testid="selected-files">
                      <div className="file-queue-head">
                        <span className="num">已选 {selected.length} 份图纸</span>
                        <button
                          type="button"
                          className="text-button"
                          data-testid="clear-selected-files"
                          disabled={uploadBusy}
                          onClick={() => setSelected([])}
                        >
                          清空
                        </button>
                      </div>
                      <ul className="file-queue-list">
                        {selected.map((file, idx) => {
                          const oversize = file.size > MAX_FILE_BYTES;
                          const ext = (fileExt(file.name) || 'FILE').toUpperCase();
                          return (
                            <li
                              key={`${file.name}:${file.size}:${file.lastModified}`}
                              className={`file-queue-item ${oversize ? 'is-oversize' : ''}`}
                              data-testid="selected-file-item"
                            >
                              <span className="file-ext-badge">{ext}</span>
                              <span className="file-queue-name" title={file.name}>
                                {file.name}
                              </span>
                              <span className="file-queue-size">{formatFileSize(file.size)}</span>
                              {oversize && <span className="file-queue-warn">超限</span>}
                              <button
                                type="button"
                                className="icon-btn"
                                data-testid="remove-selected-file"
                                aria-label={`移除 ${file.name}`}
                                disabled={uploadBusy}
                                onClick={() => removeSelectedFile(idx)}
                              >
                                ×
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    </div>
                  )}

                  <div className="upload-fields-row">
                    <label>
                      本次使用的模型供应商
                      <select
                        value={uploadProfileId}
                        disabled={uploadBusy || batchesLoading}
                        onChange={(e) => setUploadProfileId(e.target.value)}
                      >
                        <option value="">
                          默认激活供应商{modelCfg?.configured ? `（${modelCfg.provider_name || modelCfg.model_name}）` : ''}
                        </option>
                        {profiles
                          .filter((p) => p.enabled)
                          .map((p) => (
                            <option key={p.id} value={String(p.id)}>
                              {p.name}（{p.model_name}）{p.is_default ? ' · 默认' : ''}
                            </option>
                          ))}
                      </select>
                    </label>
                    <label>
                      备注 / 指定型号提示（可选）
                      <input
                        value={userHint}
                        onChange={(e) => setUserHint(e.target.value)}
                        placeholder="例如：多型号图请生成 4 针版；或留空自动识别"
                        maxLength={1000}
                      />
                    </label>
                  </div>

                  <div className="upload-submit-row">
                    <span className="muted num">
                      {selected.length ? `待上传 ${selected.length} 份图纸` : '等待选择文件'}
                    </span>
                    <button
                      type="submit"
                      className="upload-submit"
                      disabled={uploadBusy || batchesLoading || !projectId || !selected.length}
                    >
                      {uploadBusy
                        ? '正在上传并入队…'
                        : selected.length
                          ? `上传 ${selected.length} 份图纸并启动转化`
                          : '上传并启动 3D 转化'}
                    </button>
                  </div>
                </form>
              )}

              {uploadNotice && (
                <div className="upload-receipt-bar" role="status">
                  <div className="upload-receipt-text">{uploadNotice}</div>
                  <button
                    type="button"
                    className="btn-sm"
                    data-testid="go-progress-btn"
                    onClick={() => {
                      setProgressScope(lastSubmittedBatchId ?? 'active');
                      setStatusFilter('all');
                      setActiveTab('workbench');
                      document.getElementById('workbench-progress-card')?.scrollIntoView({ behavior: 'smooth' });
                    }}
                  >
                    查看进度 →
                  </button>
                </div>
              )}
              {uploadError && (
                <p role="alert" className="error" style={{ marginTop: 14, marginBottom: 0 }}>
                  {uploadError}
                </p>
              )}
            </section>

            <section className="card" id="workbench-progress-card">
            <div className="section-title">
              <div>
                <h2>
                  {progressScope === 'active'
                    ? showingFallbackLatest
                      ? '最近一次转化任务'
                      : '当前处理中任务'
                    : `${formatBatchTime(
                        batches.find((b) => b.id === progressScope)?.created_at,
                      )} 提交的任务`}
                </h2>
                <p className="muted num">每 2 秒自动同步状态 · 可按提交时间切换或点击状态卡片筛选</p>
              </div>
              <div className="progress-toolbar">
                <select
                  aria-label="按提交时间筛选记录"
                  className="progress-scope-select"
                  data-testid="progress-scope-select"
                  value={String(progressScope)}
                  onChange={(e) => {
                    const val = e.target.value;
                    setProgressScope(val === 'active' ? 'active' : Number(val));
                    setStatusFilter('all');
                  }}
                >
                  <option value="active">
                    当前处理中{sidebarActiveCount > 0 ? `（${sidebarActiveCount}）` : ''}
                  </option>
                  {batches.map((b, idx) => (
                    <option key={b.id} value={String(b.id)}>
                      {formatBatchTime(b.created_at)} 提交{idx === 0 ? '（最新）' : ''}
                    </option>
                  ))}
                </select>
                {canWrite && (
                  <button
                    type="button"
                    className="secondary btn-sm"
                    disabled={!hasVisibleFailures}
                    onClick={() => void retryAllVisibleFailed()}
                  >
                    只重试失败项
                  </button>
                )}
              </div>
            </div>

            {progressNotice && (
              <p role="status" className="notice">
                {progressNotice}
              </p>
            )}
            {progressError && (
              <p role="alert" className="error">
                {progressError}
              </p>
            )}

            {progressScope === 'active' && showingFallbackLatest && batches[0] && (
              <div className="progress-banner">
                <span>
                  当前没有正在排队或处理中的任务，正为你展示最近一次提交（
                  <strong className="num">{formatBatchTime(batches[0].created_at)}</strong>）的结果。
                </span>
                <button
                  type="button"
                  className="secondary btn-sm"
                  onClick={() => {
                    setActiveTab('workbench');
                    document.getElementById('workbench-upload-card')?.scrollIntoView({ behavior: 'smooth' });
                  }}
                >
                  去上传新图纸 →
                </button>
              </div>
            )}

            <div className="summary-strip" data-testid="batch-summary">
              <button
                type="button"
                className={`summary-tile ${statusFilter === 'all' ? 'is-active' : ''}`}
                onClick={() => setStatusFilter('all')}
              >
                <span>全部任务</span>
                <strong>{summary.all}</strong>
              </button>
              <button
                type="button"
                className={`summary-tile tone-info ${statusFilter === 'active' ? 'is-active' : ''}`}
                onClick={() => setStatusFilter((prev) => (prev === 'active' ? 'all' : 'active'))}
              >
                <span>进行中</span>
                <strong>{summary.active}</strong>
              </button>
              <button
                type="button"
                className={`summary-tile tone-ok ${statusFilter === 'published' ? 'is-active' : ''}`}
                onClick={() => setStatusFilter((prev) => (prev === 'published' ? 'all' : 'published'))}
              >
                <span>已发布</span>
                <strong>{summary.published}</strong>
              </button>
              <button
                type="button"
                className={`summary-tile tone-warn ${statusFilter === 'confirm' ? 'is-active' : ''}`}
                onClick={() => setStatusFilter((prev) => (prev === 'confirm' ? 'all' : 'confirm'))}
              >
                <span>待确认</span>
                <strong>{summary.confirm}</strong>
              </button>
              <button
                type="button"
                className={`summary-tile tone-err ${statusFilter === 'failed' ? 'is-active' : ''}`}
                onClick={() => setStatusFilter((prev) => (prev === 'failed' ? 'all' : 'failed'))}
              >
                <span>失败</span>
                <strong>{summary.failed}</strong>
              </button>
            </div>

            {batchesLoading ? (
              <div className="empty">正在加载处理进度…</div>
            ) : !visibleFiles.length ? (
              <div className="empty">
                {statusFilter !== 'all'
                  ? '当前筛选条件下没有任务，可点击「全部任务」恢复显示。'
                  : '暂无转化任务记录，在上方提交机械图纸即可开始。'}
              </div>
            ) : (
              <div className="task-list">
                {visibleFiles.map((file) => {
                  const cachedVer = file.version_id ? versionCache[file.version_id] : undefined;
                  const running = isRunningJob(file);
                  return (
                    <article
                      className={`task-row ${detail?.id === file.task_id ? 'is-selected' : ''}`}
                      key={file.task_id}
                    >
                      <div className="task-row-head">
                        <div className="task-row-info">
                          <div className="task-title-line">
                            <span className="task-filename" title={file.filename}>
                              {file.filename}
                            </span>
                            {file.part_number && (
                              <span className="part-chip" title={file.part_number}>
                                {file.part_number}
                              </span>
                            )}
                          </div>
                          <div className="task-meta">
                            <span title={formatFullTime(file.batch_created_at)}>
                              {formatBatchTime(file.batch_created_at)} 提交
                            </span>
                            <span>任务 #{file.task_id}</span>
                            <span>{(file.source_kind || 'pdf').toUpperCase()}</span>
                            <code title={file.sha256}>{file.sha256.slice(0, 12)}…</code>
                            {(file.provider_name || file.model_name) && (
                              <span>模型 {file.provider_name || file.model_name}</span>
                            )}
                            {file.version && <span className="mono">{file.version}</span>}
                          </div>
                        </div>

                        <div className="task-row-actions">
                          {statusBadge(file)}
                          {file.version_id && file.state === 'published' && (
                            <>
                              <button
                                type="button"
                                className="secondary btn-sm"
                                onClick={() => void openVersionPreview(file.version_id!)}
                              >
                                预览 3D
                              </button>
                              {cachedVer?.files.html && (
                                <a
                                  className="action-chip"
                                  data-testid="task-download-html"
                                  href={`/api/artifacts/${cachedVer.files.html.id}/download`}
                                  title={cachedVer.files.html.filename}
                                >
                                  HTML
                                </a>
                              )}
                              {cachedVer?.files.step && (
                                <a
                                  className="action-chip"
                                  data-testid="task-download-step"
                                  href={`/api/artifacts/${cachedVer.files.step.id}/download`}
                                  title={cachedVer.files.step.filename}
                                >
                                  STEP
                                </a>
                              )}
                            </>
                          )}
                          <button
                            type="button"
                            className={detail?.id === file.task_id ? 'btn-sm' : 'secondary btn-sm'}
                            onClick={() => openTask(file.task_id)}
                          >
                            查看详情
                          </button>
                          {canWrite && file.stage_state === 'failed' && (
                            <button
                              type="button"
                              className="secondary btn-sm"
                              onClick={() => void retryTask(file.task_id)}
                            >
                              重试此项
                            </button>
                          )}
                          {canWrite && (
                            <button
                              type="button"
                              className="danger-ghost btn-sm"
                              disabled={file.stage_state === 'running'}
                              title={file.stage_state === 'running' ? '正在执行建模步骤，请稍后再删' : '删除任务'}
                              onClick={() =>
                                openDeleteTaskDialog({
                                  task_id: file.task_id,
                                  label: file.filename,
                                  part_number: file.part_number,
                                  has_version: Boolean(file.version_id),
                                  stage_state: file.stage_state,
                                })
                              }
                            >
                              删除
                            </button>
                          )}
                        </div>
                      </div>

                      {file.products.length > 0 && (
                        <div className="sub-products table-scroll">
                          <table aria-label={`${file.filename} 产品`}>
                            <thead>
                              <tr>
                                <th>料号 / 版本</th>
                                <th>产品任务</th>
                                <th>状态</th>
                                <th>操作</th>
                              </tr>
                            </thead>
                            <tbody>
                              {file.products.map((product) => {
                                const pVer = product.version_id ? versionCache[product.version_id] : undefined;
                                return (
                                  <tr key={product.task_id}>
                                    <td>
                                      <strong className="cell-ellipsis mono" title={product.part_number}>
                                        {product.part_number}
                                      </strong>
                                      <small className="num">{product.version || '等待冻结'}</small>
                                    </td>
                                    <td className="num">#{product.task_id}</td>
                                    <td>{statusBadge(product)}</td>
                                    <td>
                                      <div className="m2-actions">
                                        {product.version_id && product.state === 'published' && (
                                          <>
                                            <button
                                              type="button"
                                              className="secondary btn-sm"
                                              onClick={() => void openVersionPreview(product.version_id!)}
                                            >
                                              预览 3D
                                            </button>
                                            {pVer?.files.html && (
                                              <a
                                                className="action-chip"
                                                href={`/api/artifacts/${pVer.files.html.id}/download`}
                                              >
                                                HTML
                                              </a>
                                            )}
                                            {pVer?.files.step && (
                                              <a
                                                className="action-chip"
                                                href={`/api/artifacts/${pVer.files.step.id}/download`}
                                              >
                                                STEP
                                              </a>
                                            )}
                                          </>
                                        )}
                                        <button
                                          type="button"
                                          className="secondary btn-sm"
                                          onClick={() => openTask(product.task_id)}
                                        >
                                          查看产品
                                        </button>
                                        {canWrite && product.stage_state === 'failed' && (
                                          <button
                                            type="button"
                                            className="secondary btn-sm"
                                            onClick={() => void retryTask(product.task_id)}
                                          >
                                            重试此项
                                          </button>
                                        )}
                                        {canWrite && (
                                          <button
                                            type="button"
                                            className="danger-ghost btn-sm"
                                            disabled={product.stage_state === 'running'}
                                            onClick={() =>
                                              openDeleteTaskDialog({
                                                task_id: product.task_id,
                                                label: product.part_number,
                                                part_number: product.part_number,
                                                has_version: Boolean(product.version_id),
                                                stage_state: product.stage_state,
                                              })
                                            }
                                          >
                                            删除
                                          </button>
                                        )}
                                      </div>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      )}

                      {running && <div className="task-progress-bar" aria-hidden="true" />}
                    </article>
                  );
                })}
              </div>
            )}
              </section>
            </div>
          )}
        </main>
      </div>

      {detail && (
        <div
          className="drawer-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) setDetail(null);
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
                <h2 className="num">任务 #{detail.id} 详情</h2>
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
                      openDeleteTaskDialog({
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
                  className="secondary btn-sm"
                  onClick={() => setDetail(null)}
                  aria-label="收起详情抽屉"
                >
                  收起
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
                  onPreview={setPreviewVersion}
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
      )}

      {pendingDeleteTask && canWrite && (
        <div
          className="confirm-dialog-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget && !deleteBusy) setPendingDeleteTask(null);
          }}
        >
          <div
            className="confirm-dialog"
            data-testid="confirm-task-delete-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-task-delete-title"
          >
            <h3 id="confirm-task-delete-title">确认删除任务</h3>
            <p className="muted" style={{ marginBottom: 4 }}>
              即将删除任务 <strong>{pendingDeleteTask.label}</strong>
              {pendingDeleteTask.part_number ? (
                <>
                  （<code className="mono">{pendingDeleteTask.part_number}</code>）
                </>
              ) : null}
              。
            </p>
            <label className={`delete-option-box ${deleteArtifacts ? 'is-danger' : ''}`}>
              <input
                type="checkbox"
                data-testid="delete-artifacts-checkbox"
                checked={deleteArtifacts}
                disabled={deleteBusy}
                onChange={(e) => setDeleteArtifacts(e.target.checked)}
              />
              <span>
                同时删除该任务生成的 3D 模型、STEP、验收报告及无其他引用的数据
                <span className="delete-option-hint">
                  {deleteArtifacts
                    ? '警告：将永久删除该任务生成的 3D 成品及建模过程数据，「3D 成品库」中的对应版本也会同步移除，不可恢复。'
                    : '未勾选时，仅移除处理进度中的任务记录；已生成的 3D 成品仍会保留在「3D 成品库」中。'}
                </span>
              </span>
            </label>
            <div className="confirm-dialog-actions">
              <button
                type="button"
                className="secondary"
                disabled={deleteBusy}
                onClick={() => setPendingDeleteTask(null)}
              >
                取消
              </button>
              <button
                type="button"
                className="danger"
                disabled={deleteBusy}
                onClick={() => void confirmDeleteTask()}
              >
                {deleteBusy ? '正在删除…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}

      {previewVersion && <PreviewModal version={previewVersion} onClose={() => setPreviewVersion(null)} />}
    </div>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
