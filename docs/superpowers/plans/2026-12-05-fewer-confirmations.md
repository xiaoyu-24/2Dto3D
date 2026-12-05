# 提案与实施方案：减少“待确认”次数（每任务最多确认 1 次）与确认交互改进

- **日期**：2026-12-05
- **状态**：**已获用户审批，待实施**（审批结论见 §0）
- **分支**：`feat/fewer-confirmations`（基于 `dev` @ `3514345` 创建）。完成并验收后**合并回本地 `dev`**；**未经用户另行授权不得 `git push`、部署或同步线上**。
- **变更类型**：
  - 读图、建模提示词与工具集（[agent_runner.py](../../../backend/app/agent_runner.py)）
  - 评审料号比对口径（[reading_review.py](../../../backend/app/reading_review.py)）
  - 读图规格新增两个可选字段：`variant_selection`、`confirmation_history`（[reading_spec.py](../../../backend/app/reading_spec.py)，存于 JSON blob 内）
  - 三阶段编排的确认预算（[dynamic_work.py](../../../backend/app/dynamic_work.py)）；重跑时清空答复（[dynamic_routes.py](../../../backend/app/dynamic_routes.py)）
  - 任务详情确认框交互（[DynamicDetail.tsx](../../../frontend/src/DynamicDetail.tsx)、[style.css](../../../frontend/src/style.css)）
  - **不改数据库表结构**（保持 `014`）、**不改 API 路径与请求格式**、**不改权限**、**不涉及 FCStd**

---

## 0. 用户审批结论（2026-12-05）

1. **每个任务最多人工确认 1 次**（覆盖读图提问、评审分歧门禁、建模提问三个入口的总和）。
2. 系列/多型号图纸未指定型号时，**默认选主视图所绘规格，其次选规格表首个完整型号**。
3. 实测只跑 **5 张**图纸（见 §5.3）。
4. 新建分支实施，完成后合并到 `dev`。

---

## 1. 背景与根因

现状下 `gate` 模式的一张图纸有 **3 个互不知情的挂起入口**：

```mermaid
flowchart LR
  A["阶段1 读图\nrequest_user_confirmation"] -->|多规格/缺尺寸| Q1["确认 ①"]
  A --> B["阶段2 评审盲读\n分歧门禁 dynamic_work.py L368-L393"]
  B -->|料号/尺寸 disputed| Q2["确认 ②"]
  B --> C["阶段3 建模\nrequest_user_confirmation"]
  C -->|模型认为图面矛盾| Q3["确认 ③"]
  C --> D["独立验收 → 发布"]
```

| # | 根因 | 位置 | 实证 |
|---|---|---|---|
| R1 | 读图提示词写着“多规格无法裁决时提问”，缺少建模提示词已有的“系列图默认选型”规则 | [agent_runner.py L283](../../../backend/app/agent_runner.py#L283) vs [L35](../../../backend/app/agent_runner.py#L35) | — |
| R2 | 评审盲读时料号被脱敏（正确，零泄漏契约），评审读到图框通配模板；`_matches_pn_template` 要求**等长**，长度不等即判分歧 | [reading_review.py L243-L276](../../../backend/app/reading_review.py#L243-L276) | 本地任务 **178**：`user_hint=WLU3F0-1811G1190`，评审读出 `WLU3F0-181XX190`，判 disputed 并挂起 |
| R3 | 建模阶段仍带 `request_user_confirmation` 工具，规格冻结、评审通过后还会再问 | [agent_runner.py L263](../../../backend/app/agent_runner.py#L263)、[L936-L947](../../../backend/app/agent_runner.py#L936-L947) | 本地任务 **142 / 151 / 174**（151、174 的 `choices=[]`，候选只写在长句里） |
| R4 | `answer_text` 单字段覆盖，后续阶段只看到最后一次答复 | [dynamic_routes.py L151-L155](../../../backend/app/dynamic_routes.py#L151-L155) | — |
| R5 | 选项是 `<button>`，文字不可选中复制；点选项只填进输入框，还要再点提交 | [DynamicDetail.tsx L435-L463](../../../frontend/src/DynamicDetail.tsx#L435-L463) | — |

---

## 2. 领域契约检查（实施中不得违反）

| 契约 | 本方案的处理 |
|---|---|
| **零泄漏盲读** | **不改** `build_blind_review_payload` / `sanitize_review_desc` / `find_leaked_tokens`，评审仍看不到建模料号与数值；只调整**比对结果**口径（§3.3） |
| **统计与联动诚实** | 自动选型 `part_number.source="inferred"` 并写 `variant_selection.mode="auto"`；用户指定型号的料号项记 `user_specified`，**不得记为 `consistent`（双读一致）**；预算用尽后未确认的分歧在报告和界面中如实标注“未经人工确认，按建模读数执行”；未配评审仍显示“未执行二次盲读” |
| `manual_required` / `unmatched` / `not_applicable` 不计分母 | 不涉及，保持 |
| 已下线行为不得恢复 | 不涉及（`/api/projects*` 410、FCStd 排除均不动） |
| 权限红线 | 确认框仍只对 `canWrite` 用户显示提交入口；`reader` 只读可见，可复制 |
| `READING_PIPELINE_MODE` | `gate` / `shadow` / `legacy` 语义不变；确认预算对三种模式都生效 |

---

## 3. 后端实施细则

### 3.1 确认预算（R3、R4 的核心）——`dynamic_work.py` + `agent_runner.py`

**判定口径**：`confirmation_used = bool((row["answer_text"] or "").strip())`。`dynamic_run.answer_text` 非空，表示本轮任务已有一次人工答复。

1. `run_reading_phase`、`run_modeling_phase`、`run_drawing_agent` 新增关键字参数 `allow_confirmation: bool = True`。
   - 为 `False` 时，传给模型的 `tools` **剔除** `request_user_confirmation`（读图用 `READING_TOOLS` 去掉该项，建模用 `MODELING_TOOLS` / `TOOLS` 去掉该项）。
   - 同时在 intro 追加一行固定文案（单测断言其存在）：
     > `本任务已完成一次人工确认，不得再向用户提问；仍不确定之处请按最合理的工程值试建，并在 NOTES 中逐条写明「未经确认的试建假设：…」。`
   - 防御：若模型仍调用了 `request_user_confirmation`（部分模型会幻觉调用未提供的工具），**不得挂起**，回一条 `is_error=True` 的 `tool_result`。读图阶段文案为“本任务确认次数已用完，请直接调用 `submit_reading_spec`”；建模阶段为“本任务确认次数已用完，请按最合理值试建并调用 `build_and_verify_cad`”。
2. `run_dynamic_stage` 在调用上述三个函数时传 `allow_confirmation=not confirmation_used`。
3. **评审分歧门禁**（[dynamic_work.py L368-L393](../../../backend/app/dynamic_work.py#L368-L393)）：仅当 `not confirmation_used` 时才因冲突挂起；`confirmation_used` 时**直接进入建模**，`review_diff` 照常持久化，并在 `phase_steps` 追加：
   ```python
   {"index": 1, "kind": "review_conflicts_unconfirmed",
    "summary": f"本任务已用完人工确认次数：{n} 项分歧未经人工确认，按建模读数执行", "elapsed_ms": 0}
   ```
4. **首次提问的选项质量**：`request_user_confirmation` 的 schema 把 `choices` 加入 `required`，并设 `minItems: 2`；`description` 改为“每个选项须是可直接采用的完整答复（含具体数值或型号），用户点击即提交”。读图和建模提示词的“何时挂起”段落同步写明这一要求。服务端不做重试，模型仍给空 `choices` 时照常挂起，前端保留自由输入。
5. **答复历史（R4）**：
   - `normalize_and_validate_reading_spec` 新增可选参数 `confirmation_history: list[dict] | None`，非空时原样写入输出 `out["confirmation_history"]`。注意该函数会丢弃未知字段，必须显式透传。每项格式为 `{"round": int, "question": str, "answer": str}`。
   - `apply_user_confirmation_to_reading_spec` 在 `prev_spec.get("confirmation_history", [])` 后追加本次条目。`question` 取自上一轮 `pending_question.question`，需要从库里读出：在 `run_dynamic_stage` 开头的 SQL 中，从 `stage_event` 取最近一条 `kind='needs_confirmation'` 的 `detail.question`；取不到则填空串。
   - 读图阶段因提问而挂起、此时还没有规格时，答复会作为 `confirmation_answer` 再次进入 `run_reading_phase`。规格冻结后，在 `run_dynamic_stage` 中补写 `reading_spec["confirmation_history"] = [{"round": 1, "question": ..., "answer": answer_text}]`。
   - `format_reading_spec_for_modeling` 把 `confirmation_history` 逐条输出为“- 人工确认 #n：问 … / 答 …”，替代现有单条 `confirmation_answer` 行（保留旧字段兼容旧规格）。
6. **重跑重置预算**（[dynamic_routes.py L190-L196](../../../backend/app/dynamic_routes.py#L190-L196)）：`rerun_dynamic` 的 UPDATE 增加 `answer_text=NULL, answered_by=NULL, answered_at=NULL`。理由：重跑已清空读图规格，旧答复引用的尺寸 ID 已失效；而且重跑是用户主动重新开始，应重新获得 1 次确认机会。

### 3.2 读图阶段多规格自动选型（R1）——`agent_runner.py`

1. `READING_SYSTEM_PROMPT` 新增条目（措辞与建模提示词 L35 对齐）：
   - 用户补充提示指定了具体型号时，按该型号读取全部随型号变化的尺寸，`part_number.value` 填该型号。
   - 否则，若为系列/多规格图（料号含 `X`/`*` 通配或有规格表），**选主视图所绘规格；无法判断时选规格表首个完整具体型号**，`part_number.source="inferred"`，并提交 `variant_selection`。
   - 删去 L283 中“或多规格无法裁决”的提问条件，只保留“致命缺失尺寸”。
2. `SUBMIT_READING_SPEC_TOOL.input_schema.properties` 新增可选字段：
   ```json
   "variant_selection": {"type": "object", "properties": {
     "mode": {"type": "string", "enum": ["auto", "user_hint"]},
     "selected": {"type": "string"},
     "candidates": {"type": "array", "items": {"type": "string"}},
     "basis": {"type": "string"}}}
   ```
3. `normalize_and_validate_reading_spec` 透传并规范化 `variant_selection`：仅保留上述 4 个键；`candidates` 截断为最多 20 个；`mode` 非法时丢弃整个对象。
4. 建模提示词 L61 的“**多型号冲突**（且用户未指定型号）”同步删去，只保留“致命缺失尺寸”，与读图阶段口径一致。

### 3.3 料号比对口径（R2）——`reading_review.py`

1. `run_reviewer_crosscheck(...)` 与 `compare_reading_and_review(...)` 新增关键字参数 `user_hint: str | None = None`。`dynamic_work.py` 调用时传入 `row["user_hint"]`。
   - **`user_hint` 只用于比对，严禁拼进盲读载荷。** 需补充断言：载荷 `user_text` 中不含 hint 原文。
2. 料号判定顺序，在现有 L353 分支内实现：
   1. **用户指定**：`_norm_pn(user_hint) == _norm_pn(pn_expected)` 且非空时，`pn_status = "user_specified"`，`note = "用户指定型号；评审读数 {r_val 或 '无'}"`，**不加入 `conflicts`**。
   2. 完全相等时为 `consistent`（不变）。
   3. **通配模板（放宽为不等长）**：改造 `_matches_pn_template`，去掉 `len(concrete) != len(template)` 的硬门槛。每个通配段允许匹配 `1..(段长+2)` 个 `[A-Z0-9]` 字符，正则为 `[A-Z0-9]{1,n+2}`。现有“字面字符 ≥4 且字母数字 ≥2”的约束保留；`concrete` 本身含通配时仍返回 `None`。命中时判 `consistent` 并备注模板（保持现有逻辑）。
   4. 其他情况仍为 `disputed`（不变）。
3. 总结论 `overall` 只由 `conflicts` 与 `reviewer_error` 决定，`user_specified` 不影响。
4. `parse_confirmation_updates`（[reading_spec.py L641-L662](../../../backend/app/reading_spec.py#L641-L662)）只认 `status == "disputed"`，`user_specified` 天然不会被当作分歧，**无需改动**，但要补测试确认。
5. 验收报告（[agent_runner.py L378 附近](../../../backend/app/agent_runner.py#L378)）中料号行原样输出状态；`user_specified` 显示为“用户指定型号（未参与双读判定）”。

### 3.4 验收报告补充——`render_acceptance_report`

- `reading_spec.variant_selection.mode == "auto"` 时，输出“系列图自动选型：`{selected}`（依据：{basis}；候选：A / B / …）——模型推断，如需其他型号请在任务详情『改选型号重跑』”。
- 存在 `review_conflicts_unconfirmed` 场景（`review_diff.conflicts` 非空，且规格无对应 `user_confirmed` 修订）时，输出“以下 N 项双读分歧未经人工确认，按建模读数执行”及其列表。
- 出现 `confirmation_history` 时逐条列出人工确认记录。

---

## 4. 前端实施细则（`DynamicDetail.tsx` + `style.css`）

1. **选项一键续跑**：每个 `choices` 选项渲染为一行，包含：
   - 选项文本（`<span className="confirm-choice-text">`，CSS 设 `user-select: text`）；
   - “复制”小按钮（复用 L143 的 `copyText`，复制成功后显示 2 秒“已复制”）；
   - “按此续跑”按钮，仅 `canWrite` 时显示。点击后直接以该选项文本调用现有 `POST /tasks/{id}/dynamic/confirm`，复用 `submitAnswer` 的提交逻辑，可抽出 `submitAnswerText(text)`，`busy` 期间禁用。
   - 保留原有“填入输入框后修改再提交”的方式：点击选项文本即填入输入框。
2. **问题与冲突表可复制**：`.confirm-box-question` 与冲突表中建模/评审读数单元格设 `user-select: text`；问题文本右侧加“复制问题”按钮；冲突表每行“评审读数”旁加复制图标。
3. **预算提示**：确认框标题下加一行灰字“本任务仅需确认这一次，提交后系统将自动完成后续步骤”。
4. **自动选型徽标**：类型 `reading_spec` 扩展 `variant_selection?`。`mode === "auto"` 时，在任务头部现有“提示”徽标位置（L543 附近）显示“自动选型 **{selected}**”徽标，`title` 中列出候选。
5. **改选型号重跑**：现有重跑弹窗（L572 起）增加“目标型号提示（可选）”输入框，默认值为 `data.user_hint ?? ''`，提交时作为 `payload.user_hint` 发送（API 已支持 `user_hint`，见 [dynamic_routes.py L27](../../../backend/app/dynamic_routes.py#L27)）。自动选型徽标旁提供“改选型号重跑”链接，点击打开该弹窗。
6. 样式遵循现有 Linear 浅色规范与 `btn-sm` / `secondary` 类，不新增依赖。

---

## 5. 测试与验收（TDD：每项先写失败测试，再实现）

### 5.1 宿主机单测（新增或扩展）

`backend/tests/test_reading_spec_and_review_unit.py`：
- `test_pn_user_hint_marks_user_specified_not_conflict`：hint == 建模料号，评审读出模板或其他值 → `status=="user_specified"`，`conflicts` 不含 `part_number`，`overall=="consistent"`（无其他分歧时）。
- `test_pn_template_variable_length_match`：`WLU3F0-1811G1190` 对 `WLU3F0-181XX190`，以及对 `WLU3F0-181XXX190` → `consistent`。
- `test_pn_real_mismatch_still_disputed`（**负向回归**）：`WLU3F0-1811G1190` 对 `WLU3F0-2811G1190`，无 hint → `disputed`；hint 与建模料号不同 → 仍按原逻辑判定。
- `test_pn_template_guards_kept`：通配段超长（超过段长+2）、字面过短、`concrete` 含通配 → `None`。
- `test_blind_payload_never_contains_user_hint`：构造 hint 后断言载荷 `user_text` 中无 hint 原文。
- `test_variant_selection_normalized_and_preserved`、`test_confirmation_history_appended_on_v2`。
- `test_parse_confirmation_updates_ignores_user_specified_pn`。

`backend/tests/test_agent_runner_unit.py`：
- `test_reading_prompt_auto_selects_variant_and_no_multi_spec_question`：`READING_SYSTEM_PROMPT` 含“主视图所绘规格”“规格表首个”，且不含“多规格无法裁决时”。
- `test_modeling_prompt_no_multi_model_confirmation_trigger`。
- `test_confirmation_tool_removed_when_budget_used`：`allow_confirmation=False` 时，假客户端收到的 `tools` 名称中无 `request_user_confirmation`，且 intro 含固定文案。
- `test_hallucinated_confirmation_call_does_not_suspend`：`allow_confirmation=False` 时，模型仍调用该工具 → 不返回 `needs_confirmation`，下一轮收到 `is_error` 的 `tool_result`。
- `test_confirmation_choices_required_in_schema`。
- `test_acceptance_report_auto_variant_and_unconfirmed_conflicts`：报告含“系列图自动选型”和“未经人工确认”字样；未配评审时仍含“未执行二次盲读”（**负向回归**）。

### 5.2 容器集成测试（`backend/tests/test_dynamic_pipeline.py`）

- `test_gate_budget_read_question_then_review_conflict_does_not_suspend_twice`：假模型在读图阶段先提问 → 答复 → 重新读图得到规格 → 假评审给出分歧 → **不再挂起**，直接建模并发布；`stage_event` 中 `needs_confirmation` 恰好 1 条；`steps` 含 `review_conflicts_unconfirmed`。
- `test_gate_budget_modeling_question_blocked_after_review_confirmation`：评审分歧确认 1 次 → 建模阶段工具集不含提问工具 → 发布。
- `test_gate_first_conflict_still_suspends`（**负向回归**）：无任何确认时，真实尺寸分歧仍挂起，`choices` 仍为两个快捷项。
- `test_rerun_clears_answer_and_resets_budget`：重跑后 `answer_text IS NULL`，再次运行可以提问。
- 现有 `test_gate_mode_suspends_on_conflict_resumes_v2_*`、`test_gate_mode_adopt_reviewer_reading_*`、`test_shadow_mode_three_phase_pipeline_and_rerun_resets_reading` 必须继续通过。

### 5.3 5 张图实测（真实模型，约 30 万输入 token）

在 `output/eval/cases-5/` 放 5 个用例 JSON 副本（目录已被 `.gitignore` 忽略，**不得修改 `eval/cases/` 原件**）：

| 用例 | 运行方式 | 目的 |
|---|---|---|
| `wlu3f0-181xxx190` | 保留 hint | 复现任务 178：料号不得再挂起 |
| `wldbf0-1561g1208` | 保留 hint | 复现任务 151/174：最多确认 1 次，确认后必须跑完 |
| `wldcf9-03x1xx045` | 保留 hint | 系列图料号回归 + 尺寸打分对比 |
| `b200528f0` | 副本中 `hint` 改为 `null` | 无提示自动选型：不得因选型挂起，`variant_selection.mode=="auto"` |
| `wlt2f9-141xx0200` | 副本中 `hint` 改为 `null` | 同上 |

```powershell
docker compose up -d --build api worker web
python -u eval/run.py convert --cases output/eval/cases-5 --profile 5 --reviewer-profile 3 `
  --compare output/eval/20261204-220351-convert/results.json --strict-cross-family
```
（`--profile` / `--reviewer-profile` 的 id 以本机“模型配置”页实际值为准。）

**验收标准**：
1. 5 个任务中每个任务的 `needs_confirmation` 事件 **≤ 1**（查询 `stage_event`）。
2. `wlu3f0-181xxx190` **不得**因料号挂起，`part_number_diff.status ∈ {user_specified, consistent}`。
3. 两个无提示用例不得因“选哪个型号”挂起，详情页显示“自动选型”徽标，报告含自动选型说明。这两个用例的料号或尺寸分可能因选中型号不同而偏低，**不计入准确率对比**，只验证流程。
4. 若有任务挂起：在 Edge 详情页点一次“按此续跑”，之后必须**不再挂起**并最终发布或失败（失败需附原因）。
5. 3 个保留 hint 的用例，双读一致项通过率**不低于**基线 `20261204-220351-convert` 中同用例的结果；如有下降，逐项说明原因。
6. 在 `output/eval/<本次目录>/report.md` 末尾补充：每个用例的确认次数、前后对比、token 总量。

### 5.4 回归命令（全部须通过并记录退出码）

```powershell
$env:PYTHONPATH = "backend"
python -m pytest --noconftest --basetemp=output/tmp-pytest `
  backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py `
  backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py `
  backend/tests/test_eval_score_unit.py backend/tests/test_reading_spec_and_review_unit.py -v

docker compose -f compose.yaml -f compose.test.yaml run --rm tests `
  python -m pytest -v -p no:cacheprovider `
  --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py `
  --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py

npm --prefix frontend run build
```
基线：宿主机 `65 passed`；容器 `120 passed, 10 skipped`；前端构建退出码 `0`。新增用例后数量相应增加，**不得出现新的失败或跳过**。

### 5.5 Microsoft Edge 手工 / 自动化验证（Playwright `channel="msedge"`）

1. 待确认任务详情页：问题文本可拖选复制；“复制”按钮可用；“按此续跑”一次提交成功，任务回到排队状态。
2. 以 `reader` 登录：可见、可复制，但无“按此续跑”和输入框。
3. 自动选型任务：徽标显示正确；“改选型号重跑”弹窗带出 hint 输入框，提交后任务重跑。

---

## 6. 实施顺序与提交

1. 3.3 料号比对 → 2. 3.2 自动选型提示词与字段 → 3. 3.1 确认预算与答复历史 → 4. 3.4 报告 → 5. §4 前端 → 6. §5.4 回归 → 7. §5.3 五图实测与 §5.5 Edge 验证 → 8. 更新文档。
- 每完成一个大步可在本分支做本地提交（用户已授权本任务提交与合并 `dev`），提交信息格式参考 `feat(confirm): ...`。
- **文档同步**：在 [architecture-and-handoff.md](../../architecture-and-handoff.md) §4 契约列表新增一条“**每任务最多 1 次人工确认**；预算用尽后未确认分歧须在报告和界面中如实标注；重跑重置预算”；§3 模块地图的 `agent_runner.py` / `reading_review.py` 行补充一句即可。README 无需修改。
- 全部验收通过后：`git switch dev && git merge --no-ff feat/fewer-confirmations`，然后汇报。**不 push、不部署**。

## 7. 风险与回退

| 风险 | 缓解 |
|---|---|
| 自动选错型号 | 徽标 + 报告列出候选 + 一键改型号重跑 |
| 少问导致错误尺寸被发布 | 2A 内部自查与 3C 独立校验仍是阻塞门禁；首次确认机会仍保留给致命缺失尺寸 |
| 放宽模板匹配导致误判一致 | 每个通配段长度上限为段长+2，字面约束不变，并有负向回归测试 |
| 模型幻觉调用已移除的工具 | 服务端返回工具错误，不挂起（有单测覆盖） |
| 回退 | 本方案无数据库迁移，`git revert` 合并提交即可完整回退；已产生的 `variant_selection` / `confirmation_history` 字段旧代码会忽略 |

## 8. 实施者须向用户汇报的内容

实际执行的命令与退出码、各测试套件的通过/失败/跳过数、5 图逐用例确认次数与前后对比、Edge 验证结果、未验证项、合并到 `dev` 的提交哈希。
