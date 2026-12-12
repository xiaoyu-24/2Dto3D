export type ReviewSourceKind = 'drawing' | 'rule' | 'user_confirmed' | 'user_supplied' | 'external' | 'inferred';

export type ManualCategory = 'geometry' | 'wiring' | 'pcb_reference' | 'test' | 'compliance' | 'revision' | 'other';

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
  of_face?: string | null;
  to?: string | string[] | null;
  to_face?: string | null;
  axis?: string | null;
  mode?: string | null;
  direction?: string | null;
  count?: number | null;
  expected?: number | null;
  tol?: number[] | null;
  measured?: number | null;
  status: string;
  shadow?: boolean;
  manual_category?: ManualCategory | string | null;
  source: string;
  ref?: string | null;
  ext_ref?: string | null;
  non_blocking_external?: boolean;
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
  new_measures_mode?: string;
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
  if (norm === 'external') {
    return { kind: 'external', label: '外部资料', cls: 'is-external' };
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
  item: Pick<IndependentVerifyItem, 'status' | 'of' | 'to' | 'measure'> & { source?: string },
  availablePartIds: Iterable<string>,
): PartResolveResult {
  if (String(item.source || '').trim().toLowerCase() === 'external') {
    return { kind: 'none', partIds: [] };
  }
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

export function safeHttpsUrl(raw: string | null | undefined): string | null {
  const s = String(raw || '').trim();
  return /^https:\/\/\S+$/i.test(s) ? s : null;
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

export const NON_GEOMETRY_MANUAL_CATEGORIES = new Set<ManualCategory>(['pcb_reference', 'test', 'compliance', 'revision']);

export const MANUAL_CATEGORY_META: Record<ManualCategory, { label: string; cls: string }> = {
  geometry: { label: '几何疑点', cls: 'is-cat-geometry' },
  wiring: { label: '接线与针位', cls: 'is-cat-wiring' },
  pcb_reference: { label: '推荐 PCB 布局 / 焊盘（非模型实体）', cls: 'is-cat-pcb-reference' },
  test: { label: '试验与电性能', cls: 'is-cat-test' },
  compliance: { label: '材料合规', cls: 'is-cat-compliance' },
  revision: { label: '版本与标题栏', cls: 'is-cat-revision' },
  other: { label: '其他人工项', cls: 'is-cat-other' },
};

const VALID_MANUAL_CATS = new Set<string>(['geometry', 'wiring', 'pcb_reference', 'test', 'compliance', 'revision', 'other']);
const WHOLE_ALIASES = new Set<string>(['assembly', 'all', 'overall', 'whole', 'entire_assembly', 'product']);
const PCB_ID_RE = /(?:^|_)pcb(?:_|$)|(?:^|_)land_pattern(?:_|$)|(?:^|_)footprint(?:_|$)/i;
const PCB_REFERENCE_KW = [
  'pcb', 'land pattern', 'recommended layout', 'pcb layout', 'pcb footprint',
  '推荐开孔', '印制板布局', '印制板', '线路板布局', '线路板开孔',
  '焊盘', '方焊盘', '信号焊盘', '固定焊盘', '触点焊盘', '槽焊盘',
];
const PCB_ENTITY_CONFLICT_KW = [
  '壳体', '外壳', '本体', '基座', '绝缘座', '绝缘体', '塑胶',
  '焊脚', '焊尾', '引脚', '插针', '针尖', '中心针', '接触体', '端子',
  '固定脚', '固定焊片', '定位柱', '金属壳', '金属件', '屏蔽壳', '挡壁', '插口',
  '弹片', '平片', '弯片', '线材', '线束', '导体', '线缆', '螺母', '螺钉', '压盖', '密封圈',
  '导通', '通断', '针序', '针位', '接线', '线序', '原理图', '电路图',
  '标题栏', '一般线性公差', '线性通差', '一般角度公差', '角度栏',
  '内部形状', '内部走向', '实物核对', '配合高度', '轮廓度',
  'housing', 'connector body', 'pin length', 'solder tail', 'terminal', 'metal shell', 'contact pin',
];
const TEST_KW = [
  '测试', '试验', '实测', '电测', '电性能', '耐压', '绝缘电阻', '绝缘阻抗',
  '接触电阻', '导通阻抗', '过渡电阻', '冲击电压', '拉力', '保持力', '插入力',
  '拔出力', '插拔', '摇摆', '盐雾', '机械寿命', 'ip67', 'ip68', '工作温度',
  '储存温度', '短路', '断路', '目检', '外观允收', '检验基准', '额定', 'kgf',
  'mω',
];
const COMPLIANCE_KW = [
  'rohs', 'reach', 'hsf', 'ul94', 'ccc', '环保', '合规', '材证', '材料',
  '材质', '镀层', '镀金', '镀锡', '表面处理', '阻燃', '包装', '装箱', '纸箱',
  'pe袋', '热封袋', '防水袋', '扎带', '扎丝', '盘尺寸', '标签', '标识', '线标',
  '印字', 'gb/t', 'iec', 'ipc-whma', '来料', '黄铜', 'pa66',
];
const REVISION_KW = [
  '版次', '版本', '发行版', '受控', '文控', '标题栏', '订货号', '订货码',
  '选型', '变更', '母版', '图号', '料号', 'dwg.no', 'rev:', 'sheet:', '系列标题',
];
const WIRING_KW = [
  '接线', '线序', '针序', '线色', '芯色', '并线', '极性', '针位', '端位', '测通',
  '导通', '通路', '连通', '剥线', '汽剥', '上锡', '修剪', '剪净', '不接线',
  '开关通断', 'pin1', '1→1', '火线', '零线', '地线', '屏蔽通路', 'nc只表示',
  'nc', '线规', 'awg',
];
const GEOMETRY_KW = [
  '孔径', '孔距', '间距', '跨距', '中心距', '中心线', '轴线', '端面', '基准',
  '伸出', '外露', '偏移', '高度', '宽度', '厚度', '料厚', '长度', '总长',
  '外径', '内径', '直径', '半径', '螺纹', '牙距', '螺距', '倒角', '圆角',
  '台阶', '轮廓度', '焊脚', '焊尾', '针尖', '定位柱', '定位孔', '长圆孔',
  '插口', '焊盘', 'pcb', '公差', 'it11', '朝向', '同向', '截面积', '槽轮廓',
  '板边', '基座', '背壁', '吸取面', '插合', '尺寸', '外缘', '排距', '孔位',
  '针距', '扁销', '方焊盘',
];

function hasAnyKeyword(text: string, keywords: string[]): boolean {
  return keywords.some((k) => text.includes(k));
}

function hasConcretePartOf(of: string | string[] | null | undefined): boolean {
  if (!of) return false;
  if (Array.isArray(of)) {
    return of.some((entry) => {
      const s = String(entry || '').trim();
      return Boolean(s) && s !== '*' && !WHOLE_ALIASES.has(s.toLowerCase());
    });
  }
  const s = String(of).trim();
  return Boolean(s) && s !== '*' && !WHOLE_ALIASES.has(s.toLowerCase());
}

function isPcbReferenceFallback(
  text: string,
  itemId: string,
  isDimension: boolean,
  of: string | string[] | null | undefined,
): boolean {
  if (hasConcretePartOf(of)) return false;
  if (hasAnyKeyword(text, PCB_ENTITY_CONFLICT_KW)) return false;
  if (hasAnyKeyword(text, PCB_REFERENCE_KW)) return true;
  if (isDimension && itemId && PCB_ID_RE.test(itemId)) return true;
  return false;
}

export function resolveManualCategory(
  item: Pick<IndependentVerifyItem, 'manual_category' | 'desc' | 'reason' | 'detail' | 'expected' | 'of'> & { id?: string },
): ManualCategory {
  const raw = String(item.manual_category || '').trim().toLowerCase();
  if (VALID_MANUAL_CATS.has(raw)) {
    if (raw === 'pcb_reference' && hasConcretePartOf(item.of)) {
      return 'geometry';
    }
    return raw as ManualCategory;
  }
  const text = `${item.desc || ''} ${item.reason || item.detail || ''}`.toLowerCase();
  const isDimension = (item.expected !== null && item.expected !== undefined) || Boolean(item.of);
  const itemId = String(item.id || '');
  if (isDimension) {
    if (isPcbReferenceFallback(text, itemId, true, item.of)) return 'pcb_reference';
    if (hasAnyKeyword(text, GEOMETRY_KW)) return 'geometry';
    if (hasAnyKeyword(text, WIRING_KW)) return 'wiring';
    if (hasAnyKeyword(text, TEST_KW)) return 'test';
    if (hasAnyKeyword(text, COMPLIANCE_KW)) return 'compliance';
    if (hasAnyKeyword(text, REVISION_KW)) return 'revision';
    if (item.expected !== null && item.expected !== undefined) return 'geometry';
    return 'other';
  }
  if (hasAnyKeyword(text, TEST_KW)) return 'test';
  if (hasAnyKeyword(text, COMPLIANCE_KW)) return 'compliance';
  if (hasAnyKeyword(text, REVISION_KW)) return 'revision';
  if (hasAnyKeyword(text, WIRING_KW)) return 'wiring';
  if (isPcbReferenceFallback(text, itemId, false, item.of)) return 'pcb_reference';
  if (hasAnyKeyword(text, GEOMETRY_KW)) return 'geometry';
  return 'other';
}

export function isNonGeometryManualItem(item: IndependentVerifyItem): boolean {
  if (item.status !== 'manual_required') return false;
  return NON_GEOMETRY_MANUAL_CATEGORIES.has(resolveManualCategory(item));
}

export function needsHumanJudgment(item: IndependentVerifyItem): boolean {
  if (item.status === 'verified_fail' || item.status === 'unmatched') return true;
  if (item.status === 'manual_required') {
    return !NON_GEOMETRY_MANUAL_CATEGORIES.has(resolveManualCategory(item));
  }
  return false;
}

export type PartitionedReviewItems = {
  autoItems: IndependentVerifyItem[];
  geometryManual: IndependentVerifyItem[];
  wiringOtherManual: IndependentVerifyItem[];
  pcbReferenceManual: IndependentVerifyItem[];
  nonGeometryManual: IndependentVerifyItem[];
  judgmentCount: number;
};

export function partitionReviewItems(items: IndependentVerifyItem[]): PartitionedReviewItems {
  const autoItems: IndependentVerifyItem[] = [];
  const geometryManual: IndependentVerifyItem[] = [];
  const wiringOtherManual: IndependentVerifyItem[] = [];
  const pcbReferenceManual: IndependentVerifyItem[] = [];
  const nonGeometryManual: IndependentVerifyItem[] = [];
  let judgmentCount = 0;

  for (const it of items) {
    if (needsHumanJudgment(it)) judgmentCount += 1;
    if (it.status !== 'manual_required') {
      autoItems.push(it);
      continue;
    }
    const cat = resolveManualCategory(it);
    if (cat === 'geometry') {
      geometryManual.push(it);
    } else if (cat === 'pcb_reference') {
      pcbReferenceManual.push(it);
    } else if (NON_GEOMETRY_MANUAL_CATEGORIES.has(cat)) {
      nonGeometryManual.push(it);
    } else {
      wiringOtherManual.push(it);
    }
  }

  return {
    autoItems,
    geometryManual,
    wiringOtherManual,
    pcbReferenceManual,
    nonGeometryManual,
    judgmentCount,
  };
}
