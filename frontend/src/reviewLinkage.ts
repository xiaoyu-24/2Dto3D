export type ReviewSourceKind = 'drawing' | 'rule' | 'user_confirmed' | 'user_supplied' | 'inferred';

export type ReviewSourceBadgeMeta = {
  kind: ReviewSourceKind;
  label: string;
  cls: string;
};

export type IndependentVerifyItem = {
  id: string;
  desc: string;
  measure: string;
  rank?: string | null;
  of?: string | string[] | null;
  to?: string | string[] | null;
  expected?: number | null;
  tol?: number[] | null;
  measured?: number | null;
  status: string;
  source: string;
  ref?: string | null;
  rule_version?: string | number | null;
  page: number;
  bbox?: number[] | null;
  bbox_confidence: string;
  detail?: string;
  reason?: string;
};

export type IndependentVerification = {
  schema: string;
  mode: string;
  reading_version: number;
  disclaimer: string;
  part_manifest_diff?: {
    missing_drawing_parts?: string[];
    solid_count_mismatches?: { part_id: string; expected_solids: number; actual_solids: number }[];
    extra_in_model?: string[];
  };
  counts: {
    total: number;
    verified_pass: number;
    verified_fail: number;
    manual_required: number;
    unmatched: number;
    not_applicable: number;
  };
  auto_checked_rate: number;
  auto_pass_rate: number | null;
  blocking_failures: number;
  items: IndependentVerifyItem[];
};

export type PartResolveResult =
  | { kind: 'parts'; partIds: string[] }
  | { kind: 'whole'; partIds: [] }
  | { kind: 'none'; partIds: [] };

export type PreviewOpenOptions = {
  initialCompareOpen?: boolean;
  initialChecksOpen?: boolean;
  initialFocusItemId?: string | null;
};

export const VERIFY_STATUS_META: Record<string, { label: string; pillCls: string; statusCls: string }> = {
  verified_pass: { label: '通过', pillCls: 'is-ok', statusCls: 'published' },
  verified_fail: { label: '未通过', pillCls: 'is-err', statusCls: 'failed' },
  manual_required: { label: '人工确认', pillCls: 'is-warn', statusCls: 'needs_confirmation' },
  unmatched: { label: '未匹配', pillCls: 'is-err', statusCls: 'failed' },
  not_applicable: { label: '不适用', pillCls: 'is-muted', statusCls: '' },
};

export function getSourceBadgeMeta(
  source: string | null | undefined,
  ruleVersion?: string | number | null,
): ReviewSourceBadgeMeta {
  const norm = String(source || '').trim().toLowerCase();
  if (norm === 'drawing') {
    return { kind: 'drawing', label: '图纸事实', cls: 'is-drawing' };
  }
  if (norm === 'rule') {
    const ver = ruleVersion !== null && ruleVersion !== undefined && String(ruleVersion).trim()
      ? `规则 v${String(ruleVersion).trim().replace(/^v/i, '')}`
      : '';
    return {
      kind: 'rule',
      label: ver ? `已审核规则 · ${ver}` : '已审核规则',
      cls: 'is-rule',
    };
  }
  if (norm === 'user_confirmed') {
    return { kind: 'user_confirmed', label: '人工确认', cls: 'is-user_confirmed' };
  }
  if (norm === 'user_supplied') {
    return { kind: 'user_supplied', label: '用户资料', cls: 'is-user_supplied' };
  }
  return { kind: 'inferred', label: '模型推断', cls: 'is-inferred' };
}

export function parseAttachmentRef(ref: string | null | undefined): number | null {
  const m = /^attachment:([1-9]\d*)$/.exec(String(ref || '').trim());
  return m ? Number(m[1]) : null;
}

function collectRefIds(ref: string | string[] | null | undefined): string[] {
  if (!ref) return [];
  if (typeof ref === 'string') {
    const trimmed = ref.trim();
    return trimmed ? [trimmed] : [];
  }
  if (Array.isArray(ref)) {
    const out: string[] = [];
    for (const entry of ref) {
      if (typeof entry === 'string') {
        const trimmed = entry.trim();
        if (trimmed) out.push(trimmed);
      }
    }
    return out;
  }
  return [];
}

/**
 * Strictly map a verification item to exact 3D `part_id`s.
 * Never fuzzy-matches or guesses part IDs.
 */
export function resolveItemPartIds(
  item: Pick<IndependentVerifyItem, 'status' | 'of' | 'to' | 'measure'>,
  availablePartIds: Iterable<string>,
): PartResolveResult {
  if (item.status === 'unmatched' || item.status === 'not_applicable') {
    return { kind: 'none', partIds: [] };
  }
  if (item.of === '*') {
    return { kind: 'whole', partIds: [] };
  }
  const avail = new Set<string>();
  for (const id of availablePartIds) {
    const s = String(id || '').trim();
    if (s) avail.add(s);
  }
  const rawRefs = [...collectRefIds(item.of), ...collectRefIds(item.to)];
  const matched: string[] = [];
  for (const ref of rawRefs) {
    if (ref === '*') continue;
    if (avail.has(ref) && !matched.includes(ref)) {
      matched.push(ref);
    }
  }
  if (matched.length === 0) {
    return { kind: 'none', partIds: [] };
  }
  return { kind: 'parts', partIds: matched };
}

export function normalizeBbox(bbox: unknown): [number, number, number, number] | null {
  if (!Array.isArray(bbox) || bbox.length !== 4) return null;
  const nums = bbox.map((v) => Number(v));
  if (!nums.every((n) => Number.isFinite(n))) return null;
  const clamp01 = (n: number) => Math.min(1, Math.max(0, n));
  const x0 = clamp01(nums[0]);
  const y0 = clamp01(nums[1]);
  const x1 = clamp01(nums[2]);
  const y1 = clamp01(nums[3]);
  if (x1 <= x0 || y1 <= y0) return null;
  return [x0, y0, x1, y1];
}

export function formatNum(value: number): string {
  return Number(value).toFixed(4).replace(/\.?0+$/, '') || '0';
}

export function formatExpectedWithTol(
  expected?: number | null,
  tol?: number[] | null,
): string {
  if (expected === null || expected === undefined || !Number.isFinite(Number(expected))) {
    return '—';
  }
  const expStr = formatNum(Number(expected));
  if (!Array.isArray(tol) || tol.length !== 2) return expStr;
  const lo = Number(tol[0]);
  const hi = Number(tol[1]);
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return expStr;
  if (lo === 0 && hi === 0) return expStr;
  if (lo <= 0 && hi >= 0 && Math.abs(Math.abs(lo) - hi) <= 1e-9) {
    return `${expStr} ±${formatNum(hi)}`;
  }
  const hiStr = hi >= 0 ? `+${formatNum(hi)}` : `−${formatNum(Math.abs(hi))}`;
  const loStr = lo <= 0 ? `−${formatNum(Math.abs(lo))}` : `+${formatNum(lo)}`;
  return `${expStr} ${hiStr}/${loStr}`;
}
