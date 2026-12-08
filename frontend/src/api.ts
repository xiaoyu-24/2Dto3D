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

export type LibraryEntry = {
  id: number;
  part_number: string;
  series_key: string | null;
  drawing_sha256: string;
  drawing_version: string | null;
  source_task_id: number;
  version_id: number;
  filename: string | null;
  title: string | null;
  pipeline_signature: string;
  status: 'active' | 'revoked';
  approved_by: number;
  approved_by_login: string;
  approved_at: string | null;
  approval_note: string | null;
  review_duration_seconds: number | null;
  revoked_by: number | null;
  revoked_by_login: string | null;
  revoked_at: string | null;
  revoke_reason: string | null;
  replaced_entry_id?: number;
};

export type LibraryReferencingTask = {
  task_id: number;
  part_number: string | null;
  filename: string | null;
  state: string;
  library_mode: 'l1' | 'l2' | 'l3';
  created_at: string | null;
};

export type LibraryEntryDetail = LibraryEntry & {
  referencing_tasks: LibraryReferencingTask[];
};

export type LibraryApprovalPreview = {
  task_id: number;
  part_number: string | null;
  drawing_sha256: string;
  suggested_drawing_version: string | null;
  suggested_series_key: string | null;
  manual_required_count: number;
  unconfirmed_conflict_count: number;
  is_holdout: boolean;
  can_approve: boolean;
  block_reason: string | null;
  existing_active_entry: {
    id: number;
    part_number: string;
    drawing_version: string | null;
    approved_by_login: string;
    approved_at: string | null;
  } | null;
};

export type LibrarySeriesRule = {
  id: number;
  pattern: string;
  series_key: string;
  note: string | null;
  created_by: number;
  created_by_login: string;
  created_at: string | null;
};

export function getLibraryPreview(taskId: number): Promise<LibraryApprovalPreview> {
  return api<LibraryApprovalPreview>(`/tasks/${taskId}/library/preview`);
}

export function approveTaskToLibrary(
  taskId: number,
  body: {
    drawing_version?: string | null;
    series_key?: string | null;
    approval_note?: string | null;
    replace_existing?: boolean;
  },
): Promise<LibraryEntry> {
  return api<LibraryEntry>(`/tasks/${taskId}/library`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function listLibraryEntries(params?: { q?: string; series?: string; status?: string }): Promise<LibraryEntry[]> {
  const qs = new URLSearchParams();
  if (params?.q) qs.set('q', params.q);
  if (params?.series) qs.set('series', params.series);
  if (params?.status) qs.set('status', params.status);
  const query = qs.toString();
  return api<LibraryEntry[]>(`/library${query ? `?${query}` : ''}`);
}

export function getLibraryEntryDetail(entryId: number): Promise<LibraryEntryDetail> {
  return api<LibraryEntryDetail>(`/library/${entryId}`);
}

export function revokeLibraryEntry(entryId: number, reason: string): Promise<LibraryEntry> {
  return api<LibraryEntry>(`/library/${entryId}/revoke`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

export function listLibrarySeriesRules(): Promise<LibrarySeriesRule[]> {
  return api<LibrarySeriesRule[]>('/admin/library/series-rules');
}

export function createLibrarySeriesRule(body: {
  pattern: string;
  series_key: string;
  note?: string | null;
}): Promise<LibrarySeriesRule> {
  return api<LibrarySeriesRule>('/admin/library/series-rules', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function deleteLibrarySeriesRule(ruleId: number): Promise<{ deleted: boolean; id: number }> {
  return api<{ deleted: boolean; id: number }>(`/admin/library/series-rules/${ruleId}`, {
    method: 'DELETE',
  });
}
