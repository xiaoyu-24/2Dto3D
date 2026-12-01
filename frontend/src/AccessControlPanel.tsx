import { useCallback, useEffect, useState } from 'react';
import { api } from './api';
import type { AuthUser } from './PasswordModal';

type ProjectRole = 'admin' | 'operator' | 'reader';
type ViewScope = 'all' | 'own';

type UserProjectBadge = {
  project_id: number;
  project_name: string;
  role: ProjectRole;
  view_scope: ViewScope;
};

type AdminUserItem = {
  id: number;
  login: string;
  display_name: string;
  is_admin: boolean;
  is_active: boolean;
  must_change_password: boolean;
  created_at: string | null;
  projects: UserProjectBadge[];
};

type ManagedProject = {
  id: number;
  name: string;
  member_count: number;
  my_role: ProjectRole | null;
  my_view_scope: ViewScope | null;
};

type ProjectMemberItem = {
  user_id: number;
  login: string;
  display_name: string;
  is_admin: boolean;
  is_active: boolean;
  role: ProjectRole;
  view_scope: ViewScope;
};

type CandidateUser = {
  user_id: number;
  login: string;
  display_name: string;
  is_admin: boolean;
};

type ProjectMembersResponse = {
  project: { id: number; name: string };
  members: ProjectMemberItem[];
  candidates: CandidateUser[];
};

const ROLE_LABELS: Record<ProjectRole, string> = {
  admin: '项目管理员',
  operator: '操作员',
  reader: '只读查看员',
};

const SCOPE_LABELS: Record<ViewScope, string> = {
  all: '查看全部模型',
  own: '仅看自己上传',
};

export function AccessControlPanel({
  currentUser,
  activeProjectId,
  onProjectsChanged,
}: {
  currentUser: AuthUser;
  activeProjectId: number;
  onProjectsChanged: () => void;
}) {
  const isSysAdmin = Boolean(currentUser.is_admin);
  const [subTab, setSubTab] = useState<'users' | 'projects'>(isSysAdmin ? 'users' : 'projects');
  const [users, setUsers] = useState<AdminUserItem[]>([]);
  const [managedProjects, setManagedProjects] = useState<ManagedProject[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number>(activeProjectId);
  const [membersData, setMembersData] = useState<ProjectMembersResponse | null>(null);

  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  // Create user modal state (auto-assigns to active/default project)
  const [createUserOpen, setCreateUserOpen] = useState(false);
  const [newLogin, setNewLogin] = useState('');
  const [newDisplayName, setNewDisplayName] = useState('');
  const [newIsAdmin, setNewIsAdmin] = useState(false);
  const [assignRole, setAssignRole] = useState<ProjectRole>('operator');
  const [assignScope, setAssignScope] = useState<ViewScope>('own');
  const [modalError, setModalError] = useState('');

  // Create / rename project
  const [createProjectOpen, setCreateProjectOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [renameText, setRenameText] = useState('');

  // Add member form
  const [addUserId, setAddUserId] = useState('');
  const [addRole, setAddRole] = useState<ProjectRole>('operator');
  const [addScope, setAddScope] = useState<ViewScope>('own');

  const defaultProjectId = activeProjectId || managedProjects[0]?.id || 0;

  const loadManagedProjects = useCallback(async () => {
    const list = await api<ManagedProject[]>('/admin/projects');
    setManagedProjects(list);
    setSelectedProjectId((prev) => {
      if (prev && list.some((p) => p.id === prev)) return prev;
      if (activeProjectId && list.some((p) => p.id === activeProjectId)) return activeProjectId;
      return list[0]?.id ?? 0;
    });
  }, [activeProjectId]);

  const loadUsers = useCallback(async () => {
    if (!isSysAdmin) return;
    setUsers(await api<AdminUserItem[]>('/admin/users'));
  }, [isSysAdmin]);

  const loadMembers = useCallback(async (pid: number) => {
    if (!pid) {
      setMembersData(null);
      return;
    }
    const res = await api<ProjectMembersResponse>(`/projects/${pid}/members`);
    setMembersData(res);
    setRenameText(res.project.name);
    setAddUserId((prev) =>
      res.candidates.some((c) => String(c.user_id) === prev)
        ? prev
        : (res.candidates[0] ? String(res.candidates[0].user_id) : ''),
    );
  }, []);

  useEffect(() => {
    setError('');
    void Promise.all([loadManagedProjects(), loadUsers()]).catch((err) => setError((err as Error).message));
  }, [loadManagedProjects, loadUsers]);

  useEffect(() => {
    if (selectedProjectId > 0) {
      void loadMembers(selectedProjectId).catch((err) => setError((err as Error).message));
    }
  }, [selectedProjectId, loadMembers]);

  useEffect(() => {
    if (!createUserOpen && !createProjectOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault();
        setCreateUserOpen(false);
        setCreateProjectOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [createUserOpen, createProjectOpen, busy]);

  function openCreateUserModal() {
    setNewLogin('');
    setNewDisplayName('');
    setNewIsAdmin(false);
    setAssignRole('operator');
    setAssignScope('own');
    setModalError('');
    setCreateUserOpen(true);
  }

  function openCreateProjectModal() {
    setNewProjectName('');
    setModalError('');
    setCreateProjectOpen(true);
  }

  async function handleCreateUser(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setModalError('');
    setError('');
    setNotice('');
    try {
      const memberships = defaultProjectId
        ? [
            {
              project_id: defaultProjectId,
              role: assignRole,
              view_scope: assignRole === 'admin' ? 'all' : assignScope,
            },
          ]
        : [];
      const created = await api<{ login: string; initial_password: string }>('/admin/users', {
        method: 'POST',
        body: JSON.stringify({
          login: newLogin.trim(),
          display_name: newDisplayName.trim() || null,
          is_admin: newIsAdmin,
          memberships,
        }),
      });
      setCreateUserOpen(false);
      setNotice(`已创建用户「${created.login}」，初始密码为 ${created.initial_password}（首次登录须修改）。`);
      await Promise.all([loadUsers(), loadManagedProjects()]);
      if (selectedProjectId > 0) await loadMembers(selectedProjectId);
    } catch (err) {
      setModalError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleActive(u: AdminUserItem) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/admin/users/${u.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ is_active: !u.is_active }),
      });
      setNotice(u.is_active ? `已停用账号「${u.login}」并清除其登录会话。` : `已重新启用账号「${u.login}」。`);
      await loadUsers();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleSysAdmin(u: AdminUserItem) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/admin/users/${u.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ is_admin: !u.is_admin }),
      });
      setNotice(u.is_admin ? `已撤销「${u.login}」的系统管理员身份。` : `已授予「${u.login}」系统管理员身份。`);
      await loadUsers();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleResetPassword(u: AdminUserItem) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api<{ initial_password: string }>(`/admin/users/${u.id}/reset-password`, {
        method: 'POST',
      });
      setNotice(`已将「${u.login}」密码重置为 ${res.initial_password}，该用户下次登录须重新修改密码。`);
      await loadUsers();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateProject(event: React.FormEvent) {
    event.preventDefault();
    if (!newProjectName.trim()) return;
    setBusy(true);
    setModalError('');
    setError('');
    setNotice('');
    try {
      const created = await api<{ id: number; name: string }>('/projects', {
        method: 'POST',
        body: JSON.stringify({ name: newProjectName.trim() }),
      });
      setCreateProjectOpen(false);
      setNewProjectName('');
      setNotice(`已新建项目「${created.name}」。`);
      await loadManagedProjects();
      setSelectedProjectId(created.id);
      onProjectsChanged();
    } catch (err) {
      setModalError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRenameProject(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedProjectId || !renameText.trim()) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/projects/${selectedProjectId}`, {
        method: 'PATCH',
        body: JSON.stringify({ name: renameText.trim() }),
      });
      setNotice('项目名称已更新。');
      await Promise.all([loadManagedProjects(), loadMembers(selectedProjectId)]);
      onProjectsChanged();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleAddMember(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedProjectId || !addUserId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/projects/${selectedProjectId}/members/${Number(addUserId)}`, {
        method: 'PUT',
        body: JSON.stringify({
          role: addRole,
          view_scope: addRole === 'admin' ? 'all' : addScope,
        }),
      });
      setNotice('已添加项目成员并生效权限。');
      await Promise.all([loadMembers(selectedProjectId), loadManagedProjects(), loadUsers()]);
      onProjectsChanged();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleUpdateMember(member: ProjectMemberItem, nextRole: ProjectRole, nextScope: ViewScope) {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/projects/${selectedProjectId}/members/${member.user_id}`, {
        method: 'PUT',
        body: JSON.stringify({
          role: nextRole,
          view_scope: nextRole === 'admin' ? 'all' : nextScope,
        }),
      });
      setNotice(`已更新「${member.login}」的项目权限。`);
      await Promise.all([loadMembers(selectedProjectId), loadUsers()]);
      onProjectsChanged();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRemoveMember(member: ProjectMemberItem) {
    if (!selectedProjectId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/projects/${selectedProjectId}/members/${member.user_id}`, { method: 'DELETE' });
      setNotice(`已将「${member.login}」移出本项目。`);
      await Promise.all([loadMembers(selectedProjectId), loadManagedProjects(), loadUsers()]);
      onProjectsChanged();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="access-panel" data-testid="access-control-panel">
      <div className="access-tabs" role="tablist" aria-label="权限管理模块">
        {isSysAdmin && (
          <button
            type="button"
            role="tab"
            aria-selected={subTab === 'users'}
            className={`access-tab ${subTab === 'users' ? 'is-active' : ''}`}
            onClick={() => setSubTab('users')}
          >
            用户管理（{users.length}）
          </button>
        )}
        <button
          type="button"
          role="tab"
          aria-selected={subTab === 'projects'}
          className={`access-tab ${subTab === 'projects' ? 'is-active' : ''}`}
          onClick={() => setSubTab('projects')}
        >
          项目与成员权限（{managedProjects.length}）
        </button>
      </div>

      {notice && (
        <p className="notice" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {subTab === 'users' && isSysAdmin && (
        <div className="card">
          <div className="access-card-head">
            <div>
              <h2>全部用户（{users.length}）</h2>
              <p className="muted" style={{ margin: '4px 0 0' }}>
                新增用户默认初始密码为 <code className="mono">888888</code>，首次登录系统时强制修改。
              </p>
            </div>
            <button
              type="button"
              data-testid="open-create-user-modal"
              disabled={busy}
              onClick={openCreateUserModal}
            >
              + 新增用户
            </button>
          </div>
          <div className="table-scroll">
            <table className="versions-table access-table">
              <thead>
                <tr>
                  <th>账号 / 姓名</th>
                  <th>系统身份</th>
                  <th>状态</th>
                  <th>已分配项目与权限</th>
                  <th className="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => {
                  const isSelf = u.id === currentUser.id;
                  return (
                    <tr key={u.id}>
                      <td>
                        <strong className="mono">{u.login}</strong>
                        {u.display_name && <div className="task-part-sub">{u.display_name}</div>}
                      </td>
                      <td>
                        <span className={`access-pill ${u.is_admin ? 'is-brand' : ''}`}>
                          {u.is_admin ? '系统管理员' : '普通用户'}
                        </span>
                      </td>
                      <td>
                        <div className="access-status-group">
                          <span className={`status ${u.is_active ? 'published' : 'failed'}`}>
                            {u.is_active ? '启用中' : '已停用'}
                          </span>
                          {u.must_change_password && <span className="access-pill is-warn">待改初始密码</span>}
                        </div>
                      </td>
                      <td>
                        {u.projects.length ? (
                          <div className="access-proj-tags">
                            {u.projects.map((p) => (
                              <span key={p.project_id} className="access-proj-tag">
                                {p.project_name} · {ROLE_LABELS[p.role]} · {SCOPE_LABELS[p.view_scope]}
                              </span>
                            ))}
                          </div>
                        ) : (
                          <span className="muted">未加入项目</span>
                        )}
                      </td>
                      <td className="col-actions">
                        <div className="access-row-actions">
                          <button
                            type="button"
                            className="secondary btn-sm"
                            disabled={busy || isSelf}
                            onClick={() => void handleToggleSysAdmin(u)}
                          >
                            {u.is_admin ? '撤销系统管理' : '设为系统管理'}
                          </button>
                          <button
                            type="button"
                            className="secondary btn-sm"
                            disabled={busy || isSelf}
                            onClick={() => void handleResetPassword(u)}
                          >
                            重置密码
                          </button>
                          <button
                            type="button"
                            className={`btn-sm ${u.is_active ? 'secondary' : ''}`}
                            disabled={busy || isSelf}
                            onClick={() => void handleToggleActive(u)}
                          >
                            {u.is_active ? '停用' : '启用'}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {subTab === 'projects' && (
        <div className="card">
          <div className="access-proj-header">
            <div className="access-proj-picker">
              <label>
                管理项目
                <select
                  value={selectedProjectId || ''}
                  onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                >
                  {managedProjects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}（{p.member_count} 人）
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="access-proj-header-actions">
              {selectedProjectId > 0 && (
                <form className="access-rename-form" onSubmit={handleRenameProject}>
                  <input
                    maxLength={160}
                    value={renameText}
                    onChange={(e) => setRenameText(e.target.value)}
                    aria-label="项目名称"
                  />
                  <button type="submit" className="secondary btn-sm" disabled={busy}>
                    保存名称
                  </button>
                </form>
              )}
              {isSysAdmin && (
                <button
                  type="button"
                  className="btn-sm"
                  data-testid="open-create-project-modal"
                  disabled={busy}
                  onClick={openCreateProjectModal}
                >
                  + 新建项目
                </button>
              )}
            </div>
          </div>

          {membersData && (
            <>
              <form className="access-add-member" onSubmit={handleAddMember} data-testid="add-member-form">
                <select
                  value={addUserId}
                  disabled={!membersData.candidates.length || busy}
                  onChange={(e) => setAddUserId(e.target.value)}
                  aria-label="选择要添加的用户"
                >
                  {membersData.candidates.length === 0 ? (
                    <option value="">所有启用用户均已加入该项目</option>
                  ) : (
                    membersData.candidates.map((c) => (
                      <option key={c.user_id} value={String(c.user_id)}>
                        {c.login}
                        {c.display_name ? `（${c.display_name}）` : ''}
                      </option>
                    ))
                  )}
                </select>
                <select
                  value={addRole}
                  disabled={!membersData.candidates.length || busy}
                  onChange={(e) => {
                    const next = e.target.value as ProjectRole;
                    setAddRole(next);
                    if (next === 'admin' || next === 'reader') setAddScope('all');
                  }}
                  aria-label="新成员角色"
                >
                  <option value="operator">操作员</option>
                  <option value="reader">只读查看员</option>
                  <option value="admin">项目管理员</option>
                </select>
                <select
                  value={addRole === 'admin' ? 'all' : addScope}
                  disabled={!membersData.candidates.length || busy || addRole === 'admin'}
                  onChange={(e) => setAddScope(e.target.value as ViewScope)}
                  aria-label="新成员查看范围"
                >
                  <option value="own">仅看自己上传</option>
                  <option value="all">查看全部模型</option>
                </select>
                <button type="submit" className="btn-sm" disabled={!membersData.candidates.length || !addUserId || busy}>
                  + 添加成员
                </button>
              </form>

              <div className="table-scroll">
                <table className="versions-table access-table">
                  <thead>
                    <tr>
                      <th>成员账号</th>
                      <th>操作角色</th>
                      <th>模型查看范围</th>
                      <th className="col-actions">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {membersData.members.map((m) => (
                      <tr key={m.user_id}>
                        <td>
                          <strong className="mono">{m.login}</strong>
                          {m.display_name && <span className="muted" style={{ marginLeft: 8 }}>{m.display_name}</span>}
                          {!m.is_active && <span className="access-pill is-warn" style={{ marginLeft: 8 }}>已停用</span>}
                        </td>
                        <td>
                          <select
                            aria-label={`${m.login} 操作角色`}
                            value={m.role}
                            disabled={busy}
                            onChange={(e) => {
                              const nextRole = e.target.value as ProjectRole;
                              const nextScope: ViewScope = nextRole === 'admin' ? 'all' : m.view_scope;
                              void handleUpdateMember(m, nextRole, nextScope);
                            }}
                          >
                            <option value="admin">项目管理员</option>
                            <option value="operator">操作员</option>
                            <option value="reader">只读查看员</option>
                          </select>
                        </td>
                        <td>
                          <select
                            aria-label={`${m.login} 查看范围`}
                            value={m.role === 'admin' ? 'all' : m.view_scope}
                            disabled={busy || m.role === 'admin'}
                            onChange={(e) => void handleUpdateMember(m, m.role, e.target.value as ViewScope)}
                          >
                            <option value="all">查看全部模型</option>
                            <option value="own">仅看自己上传</option>
                          </select>
                        </td>
                        <td className="col-actions">
                          <button
                            type="button"
                            className="secondary btn-sm"
                            disabled={busy}
                            onClick={() => void handleRemoveMember(m)}
                          >
                            移出项目
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <p className="muted access-legend">
                权限说明：<strong>项目管理员</strong>可配置模型、管理成员、查看并删除全部记录；<strong>操作员</strong>可上传转化并仅可删除本人上传的记录；<strong>只读查看员</strong>仅可查看、3D 预览与下载；选择<strong>仅看自己上传</strong>时，工作台、成品库、原图与下载均完全隔离他人数据。
              </p>
            </>
          )}
        </div>
      )}

      {createUserOpen && isSysAdmin && (
        <div
          className="confirm-dialog-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) setCreateUserOpen(false);
          }}
        >
          <div
            className="confirm-dialog access-modal"
            data-testid="create-user-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="create-user-modal-title"
          >
            <h3 id="create-user-modal-title">新增用户</h3>
            <p className="muted" style={{ margin: '4px 0 0' }}>
              默认初始密码为 <code className="mono">888888</code>，首次登录系统须修改为至少 8 位新密码。
            </p>
            <form className="access-modal-form" onSubmit={handleCreateUser} data-testid="create-user-form">
              <label>
                登录账号 *
                <input
                  required
                  autoFocus
                  pattern="[A-Za-z0-9._@\-]{2,80}"
                  value={newLogin}
                  onChange={(e) => setNewLogin(e.target.value)}
                  placeholder="如 zhangsan（字母/数字/._@-）"
                />
              </label>
              <label>
                姓名 / 备注
                <input
                  maxLength={120}
                  value={newDisplayName}
                  onChange={(e) => setNewDisplayName(e.target.value)}
                  placeholder="可选，如 张三"
                />
              </label>
              <label>
                操作角色
                <select
                  value={assignRole}
                  onChange={(e) => {
                    const next = e.target.value as ProjectRole;
                    setAssignRole(next);
                    if (next === 'admin' || next === 'reader') setAssignScope('all');
                  }}
                >
                  <option value="operator">操作员（可上传/转化/删本人）</option>
                  <option value="reader">只读查看员（仅浏览/预览/下载）</option>
                  <option value="admin">项目管理员（全权 + 管成员/模型）</option>
                </select>
              </label>
              <label>
                模型查看范围
                <select
                  value={assignRole === 'admin' ? 'all' : assignScope}
                  disabled={assignRole === 'admin'}
                  onChange={(e) => setAssignScope(e.target.value as ViewScope)}
                >
                  <option value="own">仅看自己上传</option>
                  <option value="all">查看全部模型</option>
                </select>
              </label>
              <label className="access-checkbox-label">
                <input
                  type="checkbox"
                  checked={newIsAdmin}
                  onChange={(e) => setNewIsAdmin(e.target.checked)}
                />
                <span>设为系统管理员</span>
              </label>
              {modalError && (
                <p role="alert" className="error" style={{ margin: '4px 0 0' }}>
                  {modalError}
                </p>
              )}
              <div className="confirm-dialog-actions">
                <button type="button" className="secondary" disabled={busy} onClick={() => setCreateUserOpen(false)}>
                  取消
                </button>
                <button type="submit" disabled={busy}>
                  {busy ? '正在创建…' : '确认新增'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {createProjectOpen && isSysAdmin && (
        <div
          className="confirm-dialog-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) setCreateProjectOpen(false);
          }}
        >
          <div
            className="confirm-dialog access-modal"
            data-testid="create-project-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="create-project-modal-title"
          >
            <h3 id="create-project-modal-title">新建项目</h3>
            <form className="access-modal-form" onSubmit={handleCreateProject} data-testid="create-project-form">
              <label>
                项目名称 *
                <input
                  required
                  autoFocus
                  maxLength={160}
                  value={newProjectName}
                  onChange={(e) => setNewProjectName(e.target.value)}
                  placeholder="如 线束 2026 产线项目"
                />
              </label>
              {modalError && (
                <p role="alert" className="error" style={{ margin: '4px 0 0' }}>
                  {modalError}
                </p>
              )}
              <div className="confirm-dialog-actions">
                <button type="button" className="secondary" disabled={busy} onClick={() => setCreateProjectOpen(false)}>
                  取消
                </button>
                <button type="submit" disabled={busy}>
                  {busy ? '正在创建…' : '确认新建'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </section>
  );
}
