import { StrictMode, useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, ApiError } from './api';
import { AccessControlPanel } from './AccessControlPanel';
import { LibraryPanel } from './LibraryPanel';
import { ModelConfigPanel, type ModelConfigState, type ModelProfile } from './ModelConfigPanel';
import { SystemConfigPanel } from './SystemConfigPanel';
import { ChangePasswordModal, ForcePasswordChangeModal, type AuthUser } from './PasswordModal';
import { PreviewModal } from './PreviewModal';
import type { PreviewOpenOptions } from './reviewLinkage';
import {
  fileExt,
  isImageFile,
  MAX_ATTACHMENTS,
  MAX_FILE_BYTES,
  UploadStudio,
  type DraftAttachment,
  type DraftFile,
} from './UploadStudio';
import { Versions, type Version } from './Versions';
import {
  classifyJob,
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
type Receipt = { task_id: number; reused: boolean; message: string };
type WorkspaceTab = 'workbench' | 'upload' | 'versions' | 'library' | 'model' | 'access' | 'system';

const ROLE_TEXT: Record<string, string> = {
  admin: '管理员',
  operator: '操作员',
  reader: '只读查看员',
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
                <input name="login" autoComplete="username" required maxLength={160} placeholder="输入工程账号" />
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
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('workbench');
  const [workbenchView, setWorkbenchView] = useState<'active' | 'history'>('active');
  const [includeEval, setIncludeEval] = useState(false);
  const [railExpanded, setRailExpanded] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('ui.railExpanded');
      if (saved === 'true') return true;
      if (saved === 'false') return false;
      return typeof window !== 'undefined' && window.innerWidth >= 1360;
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
  const [uploadReviewerValue, setUploadReviewerValue] = useState<string>('');

  const [batches, setBatches] = useState<BatchRef[]>([]);
  const [batchesMap, setBatchesMap] = useState<Record<number, Batch>>({});
  const [progressScope, setProgressScope] = useState<'active' | number>('active');
  const [statusFilter, setStatusFilter] = useState<StatusBucket>('all');
  const [searchText, setSearchText] = useState('');
  const [batchesLoading, setBatchesLoading] = useState(true);

  const [detail, setDetail] = useState<Task | null>(null);
  const [focusConfirmTaskId, setFocusConfirmTaskId] = useState<number | null>(null);
  const [previewVersion, setPreviewVersion] = useState<Version | null>(null);
  const [previewList, setPreviewList] = useState<Version[]>([]);
  const [previewOptions, setPreviewOptions] = useState<PreviewOpenOptions | undefined>(undefined);
  const [versionsRefreshKey, setVersionsRefreshKey] = useState(0);

  function openPreview(version: Version, options?: PreviewOpenOptions, list?: Version[]) {
    setPreviewOptions(options);
    setPreviewList(list && list.length > 0 ? list : [version]);
    setPreviewVersion(version);
  }
  const [versionCache, setVersionCache] = useState<Record<number, Version>>({});
  const [isNarrowViewport, setIsNarrowViewport] = useState<boolean>(
    () => typeof window !== 'undefined' && window.innerWidth < 1024,
  );

  const [commonNotes, setCommonNotes] = useState('');
  const [drafts, setDrafts] = useState<DraftFile[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [uploadNotice, setUploadNotice] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [lastSubmittedBatchId, setLastSubmittedBatchId] = useState<number | null>(null);
  const draftUrlsRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    const urls = draftUrlsRef.current;
    return () => {
      for (const u of urls) URL.revokeObjectURL(u);
      urls.clear();
    };
  }, []);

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
    const mq = window.matchMedia('(max-width: 1023px)');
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

  const role = user.role || (user.is_admin ? 'admin' : 'reader');
  const isAdmin = role === 'admin' || Boolean(user.is_admin);
  const canWrite = role !== 'reader';
  const viewScope: 'all' | 'own' = isAdmin ? 'all' : (user.view_scope ?? 'own');
  const canManageAccess = isAdmin;

  useEffect(() => {
    if (!canWrite && activeTab === 'upload') {
      setActiveTab('workbench');
    }
    if (!isAdmin && activeTab === 'model') {
      setActiveTab('workbench');
    }
    if (!canManageAccess && activeTab === 'access') {
      setActiveTab('workbench');
    }
    if (!isAdmin && activeTab === 'system') {
      setActiveTab('workbench');
    }
  }, [canWrite, isAdmin, canManageAccess, activeTab]);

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

  const refreshBatchesAndDetails = useCallback(
    async (scope: 'active' | number, showEval: boolean) => {
      const list = await api<BatchRef[]>(`/batches?include_eval=${showEval ? 'true' : 'false'}`);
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
    if (workbenchView === 'history' && progressScope === 'active' && batches.length > 0) {
      const firstId = batches[0].id;
      setProgressScope(firstId);
      if (!batchesMap[firstId] && !user.must_change_password) {
        void refreshBatchesAndDetails(firstId, includeEval).catch((e) => report(e));
      }
    }
  }, [
    workbenchView,
    progressScope,
    batches,
    batchesMap,
    includeEval,
    user.must_change_password,
    refreshBatchesAndDetails,
    report,
  ]);

  useEffect(() => {
    let active = true;
    setBatches([]);
    setBatchesMap({});
    setWorkbenchView('active');
    setProgressScope('active');
    setStatusFilter('all');
    setSearchText('');
    setDetail(null);
    setFocusConfirmTaskId(null);
    setVersionCache({});
    fetchingVersionsRef.current.clear();
    setDrafts((prev) => {
      for (const d of prev) {
        if (d.previewUrl) {
          URL.revokeObjectURL(d.previewUrl);
          draftUrlsRef.current.delete(d.previewUrl);
        }
        for (const att of d.attachments) {
          if (att.previewUrl) {
            URL.revokeObjectURL(att.previewUrl);
            draftUrlsRef.current.delete(att.previewUrl);
          }
        }
      }
      return [];
    });
    setCommonNotes('');
    setUploadNotice('');
    setUploadError('');
    setLastSubmittedBatchId(null);
    setProgressNotice('');
    setProgressError('');
    setPendingDeleteTask(null);
    setModelCfg(null);
    setProfiles([]);
    setUploadProfileId('');
    setUploadReviewerValue('');
    if (user.must_change_password) {
      setBatchesLoading(false);
      return;
    }
    setBatchesLoading(true);
    Promise.all([
      api<ModelConfigState>('/model-config'),
      api<ModelProfile[]>('/model-profiles'),
    ])
      .then(([cfg, list]) => {
        if (!active) return;
        setModelCfg(cfg);
        setProfiles(list);
      })
      .catch(() => {});

    return () => {
      active = false;
    };
  }, [user.id, user.must_change_password]);

  useEffect(() => {
    if (user.must_change_password) {
      setBatchesLoading(false);
      return;
    }
    let active = true;
    setBatchesLoading(true);
    refreshBatchesAndDetails('active', includeEval)
      .then((list) => {
        if (!active) return;
        setProgressScope((prev) => (typeof prev === 'number' && !list.some((b) => b.id === prev) ? 'active' : prev));
      })
      .catch((e) => {
        if (active) report(e);
      })
      .finally(() => {
        if (active) setBatchesLoading(false);
      });
    return () => {
      active = false;
    };
  }, [user.id, user.must_change_password, includeEval, refreshBatchesAndDetails, report]);

  useEffect(() => {
    if (user.must_change_password) return;
    const intervalMs = activeTab === 'workbench' ? 2000 : 4000;
    const timer = window.setInterval(() => {
      void refreshBatchesAndDetails(progressScope, includeEval).catch((e) => report(e));
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [user.must_change_password, activeTab, progressScope, includeEval, refreshBatchesAndDetails, report]);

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
          setActiveTab('upload');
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
        is_eval: Boolean(b.is_eval ?? ref.is_eval),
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

  function revokeAttachmentUrls(attachments: DraftAttachment[]) {
    for (const att of attachments) {
      if (att.previewUrl) {
        URL.revokeObjectURL(att.previewUrl);
        draftUrlsRef.current.delete(att.previewUrl);
      }
    }
  }

  function revokeDraftUrls(draft: DraftFile) {
    if (draft.previewUrl) {
      URL.revokeObjectURL(draft.previewUrl);
      draftUrlsRef.current.delete(draft.previewUrl);
    }
    revokeAttachmentUrls(draft.attachments);
  }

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
      setDrafts((prev) => {
        const seen = new Set(prev.map((d) => `${d.file.name}:${d.file.size}:${d.file.lastModified}`));
        const next = [...prev];
        for (const f of accepted) {
          const key = `${f.name}:${f.size}:${f.lastModified}`;
          if (!seen.has(key)) {
            seen.add(key);
            let previewUrl: string | undefined;
            if (isImageFile(f)) {
              previewUrl = URL.createObjectURL(f);
              draftUrlsRef.current.add(previewUrl);
            }
            next.push({
              file: f,
              targetModel: '',
              notes: '',
              attachments: [],
              previewUrl,
            });
          }
        }
        return next;
      });
    }
  }

  function removeSelectedFile(index: number) {
    setDrafts((prev) => {
      const target = prev[index];
      if (target) revokeDraftUrls(target);
      return prev.filter((_, i) => i !== index);
    });
  }

  function clearDrafts() {
    setDrafts((prev) => {
      for (const d of prev) revokeDraftUrls(d);
      return [];
    });
  }

  function updateDraft(index: number, patch: Partial<Pick<DraftFile, 'targetModel' | 'notes'>>) {
    setDrafts((prev) => prev.map((d, i) => (i === index ? { ...d, ...patch, uploadError: undefined } : d)));
  }

  function addDraftAttachments(index: number, incoming: File[]) {
    if (!incoming.length) return;
    setDrafts((prev) =>
      prev.map((draft, i) => {
        if (i !== index) return draft;
        const errors: string[] = [];
        const nextAtts = [...draft.attachments];
        for (const file of incoming) {
          if (!isSupportedDrawing(file)) {
            errors.push(`不支持的附件格式：${file.name}（仅支持 PDF / PNG / JPG / WEBP）`);
            continue;
          }
          if (file.size > MAX_FILE_BYTES) {
            errors.push(`附件超过 32 MiB 上限：${file.name}`);
            continue;
          }
          if (nextAtts.length >= MAX_ATTACHMENTS) {
            errors.push(`单份图纸最多上传 ${MAX_ATTACHMENTS} 个补充附件（已忽略多余文件）`);
            break;
          }
          let previewUrl: string | undefined;
          if (isImageFile(file)) {
            previewUrl = URL.createObjectURL(file);
            draftUrlsRef.current.add(previewUrl);
          }
          nextAtts.push({ file, note: '', previewUrl });
        }
        return {
          ...draft,
          attachments: nextAtts,
          attachmentError: errors.join('；'),
          uploadError: undefined,
        };
      }),
    );
  }

  function updateDraftAttachmentNote(index: number, attIndex: number, note: string) {
    setDrafts((prev) =>
      prev.map((draft, i) =>
        i === index
          ? {
              ...draft,
              attachments: draft.attachments.map((att, ai) => (ai === attIndex ? { ...att, note } : att)),
              uploadError: undefined,
            }
          : draft,
      ),
    );
  }

  function removeDraftAttachment(index: number, attIndex: number) {
    setDrafts((prev) =>
      prev.map((draft, i) => {
        if (i !== index) return draft;
        const target = draft.attachments[attIndex];
        if (target) revokeAttachmentUrls([target]);
        return {
          ...draft,
          attachments: draft.attachments.filter((_, ai) => ai !== attIndex),
          attachmentError: '',
          uploadError: undefined,
        };
      }),
    );
  }

  function applyCommonNotes(mode: 'all' | 'empty') {
    const value = commonNotes.trim();
    if (!value) return;
    setDrafts((prev) =>
      prev.map((d) => {
        if (mode === 'empty' && d.notes.trim()) return d;
        return { ...d, notes: value, uploadError: undefined };
      }),
    );
  }

  async function upload(event: React.FormEvent) {
    event.preventDefault();
    if (!drafts.length) return;
    setUploadBusy(true);
    setUploadError('');
    setUploadNotice('');
    try {
      const created = await api<{ id: number }>('/batches', {
        method: 'POST',
        body: JSON.stringify({ request_key: createRequestKey(), is_eval: false }),
      });
      const receipts: Receipt[] = [];
      const failures: string[] = [];
      const remainingDrafts: DraftFile[] = [];
      for (const draft of drafts) {
        const file = draft.file;
        try {
          if (file.size > MAX_FILE_BYTES) throw new Error('单份图纸不能超过 32 MiB');
          const key = await sha256Hex(await file.arrayBuffer());
          const data = new FormData();
          data.append('client_file_key', key);
          data.append('file', file);
          data.append('workflow', 'dynamic');
          if (draft.targetModel.trim()) data.append('user_hint', draft.targetModel.trim());
          if (draft.notes.trim()) data.append('user_notes', draft.notes.trim());
          if (draft.attachments.length > 0) {
            for (const att of draft.attachments) {
              data.append('attachments', att.file);
            }
            data.append(
              'attachment_notes',
              JSON.stringify(draft.attachments.map((att) => att.note.trim())),
            );
          }
          if (uploadProfileId) data.append('profile_id', uploadProfileId);
          if (uploadReviewerValue === 'none') data.append('disable_reviewer', 'true');
          else if (uploadReviewerValue) data.append('reviewer_profile_id', uploadReviewerValue);
          const receipt = await api<Receipt>(`/batches/${created.id}/files`, { method: 'POST', body: data });
          receipts.push(receipt);
          revokeDraftUrls(draft);
        } catch (e) {
          if (e instanceof ApiError && e.status === 401) {
            onLogout();
            return;
          }
          const msg = (e as Error).message;
          failures.push(`${file.name}：${msg}`);
          remainingDrafts.push({ ...draft, uploadError: msg });
        }
      }
      setDrafts(remainingDrafts);
      if (failures.length) setUploadError(failures.join('\n'));
      await refreshBatchesAndDetails(receipts.length ? created.id : progressScope, includeEval);
      if (receipts.length) {
        setLastSubmittedBatchId(created.id);
        setStatusFilter('all');
        if (remainingDrafts.length === 0) {
          const hasFreshQueued = receipts.some((r) => !r.reused);
          if (hasFreshQueued) {
            setWorkbenchView('active');
            setProgressScope('active');
          } else {
            setWorkbenchView('history');
            setProgressScope(created.id);
          }
          setActiveTab('workbench');
          setUploadNotice(`已提交 ${receipts.length} 份图纸进入后台转化队列`);
        } else {
          setUploadNotice(`已提交 ${receipts.length} 份，另有 ${remainingDrafts.length} 份失败已保留在配置清单中`);
        }
      }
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
      setPreviewOptions(undefined);
      setPreviewVersion(cached);
      return;
    }
    try {
      const v = await api<Version>(`/versions/${versionId}`);
      setVersionCache((prev) => ({ ...prev, [versionId]: v }));
      setPreviewOptions(undefined);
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
      await refreshBatchesAndDetails(progressScope, includeEval);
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
      await refreshBatchesAndDetails(progressScope, includeEval);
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
      const nextList = await refreshBatchesAndDetails(progressScope, includeEval);
      if (typeof progressScope === 'number' && !nextList.some((b) => b.id === progressScope)) {
        if (workbenchView === 'history' && nextList.length > 0) {
          setProgressScope(nextList[0].id);
        } else {
          setWorkbenchView('active');
          setProgressScope('active');
        }
      }
    } catch (e) {
      report(e);
      setPendingDeleteTask(null);
    } finally {
      setDeleteBusy(false);
    }
  }

  function selectViewMode(mode: 'active' | 'history') {
    setWorkbenchView(mode);
    setStatusFilter('all');
    if (mode === 'active') {
      setProgressScope('active');
    } else if (progressScope === 'active' && batches.length > 0) {
      const targetId = batches[0].id;
      setProgressScope(targetId);
      if (!batchesMap[targetId] && !user.must_change_password) {
        void refreshBatchesAndDetails(targetId, includeEval).catch((e) => report(e));
      }
    }
  }

  function selectBatchScope(scope: 'active' | number) {
    setProgressScope(scope);
    setWorkbenchView(scope === 'active' ? 'active' : 'history');
    setStatusFilter('all');
    if (typeof scope === 'number' && !batchesMap[scope] && !user.must_change_password) {
      void refreshBatchesAndDetails(scope, includeEval).catch((e) => report(e));
    }
  }

  function handleFocusConfirm(taskId: number) {
    setFocusConfirmTaskId(taskId);
    openTask(taskId, true);
  }

  const pageTitles: Record<WorkspaceTab, string> = {
    workbench: '任务与批次',
    upload: '上传转化',
    versions: '3D 成品库',
    library: '标准库',
    model: '模型供应商',
    access: '用户与权限',
    system: '系统配置',
  };

  const pickerDisabled = uploadBusy || batchesLoading;
  const hasVisibleFailures = scopedJobs.some((job) => job.stage_state === 'failed');

  const isDesktopPane =
    (activeTab === 'workbench' || (activeTab === 'upload' && drafts.length > 0)) && !isNarrowViewport;

  return (
    <div className={`workspace ${railExpanded ? 'is-rail-expanded' : ''} ${isDesktopPane ? 'is-workbench-desktop' : ''}`}>
      <aside className={`rail ${railExpanded ? 'is-expanded' : ''}`}>
        <div className="wordmark" title="2D → 3D 平台">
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
            data-testid="nav-workbench"
            data-tooltip="任务与批次"
            title={railExpanded ? undefined : '任务与批次'}
            aria-label="任务与批次"
            onClick={() => setActiveTab('workbench')}
          >
            <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <rect x="2" y="2.5" width="4.5" height="11" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="8" y="2.5" width="6" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
              <rect x="8" y="8.5" width="6" height="5" rx="1" stroke="currentColor" strokeWidth="1.4" />
            </svg>
            <span className="nav-label">任务与批次</span>
            {sidebarActiveCount > 0 && (
              <span className={`rail-badge ${globalConfirmCount > 0 ? 'is-warn' : 'is-info'}`}>
                {sidebarActiveCount}
              </span>
            )}
          </button>
          {canWrite && (
            <button
              type="button"
              className={`nav-button ${activeTab === 'upload' ? 'active' : ''}`}
              data-testid="nav-upload"
              data-tooltip="上传转化"
              title={railExpanded ? undefined : '上传转化'}
              aria-label="上传转化"
              onClick={() => setActiveTab('upload')}
            >
              <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M8 10.5V3M8 3L5 6M8 3l3 3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                <path d="M2.5 11.5v1a1 1 0 001 1h9a1 1 0 001-1v-1" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              <span className="nav-label">上传转化</span>
              {drafts.length > 0 && (
                <span className="rail-badge is-draft" title={`${drafts.length} 份待提交草稿`}>
                  {drafts.length}
                </span>
              )}
            </button>
          )}
          <button
            type="button"
            className={`nav-button ${activeTab === 'versions' ? 'active' : ''}`}
            data-testid="nav-versions"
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
            className={`nav-button ${activeTab === 'library' ? 'active' : ''}`}
            data-testid="nav-library"
            data-tooltip="标准库"
            title={railExpanded ? undefined : '标准库'}
            aria-label="标准库"
            onClick={() => setActiveTab('library')}
          >
            <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path d="M3 2.5h10a1 1 0 011 1v9a1 1 0 01-1 1H3a1 1 0 01-1-1v-9a1 1 0 011-1z" stroke="currentColor" strokeWidth="1.4" />
              <path d="M5.5 8l1.7 1.7L10.8 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span className="nav-label">标准库</span>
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
          {isAdmin && (
            <button
              type="button"
              className={`nav-button ${activeTab === 'system' ? 'active' : ''}`}
              data-tooltip="系统配置"
              data-testid="nav-system-config"
              title={railExpanded ? undefined : '系统配置'}
              aria-label="系统配置"
              onClick={() => setActiveTab('system')}
            >
              <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <circle cx="8" cy="8" r="2.2" stroke="currentColor" strokeWidth="1.4" />
                <path
                  d="M8 1.8v1.5M8 12.7v1.5M1.8 8h1.5M12.7 8h1.5M3.6 3.6l1.1 1.1M11.3 11.3l1.1 1.1M12.4 3.6l-1.1 1.1M4.7 11.3l-1.1 1.1"
                  stroke="currentColor"
                  strokeWidth="1.4"
                  strokeLinecap="round"
                />
              </svg>
              <span className="nav-label">系统配置</span>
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
            {viewScope === 'own' && activeTab !== 'access' && (
              <span className="scope-chip" data-testid="own-scope-badge" title="您在此系统中仅可查看与操作本人上传的图纸与 3D 成品">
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
                    <span>{ROLE_TEXT[role] || role}</span>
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
              任务与批次
              {sidebarActiveCount > 0 && <span className="count num">{sidebarActiveCount}</span>}
            </button>
            {canWrite && (
              <button
                type="button"
                className={`mobile-nav-item ${activeTab === 'upload' ? 'active' : ''}`}
                onClick={() => {
                  setActiveTab('upload');
                  setMobileNavOpen(false);
                }}
              >
                上传转化
                {drafts.length > 0 && <span className="count num">{drafts.length}</span>}
              </button>
            )}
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
            <button
              type="button"
              className={`mobile-nav-item ${activeTab === 'library' ? 'active' : ''}`}
              onClick={() => {
                setActiveTab('library');
                setMobileNavOpen(false);
              }}
            >
              标准库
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
            {isAdmin && (
              <button
                type="button"
                className={`mobile-nav-item ${activeTab === 'system' ? 'active' : ''}`}
                onClick={() => {
                  setActiveTab('system');
                  setMobileNavOpen(false);
                }}
              >
                系统配置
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

        <main
          className={`content ${
            activeTab === 'workbench' || activeTab === 'upload' ? 'content-workbench' : ''
          }`}
        >
          {activeTab === 'system' && isAdmin ? (
            <SystemConfigPanel />
          ) : activeTab === 'access' && canManageAccess ? (
            <AccessControlPanel
              currentUser={user}
              onUsersChanged={() => {
                void api<User>('/me').then(onUserChange).catch(() => {});
              }}
            />
          ) : activeTab === 'model' && isAdmin ? (
            <ModelConfigPanel
              onUpdated={(cfg, list) => {
                setModelCfg(cfg);
                setProfiles(list);
              }}
            />
          ) : activeTab === 'library' ? (
            <LibraryPanel
              canWrite={canWrite}
              onOpenTask={(tid) => {
                setActiveTab('workbench');
                openTask(tid);
              }}
            />
          ) : activeTab === 'versions' ? (
            <Versions
              canWrite={canWrite}
              isAdmin={isAdmin}
              currentUserId={user.id}
              viewScope={viewScope}
              refreshKey={versionsRefreshKey}
              onReview={(v, list) => openPreview(v, { initialCompareOpen: true, initialChecksOpen: true }, list)}
              onPreview={(v, list) => openPreview(v, undefined, list)}
              onOpenTask={(tid) => {
                setActiveTab('workbench');
                openTask(tid);
              }}
              onDeleted={() => {
                void refreshBatchesAndDetails(progressScope, includeEval);
              }}
            />
          ) : activeTab === 'upload' && canWrite ? (
            <UploadStudio
              canWrite={canWrite}
              isAdmin={isAdmin}
              pickerDisabled={pickerDisabled}
              isDragging={isDragging}
              drafts={drafts}
              uploadBusy={uploadBusy}
              batchesLoading={batchesLoading}
              profiles={isAdmin ? profiles : []}
              modelCfg={modelCfg}
              uploadProfileId={uploadProfileId}
              uploadReviewerValue={uploadReviewerValue}
              commonNotes={commonNotes}
              uploadError={uploadError}
              dragDepthRef={dragDepthRef}
              onSetDragging={(dragging) => {
                if (!dragging) dragDepthRef.current = 0;
                setIsDragging(dragging);
              }}
              onAddFiles={addFiles}
              onRemoveFile={removeSelectedFile}
              onClearFiles={clearDrafts}
              onUpdateDraft={updateDraft}
              onAddDraftAttachments={addDraftAttachments}
              onUpdateDraftAttachmentNote={updateDraftAttachmentNote}
              onRemoveDraftAttachment={removeDraftAttachment}
              onChangeCommonNotes={setCommonNotes}
              onApplyCommonNotes={applyCommonNotes}
              onChangeProfile={setUploadProfileId}
              onChangeReviewer={setUploadReviewerValue}
              onSubmit={(e) => void upload(e)}
            />
          ) : (
            <Workbench
              canWrite={canWrite}
              batches={batches}
              batchesMap={batchesMap}
              batchesLoading={batchesLoading}
              viewMode={workbenchView}
              progressScope={progressScope}
              includeEval={includeEval}
              statusFilter={statusFilter}
              searchText={searchText}
              scopedFiles={scopedFiles}
              visibleFiles={visibleFiles}
              showingFallbackLatest={showingFallbackLatest}
              summary={summary}
              sidebarActiveCount={sidebarActiveCount}
              globalConfirmCount={globalConfirmCount}
              hasVisibleFailures={hasVisibleFailures}
              isDragging={isDragging}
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
              onSelectViewMode={selectViewMode}
              onSelectScope={selectBatchScope}
              onChangeIncludeEval={setIncludeEval}
              onChangeStatusFilter={setStatusFilter}
              onChangeSearchText={setSearchText}
              onGoToUpload={() => setActiveTab('upload')}
              onDropFilesToUpload={(files) => {
                addFiles(files);
                setActiveTab('upload');
              }}
              onSetDragging={(dragging) => {
                if (!dragging) dragDepthRef.current = 0;
                setIsDragging(dragging);
              }}
              onRetryTask={(id) => void retryTask(id)}
              onRetryAllVisibleFailed={() => void retryAllVisibleFailed()}
              onOpenTask={openTask}
              onFocusConfirm={handleFocusConfirm}
              onCloseDetail={() => setDetail(null)}
              onOpenPreview={openPreview}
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
                if (lastSubmittedBatchId) {
                  setWorkbenchView('history');
                  setProgressScope(lastSubmittedBatchId);
                } else {
                  setWorkbenchView('active');
                  setProgressScope('active');
                }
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

      {previewVersion && (
        <PreviewModal
          key={`${previewVersion.id}-${previewVersion.version}-${previewVersion.geometry_revision}`}
          version={previewVersion}
          canWrite={canWrite}
          isAdmin={isAdmin}
          profiles={isAdmin ? profiles : []}
          defaultReviewer={modelCfg?.default_reviewer ?? null}
          defaultModelFamily={modelCfg?.model_family ?? null}
          versionList={previewList}
          onSelectVersion={(nextVer) => setPreviewVersion(nextVer)}
          onOpenTaskDetail={(tid) => {
            setPreviewVersion(null);
            setPreviewList([]);
            setPreviewOptions(undefined);
            setActiveTab('workbench');
            openTask(tid);
          }}
          onVersionMutated={() => {
            setVersionsRefreshKey((k) => k + 1);
            void refreshBatchesAndDetails(progressScope, includeEval);
          }}
          initialCompareOpen={previewOptions?.initialCompareOpen}
          initialChecksOpen={previewOptions?.initialChecksOpen}
          initialFocusItemId={previewOptions?.initialFocusItemId}
          onClose={() => {
            setPreviewVersion(null);
            setPreviewList([]);
            setPreviewOptions(undefined);
          }}
        />
      )}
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
