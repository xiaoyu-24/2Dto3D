import { useState } from 'react';
import { api } from './api';

export type AuthUser = {
  id: number;
  login: string;
  display_name?: string;
  is_admin?: boolean;
  role?: 'admin' | 'operator' | 'reader';
  view_scope?: 'all' | 'own';
  must_change_password?: boolean;
};

export function ForcePasswordChangeModal({
  user,
  onChanged,
  onLogout,
}: {
  user: AuthUser;
  onChanged: (next: AuthUser) => void;
  onLogout: () => void;
}) {
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError('');
    if (newPassword.length < 8) {
      setError('新密码长度至少为 8 位');
      return;
    }
    if (newPassword === '888888') {
      setError('新密码不能使用初始密码 888888');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('两次输入的新密码不一致');
      return;
    }
    setBusy(true);
    try {
      const updated = await api<AuthUser>('/me/password', {
        method: 'POST',
        body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
      });
      onChanged(updated);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleLogout() {
    try {
      await api('/logout', { method: 'POST' });
    } catch {
      // ignore logout error
    }
    onLogout();
  }

  return (
    <div className="confirm-dialog-backdrop" data-testid="force-password-modal">
      <div
        className="confirm-dialog access-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="force-password-title"
      >
        <h3 id="force-password-title">登录成功 · 请先修改初始密码</h3>
        <p className="muted" style={{ margin: '6px 0 0' }}>
          欢迎，<strong>{user.display_name || user.login}</strong>。当前账号正在使用初始密码{' '}
          <code className="mono">888888</code>（或已被管理员重置），为保障数据安全，请先修改为至少 8 位的新密码。
        </p>
        <form onSubmit={handleSubmit} className="pwd-modal-form" data-testid="force-password-form">
          <label>
            原密码
            <input
              name="old_password"
              type="password"
              autoFocus
              autoComplete="current-password"
              required
              value={oldPassword}
              onChange={(e) => setOldPassword(e.target.value)}
              placeholder="输入当前密码（初始为 888888）"
            />
          </label>
          <label>
            新密码（至少 8 位）
            <input
              name="new_password"
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="输入至少 8 位的新密码"
            />
          </label>
          <label>
            确认新密码
            <input
              name="confirm_password"
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="再次输入新密码"
            />
          </label>
          {error && (
            <p role="alert" className="error" style={{ margin: '4px 0 0' }}>
              {error}
            </p>
          )}
          <div className="confirm-dialog-actions">
            <button type="button" className="secondary" disabled={busy} onClick={() => void handleLogout()}>
              退出登录
            </button>
            <button type="submit" disabled={busy}>
              {busy ? '正在保存…' : '确认修改'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function ChangePasswordModal({
  onClose,
  onSuccess,
}: {
  onClose: () => void;
  onSuccess: (user: AuthUser) => void;
}) {
  const [oldPassword, setOldPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError('');
    if (newPassword.length < 8) {
      setError('新密码长度至少为 8 位');
      return;
    }
    if (newPassword === '888888') {
      setError('新密码不能使用初始密码 888888');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('两次输入的新密码不一致');
      return;
    }
    setBusy(true);
    try {
      const updated = await api<AuthUser>('/me/password', {
        method: 'POST',
        body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
      });
      onSuccess(updated);
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="confirm-dialog-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <div
        className="confirm-dialog"
        data-testid="change-password-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="change-password-title"
      >
        <h3 id="change-password-title">修改登录密码</h3>
        <form onSubmit={handleSubmit} className="pwd-modal-form">
          <label>
            原密码
            <input
              type="password"
              autoComplete="current-password"
              required
              value={oldPassword}
              onChange={(e) => setOldPassword(e.target.value)}
            />
          </label>
          <label>
            新密码（至少 8 位）
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
          </label>
          <label>
            确认新密码
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
            />
          </label>
          {error && (
            <p role="alert" className="error" style={{ margin: '8px 0 0' }}>
              {error}
            </p>
          )}
          <div className="confirm-dialog-actions">
            <button type="button" className="secondary" disabled={busy} onClick={onClose}>
              取消
            </button>
            <button type="submit" disabled={busy}>
              {busy ? '正在保存…' : '保存新密码'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
