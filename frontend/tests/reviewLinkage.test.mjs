import assert from 'node:assert/strict';
import test from 'node:test';
import { filterReviewItems, reviewGuidance, reviewOverview, issueLine, removeIssueLine, restoreReviewDraft } from '../src/reviewLinkage.ts';

const manual = { id: 'D1', status: 'manual_required', of: 'body', desc: '外壳倒角', reason: '图纸局部/工艺细节需人工确认' };
const shadow = { id: 'D2', status: 'verified_fail', shadow: true, detail: '孔距超出公差', measure: 'hole_pitch' };
const pcb = { id: 'P', status: 'manual_required', manual_category: 'pcb_reference' };
const pass = { id: 'S', status: 'verified_pass', shadow: true };

test('默认全量，已审、已标、待判断互斥，含折叠组及观测异常', () => {
  const items = [manual, shadow, pcb, pass];
  const reviews = { D1: { decision: 'confirmed' }, D2: { decision: 'flagged' } };
  assert.deepEqual(filterReviewItems(items, 'all', reviews), items);
  assert.deepEqual(filterReviewItems(items, 'judgment', {}), [manual, shadow, pcb]);
  assert.deepEqual(filterReviewItems(items, 'judgment', reviews), [pcb]);
  assert.deepEqual(filterReviewItems(items, 'confirmed', reviews), [manual]);
  assert.deepEqual(filterReviewItems(items, 'flagged', reviews), [shadow]);
  assert.deepEqual(filterReviewItems(items, 'manual', reviews), [manual, pcb]);
});

test('保留原始原因，指引区分几何、资料、匹配失败和盲读状态', () => {
  assert.match(reviewGuidance(manual), /图纸局部.*倒角/);
  assert.match(reviewGuidance(shadow), /孔距超出公差/);
  assert.match(reviewGuidance({ ...manual, source: 'external' }), /引用/);
  assert.doesNotMatch(reviewGuidance({ ...manual, status: 'unmatched' }), /3D 高亮/);
  assert.match(reviewOverview([manual, shadow, pcb], null), /未执行二次盲读/);
  assert.match(reviewOverview([pass], { status: 'consistent' }), /自动校验已全部通过/);
  assert.doesNotMatch(reviewOverview([pcb], null), /全部通过/);
  assert.doesNotMatch(reviewOverview([pass], { status: 'consistent', summary: { not_reviewable: 1 } }), /双读一致/);
});

test('只移除受管的预填行，手写同编号和改写过的行保留', () => {
  const line = issueLine(manual, null, 'R2');
  const handwritten = '手写 [D1] 保留\n' + line + '，请按第二页核实';
  assert.equal(removeIssueLine(`${handwritten}\n${line}`, line), handwritten);
  assert.equal(removeIssueLine(handwritten, line), handwritten);
});

test('恢复草稿时只清理当前修订已取消的自动行，保留手写修改和上次重跑意见', () => {
  const generated = issueLine(manual, null, 'R2');
  const previous = issueLine(manual, null, 'R1');
  const text = `${previous}\n手写补充\n${generated}`;
  const flagged = { D1: { decision: 'flagged', note: null } };
  assert.equal(restoreReviewDraft([manual], flagged, text, 'R2').draft, text);
  assert.equal(restoreReviewDraft([manual], {}, text, 'R2').draft, `${previous}\n手写补充`);
  assert.equal(restoreReviewDraft([manual], {}, text + '，已核实', 'R2').draft, text + '，已核实');
  assert.equal(restoreReviewDraft([manual], flagged, previous, 'R2').draft, `${previous}\n${generated}`);
});

test('同一检查项保留单项说明，不会把改写后的正文识别为自动行', () => {
  const manualLine = issueLine(manual, '手写说明', 'R2');
  const saved = restoreReviewDraft([manual], {}, manualLine, 'R2');
  assert.equal(saved.draft, manualLine);
  const edited = issueLine(manual, null, 'R2') + '，尺寸按第二页';
  const restored = restoreReviewDraft([manual], { D1: { decision: 'flagged' } }, edited, 'R2');
  assert.equal(restored.draft, edited);
  assert.equal(restored.autoLines.has('D1'), false);
});
