import { useEffect, useRef, useState } from 'react';
import { getConcurrency, saveConcurrency, type ConcurrencySettings as ConcurrencyState } from './api';

const POLL_INTERVAL_MS = 5000;

export function ConcurrencySettings() {
  const [state, setState] = useState<ConcurrencyState | null>(null);
  const [inputValue, setInputValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const dirtyRef = useRef(false);

  useEffect(() => {
    let active = true;

    async function refresh(initial: boolean) {
      try {
        const data = await getConcurrency();
        if (!active) return;
        setState(data);
        if (initial || !dirtyRef.current) {
          setInputValue(String(data.max_concurrent_tasks));
        }
        if (initial) setError('');
      } catch (err) {
        if (active && initial) {
          setError((err as Error).message);
        }
      }
    }

    void refresh(true);
    const timer = window.setInterval(() => {
      void refresh(false);
    }, POLL_INTERVAL_MS);

    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  async function handleSave(event: React.FormEvent) {
    event.preventDefault();
    if (!state) return;
    const parsed = Number(inputValue);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > state.limit) {
      setError(`请输入 1 到 ${state.limit} 之间的整数`);
      setNotice('');
      return;
    }
    setSaving(true);
    setNotice('');
    setError('');
    try {
      const updated = await saveConcurrency(parsed);
      setState(updated);
      setInputValue(String(updated.max_concurrent_tasks));
      dirtyRef.current = false;
      setNotice(`已保存：同时处理任务数上限调整为 ${updated.max_concurrent_tasks}（无需重启，几秒内生效）。`);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card concurrency-card" data-testid="concurrency-settings-card">
      <div className="section-title">
        <div>
          <h2>任务并发</h2>
        </div>
        {state && (
          <span className="count num" data-testid="concurrency-status">
            运行中 {state.running} / 排队 {state.queued}
          </span>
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

      {!state ? (
        <p className="muted">正在加载任务并发配置…</p>
      ) : (
        <form className="concurrency-form" onSubmit={(e) => void handleSave(e)}>
          <div className="concurrency-row">
            <label className="concurrency-field">
              <span>同时处理任务数</span>
              <input
                type="number"
                className="concurrency-input num"
                data-testid="concurrency-input"
                min={1}
                max={state.limit}
                step={1}
                value={inputValue}
                disabled={saving}
                onChange={(e) => {
                  dirtyRef.current = true;
                  setInputValue(e.target.value);
                }}
              />
            </label>
            <button type="submit" disabled={saving} data-testid="concurrency-save">
              {saving ? '保存中…' : '保存'}
            </button>
            <span className="muted">服务器上限：{state.limit}</span>
          </div>
          <p className="muted concurrency-hint">
            调低后，正在执行的任务不会中断，运行数降到新上限以下后才会开始新任务；等待人工确认的任务不占名额；排队按先来先到。
          </p>
        </form>
      )}
    </section>
  );
}
