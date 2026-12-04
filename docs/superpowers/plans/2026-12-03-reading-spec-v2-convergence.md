# 提案与实施方案：阶段 3C-v2 —— 3C-Shadow 审查缺陷修复与 3C-Gate 准入收敛

- **日期**：2026-12-03
- **状态**：已完成本地保底提交（`f61914b`）、5 项收敛实现、全量测试与 20 图实测（2026-12-03）；3C-Gate 启用收口见 [2026-12-04-stage-3c-gate-readiness.md](2026-12-04-stage-3c-gate-readiness.md)
- **变更类型**：针对 3C-Shadow 20 图实测与代码审查暴露的 5 项精准问题做最小化修复与回归验证，不改数据库结构（仍保持 `014_reading_spec_verify`）、不改外部 API 路径、暂保持 `READING_PIPELINE_MODE=shadow`；待 20 图复跑达到准入门槛后再审批切入 `3C-Gate`
- **前置基础**：阶段 3C-Shadow 实测报告 [shadow_3c_report.md](../../../output/eval/20261203-001914-convert/shadow_3c_report.md)（`19/20` 发布、`reading_spec` 20/20、盲读 20/20、独立校验 353 项）
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-reading-spec-and-independent-verify.md](2026-12-02-reading-spec-and-independent-verify.md)

---

## 1. 背景与待收敛问题清单

阶段 3C-Shadow 在 20 张冻结测试集上的实测与独立代码审查共定位出 **5 项在开启 `3C-Gate` 前必须修干净的具体问题**（均已由真实数据或代码行号证实）：

| # | 类别 | 问题与根因 | 实测影响 |
|---|---|---|---|
| 1 | **`gate` 逻辑 Bug（代码审查发现）** | [dynamic_work.py](../../../backend/app/dynamic_work.py#L385) 在 `gate` 挂起确认时提供快捷按钮 `"按评审读数修正"`，但 [reading_spec.py](../../../backend/app/reading_spec.py#L536-L586) 的 `parse_confirmation_updates()` 未识别该选项，返回空字典 `{}`；同时点击 `"确认按建模读数执行"` 未将冲突料号的 `source` 升为 `user_confirmed` | 在 `gate` 模式下点击「按评审读数修正」静默失效，升版 `v2` 仍沿用错误建模旧值 |
| 2 | **3A 准确率回退根因（代码审查发现）** | [agent_runner.py](../../../backend/app/agent_runner.py#L255-L266) 的 `READING_SYSTEM_PROMPT` 未复用 3A 的标准推荐 `part_id` 词表与拆件规范（如 `coupling_nut`、`rear_nut`、`gland_nut`、`o_ring`、`cable_seal`、`heat_shrinks`、`pins`），导致读图把螺母/密封件合并进主体或起非常规名，建模照搬后冲抵 3A 成果；同时 [reading_spec.py](../../../backend/app/reading_spec.py#L438) 仅对 `extent`/`pitch` 调 `calibrate_bbox()`，跳过了矢量页上 34 项带数值的 `manual`/`count` 尺寸 | 图纸标注通过率由 3A 的 `99%` 跌至 `90%`，零件 ID 精确命中 `80 → 44`；矢量校准仅 `17/495` |
| 3 | **`of` / `extent.rank` / `pitch` 规格约束缺口（Shadow 暴露）** | 读图模型写出 `of="assembly"`（12 条）、dict 型 `of`（`flg-8050` 2 条单实体孔距）及缺 `rank` 的 `extent`（`wldcf9-03x110059` `body_height` 按默认 `max` 误报 `9.6` vs `7.4`） | 产生全部 `14/14` `unmatched` 与 `1/2` `verified_fail` 误报 |
| 4 | **阵列单件长度 vs 整组包络语义混用（Shadow 暴露）** | `0119-0595-001-header` 中 `pins` 是 5 根插针 Compound，用整组外接包围盒最大边测单针长 `14.0 mm` 实测出阵列总跨度 `16.98 mm` | 产生另 `1/2` `verified_fail` 结构性误报 |
| 5 | **通配料号比对口径与评审 JSON 截断（Shadow 暴露）** | 9 份多规格图纸中建模输出具体料号（如 `M08A03-02-010`），评审读取图框通配模板（如 `M08XXX-02-010`），100% 呈精确位置通配匹配却被判 `disputed`；`b040108m0` 评审在 `max_tokens=4096` 下触发 `reviewer_error` | 若直接开 `gate`，将引发 9 份无谓挂起与 1 例解析错误 |

---

## 2. 最小化技术方案

### 2.1 修复 `parse_confirmation_updates()` 与 `v2` 人工确认语义（`backend/app/reading_spec.py`）
- 识别 **采纳评审读数**（命中 `"按评审"` / `"采纳评审"` / `"评审读数"`）：
  - 若 `review_diff["part_number_diff"]` 为 `disputed` 且 `reviewer_value` 非空 → 写入 `updates["part_number"] = reviewer_value`；
  - 遍历 `review_diff["item_diffs"]` 中 `status == "disputed"` 的项：若 `measure in ("extent", "single_solid_extent", "pitch", "count")` 且 `reviewer_value` 为有限数值 → 写入 `updates["dimensions"][id] = {"value": reviewer_value}`（`count` 项同时联动更新对应单一 `parts[].expected_solids` 避免触发 `count_matches_part_solids` 自洽冲突！）；若评审值为 `None` 则保留原值并标记 `source = "user_confirmed"`（由用户后续补充或手工核对）。
- 识别 **确认按建模读数执行**（命中 `"按建模"` / `"确认"` / `"按原图"` / `"采纳"` / `"不变"` / `"为准"`）：
  - 若 `review_diff["part_number_diff"]` 为 `disputed` → 写入 `updates["part_number"] = {"source": "user_confirmed"}`（显式升为 `user_confirmed` 保留建模料号）；
  - 将全部 `disputed_ids` 显式保留原值并升为 `source = "user_confirmed"`。
- 保留显式键值覆盖（如 `D1=848`、`料号=WL-B21-672` 或 JSON 对象）最高优先级，覆盖在上述快捷语义之上。

### 2.2 统一 3A 标准 `part_id` 词表并扩展矢量校准覆盖（`backend/app/agent_runner.py`、`backend/app/reading_spec.py`）
- 在 `backend/app/agent_runner.py` 中抽取唯一常量 `STANDARD_PART_ID_VOCABULARY`（复用 3A 已验证的 4 组推荐标准 ID：`housing`/`plug_body`/`overmold`/`inner_mold`/`insulator`/`metal_shell`/`cap`/`cover`/`flange_plate`/`midplate`、`coupling_nut`/`rear_nut`/`gland_nut`/`clamp`/`solder_tabs`/`splices`、`pins`/`contacts`/`terminals`/`sockets`/`center_pin`/`pin_l`/`pin_n`/`pin_e`/`conductors`/`plug_wires`/`socket_wires`、`cable_jacket`/`cable_shield`/`drain_wire`/`heat_shrinks`/`strain_relief`/`o_ring`/`cable_seal`/`core_<color>`），同时嵌入 `SYSTEM_PROMPT` 与 `READING_SYSTEM_PROMPT`，零重复维护。
- 在 `READING_SYSTEM_PROMPT` 中明确 4 条读图约束：
  1. 图面可见的独立结构件（前端锁紧螺母 `coupling_nut`、尾端压紧螺母 `rear_nut`/`gland_nut`、密封圈 `o_ring`/`cable_seal`、热缩套管 `heat_shrinks`、插针组 `pins` 等）必须各自独立列项，严禁合并成一个笼统外壳；
  2. 测量整体外包络必须写 `of="*"`（严禁写 `"assembly"` 或字典对象）；
  3. `measure="extent"` / `"single_solid_extent"` 必须显式给出 `rank`（`"min"` / `"mid"` / `"max"`）；多实体阵列（如 `pins`、`contacts`）测单根长度/直径用 `"single_solid_extent"`，测整组外包络用 `"extent"`；单实体内部孔位间距设 `measure="manual"`，不要设 `"pitch"`；
  4. 多分支线束（如 Y 型线束）中分支壳体和端头端子保持清晰命名，仅把沿主线缆贯通的层归入线缆外被/屏蔽/芯线（辅助缓解 `wl-b03-y50` 建模期 `HARNESS` 混淆）。
- 在 `backend/app/reading_spec.py` 中扩展 `calibrate_bbox()` 触发范围：不仅 `extent`/`pitch`，凡 `val_num is not None` 的 `single_solid_extent`、`manual`、`count` 尺寸同样尝试矢量坐标校准（保持 `max_center_dist=0.25` 与精确数值校验防误匹配）。

### 2.3 `of` 归一化与 `extent.rank` / `pitch` 强校验（`backend/app/reading_spec.py`）
- `of` 清洗规则：
  - 若 `raw_of` 是 `dict`（例如模型输出 `{"part_id": ..., "feature": ...}`）→ 立即抛 `ValueError`（明确提示：`of` 必须是 `"*"`、单个 `part_id` 或 `part_id` 列表；单实体上的孔距/局部特征请设 `measure="manual"`）；
  - 若 `raw_of` 是字符串且 `.lower()` 属于 `{"assembly", "all", "overall", "whole", "entire_assembly", "product"}` → 自动归一化为 `"*"`。
- `extent` / `single_solid_extent` 强校验：
  - `rank` 缺失（`None`）时抛 `ValueError`（要求显式指定 `"min"` / `"mid"` / `"max"`，若无法确定三维主次轴请改设为 `measure="manual"`）。
- `pitch` 实体数前置检查（加入 `_run_consistency_checks` 或直接 `ValueError`）：
  - 当 `measure == "pitch"` 且 `of` 引用的零件在 `parts_by_id` 中 `sum(expected_solids) < 2` 时，直接抛 `ValueError`（明确提示：`pitch` 仅适用于至少 2 个独立实体的中心距，单实体内部孔距请设为 `measure="manual"`）。

### 2.4 新增多实体单件外包络原语 `single_solid_extent`（`cad_runner/scripts/independent_verify.py` + `reading_spec.py` + `reading_review.py` + `agent_runner.py`）
- `VALID_MEASURES` 与 `SUBMIT_READING_SPEC_TOOL` 新增 `"single_solid_extent"`。
- `cad_runner/scripts/independent_verify.py` 实现 `measure == "single_solid_extent"`：
  - 若 `of` 未命中或 `expected is None` → `unmatched`（与 `extent` 一致）；
  - 展开 `of_shapes` 全部独立 `Solid`（`solids = [s for sh in of_shapes for s in _get_solids(sh)]`），对每个独立 `Solid` 分别计算 `sorted((xlen, ylen, zlen))[rank]`；
  - 若全部实体实测值均落在 `[expected + tol[0] - 1e-6, expected + tol[1] + 1e-6]` → `verified_pass`（`measured` 记平均值/代表值，保留 3 位小数）；
  - 否则 → `verified_fail`（`measured` 记偏差最大实体的实测值，并在 `detail` 与 `blocking_details` 指明实测范围 `[min_v, max_v]`）。
- `reading_review.py` 将 `single_solid_extent` 纳入盲读筛选集合与数值公差比对（与 `extent` 一致）。

### 2.5 安全通配料号比对与评审截断容错（`backend/app/reading_review.py`）
- 新增 `_is_template_part_number_match(concrete: str, template: str) -> bool`：
  - 规范化两者（去空白转大写）；
  - 仅在两者**长度完全相等**且 `template` 含至少 1 个受控通配位（`'*'`，或连续 `XX+`，或数字/连字符夹持的单个 `X` 如 `03X11`）时启用；
  - 将受控通配位转为 `[A-Z0-9]`、其余字符做字面精确转义；要求非通配固定字面字符至少 `4` 个（防止 `"XXXXXXXX"` 等退化通配蒙混过关），且 `concrete` 不含 `'*'`；
  - 双向检查 `_is_template_part_number_match(modeling_pn, reviewer_pn)`：命中时判 `part_number_diff.status = "consistent"` 并写入清晰 `note = f"具体型号匹配图面通配模板 {reviewer_pn}"`；
  - 真实字符错读（如 `0119-0595-001` vs `D119-0595-001`，`D` 非通配符）与长度不符仍严格判 `disputed`！
- `run_reviewer_crosscheck()` 中 `max_tokens` 由 `4096` 提高至 `8192`，降低多检查项图（如 `b040108m0`）响应被截断导致 `reviewer_error` 的概率。

---

## 3. 验收标准（TDD + 20 图 3C-v2 Shadow 复跑准入门槛）

### 3.1 自动化测试（先写失败测试 Red，再实现 Green）
1. `backend/tests/test_reading_spec_and_review_unit.py` 新增用例：
   - `parse_confirmation_updates("按评审读数修正", ...)` 正确覆盖冲突的 `part_number` 与 `dimensions`（含 `count` 联动 `expected_solids`），且 `"确认按建模读数执行"` 将冲突 `part_number` 与尺寸一并标 `user_confirmed`；
   - `of="assembly"` / `"all"` 自动归一 `"*"`；dict 型 `of` 抛 `ValueError`；`extent` 缺 `rank` 抛 `ValueError`；单实体 `pitch` 抛 `ValueError`；带数值的 `manual`/`count` 在矢量页命中 `vector_calibrated`；
   - 通配料号比对：9 类真实通配模板（`A3962A-**-A5WA-P`、`M08XXX-02-010`、`WLDCF9-03X110059`、`B200528F0-2XX1XXX01` 等）匹配对应具体料号判 `consistent`；反例 `0119-0595-001` vs `D119-0595-001`、`"MAX232"` vs `"MA1232"`、`"XXXXXXXX"` 全部严格判 `disputed`。
2. `backend/tests/test_independent_verify_unit.py` 新增真实 OCCT 用例：
   - 5 根长 `14.0 mm`、阵列跨度 `16.98 mm` 的 `pins` Compound：`single_solid_extent(rank="max", value=14.0)` 判 `verified_pass`；故意把其中 1 根缩短到 `10.0 mm` 时判 `verified_fail`（`gate` 模式阻塞）。
3. `backend/tests/test_dynamic_pipeline.py` 新增 `gate` 端到端回归：
   - 模拟评审发现尺寸/料号错误 → 挂起确认 → 调用 `/api/tasks/{id}/dynamic/confirm` 提交 `"按评审读数修正"` → 验证 `reading_spec` v2 实际采纳了评审值且 `source == "user_confirmed"`，随后成功续跑发布。
4. 全量回归（容器 pytest + 宿主机 CAD/评测 pytest + `npm --prefix frontend run build`）全部通过。

### 3.2 20 图 3C-v2 Shadow 实测准入门槛（达标后再单独审批切 `gate`）
- 重建本地服务（保持 `READING_PIPELINE_MODE=shadow`），重跑 20 张冻结测试集：
  ```powershell
  python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family
  ```
- 对比 3A 基线（`20261202-190339-convert`）与 3C-Shadow 首轮（`20261203-001914-convert`），产出新版 `shadow_3c_report.md` 并核查以下准入指标：
  1. 转换发布率恢复 **`20/20`（或 ≥19/20 且零 3C 导致失败）**，`part_manifest` 合规 **100%**；
  2. 图纸标注通过率由 `90%` 回升至 **`≥97%`**，`part_id` 精确命中显著回升；
  3. 平台独立校验 **`unmatched = 0`**、`verified_fail` 误报清零；
  4. 评审盲读 9 例通配料号误报清零、`reviewer_error = 0`（同时保留对 `wldbf0-1561g1208` `1.25` vs `12.5` 等真实图面错标的检出）；
  5. 矢量坐标校准命中数较首轮（`17`）明显提升。

---

## 4. 获批后可直接复制给执行方的开工提示词（含 Step 0 本地保底提交）

> 本提示词已按你“先做一笔本地 `git commit` 保底”的授权，将**纯本地保底提交**列为第 0 步（仅暂存已验收代码与文档目录，显式排除根目录 `nul` 及 `.gitignore` 私有数据，**严禁 `git push`**），再进入阶段 3C-v2 的 TDD 修复与 20 图 Shadow 复跑验证。

```markdown
确定，按以下两步顺序执行：先为已完成验收的阶段 0–3C-Shadow 做一笔纯本地 `git commit` 保底，再开工执行提案 `docs/superpowers/plans/2026-12-03-reading-spec-v2-convergence.md`（阶段 3C-v2 收敛与 3C-Gate 准入验证）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

0. **本地 `git commit` 保底（仅此一笔本地提交，严禁 `git push`，严禁动 `nul`）**：
   - 先运行 `git status --short --branch`，确认当前位于 `feat/eval-testset`（非 `dev`/`local`/`master`）。
   - 使用显式路径暂存（**严禁使用 `git add -A` 或 `git add .`**，避免触碰根目录 `nul` 或意外纳入私有文件）：
     `git add -- .gitignore backend cad_runner compose.yaml docs eval frontend`
   - 运行 `git diff --cached --name-only` 逐项复核：确认暂存列表**不含** `nul`、`.env`、`output/`、`eval/cases/`、`eval/drawings/`、`*.local.md`。
   - 执行一笔纯本地保底提交（不推送）：
     `git commit -m "feat: complete stages 0-3C-shadow (single workspace, eval baseline, 2A audit gate, 3A part contract, 3B reviewer guard, 3C shadow pipeline)"`
   - 提交后运行 `git status --short --branch` 与 `git log -n 2 --oneline` 确认基线干净（仅剩未追踪的 `nul`）。此后整个 3C-v2 过程结束前**不要再执行 `git commit`、`git push` 或线上部署**。

1. **先写失败测试（Red），再按提案第 2 节完成 5 项精准修复（Green）**：
   - **2.1 `backend/app/reading_spec.py`**：
     - 修复 `parse_confirmation_updates()`：完整支持 `"按评审读数修正"`（将 `review_diff` 中 `disputed` 的 `part_number` 与 `dimensions` 评审值回填并标 `user_confirmed`，`count` 项联动更新单一 `parts[].expected_solids`）及 `"确认按建模读数执行"`（将冲突 `part_number` 与尺寸均标 `user_confirmed`），显式键值/JSON 覆写优先级最高。
     - 补充 `of` 归一化与校验：`"assembly"`/`"all"`/`"overall"`/`"whole"`/`"entire_assembly"`/`"product"` 归一为 `"*"`；拒绝 dict 型 `of`；`extent`/`single_solid_extent` 强制 `rank in ("min","mid","max")`；`pitch` 强制目标 `expected_solids` 合计 `>= 2`。
     - 扩展矢量校准范围：带数值的 `single_solid_extent`、`manual`、`count` 尺寸一并调用 `calibrate_bbox()`。
   - **2.2 `backend/app/agent_runner.py`**：
     - 抽取唯一常量 `STANDARD_PART_ID_VOCABULARY` 同时注入 `SYSTEM_PROMPT` 与 `READING_SYSTEM_PROMPT`，要求将可见的 `coupling_nut`、`rear_nut`/`gland_nut`、`o_ring`/`cable_seal`、`heat_shrinks`、`pins` 等独立列项；明确 `of="*"`、`rank` 必填、阵列单件用 `single_solid_extent`、单实体孔距用 `manual`。
     - `SUBMIT_READING_SPEC_TOOL` 的 `measure` 枚举增加 `"single_solid_extent"`。
   - **2.3 `cad_runner/scripts/independent_verify.py`**：
     - 新增 `measure == "single_solid_extent"`：遍历 `of` 内每个独立 `Solid` 测其单件包围盒排序边长，全部在 `[expected+tol[0], expected+tol[1]]` 内判 `verified_pass`，否则判 `verified_fail` 并报告范围。
   - **2.4 `backend/app/reading_review.py`**：
     - 将 `"single_solid_extent"` 纳入盲读关键项筛选与公差比对；
     - 实现安全位置通配匹配 `_is_template_part_number_match()`（`*`、连续 `XX+`、数字/连字符夹持的 `X`，要求等长且固定字面字符 ≥ 4），消除多规格图框通配模板误报，同时保证 `0119` vs `D119`、`"MAX232"` vs `"MA1232"`、全 `X` 仍严格判 `disputed`；
     - 将 `run_reviewer_crosscheck()` 的 `max_tokens` 由 `4096` 提至 `8192`。
   - **2.5 补齐提案第 3.1 节全部 TDD 单元测试与 `gate` 端到端确认回归**（`test_reading_spec_and_review_unit.py`、`test_independent_verify_unit.py`、`test_dynamic_pipeline.py`、`test_agent_runner_unit.py`）。

2. **全量自动化验证与 20 图 3C-v2 Shadow 复跑（全部记录命令与退出码）**：
   - 确保 Docker Desktop 与本地容器运行正常后，重建本地服务（保持默认 `READING_PIPELINE_MODE=shadow`）：`docker compose up -d --build`（确认 `alembic_version = 014_reading_spec_verify` 且 `/api/health` 200）。
   - 容器后端测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py`
   - 宿主机 CAD 与评测单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v`
   - 前端构建校验：`npm --prefix frontend run build`
   - **20 张冻结测试集 3C-v2 Shadow 复跑**：运行 `python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family`，产出新版 `shadow_3c_report.md`，逐项对比 3A 基线、3C-Shadow 首轮与 3C-v2 的 5 项准入指标（发布率、图纸标注通过率与 `part_id` 精确命中、`unmatched`、`verified_fail`、盲读分歧与 `reviewer_error`、矢量校准数、三阶段耗时与 token）。

3. **收尾汇报**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照与 3C-v2 复跑对比结果、命令与退出码）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查 3C-v2 数据后再决定是否审批开启 `READING_PIPELINE_MODE=gate`，切勿对 3C-v2 改动执行新的 `git commit` 或 `git push`。
```
