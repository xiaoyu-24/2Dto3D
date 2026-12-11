import { useEffect, useState } from 'react';
import {
  api,
  getExternalResearchSettings,
  saveExternalResearchSettings,
  type ExternalResearchSettings,
} from './api';
import type { ModelProfile } from './ModelConfigPanel';

const DEFAULT_DOMAINS = [
  'te.com',
  'molex.com',
  'amphenol.com',
  'jst-mfg.com',
  'hirose.com',
  'jae.com',
  'phoenixcontact.com',
  'weidmuller.com',
  'harting.com',
  'binder-connector.com',
  'lemo.com',
  'samtec.com',
  'we-online.com',
  'wago.com',
  'belden.com',
  'lappgroup.com',
  'igus.com',
  'iec.ch',
  'iso.org',
  'ul.com',
];

export const WEB_SEARCH_MODE_LABELS: Record<string, string> = {
  none: '无联网 (none)',
  anthropic_server_tool: 'Anthropic 服务端工具',
  openai_responses: 'OpenAI Responses',
  qwen_enable_search: '通义千问联网',
  openrouter_web: 'OpenRouter Web',
};

export function ExternalResearchSettingsCard() {
  const [settings, setSettings] = useState<ExternalResearchSettings | null>(null);
  const [profiles, setProfiles] = useState<ModelProfile[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [profileId, setProfileId] = useState<string>('');
  const [domainsText, setDomainsText] = useState('');
  const [maxSearches, setMaxSearches] = useState(3);
  const [maxFetches, setMaxFetches] = useState(5);
  const [archiveFetch, setArchiveFetch] = useState(true);
  const [ttlDays, setTtlDays] = useState(180);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    Promise.all([
      getExternalResearchSettings(),
      api<ModelProfile[]>('/model-profiles'),
    ])
      .then(([cfg, list]) => {
        if (!active) return;
        setSettings(cfg);
        setProfiles(list);
        setEnabled(cfg.external_research_enabled);
        setProfileId(cfg.research_profile_id ? String(cfg.research_profile_id) : '');
        setDomainsText((cfg.research_allowed_domains || []).join('\n'));
        setMaxSearches(cfg.research_max_searches);
        setMaxFetches(cfg.research_max_fetches);
        setArchiveFetch(cfg.research_archive_fetch);
        setTtlDays(cfg.research_cache_ttl_days);
      })
      .catch((err) => {
        if (active) setError((err as Error).message || '加载外部资料检索配置失败');
      });
    return () => {
      active = false;
    };
  }, []);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setSaving(true);
    setNotice('');
    setError('');
    try {
      const parsedDomains = domainsText
        .split(/[\n,;，；\s]+/)
        .map((d) => d.trim().toLowerCase())
        .filter(Boolean);
      const updated = await saveExternalResearchSettings({
        external_research_enabled: enabled,
        research_profile_id: profileId ? Number(profileId) : null,
        research_allowed_domains: parsedDomains,
        research_max_searches: Number(maxSearches),
        research_max_fetches: Number(maxFetches),
        research_archive_fetch: archiveFetch,
        research_cache_ttl_days: Number(ttlDays),
      });
      setSettings(updated);
      setEnabled(updated.external_research_enabled);
      setProfileId(updated.research_profile_id ? String(updated.research_profile_id) : '');
      setDomainsText((updated.research_allowed_domains || []).join('\n'));
      setMaxSearches(updated.research_max_searches);
      setMaxFetches(updated.research_max_fetches);
      setArchiveFetch(updated.research_archive_fetch);
      setTtlDays(updated.research_cache_ttl_days);
      setNotice('已保存外部资料检索配置。');
    } catch (err) {
      setError((err as Error).message || '保存失败');
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card" data-testid="external-research-settings-card" aria-label="外部资料检索配置">
      <div className="section-title">
        <div>
          <h2>外部资料检索（模型供应商自带联网搜索）</h2>
          <p className="muted" style={{ marginTop: 4 }}>
            仅发送「料号、厂家、品名、建模缺口」，图纸图片、标题栏原文、客户名与补充附件永不外发。
          </p>
        </div>
        <span className={`enabled-tag ${enabled ? 'is-on' : 'is-off'}`}>
          {enabled ? '已启用' : '默认关闭'}
        </span>
      </div>

      {notice && (
        <p className="notice" role="status" data-testid="ext-settings-notice">
          {notice}
        </p>
      )}
      {error && (
        <p className="error" role="alert" data-testid="ext-settings-error">
          {error}
        </p>
      )}

      {!settings && !error ? (
        <p className="muted">正在加载外部资料检索配置…</p>
      ) : (
        <form className="config-grid" onSubmit={onSubmit}>
          <div className="span-2">
            <label className="m2-check">
              <input
                type="checkbox"
                data-testid="ext-research-enabled-toggle"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
              />
              <strong>启用受控外部资料检索</strong>（读图存在关键缺口且料号具体时触发）
            </label>
          </div>

          <label className="span-2">
            独立检索模型（可选；留空则优先跟随本次任务建模模型，不受跨家族约束）
            <select
              data-testid="ext-research-profile-select"
              value={profileId}
              onChange={(e) => setProfileId(e.target.value)}
            >
              <option value="">跟随建模模型（默认）</option>
              {profiles
                .filter((p) => p.enabled)
                .map((p) => {
                  const mode = p.web_search_mode || 'none';
                  const modeTxt = WEB_SEARCH_MODE_LABELS[mode] || mode;
                  return (
                    <option key={p.id} value={String(p.id)}>
                      {p.name}（{p.model_name} · {modeTxt}）
                    </option>
                  );
                })}
            </select>
          </label>

          <label className="span-2">
            <span style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span>域名白名单（每行一个纯域名，支持子域名匹配）</span>
              <button
                type="button"
                className="text-button"
                onClick={() => setDomainsText(DEFAULT_DOMAINS.join('\n'))}
              >
                恢复预置白名单
              </button>
            </span>
            <textarea
              rows={5}
              data-testid="ext-research-domains-textarea"
              value={domainsText}
              onChange={(e) => setDomainsText(e.target.value)}
              placeholder="te.com&#10;molex.com&#10;amphenol.com"
            />
          </label>

          <label>
            单任务搜索次数上限（1–10）
            <input
              type="number"
              min={1}
              max={10}
              data-testid="ext-research-max-searches"
              value={maxSearches}
              onChange={(e) => setMaxSearches(Number(e.target.value))}
            />
          </label>

          <label>
            单任务抓取次数上限（1–15）
            <input
              type="number"
              min={1}
              max={15}
              data-testid="ext-research-max-fetches"
              value={maxFetches}
              onChange={(e) => setMaxFetches(Number(e.target.value))}
            />
          </label>

          <label>
            缓存有效期（1–365 天）
            <input
              type="number"
              min={1}
              max={365}
              data-testid="ext-research-ttl-days"
              value={ttlDays}
              onChange={(e) => setTtlDays(Number(e.target.value))}
            />
          </label>

          <div style={{ display: 'flex', alignItems: 'flex-end', paddingBottom: 6 }}>
            <label className="m2-check">
              <input
                type="checkbox"
                data-testid="ext-research-archive-toggle"
                checked={archiveFetch}
                onChange={(e) => setArchiveFetch(e.target.checked)}
              />
              开启规格书存档抓取（仅内部留档，永不进入交付包）
            </label>
          </div>

          <div className="m2-actions span-2">
            <button type="submit" disabled={saving} data-testid="ext-research-save-btn">
              {saving ? '正在保存…' : '保存外部资料检索配置'}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
