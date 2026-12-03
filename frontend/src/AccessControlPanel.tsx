import { useCallback, useEffect, useState } from 'react';
import { api } from './api';
import type { AuthUser } from './PasswordModal';

type GlobalRole = 'admin' | 'operator' | 'reader';
type ViewScope = 'all' | 'own';

type AdminUserItem = {
  id: number;
  login: string;
  display_name: string;
  is_admin: boolean;
  role: GlobalRole;
  view_scope: ViewScope;
  is_active: boolean;
  must_change_password: boolean;
  created_at: string | null;
};

const ROLE_LABELS: Record<GlobalRole, string> = {
  admin: '管理员',
  operator: '操作员',
  reader: '只读查看员',
};

export function AccessControlPanel({
  currentUser,
  onUsersChanged,
}: {
  currentUser: AuthUser;
  onUsersChanged?: () => void;
}) {
  const [users, setUsers] = useState<AdminUserItem[]>([]);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const [createUserOpen, setCreateUserOpen] = useState(false);
  const [newLogin, setNewLogin] = useState('');
  const [newDisplayName, setNewDisplayName] = useState('');
  const [newRole, setNewRole] = useState<GlobalRole>('operator');
  const [newScope, setNewScope] = useState<ViewScope>('own');
  const [modalError, setModalError] = useState('');

  const loadUsers = useCallback(async () => {
    const items = await api<AdminUserItem[]>('/admin/users');
    setUsers(items);
  }, []);

  useEffect(() => {
    void loadUsers().catch((err) => setError((err as Error).message));
  }, [loadUsers]);

  useEffect(() => {
    if (!createUserOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault();
        setCreateUserOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [createUserOpen, busy]);

  function openCreateUserModal() {
    setNewLogin('');
    setNewDisplayName('');
    setNewRole('operator');
    setNewScope('own');
    setModalError('');
    setCreateUserOpen(true);
  }

  async function handleCreateUser(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setModalError('');
    setError('');
    setNotice('');
    try {
      const created = await api<AdminUserItem & { initial_password: string }>('/admin/users', {
        method: 'POST',
        body: JSON.stringify({
          login: newLogin.trim(),
          display_name: newDisplayName.trim() || null,
          role: newRole,
          view_scope: newRole === 'admin' ? 'all' : newScope,
        }),
      });
      setCreateUserOpen(false);
      setNotice(
        `已创建用户「${created.login}」（${ROLE_LABELS[created.role]}），初始密码为 ${created.initial_password}（首次登录须改密）。`,
      );
      await loadUsers();
      onUsersChanged?.();
    } catch (err) {
      setModalError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleUpdateUser(
    target: AdminUserItem,
    patch: { role?: GlobalRole; view_scope?: ViewScope; is_active?: boolean },
    successMsg: string,
  ) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await api(`/admin/users/${target.id}`, {
        method: 'PATCH',
        body: JSON.stringify(patch),
      });
      setNotice(successMsg);
      await loadUsers();
      onUsersChanged?.();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleResetPassword(target: AdminUserItem) {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await api<{ login: string; initial_password: string }>(`/admin/users/${target.id}/reset-password`, {
        method: 'POST',
      });
      setNotice(`已将「${res.login}」的密码重置为 ${res.initial_password}，下次登录时强制要求修改密码。`);
      await loadUsers();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="access-panel" data-testid="access-control-panel">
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

      <div className="card">
        <div className="access-card-head">
          <div>
            <h2>用户与全局权限（{users.length}）</h2>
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
                <th>全局角色</th>
                <th>可见范围</th>
                <th>状态</th>
                <th className="col-actions">操作</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => {
                const isSelf = u.id === currentUser.id;
                const effectiveScope: ViewScope = u.role === 'admin' ? 'all' : u.view_scope;
                return (
                  <tr key={u.id}>
                    <td>
                      <strong className="mono">{u.login}</strong>
                      {u.display_name && <div className="task-part-sub">{u.display_name}</div>}
                    </td>
                    <td>
                      <select
                        aria-label={`${u.login} 全局角色`}
                        data-testid={`user-role-${u.login}`}
                        value={u.role}
                        disabled={busy || isSelf}
                        onChange={(e) => {
                          const nextRole = e.target.value as GlobalRole;
                          const nextScope: ViewScope = nextRole === 'admin' ? 'all' : u.view_scope;
                          void handleUpdateUser(
                            u,
                            { role: nextRole, view_scope: nextScope },
                            `已更新「${u.login}」角色为「${ROLE_LABELS[nextRole]}」。`,
                          );
                        }}
                      >
                        <option value="admin">管理员</option>
                        <option value="operator">操作员</option>
                        <option value="reader">只读查看员</option>
                      </select>
                    </td>
                    <td>
                      <select
                        aria-label={`${u.login} 可见范围`}
                        data-testid={`user-scope-${u.login}`}
                        value={effectiveScope}
                        disabled={busy || isSelf || u.role === 'admin'}
                        onChange={(e) => {
                          const nextScope = e.target.value as ViewScope;
                          void handleUpdateUser(
                            u,
                            { view_scope: nextScope },
                            `已更新「${u.login}」可见范围为「${nextScope === 'all' ? '查看全部' : '仅看自己'}」。`,
                          );
                        }}
                      >
                        <option value="own">仅看自己</option>
                        <option value="all">查看全部</option>
                      </select>
                    </td>
                    <td>
                      <div className="access-status-group">
                        <span className={`status ${u.is_active ? 'published' : 'failed'}`}>
                          {u.is_active ? '启用中' : '已停用'}
                        </span>
                        {u.must_change_password && <span className="access-pill is-warn">待改初始密码</span>}
                      </div>
                    </td>
                    <td className="col-actions">
                      <div className="access-row-actions">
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
                          onClick={() =>
                            void handleUpdateUser(
                              u,
                              { is_active: !u.is_active },
                              u.is_active ? `已停用账号「${u.login}」。` : `已重新启用账号「${u.login}」。`,
                            )
                          }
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

        <p className="muted access-legend">
          说明：<strong>管理员</strong>拥有全系统管理、模型供应商配置与用户权限管理权限；
          <strong>操作员</strong>可上传图纸、发起/确认建模，按可见范围查看与删除任务或成品；
          <strong>只读查看员</strong>仅可查看与下载模型，无法上传、修改或删除。
        </p>
      </div>

      {createUserOpen && (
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
                全局角色
                <select
                  value={newRole}
                  onChange={(e) => {
                    const next = e.target.value as GlobalRole;
                    setNewRole(next);
                    if (next === 'admin') setNewScope('all');
                  }}
                >
                  <option value="operator">操作员（可上传/转化/删本人）</option>
                  <option value="reader">只读查看员（仅浏览/预览/下载）</option>
                  <option value="admin">管理员（全权 + 供应商 + 用户权限）</option>
                </select>
              </label>
              <label>
                可见范围
                <select
                  value={newRole === 'admin' ? 'all' : newScope}
                  disabled={newRole === 'admin'}
                  onChange={(e) => setNewScope(e.target.value as ViewScope)}
                >
                  <option value="own">仅看自己</option>
                  <option value="all">查看全部</option>
                </select>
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
    </section>
  );
}
