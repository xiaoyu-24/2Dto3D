# 提案与实施方案：阶段 3C-Gate —— 收口最后两项误杀/假分歧并正式启用 `READING_PIPELINE_MODE=gate`

- **日期**：2026-12-04
- **状态**：已完成（2026-12-04；TDD 全部 3 项最小改动落地，宿主机 `63 passed`、容器 `118 passed, 10 skipped`、前端构建 `0`、Edge 4 场景全通过、20 图默认 `gate` 实测见 [gate_3c_report.md](../../../output/eval/20261204-220351-convert/gate_3c_report.md)，本地待统一提交）
- **变更类型**：CAD 省略视图角色感知与主缆段径向修正（`harness_view.py` + `build_cad.py`）+ 盲审 ID 大小写归一与缺项补全重试（`reading_review.py`）+ 默认门禁开关切换 `shadow → gate`（`compose.yaml` + `agent_runner.py`）；**不改数据库结构**（仍为 `014_reading_spec_verify`）、**不改外部 API 路径与前端交互**
- **前置基础**：本地保底提交 `f61914b`（阶段 0–3C-Shadow）+ 阶段 3C-v2 收敛实测 [shadow_3c_report.md](../../../output/eval/20261203-092902-convert/shadow_3c_report.md)（独立 STEP 校验已实现 `verified_fail=0`、`unmatched=0`、`missing_drawing_parts=0`、`63/63=100%`；料号跨家族盲审 `20/20=100%`、`reviewer_error=0`；容器 `113 passed`、宿主机 `55 passed`）
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-03-reading-spec-v2-convergence.md](2026-12-03-reading-spec-v2-convergence.md)

---

## 1. 背景与最后两项阻塞根因（经日志与源码逐行证实）

阶段 3C-v2 已使 **独立 STEP 几何校验子门禁达到零误报零失配**（`verified_fail=0`、`unmatched=0`、`63/63=100%`），并清零了全部 9 例通配料号误报与 `reviewer_error`。在最终切入默认 `READING_PIPELINE_MODE=gate` 前，实测数据仅余 **2 处精准代码缺陷**：

| # | 阻塞现象（3C-v2 实测） | 定位到的精确源码根因 |
|---|---|---|
| 1 | 2 份复杂线束 `e200916071b` 与 `wl-b03-y50` 均已通过 STEP 回读、2A 内部自查与全部冻结 `PART_MANIFEST` 校验，却都在生成 HTML 省略视图阶段被 `HARNESS` 贯通校验误杀失败 | [cad_runner/scripts/harness_view.py](../../../cad_runner/scripts/harness_view.py#L9-L104)：<br>① 未接收 `part_manifest` 角色，直接用 `_CABLE_INTERIOR_RE` 正则匹配名称，导致 `e200916071b` 的热缩管 `shield_sleeve`（`role="sleeve"`）命中 `"shield"` 被误判为未贯通屏蔽层；<br>② 用整根线缆全长 `outer_box` 的最大宽/高估算 `cable_r`（L60–64），在 `wl-b03-y50` 这类 Y 型弯曲分支线束上 `outer_box` 横向膨胀数十毫米，把分支胶壳 `p_four`、压线扣 `splices`、布基胶带 `cloth_tape`、标签 `label`、端子 `usb_pins` 全部吞进 `in_radial_cable`，导致 `non_wire_enclosures` 失效并集体误判为“端头假贴片”！ |
| 2 | 4 份完全正确的图纸（`b200528f0`、`e200916071b`、`m08xxx-02-010`、`wl-b21-672`）在盲审中被判 `disputed`，其 14 条分歧项**全部为 `reviewer_value=None, note=""`**（占全部 5 份 `disputed` 的 80%） | [backend/app/reading_review.py](../../../backend/app/reading_review.py#L299-L303) & [L423-L444](../../../backend/app/reading_review.py#L423-L444)：<br>① `rev_by_id` 仅做大小写敏感精确键查找（`wl-b21-672` 用小写 `d2..d9`，而提示词示例为大写 `"D1"`），且不支持 `items` 字典格式；<br>② `run_reviewer_crosscheck()` 解析到任意合法 JSON 即 `break`，**未检查请求的 `key_items` ID 是否齐全**，导致 `deepseek-flash` 漏回部分项或大小写不一致时未触发重试，直接把漏回项静默标为 `reviewer_value=None` 的假分歧。 |

> **注：3C-v2 中的另外 2 例 `needs_confirmation`（`wldbf0-1561g1208` 图面错标 `1.25 mm` 装不下 `Ø3.05` 孔、`e200916077b` 标题栏「套厚度 0.8 mm」与 `1.0 mm` 节距物理冲突）属于高价值真实图纸矛盾检出，在 `gate` 模式下本就应当挂起请工程师确认，并非缺陷。**

---

## 2. 最小化技术方案

### 2.1 修复 `harness_view.py` 角色感知与主缆段径向基准（`cad_runner/scripts/harness_view.py`、`build_cad.py`）
1. **`build_cad.py`（[L378](../../../cad_runner/scripts/build_cad.py#L378)）**：调用 `prepare_harness` 时透传 `part_manifest=manifest`（保持默认参数 `part_manifest=None` 向后兼容旧调用方）。
2. **`harness_view.py` 修正主缆中心与半径基准（L60–65）**：
   - 将 `outer_name` 的 `local_shapes[outer_name]` 先裁切到省略直线段 `z ∈ [0, span]`（复用 `clip` 逻辑，若截段非空取其包围盒 `span_box`），以此计算该直线段真实轴心 `(cx, cy)` 与半径 `cable_r = max(diameter / 2.0, span_box.xlen / 2.0, span_box.ylen / 2.0)`；
   - 在 Y 型/弯折分支线束上，`span_box` 仅反映直线省略段的真实线径（如 3–6 mm），不再被偏离主轴的分支外包络拉爆，分支胶壳、压线扣与端头端子自然落于主缆截面外或被各自连接器包裹。
3. **`harness_view.py` 优先使用 `part_manifest` 语义角色（L79–104）**：
   - 定义 `_NON_CABLE_INTERIOR_ROLES = frozenset({"outer_shell", "metal_shell", "insulator", "pin", "seal", "sleeve", "fastener", "plate", "other"})` 与 `_CABLE_INTERIOR_ROLES = frozenset({"cable_core", "shield", "cable_jacket"})`；
   - 遍历 `parts` 检查 `non_through` 时：
     - 若 `part_manifest` 中该部件 `role in _NON_CABLE_INTERIOR_ROLES`（如 `shield_sleeve` 的 `sleeve`、`p_four` 的 `outer_shell`、`splices` 的 `fastener`、`usb_pins` 的 `pin`）→ **直接跳过，绝不误判为线缆内部假贴片**；
     - 若 `role in _CABLE_INTERIOR_ROLES` → 满足 `in_axial_cable and in_radial_cable and one_side_only` 即严格判定为未贯通内部层假贴片（不因连接器覆盖而放水）；
     - 若 `role == "conductor"` → 仅当 `not covered_by_connector`（暴露在无胶壳保护的裸线端假贴片）时判为 `non_through`，允许 2A 规范要求的连接器内部转弯导线（如 `plug_wires`、`socket_wires`）；
     - 若无 `part_manifest`（兼容历史脚本）：沿用 `_CABLE_INTERIOR_RE` 与 `covered_by_connector` 逻辑，但排除显式非缆层词（`sleeve|shrink|套管|热缩|tape|胶带|label|标签|clip|splice|压线`）。

### 2.2 修复 `reading_review.py` 大小写不敏感匹配与缺项补全重试（`backend/app/reading_review.py`）
1. **新增 `_extract_review_items_map(review_json)`**：
   - 支持 `items` 为标准列表 `[{"id": ..., ...}]` 或对象字典 `{"d2": {...}}`；
   - 统一以 `str(raw_id).strip().strip("`").lower()` 为键索引；`compare_reading_and_review()` 按 `did.strip().lower()` 查询。
2. **新增完整性校验与 1 次零泄漏补全重试（`run_reviewer_crosscheck()`）**：
   - 在 `attempt == 0` 解析到合法 JSON 后，立即检查：
     - `missing_pn = bool(key_items.get("include_part_number") and not isinstance(parsed.get("part_number"), dict))`
     - `missing_ids = [it["id"] for it in key_items.get("items") or [] if it["id"].strip().lower() not in rev_map]`
   - 若 `missing_pn` 或 `missing_ids` 非空：
     - 保留已成功解析的 `first_parsed`（绝不丢弃首轮已读出项）；
     - 追加 1 轮极简补全提示（**仅包含缺失的精确 `id` 字符串，绝不附带任何建模数值/料号**，并经过 `find_leaked_tokens()` 零泄漏校验！）：
       `你上一次返回的 JSON 缺少以下检查项，请严格沿用原样 id 字符串补齐并仅输出合法 JSON：缺失 items id = [...]（若需补料号请含 part_number）。`
     - 将第二次返回结果合并入 `first_parsed`（补齐缺失项，不覆盖首轮已返回项）。
   - 若重试后仍缺失或模型明确返回 `status="uncertain"` → 仍严格标 `disputed`（并在 `note` 写明 `"评审未返回该检查项"` 而非空字符串），绝不静默通过。

### 2.3 正式切换默认运行模式为 `gate`（保留一键回退开关）
1. [compose.yaml](file:///d:/projects/2Dto3D/compose.yaml#L15)：`READING_PIPELINE_MODE: ${READING_PIPELINE_MODE:-gate}`（需回退时仅在 `.env` 设 `READING_PIPELINE_MODE=shadow` 并重启即可，零代码改动）。
2. [backend/app/agent_runner.py](file:///d:/projects/2Dto3D/backend/app/agent_runner.py#L17)：`get_reading_pipeline_mode()` 默认值由 `"shadow"` 更新为 `"gate"`（合法值仍为 `gate` / `shadow` / `legacy`）。
3. 核查现有测试套件（`backend/tests/test_dynamic_pipeline.py`、`test_multi_provider.py` 等）：确保所有依赖 `shadow` 或 `legacy` 行为的用例显式通过 `monkeypatch.setenv("READING_PIPELINE_MODE", ...)` 指定模式，不依赖隐式默认值；同时确认默认 `gate` 下的核心端到端用例全绿。

---

## 3. TDD 测试计划与 3C-Gate 验收条件

### 3.1 自动化测试（先写失败测试 Red，再实现 Green）
1. **`backend/tests/test_cad_runner_unit.py` 新增 3 项真实 CadQuery 回归用例**：
   - 正例 1：`e200916071b` 风格线束含 `shield_sleeve`（`role="sleeve"`，局部套在 P1 端屏蔽线上）+ 贯通 `cable_shield`（`role="shield"`）→ `build_pair()` 通过不误杀；
   - 正例 2：`wl-b03-y50` 风格 Y 型分支线束（主缆在 `omit` 段外偏折 + 分支 `p_four`/`splices`/`cloth_tape`）→ `build_pair()` 通过不误杀；
   - 负例 3（防削弱门禁）：在 P2 端头仅建 1 mm `cable_core` 或 `shield` 假贴片（未列入 `HARNESS['cable_parts']`）→ 依然被 `harness_view.py` 严格拦截报错！
2. **`backend/tests/test_reading_spec_and_review_unit.py` 新增 4 项单测**：
   - 大小写不一致（spec 为 `d2`/`d4`，评审返回 `D2`/`D4`）与字典型 `items` 正确匹配 `consistent`；
   - 首轮评审漏回部分 `id` 时自动触发 1 次补全重试、合并首轮与次轮结果且补全提示词通过 `find_leaked_tokens()` 零泄漏断言；
   - 重试后仍缺项严格判 `disputed` 且 `note` 非空（`"评审未返回该检查项"`），绝不静默通过；
   - `get_reading_pipeline_mode()` 默认返回 `"gate"`，环境变量 `shadow` / `legacy` 正常生效。
3. **全量回归**：容器后端 pytest、宿主机 CAD/评测 pytest、`npm --prefix frontend run build` 退出码均为 `0`。

### 3.2 本地 `gate` 部署、Microsoft Edge E2E 与 20 图 `3C-Gate` 实测
- `docker compose up -d --build` 重建本地栈，验证 `api` / `worker` 均运行于 `READING_PIPELINE_MODE=gate`、`/api/health` 返回 `{"ok":true}`、`alembic_version = 014_reading_spec_verify`。
- Microsoft Edge（Playwright `channel="msedge"`）：验证 `gate` 模式下任务详情与人工确认冲突页（含点击「按评审读数修正」续跑后界面展示 `读图 v2`），清理临时 E2E 测试数据。
- **20 张冻结测试集 `3C-Gate` 全流程实测**：
  ```powershell
  python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family
  ```
  生成 `gate_3c_report.md` 对比 **3A → 3C-Shadow → 3C-v2 → 3C-Gate** 四轮结果，重点核验：
  1. `e200916071b` 与 `wl-b03-y50` 均不再被 `harness_view.py` 误杀，恢复发布；
  2. 盲审缺项型假争议由 `4/20` 降至 **`0/20`**；
  3. 独立 STEP 门禁在 `gate` 阻塞模式下保持 **`verified_fail = 0`、`unmatched = 0`**，若有建模尺寸初版偏离（如 `gb-power-cord` `c13_length`）则记录 `gate` 触发自修复重做的实证；
  4. 如实列出全部进入 `needs_confirmation` 的用例及其原因（验证均为真实图面矛盾或真实读数分歧，非工具假阳性）。

---

## 4. 获批后可直接复制给执行方的开工提示词

> 若你批准修复上述最后 2 处根因并正式开启默认 `READING_PIPELINE_MODE=gate`，直接复制以下提示词发给执行方即可（本次不执行 `git commit` / `git push` / 线上部署，待 20 图 `3C-Gate` 实测审查通过后再统一提交）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-04-stage-3c-gate-readiness.md`（阶段 3C-Gate：修复复杂线束 `harness_view` 误杀与盲审缺项重试两处根因，并正式将默认模式切换为 `READING_PIPELINE_MODE=gate`）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

1. **分支与保护**：
   - 先运行 `git status --short --branch`，确认位于 `feat/eval-testset`（非 `dev`/`local`/`master`），保护已完成的保底提交 `f61914b` 与 3C-v2 改动，严禁触碰根目录 `nul`。
   - **严格边界**：不改数据库迁移（保持 `014_reading_spec_verify`）、不涉 FCStd、不削弱端头假贴片拦截与零泄漏盲读红线；**严禁执行 `git commit`、`git push` 或线上 GCP 部署**。

2. **先写失败测试（Red），再按提案第 2 节实施 3 项最小改动（Green）**：
   - **2.1 `cad_runner/scripts/harness_view.py` 与 `cad_runner/scripts/build_cad.py`**：
     - `build_cad.py:write_html()` 调用 `prepare_harness` 时透传 `part_manifest=manifest`；
     - `prepare_harness(..., part_manifest=None)` 改以 `outer_name` 在省略直线段 `z ∈ [0, span]` 内的截段确定真实主缆轴心 `(cx, cy)` 与半径 `cable_r`（消除 Y 型/弯折分支线束径向膨胀误伤）；
     - 按 `part_manifest[name]["role"]` 精准区分：非缆层角色（`outer_shell`/`metal_shell`/`insulator`/`pin`/`seal`/`sleeve`/`fastener`/`plate`/`other`）跳过假贴片检查；`cable_core`/`shield`/`cable_jacket` 严格检查贯通；`conductor` 仅拦截无连接器壳体包裹的端头假片；无 `part_manifest` 旧脚本保留正则并排除 `sleeve|shrink|套管|热缩|tape|胶带|label|标签|clip|splice|压线`。
     - 先在 `backend/tests/test_cad_runner_unit.py` 写并跑通 3 项正反例（`shield_sleeve` 放行、Y 型分支放行、P2 端 1 mm 假贴片仍严格拦截）。
   - **2.2 `backend/app/reading_review.py`**：
     - 实现 `_extract_review_items_map()` 支持列表/字典型 `items` 及 `id` 大小写不敏感查找；
     - 在 `run_reviewer_crosscheck()` 首轮解析到合法 JSON 后校验是否遗漏 `part_number` 或任何 `key_items["items"]` ID：若有遗漏则自动触发 1 次零泄漏补全重试（补全提示须经 `find_leaked_tokens()` 校验），将补全项合并入首轮结果；重试后仍缺失的项严格判 `disputed` 且写入非空 `note="评审未返回该检查项"`。
     - 先在 `backend/tests/test_reading_spec_and_review_unit.py` 写并跑通大小写匹配、缺项补全合并、零泄漏校验与重试仍缺项判 `disputed` 4 项用例。
   - **2.3 正式切换默认模式为 `gate`（保留 `.env` 回退能力）**：
     - `compose.yaml` 默认值改为 `READING_PIPELINE_MODE: ${READING_PIPELINE_MODE:-gate}`；
     - `backend/app/agent_runner.py` `get_reading_pipeline_mode()` 默认值改为 `"gate"`；
     - 核查并适配既有测试中隐式依赖 `shadow` 默认值的用例（显式设置 `READING_PIPELINE_MODE`），保证全部 `shadow` / `gate` / `legacy` 回归用例通过。

3. **全量验证、Edge 复验与 20 图 `3C-Gate` 实测（全部记录命令与退出码）**：
   - 宿主机 CAD 与评测单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py backend/tests/test_reading_spec_and_review_unit.py -v`（需要时加 `PYTHONPATH=backend`）
   - 容器后端全量集成测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py`
   - 前端构建：`npm --prefix frontend run build`
   - 重建本地栈并验证默认 `gate`：`docker compose up -d --build`（确认 `api`/`worker` 内 `READING_PIPELINE_MODE=gate`、`/api/health` 200、`alembic_version = 014_reading_spec_verify`）。
   - Microsoft Edge E2E（Playwright 显式指定 `channel="msedge"`）：验证 `gate` 模式下确认冲突对照表、点击「按评审读数修正」续跑升版 `读图 v2` 及非管理员隐藏红线，并清理临时测试数据。
   - **20 张冻结测试集 `3C-Gate` 全流程实测**：运行 `python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family`，生成 `gate_3c_report.md` 对比 3A / 3C-Shadow / 3C-v2 / 3C-Gate 四轮核心指标（重点核查 `e200916071b`/`wl-b03-y50` 恢复情况、盲审缺项清零、`gate` 独立校验自修复案例及全部 `needs_confirmation` 明细归因）。

4. **收尾汇报**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、阶段 3 最终状态、对比表追加 `3C-Gate` 列及实测结果/退出码）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查 `3C-Gate` 实测结果，切勿执行 `git commit`、`git push` 或线上部署。
```
