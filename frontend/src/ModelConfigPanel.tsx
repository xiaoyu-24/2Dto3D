import { useEffect, useState } from 'react';
import { api, probeModelProfileWebSearch } from './api';
import { WEB_SEARCH_MODE_LABELS } from './ExternalResearchSettings';

export type DefaultReviewerInfo = {
  profile_id: number;
  provider_name: string;
  provider_type: string;
  protocol: 'anthropic' | 'openai';
  model_name: string;
  model_family: string;
  cross_family_ok: boolean;
  cross_family_message: string;
};

export type ModelProfile = {
  id: number;
  name: string;
  provider_type: string;
  protocol: 'anthropic' | 'openai';
  model_name: string;
  model_family: string;
  base_url?: string;
  has_api_key?: boolean;
  api_key_hint?: string | null;
  using_env_key?: boolean;
  enable_thinking: boolean;
  max_steps: number;
  timeout_seconds: number;
  is_default: boolean;
  is_default_reviewer: boolean;
  enabled: boolean;
  configured: boolean;
  can_edit: boolean;
  last_test_status: string | null;
  last_test_message: string | null;
  last_tested_at: string | null;
  web_search_mode?: string;
  web_search_probed_at?: string | null;
};

export type ModelConfigState = {
  configured: boolean;
  source: 'global' | 'project' | 'env' | 'none';
  profile_id?: number | null;
  provider_name?: string | null;
  provider_type?: string;
  can_edit: boolean;
  protocol: 'anthropic' | 'openai';
  base_url?: string;
  model_name: string;
  model_family?: string;
  default_reviewer?: DefaultReviewerInfo | null;
  has_api_key?: boolean;
  api_key_hint?: string | null;
  using_env_key?: boolean;
  enable_thinking: boolean;
  max_steps: number;
  timeout_seconds: number;
  last_test_status: string | null;
  last_test_message: string | null;
  last_tested_at: string | null;
  web_search_mode?: string;
  web_search_probed_at?: string | null;
};

export function evaluateReviewerOption(
  candidate: ModelProfile,
  modelingFamily: string | null | undefined,
): { disabled: boolean; suffix: string } {
  if (candidate.model_family === 'unknown') {
    return { disabled: true, suffix: '（家族未知）' };
  }
  if (modelingFamily && modelingFamily !== 'unknown' && candidate.model_family === modelingFamily) {
    return { disabled: true, suffix: '（同源不可选）' };
  }
  return { disabled: false, suffix: '' };
}

export function resolveReviewerValidationError(
  modelingFamily: string | null | undefined,
  reviewerValue: string,
  profiles: ModelProfile[],
  defaultReviewer?: DefaultReviewerInfo | null,
): string {
  if (reviewerValue === 'none') return '';
  if (reviewerValue) {
    const rev = profiles.find((p) => String(p.id) === reviewerValue);
    if (!rev) return '';
    if (rev.model_family === 'unknown') {
      return `评审模型「${rev.name}（${rev.model_name}）」家族未知，无法认定不同源，请改选或选不指定评审。`;
    }
    if (!modelingFamily || modelingFamily === 'unknown') {
      return '当前建模模型家族未知，无法校验不同源，请改选已知家族建模模型或本次不指定评审模型。';
    }
    if (rev.model_family === modelingFamily) {
      return `所选评审模型「${rev.name}」与建模模型同属 ${modelingFamily} 家族，请改选其他家族或选不指定评审。`;
    }
    return '';
  }
  if (!defaultReviewer) return '';
  if (defaultReviewer.model_family === 'unknown') {
    return `默认评审模型「${defaultReviewer.provider_name}」家族未知，请改选评审模型或选择「本次不指定评审模型」。`;
  }
  if (!modelingFamily || modelingFamily === 'unknown') {
    return '当前建模模型家族未知，无法与默认评审校验不同源，请选择「本次不指定评审模型」。';
  }
  if (defaultReviewer.model_family === modelingFamily) {
    return `默认评审「${defaultReviewer.provider_name}（${defaultReviewer.model_family}）」与当前建模同源，请改选异源评审或选「本次不指定评审模型」。`;
  }
  return '';
}

type Preset = {
  label: string;
  name: string;
  provider_type: string;
  protocol: 'anthropic' | 'openai';
  base_url: string;
  model_name: string;
  enable_thinking: boolean;
};

const PRESETS: Preset[] = [
  {
    label: 'OpenAI',
    name: 'OpenAI GPT',
    provider_type: 'openai',
    protocol: 'openai',
    base_url: 'https://api.openai.com/v1',
    model_name: 'gpt-6.2-sol',
    enable_thinking: true,
  },
  {
    label: 'Anthropic Claude',
    name: 'Anthropic Claude',
    provider_type: 'anthropic',
    protocol: 'anthropic',
    base_url: 'https://api.anthropic.com',
    model_name: 'claude-sonnet-4-20250514',
    enable_thinking: true,
  },
  {
    label: 'DeepSeek (Anthropic)',
    name: 'DeepSeek Anthropic',
    provider_type: 'deepseek',
    protocol: 'anthropic',
    base_url: 'https://api.deepseek.com/anthropic',
    model_name: 'deepseek-flash',
    enable_thinking: true,
  },
  {
    label: 'DeepSeek (OpenAI)',
    name: 'DeepSeek OpenAI',
    provider_type: 'deepseek',
    protocol: 'openai',
    base_url: 'https://api.deepseek.com/v1',
    model_name: 'deepseek-reasoner',
    enable_thinking: true,
  },
  {
    label: '通义千问',
    name: '通义千问 VL',
    provider_type: 'qwen',
    protocol: 'openai',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    model_name: 'qwen-vl-max',
    enable_thinking: true,
  },
  {
    label: 'OpenRouter',
    name: 'OpenRouter',
    provider_type: 'openrouter',
    protocol: 'openai',
    base_url: 'https://openrouter.ai/api/v1',
    model_name: 'anthropic/claude-sonnet-4',
    enable_thinking: true,
  },
  {
    label: '自定义',
    name: '自定义中转',
    provider_type: 'custom',
    protocol: 'openai',
    base_url: 'https://',
    model_name: '',
    enable_thinking: true,
  },
];

export function ModelConfigPanel({
  onUpdated,
}: {
  onUpdated?: (cfg: ModelConfigState, profiles: ModelProfile[]) => void;
}) {
  const [config, setConfig] = useState<ModelConfigState | null>(null);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [pendingDelete, setPendingDelete] = useState<ModelProfile | null>(null);
  const [name, setName] = useState('');
  const [providerType, setProviderType] = useState('openai');
  const [protocol, setProtocol] = useState<'anthropic' | 'openai'>('openai');
  const [baseUrl, setBaseUrl] = useState('https://api.openai.com/v1');
  const [modelName, setModelName] = useState('gpt-6.2-sol');
  const [apiKey, setApiKey] = useState('');
  const [apiKeyHint, setApiKeyHint] = useState<string | null>(null);
  const [enableThinking, setEnableThinking] = useState(true);
  const [maxSteps, setMaxSteps] = useState(10);
  const [timeoutSeconds, setTimeoutSeconds] = useState(180);
  const [isDefault, setIsDefault] = useState(true);
  const [isDefaultReviewer, setIsDefaultReviewer] = useState(false);
  const [webSearchMode, setWebSearchMode] = useState('none');
  const [busy, setBusy] = useState(false);
  const [testingId, setTestingId] = useState<number | 'form' | null>(null);
  const [probingWebId, setProbingWebId] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  function fillFromProfile(item: ModelProfile) {
    setEditingId(item.id);
    setName(item.name);
    setProviderType(item.provider_type);
    setProtocol(item.protocol);
    setBaseUrl(item.base_url || '');
    setModelName(item.model_name);
    setApiKey('');
    setApiKeyHint(item.api_key_hint || null);
    setEnableThinking(item.enable_thinking);
    setMaxSteps(item.max_steps);
    setTimeoutSeconds(item.timeout_seconds);
    setIsDefault(item.is_default);
    setIsDefaultReviewer(item.is_default_reviewer);
    setWebSearchMode(item.web_search_mode || 'none');
  }

  async function loadAll() {
    const [cfg, list] = await Promise.all([
      api<ModelConfigState>('/model-config'),
      api<ModelProfile[]>('/model-profiles'),
    ]);
    setConfig(cfg);
    setProfiles(list);
    onUpdated?.(cfg, list);
  }

  useEffect(() => {
    let active = true;
    setNotice('');
    setError('');
    setPendingDelete(null);
    resetForm();
    Promise.all([
      api<ModelConfigState>('/model-config'),
      api<ModelProfile[]>('/model-profiles'),
    ])
      .then(([cfg, list]) => {
        if (!active) return;
        setConfig(cfg);
        setProfiles(list);
        if (!cfg.can_edit && list.length > 0) {
          fillFromProfile(list.find((p) => p.is_default) || list[0]);
        } else {
          setIsDefault(list.length === 0);
        }
        onUpdated?.(cfg, list);
      })
      .catch((err) => {
        if (active) setError((err as Error).message);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!pendingDelete) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault();
        setPendingDelete(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [pendingDelete, busy]);

  function resetForm(defaultChecked?: boolean) {
    setEditingId(null);
    setName('');
    setProviderType('openai');
    setProtocol('openai');
    setBaseUrl('https://api.openai.com/v1');
    setModelName('gpt-6.2-sol');
    setApiKey('');
    setApiKeyHint(null);
    setEnableThinking(true);
    setMaxSteps(10);
    setTimeoutSeconds(180);
    setIsDefault(defaultChecked ?? profiles.length === 0);
    setIsDefaultReviewer(false);
    setWebSearchMode('none');
  }

  function applyPreset(preset: Preset) {
    setEditingId(null);
    setName(preset.name);
    setProviderType(preset.provider_type);
    setProtocol(preset.protocol);
    setBaseUrl(preset.base_url);
    setModelName(preset.model_name);
    setApiKey('');
    setApiKeyHint(null);
    setEnableThinking(preset.enable_thinking);
    setMaxSteps(10);
    setTimeoutSeconds(180);
    setIsDefault(profiles.length === 0);
    setIsDefaultReviewer(false);
    setWebSearchMode('none');
    setNotice(`已填入「${preset.label}」预设，请补充 API Key 后保存。`);
    setError('');
  }

  function startEdit(item: ModelProfile) {
    fillFromProfile(item);
    setNotice('');
    setError('');
  }

  async function saveProfile(event: React.FormEvent) {
    event.preventDefault();
    if (!config?.can_edit) return;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      const payload = {
        name: name.trim(),
        provider_type: providerType,
        protocol,
        base_url: baseUrl.trim(),
        model_name: modelName.trim(),
        api_key: apiKey.trim() || null,
        enable_thinking: enableThinking,
        max_steps: Number(maxSteps),
        timeout_seconds: Number(timeoutSeconds),
        is_default: isDefault,
        is_default_reviewer: isDefaultReviewer,
        enabled: true,
        web_search_mode: webSearchMode,
      };
      if (editingId) {
        await api<ModelProfile>(`/model-profiles/${editingId}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        setNotice(`已更新供应商配置「${payload.name}」。`);
      } else {
        await api<ModelProfile>('/model-profiles', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        setNotice(`已添加供应商配置「${payload.name}」。`);
      }
      resetForm(false);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function activateProfile(item: ModelProfile) {
    setBusy(true);
    setNotice('');
    setError('');
    try {
      await api<ModelProfile>(`/model-profiles/${item.id}/activate`, { method: 'POST' });
      setNotice(`已将默认模型供应商切换为「${item.name}（${item.model_name}）」。`);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function activateReviewer(item: ModelProfile) {
    setBusy(true);
    setNotice('');
    setError('');
    try {
      await api<ModelProfile>(`/model-profiles/${item.id}/activate-reviewer`, { method: 'POST' });
      setNotice(`已将默认评审模型切换为「${item.name}（${item.model_name}）」。`);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function clearDefaultReviewer() {
    setBusy(true);
    setNotice('');
    setError('');
    try {
      await api<ModelConfigState>('/model-profiles/default-reviewer', { method: 'DELETE' });
      setNotice('已取消全局默认评审模型。');
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function confirmDelete() {
    if (!pendingDelete) return;
    const target = pendingDelete;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      await api(`/model-profiles/${target.id}`, { method: 'DELETE' });
      if (editingId === target.id) resetForm(false);
      setPendingDelete(null);
      setNotice(`已删除供应商配置「${target.name}」。`);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
      setPendingDelete(null);
    } finally {
      setBusy(false);
    }
  }

  async function testProfile(item?: ModelProfile) {
    setTestingId(item ? item.id : 'form');
    setNotice('');
    setError('');
    try {
      const body = item
        ? { profile_id: item.id }
        : {
            profile_id: editingId,
            provider_type: providerType,
            protocol,
            base_url: baseUrl.trim(),
            model_name: modelName.trim(),
            api_key: apiKey.trim() || null,
            enable_thinking: enableThinking,
            timeout_seconds: Math.min(Number(timeoutSeconds) || 45, 60),
          };
      const result = await api<{ ok: boolean; message: string }>('/model-profiles/test', {
        method: 'POST',
        body: JSON.stringify(body),
      });
      if (result.ok) setNotice(result.message);
      else setError(result.message);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setTestingId(null);
    }
  }

  async function probeWebSearch(item: ModelProfile) {
    setProbingWebId(item.id);
    setNotice('');
    setError('');
    try {
      const res = await probeModelProfileWebSearch(item.id);
      if (res.supported) setNotice(res.message);
      else setError(res.message);
      await loadAll();
    } catch (err) {
      setError((err as Error).message || '探测联网能力失败');
    } finally {
      setProbingWebId(null);
    }
  }

  if (!config) {
    return (
      <section className="card">
        <p className="muted">正在加载模型供应商配置…</p>
      </section>
    );
  }

  const readOnly = !config.can_edit;

  return (
    <>
      {readOnly && (
        <div className="readonly-banner" role="note">
          仅管理员可修改模型供应商与密钥配置；点击左侧列表项可查看对应模型参数。
        </div>
      )}

      {!readOnly && config.default_reviewer && !config.default_reviewer.cross_family_ok && (
        <div className="reviewer-conflict-banner" role="alert" data-testid="reviewer-conflict-banner">
          <div className="reviewer-conflict-text">
            <strong>默认建模与默认评审存在同源或家族未知冲突</strong>
            <span>
              当前默认建模为 <code>{config.model_name}</code>（<code>{config.model_family || 'unknown'}</code>），默认评审为{' '}
              <code>{config.default_reviewer.model_name}</code>（<code>{config.default_reviewer.model_family}</code>）：
              {config.default_reviewer.cross_family_message}
            </span>
          </div>
          <button type="button" className="secondary btn-sm" disabled={busy} onClick={() => void clearDefaultReviewer()}>
            取消默认评审
          </button>
        </div>
      )}

      <div className="model-layout">
        <section className="card model-list-card">
          <div className="model-list-head">
            <div className="model-list-title">
              <h2>供应商列表</h2>
              <span className="count num">{profiles.length}</span>
            </div>
            {!readOnly && (
              <button type="button" className="secondary btn-sm" onClick={() => resetForm(false)}>
                ＋ 新增
              </button>
            )}
          </div>

          {notice && (
            <p role="status" className="notice">
              {notice}
            </p>
          )}
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}

          {profiles.length === 0 ? (
            <div className="empty">
              {config.source === 'env'
                ? `当前使用环境变量回退（${config.model_name}）`
                : '尚未配置模型供应商'}
            </div>
          ) : (
            <div className="provider-list" role="list">
              {profiles.map((item) => {
                const isSelected = editingId === item.id;
                const dotTone =
                  item.last_test_status === 'passed'
                    ? 'ok'
                    : item.last_test_status
                      ? 'err'
                      : 'idle';
                const statusLabel =
                  item.last_test_status === 'passed'
                    ? '连通通过'
                    : item.last_test_status
                      ? '连通失败'
                      : '未测试';
                return (
                  <article
                    key={item.id}
                    role="listitem"
                    tabIndex={0}
                    className={`provider-item ${item.is_default ? 'active' : ''} ${isSelected ? 'is-editing' : ''}`}
                    onClick={() => startEdit(item)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && e.target === e.currentTarget) {
                        e.preventDefault();
                        startEdit(item);
                      }
                    }}
                  >
                    <div className="provider-item-top">
                      <strong className="provider-item-name" title={item.name}>
                        {item.name}
                      </strong>
                      <div className="provider-item-badges">
                        <span
                          className={`family-tag mono ${item.model_family === 'unknown' ? 'is-unknown' : ''}`}
                          title={`模型家族：${item.model_family}`}
                        >
                          {item.model_family}
                        </span>
                        {item.is_default && <span className="default-badge mono">DEFAULT</span>}
                        {item.is_default_reviewer && <span className="reviewer-badge mono">REVIEWER</span>}
                        <span className={`enabled-tag ${item.enabled ? 'is-on' : 'is-off'}`}>
                          {item.enabled ? '已启用' : '已停用'}
                        </span>
                      </div>
                    </div>

                    <div className="provider-item-model mono" title={item.model_name}>
                      {item.model_name}
                    </div>

                    <div className="provider-test-line">
                      <span className={`dot-indicator ${dotTone}`} aria-hidden="true" />
                      <span className="provider-test-text" title={item.last_test_message || statusLabel}>
                        {statusLabel}
                        {item.last_test_message ? ` · ${item.last_test_message}` : ''}
                      </span>
                    </div>

                    {!readOnly && (
                      <div className="provider-web-search-line" data-testid={`profile-web-search-${item.id}`}>
                        <span
                          className={`web-search-pill ${
                            item.web_search_mode && item.web_search_mode !== 'none' ? 'is-capable' : 'is-none'
                          }`}
                        >
                          联网：{WEB_SEARCH_MODE_LABELS[item.web_search_mode || 'none'] || item.web_search_mode}
                        </span>
                        {item.web_search_probed_at && (
                          <span className="muted num" style={{ fontSize: '0.76rem' }}>
                            已探测
                          </span>
                        )}
                      </div>
                    )}

                    {!readOnly && (
                      <div className="provider-item-actions" onClick={(e) => e.stopPropagation()}>
                        {!item.is_default && (
                          <button type="button" className="secondary btn-sm" disabled={busy} onClick={() => void activateProfile(item)}>
                            设为默认
                          </button>
                        )}
                        {item.is_default_reviewer ? (
                          <button
                            type="button"
                            className="secondary btn-sm"
                            disabled={busy}
                            onClick={() => void clearDefaultReviewer()}
                          >
                            取消默认评审
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="secondary btn-sm"
                            disabled={busy}
                            onClick={() => void activateReviewer(item)}
                          >
                            设为默认评审
                          </button>
                        )}
                        <button
                          type="button"
                          className="secondary btn-sm"
                          disabled={busy || testingId !== null || probingWebId !== null}
                          onClick={() => void testProfile(item)}
                        >
                          {testingId === item.id ? '测试中…' : '测试'}
                        </button>
                        <button
                          type="button"
                          className="secondary btn-sm"
                          data-testid={`probe-web-search-btn-${item.id}`}
                          disabled={busy || testingId !== null || probingWebId !== null}
                          onClick={() => void probeWebSearch(item)}
                        >
                          {probingWebId === item.id ? '探测中…' : '探测联网能力'}
                        </button>
                        <button
                          type="button"
                          className="danger-ghost btn-sm"
                          disabled={busy}
                          onClick={() => setPendingDelete(item)}
                        >
                          删除
                        </button>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <section className="card sticky-form-card">
          <div className="section-title">
            <div>
              <h2>
                {readOnly
                  ? editingId
                    ? `供应商详情：${name}`
                    : '供应商详情'
                  : editingId
                    ? `编辑模型供应商：${name}`
                    : '新增模型供应商'}
              </h2>
            </div>
            {!readOnly && editingId && (
              <button type="button" className="secondary btn-sm" onClick={() => resetForm(false)}>
                取消编辑
              </button>
            )}
          </div>

          {!readOnly && (
            <div className="preset-chips" aria-label="快速预设">
              {PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  className="preset-chip"
                  onClick={() => applyPreset(preset)}
                >
                  + {preset.label}
                </button>
              ))}
            </div>
          )}

          <form className="config-grid" onSubmit={saveProfile}>
            <div className="form-section-label">连接配置</div>

            <label>
              显示名称
              <input
                value={name}
                disabled={readOnly}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：Claude Sonnet 4 / GPT-6.2"
                required
                maxLength={120}
              />
            </label>

            <label>
              接口协议
              <select
                value={protocol}
                disabled={readOnly}
                onChange={(e) => setProtocol(e.target.value as 'anthropic' | 'openai')}
              >
                <option value="openai">OpenAI 兼容（/v1/chat/completions）</option>
                <option value="anthropic">Anthropic 兼容（/v1/messages）</option>
              </select>
            </label>

            <label>
              模型名称（Model ID）
              <input
                value={modelName}
                disabled={readOnly}
                onChange={(e) => setModelName(e.target.value)}
                placeholder="例如 gpt-6.2-sol / claude-sonnet-4-20250514"
                required
                maxLength={160}
              />
            </label>

            <label>
              供应商分类
              <select value={providerType} disabled={readOnly} onChange={(e) => setProviderType(e.target.value)}>
                <option value="openai">OpenAI</option>
                <option value="anthropic">Anthropic Claude</option>
                <option value="deepseek">DeepSeek</option>
                <option value="qwen">通义千问 (DashScope)</option>
                <option value="openrouter">OpenRouter</option>
                <option value="custom">自定义兼容中转</option>
              </select>
            </label>

            {!readOnly && (
              <>
                <label className="span-2">
                  接口地址（Base URL）
                  <input
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder="https://api.openai.com/v1 或 https://api.anthropic.com"
                    required
                    maxLength={512}
                  />
                </label>

                <label className="span-2">
                  API Key
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder={
                      apiKeyHint
                        ? `当前已保存密钥（${apiKeyHint}），留空则保持不变`
                        : '输入对应供应商的 API Key'
                    }
                    autoComplete="new-password"
                    maxLength={512}
                  />
                </label>
              </>
            )}

            <div className="form-section-label">运行参数</div>

            <label>
              最大自动修模步数
              <input
                type="number"
                min={1}
                max={20}
                value={maxSteps}
                disabled={readOnly}
                onChange={(e) => setMaxSteps(Number(e.target.value))}
              />
            </label>

            <label>
              单轮请求超时（秒）
              <input
                type="number"
                min={15}
                max={600}
                value={timeoutSeconds}
                disabled={readOnly}
                onChange={(e) => setTimeoutSeconds(Number(e.target.value))}
              />
            </label>

            {!readOnly && (
              <label className="span-2">
                联网搜索能力模式（可手动覆盖或点击列表「探测联网能力」自动识别）
                <select
                  data-testid="model-web-search-mode-select"
                  value={webSearchMode}
                  onChange={(e) => setWebSearchMode(e.target.value)}
                >
                  <option value="none">无联网 (none)</option>
                  <option value="anthropic_server_tool">Anthropic 服务端工具 (anthropic_server_tool)</option>
                  <option value="openai_responses">OpenAI Responses API (openai_responses)</option>
                  <option value="qwen_enable_search">通义千问 enable_search (qwen_enable_search)</option>
                  <option value="openrouter_web">OpenRouter Web 插件 (openrouter_web)</option>
                </select>
              </label>
            )}

            <div className="m2-actions span-2">
              <label className="m2-check">
                <input
                  type="checkbox"
                  checked={enableThinking}
                  disabled={readOnly}
                  onChange={(e) => setEnableThinking(e.target.checked)}
                />
                启用深度推理（Thinking / Reasoning）
              </label>
              <label className="m2-check">
                <input
                  type="checkbox"
                  checked={isDefault}
                  disabled={readOnly}
                  onChange={(e) => setIsDefault(e.target.checked)}
                />
                保存后设为系统默认供应商
              </label>
              <label className="m2-check">
                <input
                  type="checkbox"
                  checked={isDefaultReviewer}
                  disabled={readOnly}
                  onChange={(e) => setIsDefaultReviewer(e.target.checked)}
                />
                保存后设为默认评审模型
              </label>
            </div>

            {!readOnly && (
              <div className="m2-actions span-2">
                <button type="submit" disabled={busy || testingId !== null}>
                  {busy ? '正在保存…' : editingId ? '保存修改' : '添加模型供应商'}
                </button>
                <button
                  type="button"
                  className="secondary"
                  disabled={busy || testingId !== null}
                  onClick={() => void testProfile()}
                >
                  {testingId === 'form' ? '正在测试视觉与工具连接…' : '测试连接（多模态探针）'}
                </button>
              </div>
            )}
          </form>
        </section>
      </div>

      {pendingDelete && config.can_edit && (
        <div
          className="confirm-dialog-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) setPendingDelete(null);
          }}
        >
          <div
            className="confirm-dialog"
            data-testid="confirm-delete-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="confirm-delete-title"
          >
            <h3 id="confirm-delete-title">确认删除模型供应商</h3>
            <p className="muted" style={{ marginBottom: 8 }}>
              即将删除供应商配置 <strong>{pendingDelete.name}</strong>（<code>{pendingDelete.model_name}</code>），该操作不可撤销，已保存的加密密钥也将一并移除。
            </p>
            {pendingDelete.is_default && (
              <p className="error" style={{ marginBottom: 0 }}>
                该配置当前是系统默认供应商，删除后需确保系统仍有其他可用供应商。
              </p>
            )}
            <div className="confirm-dialog-actions">
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => setPendingDelete(null)}
              >
                取消
              </button>
              <button type="button" className="danger" disabled={busy} onClick={() => void confirmDelete()}>
                {busy ? '正在删除…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
