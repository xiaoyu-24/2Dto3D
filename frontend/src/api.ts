export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

export type ConcurrencySettings = {
  max_concurrent_tasks: number;
  limit: number;
  running: number;
  queued: number;
  updated_at: string | null;
};

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set('X-Requested-With', 'drawing-web');
  if (typeof options.body === 'string') headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api${path}`, { ...options, headers, credentials: 'same-origin' });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(typeof data?.detail === 'string' ? data.detail : '请求未完成，请重试', response.status);
  }
  return data as T;
}

export function getConcurrency(): Promise<ConcurrencySettings> {
  return api<ConcurrencySettings>('/admin/settings/concurrency');
}

export function saveConcurrency(maxConcurrentTasks: number): Promise<ConcurrencySettings> {
  return api<ConcurrencySettings>('/admin/settings/concurrency', {
    method: 'PUT',
    body: JSON.stringify({ max_concurrent_tasks: maxConcurrentTasks }),
  });
}
