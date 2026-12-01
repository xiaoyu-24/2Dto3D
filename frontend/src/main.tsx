import { StrictMode, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, ApiError } from './api';
import { AccessControlPanel } from './AccessControlPanel';
import { ModelConfigPanel, type ModelConfigState, type ModelProfile } from './ModelConfigPanel';
import { ChangePasswordModal, ForcePasswordChangeModal, type AuthUser } from './PasswordModal';
import { PreviewModal } from './PreviewModal';
import { Versions, type Version } from './Versions';
import {
  classifyJob,
  fileExt,
  MAX_FILE_BYTES,
  Workbench,
  type Batch,
  type BatchRef,
  type DeleteTarget,
  type DisplayTaskFile,
  type Progress,
  type StatusBucket,
  type Task,
  type TaskFile,
} from './Workbench';
import './style.css';

type User = AuthUser;
type Project = { id: number; name: string; role: string; view_scope?: 'all' | 'own' };
type Receipt = { task_id: number; reused: boolean; message: string };
type WorkspaceTab = 'workbench' | 'versions' | 'model' | 'access';

const ROLE_TEXT: Record<string, string> = {
  admin: '项目管理员',
  operator: '操作员',
  reader: '只读',
};

const ALLOWED_EXTS = new Set(['pdf', 'png', 'jpg', 'jpeg', 'webp']);
const ALLOWED_MIMES = new Set(['application/pdf', 'image/png', 'image/jpeg', 'image/webp']);
const ACTIVE_BATCH_POLL_LIMIT = 8;

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

function createRequestKey(): string {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === 'function') return c.randomUUID();
  const bytes = new Uint8Array(16);
  if (typeof c?.getRandomValues === 'function') {
    c.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function sha256HexFallback(buffer: ArrayBuffer): string {
  const src = new Uint8Array(buffer);
  const len = src.length;
  const paddedLen = Math.ceil((len + 9) / 64) * 64;
  const data = new Uint8Array(paddedLen);
  data.set(src);
  data[len] = 0x80;
  const view = new DataView(data.buffer);
  view.setUint32(paddedLen - 8, Math.floor(len / 0x20000000), false);
  view.setUint32(paddedLen - 4, (len << 3) >>> 0, false);

  let h0 = 0x6a09e667;
  let h1 = 0xbb67ae85;
  let h2 = 0x3c6ef372;
  let h3 = 0xa54ff53a;
  let h4 = 0x510e527f;
  let h5 = 0x9b05688c;
  let h6 = 0x1f83d9ab;
  let h7 = 0x5be0cd19;
  const w = new Uint32Array(64);

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) w[i] = view.getUint32(offset + i * 4, false);
    for (let i = 16; i < 64; i += 1) {
      const s0 = ((w[i - 15] >>> 7) | (w[i - 15] << 25)) ^ ((w[i - 15] >>> 18) | (w[i - 15] << 14)) ^ (w[i - 15] >>> 3);
      const s1 = ((w[i - 2] >>> 17) | (w[i - 2] << 15)) ^ ((w[i - 2] >>> 19) | (w[i - 2] << 13)) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;
    let f = h5;
    let g = h6;
    let h = h7;
    for (let i = 0; i < 64; i += 1) {
      const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
      const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }
    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
    h5 = (h5 + f) >>> 0;
    h6 = (h6 + g) >>> 0;
    h7 = (h7 + h) >>> 0;
  }
  return [h0, h1, h2, h3, h4, h5, h6, h7].map((n) => n.toString(16).padStart(8, '0')).join('');
}

async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  if (globalThis.crypto?.subtle?.digest) {
    const hash = await globalThis.crypto.subtle.digest('SHA-256', buffer);
    return Array.from(new Uint8Array(hash), (n) => n.toString(16).padStart(2, '0')).join('');
  }
  return sha256HexFallback(buffer);
}

function isSupportedDrawing(file: File): boolean {
  const ext = fileExt(file.name);
  return ALLOWED_EXTS.has(ext) || ALLOWED_MIMES.has(file.type);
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
  return <Workspace user={user} onUserChange={setUser} onLogout={() => setUser(null)} />;
}

function Workspace({
  user,
  onUserChange,
  onLogout,
}: {
  user: User;
  onUserChange: (next: User) => void;
  onLogout: () => void;
}) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsLoaded, setProjectsLoaded] = useState(false);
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
  const [changePwdOpen, setChangePwdOpen] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [modelCfg, setModelCfg] = useState<ModelConfigState | null>(null);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [uploadProfileId, setUploadProfileId] = useState<string>('');

  const [batches, setBatches] = useState<BatchRef[]>([]);
  const [batchesMap, setBatchesMap] = useState<Record<number, Batch>>({});
  const [progressScope, setProgressScope] = useState<'active' | number>('active');
  const [statusFilter, setStatusFilter] = useState<StatusBucket>('all');
  const [searchText, setSearchText] = useState('');
  const [newBatchOpen, setNewBatchOpen] = useState(false);
  const [batchesLoading, setBatchesLoading] = useState(true);

  const [detail, setDetail] = useState<Task | null>(null);
  const [focusConfirmTaskId, setFocusConfirmTaskId] = useState<number | null>(null);
  const [previewVersion, setPreviewVersion] = useState<Version | null>(null);
  const [versionCache, setVersionCache] = useState<Record<number, Version>>({});
  const [isNarrowViewport, setIsNarrowViewport] = useState<boolean>(
    () => typeof window !== 'undefined' && window.innerWidth < 1280,
  );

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
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 1279px)');
    const sync = () => setIsNarrowViewport(mq.matches);
    sync();
    mq.addEventListener('change', sync);
    return () => mq.removeEventListener('change', sync);
  }, []);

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
    window.addEventListener('mousedown', onPointerDown);
    return () => window.removeEventListener('mousedown', onPointerDown);
  }, [accountMenuOpen]);

  const project = projects.find((p) => p.id === projectId);
  const canWrite = Boolean(project && project.role !== 'reader');
  const isAdmin = Boolean(project && project.role === 'admin');
  const viewScope: 'all' | 'own' = project?.role === 'admin' ? 'all' : (project?.view_scope ?? 'all');
  const canManageAccess = Boolean(user.is_admin || projects.some((p) => p.role === 'admin'));

  useEffect(() => {
    if (!isAdmin && activeTab === 'model') {
      setActiveTab('workbench');
    }
  }, [isAdmin, activeTab]);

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

  const reloadProjects = useCallback(() => {
    if (user.must_change_password) return Promise.resolve();
    return api<Project[]>('/projects')
      .then((items) => {
        setProjects(items);
        setProjectsLoaded(true);
        setProjectId((prev) => (prev && items.some((p) => p.id === prev) ? prev : (items[0]?.id || 0)));
      })
      .catch((e) => report(e));
  }, [report, user.must_change_password]);

  useEffect(() => {
    if (user.must_change_password) {
      setBatchesLoading(false);
      return;
    }
    void reloadProjects();
  }, [reloadProjects, user.must_change_password]);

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
    setSearchText('');
    setNewBatchOpen(false);
    setDetail(null);
    setFocusConfirmTaskId(null);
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

  // Lock body scroll while the modal detail drawer is open.
  useEffect(() => {
    if (!detail) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [detail]);

  // Global keyboard shortcuts & layered Esc dismissal.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const inInput =
        Boolean(target) &&
        (target!.tagName === 'INPUT' ||
          target!.tagName === 'TEXTAREA' ||
          target!.tagName === 'SELECT' ||
          target!.isContentEditable);

      if (event.key === 'Escape') {
        if (accountMenuOpen) {
          event.preventDefault();
          setAccountMenuOpen(false);
          return;
        }
        if (mobileNavOpen) {
          event.preventDefault();
          setMobileNavOpen(false);
          return;
        }
        if (previewVersion) return;
        if (pendingDeleteTask) {
          if (!deleteBusy) {
            event.preventDefault();
            setPendingDeleteTask(null);
          }
          return;
        }
        if (detail) {
          event.preventDefault();
          setDetail(null);
        }
        return;
      }

      if (inInput || event.ctrlKey || event.metaKey || event.altKey) return;
      if (previewVersion || pendingDeleteTask) return;

      if (activeTab === 'workbench') {
        if ((event.key === 'n' || event.key === 'N') && canWrite) {
          event.preventDefault();
          setNewBatchOpen((v) => !v);
          return;
        }
        if (event.key === '/') {
          event.preventDefault();
          searchInputRef.current?.focus();
          return;
        }
        if (
          (event.key === 'p' || event.key === 'P') &&
          detail &&
          detailProgress?.version_id &&
          detailProgress.state === 'published'
        ) {
          event.preventDefault();
          void openVersionPreview(detailProgress.version_id);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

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
        body: JSON.stringify({ request_key: createRequestKey() }),
      });
      const receipts: string[] = [];
      const failures: string[] = [];
      for (const file of selected) {
        try {
          if (file.size > MAX_FILE_BYTES) throw new Error('单份图纸不能超过 32 MiB');
          const key = await sha256Hex(await file.arrayBuffer());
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
        setProgressScope(created.id);
        setStatusFilter('all');
        setNewBatchOpen(false);
        setUploadNotice(`已提交 ${receipts.length} 份图纸进入后台转化队列`);
      }
      if (failures.length) setUploadError(failures.join('\n'));
      setSelected([]);
      await refreshBatchesAndDetails(projectId, receipts.length ? created.id : progressScope);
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

  function openTask(taskId: number, keepFocusConfirm = false) {
    if (!keepFocusConfirm) setFocusConfirmTaskId(null);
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

  function selectBatchScope(scope: 'active' | number) {
    setProgressScope(scope);
    setStatusFilter('all');
    if (typeof scope === 'number' && !batchesMap[scope] && projectId) {
      void refreshBatchesAndDetails(projectId, scope).catch((e) => report(e));
    }
  }

  function handleFocusConfirm(taskId: number) {
    setFocusConfirmTaskId(taskId);
    openTask(taskId, true);
  }

  const pageTitles: Record<WorkspaceTab, string> = {
    workbench: '批量工作台',
    versions: '3D 成品库',
    model: '模型供应商',
    access: '用户与权限',
  };

  const pickerDisabled = uploadBusy || batchesLoading || !projectId;
  const hasVisibleFailures = scopedJobs.some((job) => job.stage_state === 'failed');

  const isWorkbenchDesktop = activeTab === 'workbench' && !isNarrowViewport;

  return (
    <div className={`workspace ${railExpanded ? 'is-rail-expanded' : ''} ${isWorkbenchDesktop ? 'is-workbench-desktop' : ''}`}>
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
          {isAdmin && (
            <button
              type="button"
              className={`nav-button ${activeTab === 'model' ? 'active' : ''}`}
              data-tooltip="模型供应商"
              data-testid="nav-model-config"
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
          )}
          {canManageAccess && (
            <button
              type="button"
              className={`nav-button ${activeTab === 'access' ? 'active' : ''}`}
              data-tooltip="用户与权限"
              data-testid="nav-access-control"
              title={railExpanded ? undefined : '用户与权限'}
              aria-label="用户与权限"
              onClick={() => setActiveTab('access')}
            >
              <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <circle cx="6" cy="5.2" r="2.3" stroke="currentColor" strokeWidth="1.4" />
                <path d="M2.2 13c.5-2.2 2-3.4 3.8-3.4s3.3 1.2 3.8 3.4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <circle cx="11.5" cy="5.8" r="1.7" stroke="currentColor" strokeWidth="1.3" />
                <path d="M10.4 9.7c1.6.2 2.9 1.2 3.4 3.1" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
              </svg>
              <span className="nav-label">用户与权限</span>
            </button>
          )}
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
            <button
              type="button"
              className="icon-btn mobile-nav-btn"
              aria-label="打开导航菜单"
              aria-expanded={mobileNavOpen}
              onClick={() => setMobileNavOpen((v) => !v)}
            >
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M2.5 4h11M2.5 8h11M2.5 12h11" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
            </button>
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
                    {p.name} ({ROLE_TEXT[p.role] || p.role})
                  </option>
                ))}
              </select>
            )}
            {project && viewScope === 'own' && activeTab !== 'access' && (
              <span className="scope-chip" data-testid="own-scope-badge" title="您在此项目中仅可查看与操作本人上传的图纸与 3D 成品">
                仅看本人上传
              </span>
            )}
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
                <span className="account-login" title={user.display_name ? `${user.display_name} (${user.login})` : user.login}>
                  {user.display_name || user.login}
                </span>
                <span aria-hidden="true">▾</span>
              </button>
              {accountMenuOpen && (
                <div className="account-menu" role="menu">
                  <div className="account-menu-meta">
                    <span className="mono">{user.login}</span>
                    <span>{ROLE_TEXT[project?.role || ''] || project?.role || '未分配项目'}</span>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    className="account-menu-item"
                    onClick={() => {
                      setAccountMenuOpen(false);
                      setChangePwdOpen(true);
                    }}
                  >
                    修改密码
                  </button>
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

        {mobileNavOpen && (
          <nav className="mobile-nav-drawer" aria-label="移动端主导航">
            <button
              type="button"
              className={`mobile-nav-item ${activeTab === 'workbench' ? 'active' : ''}`}
              onClick={() => {
                setActiveTab('workbench');
                setMobileNavOpen(false);
              }}
            >
              工作台
              {sidebarActiveCount > 0 && <span className="count num">{sidebarActiveCount}</span>}
            </button>
            <button
              type="button"
              className={`mobile-nav-item ${activeTab === 'versions' ? 'active' : ''}`}
              onClick={() => {
                setActiveTab('versions');
                setMobileNavOpen(false);
              }}
            >
              成品库
            </button>
            {isAdmin && (
              <button
                type="button"
                className={`mobile-nav-item ${activeTab === 'model' ? 'active' : ''}`}
                onClick={() => {
                  setActiveTab('model');
                  setMobileNavOpen(false);
                }}
              >
                模型供应商
              </button>
            )}
            {canManageAccess && (
              <button
                type="button"
                className={`mobile-nav-item ${activeTab === 'access' ? 'active' : ''}`}
                onClick={() => {
                  setActiveTab('access');
                  setMobileNavOpen(false);
                }}
              >
                用户与权限
              </button>
            )}
          </nav>
        )}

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

        <main className={`content ${activeTab === 'workbench' ? 'content-workbench' : ''}`}>
          {activeTab === 'access' && canManageAccess ? (
            <AccessControlPanel
              currentUser={user}
              activeProjectId={projectId}
              onProjectsChanged={() => void reloadProjects()}
            />
          ) : projectId === 0 && projectsLoaded && !user.must_change_password ? (
            <div className="card" style={{ margin: 20 }}>
              <h2>尚未分配项目</h2>
              <p className="muted">您当前尚未加入任何项目，请联系系统管理员在「用户与权限」中为您分配项目与访问权限。</p>
            </div>
          ) : activeTab === 'model' && isAdmin ? (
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
                isProjectAdmin={isAdmin}
                currentUserId={user.id}
                viewScope={viewScope}
                onPreview={setPreviewVersion}
                onDeleted={() => {
                  void refreshBatchesAndDetails(projectId, progressScope);
                }}
              />
            )
          ) : (
            <Workbench
              projectId={projectId}
              canWrite={canWrite}
              isAdmin={isAdmin}
              batches={batches}
              batchesMap={batchesMap}
              batchesLoading={batchesLoading}
              progressScope={progressScope}
              statusFilter={statusFilter}
              searchText={searchText}
              newBatchOpen={newBatchOpen}
              scopedFiles={scopedFiles}
              visibleFiles={visibleFiles}
              showingFallbackLatest={showingFallbackLatest}
              summary={summary}
              sidebarActiveCount={sidebarActiveCount}
              hasVisibleFailures={hasVisibleFailures}
              selected={selected}
              isDragging={isDragging}
              uploadBusy={uploadBusy}
              uploadError={uploadError}
              uploadProfileId={uploadProfileId}
              userHint={userHint}
              profiles={isAdmin ? profiles : []}
              modelCfg={modelCfg}
              progressNotice={progressNotice}
              progressError={progressError}
              detail={detail}
              detailRecord={detailRecord}
              detailProgress={detailProgress}
              detailState={detailState}
              focusConfirmTaskId={focusConfirmTaskId}
              versionCache={versionCache}
              previewOpen={Boolean(previewVersion)}
              deleteDialogOpen={Boolean(pendingDeleteTask)}
              pickerDisabled={pickerDisabled}
              dragDepthRef={dragDepthRef}
              searchInputRef={searchInputRef}
              onSelectScope={selectBatchScope}
              onChangeStatusFilter={setStatusFilter}
              onChangeSearchText={setSearchText}
              onToggleNewBatch={() => setNewBatchOpen((v) => !v)}
              onSetNewBatchOpen={setNewBatchOpen}
              onSetDragging={(dragging) => {
                if (!dragging) dragDepthRef.current = 0;
                setIsDragging(dragging);
              }}
              onAddFiles={addFiles}
              onRemoveFile={removeSelectedFile}
              onClearFiles={() => setSelected([])}
              onChangeProfile={setUploadProfileId}
              onChangeHint={setUserHint}
              onSubmitUpload={(e) => void upload(e)}
              onRetryTask={(id) => void retryTask(id)}
              onRetryAllVisibleFailed={() => void retryAllVisibleFailed()}
              onOpenTask={openTask}
              onFocusConfirm={handleFocusConfirm}
              onCloseDetail={() => setDetail(null)}
              onOpenPreview={setPreviewVersion}
              onOpenVersionPreview={(vid) => void openVersionPreview(vid)}
              onRequestDelete={openDeleteTaskDialog}
            />
          )}
        </main>
      </div>

      {uploadNotice && (
        <div className="toast-stack" role="status" aria-live="polite">
          <div className="toast">
            <span className="toast-dot" aria-hidden="true" />
            <span className="toast-text">{uploadNotice}</span>
            <button
              type="button"
              className="btn-sm"
              data-testid="go-progress-btn"
              onClick={() => {
                setProgressScope(lastSubmittedBatchId ?? 'active');
                setStatusFilter('all');
                setActiveTab('workbench');
                setUploadNotice('');
              }}
            >
              定位到批次
            </button>
            <button
              type="button"
              className="icon-btn"
              aria-label="关闭通知"
              onClick={() => setUploadNotice('')}
            >
              ×
            </button>
          </div>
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
      {user.must_change_password && (
        <ForcePasswordChangeModal
          user={user}
          onChanged={(updated) => {
            onUserChange(updated);
            setProgressNotice('初始密码已修改，欢迎使用工作台。');
          }}
          onLogout={onLogout}
        />
      )}
      {changePwdOpen && !user.must_change_password && (
        <ChangePasswordModal
          onClose={() => setChangePwdOpen(false)}
          onSuccess={(updated) => {
            onUserChange(updated);
            setProgressNotice('登录密码已修改。');
          }}
        />
      )}
    </div>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
