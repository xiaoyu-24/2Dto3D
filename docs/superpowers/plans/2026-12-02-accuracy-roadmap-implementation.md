# 2D 图纸转 3D 准确性改进总体实施方案

- **日期**：2026-12-02
- **依据文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[eval/README.md](../../../eval/README.md)
- **文档定位**：将六步路线细化为可落地的架构设计、文件改动清单、数据结构、边界约束、TDD 测试用例与验收门禁，供实施方按阶段执行。**本文属于实施蓝图，不代替各阶段的产品变更审批**；涉及产品流程、API、数据库、建模契约或发布门禁的子阶段，仍须在开工前按 `AGENTS.md` 获明确授权。
- **当前分支参考**：`feat/eval-testset`（评测草稿所在分支）；直角插头接线专项提交 `a571120` 位于本地 `feat/plug-internal-wiring`。

---

## 0. 全局红线与既有契约

所有阶段的实施均不得突破以下边界：

1. **交付物契约**：平台仅交付离线单文件 3D HTML、STEP 与验收报告；**FCStd 不纳入任何产物、验收、存储或发布范围**。
2. **线束真实尺寸契约**：线束 STEP 必须按图纸 1:1 真实全长建模，`HARNESS` 断线省略仅用于 HTML 展示，严禁截短 STEP。
3. **不削弱既有门禁**：保留现有 CAD 沙箱白名单（`cad_runner/sandbox.py`）、STEP 回读一致性校验（`read_back`）、实体封闭校验（`check_solids`）、查看器部件上限与长宽比校验（`check_ux_quality`）、工程物理合理性校验（`check_engineering_sanity`）、人工确认续跑（`needs_confirmation`）与全局角色权限隔离（按前置 0 步取消多项目后执行）。
4. **模型双角色与逐次不同源**：
   - **建模模型**：上传/重跑时选择，未选则取全局默认供应商（系统兜底 `deepseek-flash`，见 `backend/app/model_config.py:19`）。
   - **评审模型**：从已配置全局供应商中选择，须与**该次实际使用的建模模型**不同源（不同厂商/模型家族，同家族不同档位不算不同源）。评审模型只输出读数、疑点与分歧，不能判定通过或删除独立检查项。
5. **不缩小分母刷指标**：人工项、未匹配项、存疑项均独立记录与展示，严禁计入通过率；报告须同时给出覆盖率/有效项占比与负例回归结果。
6. **验证规范**：所有前端与浏览器自动化验证统一使用 **Microsoft Edge**（Playwright 显式指定 `channel="msedge"`），不使用 Google Chrome；遵循 TDD（先写失败测试再实现）。
7. **Git 与发布规范**：实施前须检查 `git status --short --branch`，不在 `dev`/`local`/`master` 直接编辑；提交、推送、部署与文件删除均须另行授权。

---

## 1. 总体实施顺序与审批门禁

按评审决定，实施顺序为 **阶段 0（单工作区合并前置重构）→ 阶段 1 续跑闭环（路线第 1 步）→ 阶段 2（路线第 2 步）→ 阶段 3（3A → 3B → 3C）→ 阶段 4（路线第 5 步）→ 阶段 5（路线第 6 步）→ 阶段 6（路线第 4 步，推迟）**。

```mermaid
flowchart TD
  S0["阶段 0（前置重构）\n取消多项目，合并为单一全局工作区\n统一全局三角色 + 评测批次 is_eval 标记"]
  S1["阶段 1（路线第 1 步）\n盲读交叉核对（已完成）+ 负例（已完成）\n+ 复用全局模型跑完 convert 基线对照"]
  S2["阶段 2（路线第 2 步）\n2A 通用几何内部自查（主，旁路）\n2B 投影定性比对（辅，可选试验）"]
  S3A["阶段 3A（路线第 3 步-1）\n零件身份约定 Part ID Contract"]
  S3B["阶段 3B（路线第 3 步-2）\n产品内评审模型与逐次不同源校验"]
  S3C["阶段 3C（路线第 3 步-3）\n矢量坐标校准 + 读写分离 + 双读 + 独立校验与覆盖检查"]
  S5["阶段 4（路线第 5 步）\n高频系列参数化生成器（可选快车道）"]
  S6["阶段 5（路线第 6 步）\n审核页面原图区域与 3D 零件联动"]
  S4["阶段 6（路线第 4 步，推迟）\n规则库与修正闭环（样本足够后启动）"]

  S0 --> S1 --> S2 --> S3A --> S3B --> S3C --> S5 --> S6 --> S4
```

| 实施阶段 | 对应路线 | 触及范围 | 是否影响线上发布 | 审批门禁 |
|---|---|---|---|---|
| 阶段 0（前置） | 单工作区重构 | DB 迁移 `012`、全局权限与供应商 API、前端去项目化、`eval/run.py` | 是（权限与路由重构） | **独立提案审批**（见[专项提案](2026-12-02-single-workspace-unification.md)） |
| 阶段 1 | 第 1 步 | `eval/`、`backend/tests/`（仅评测工具） | 否 | 核心已完成；阶段 0 落地后直接接续 `convert` |
| 阶段 2 | 第 2 步 | `cad_runner/scripts/`、`eval/`（先只读旁路） | 旁路否；接门禁是 | 旁路开工需授权；**接入 `/build` 门禁另提审批** |
| 阶段 3A | 第 3 步-1 | 提示词、CAD 作业契约、`build_cad.py`、`score.py` | 是（建模契约） | **独立提案审批** |
| 阶段 3B | 第 3 步-2 | DB 迁移、供应商/上传 API、前端选择器 | 是（配置与上传） | **独立提案审批** |
| 阶段 3C | 第 3 步-3 | 预处理、读图/建模拆分、独立校验与覆盖检查 | 是（核心主流程） | **独立提案审批**（先旁路后门禁） |
| 阶段 4 | 第 5 步 | `cad_runner/generators/`、路由分流 | 是（可选生成通道） | **独立提案审批** |
| 阶段 5 | 第 6 步 | `viewer.html`、`DrawingViewer`、`DynamicDetail`/`PreviewModal` | 否（展示与审核） | **独立提案审批** |
| 阶段 6 | 第 4 步 | 纠正归档表、版本化规则引擎 | 是（读图补全） | **推迟至样本达标后另提提案** |

---

## 2. 阶段 1（路线第 1 步）：测试集交叉核对、按项评分与对照基线

### 2.1 目标与边界
- 将 20 份草稿（239 项检查）通过与建模模型不同源的**评审模型**完成真正盲读的交叉核对，形成“AI 交叉核对基线”。
- 改造 `eval/score.py` 为按项状态统计，引入负例集验证打分器不会放行错误模型。
- 修复 `backend/tests/test_eval_score_unit.py` 复跑超时问题，建立稳定可复跑的单元测试。
- 2026-12-02 补充：原计划通过新建「准确率测试」项目隔离评测，但多项目导致供应商密钥无法共享；已改为先执行阶段 0（[单工作区合并提案](2026-12-02-single-workspace-unification.md)），合并后再直接复用全局模型供应商跑完本步的 `convert` 对照基线，并通过 `is_eval=TRUE` 标记使评测批次在日常界面默认隐藏。
- **非目标**：不修改核心建模逻辑或线上发布门禁。

### 2.2 关键设计决策与防泄漏陷阱

1. **核心陷阱：原答案 `desc` 与 `where` 泄露标准答案**
   - 现状检查发现，现有草稿（如 `eval/cases/wl-b21-672.json`）的 `desc` 和 `where` 中直接写明了期望值（如 `"整体总长（插芯前端面到线尾端面，48 + 800）"`、`"线缆外径 OD 4.5"`、`"插针数量 4"`、`"1# 800±20"`）。若直接将 `desc`/`where` 发给评审模型，盲读将完全失效。
   - **方案**：在 `eval/crosscheck.py` 中实现**盲读脱敏器（Blind Prompt Sanitizer）**：
     - 仅向评审模型传递：① 原图整页图像；② 从 `where` 中解析出的归一化 `[x0, y0, x1, y1]` 局部放大裁切图（坐标保留，说明文字不原样透传）；③ 脱敏后的几何查询目标（去掉括号内算式、数值、公差 `±...`、型号字符串及 `source` 分类）；④ 明确告知预期返回格式（数值+单位 / 整数计数 / 布尔存在性 / 料号字符串 / 无法确认）。
     - 对 `part_numbers`：仅提供整页图与标题栏放大图（以及 `hint`，若非空），绝不传入 `case["part_numbers"]`。
     - 单元测试强制断言：发给评审模型的 prompt 文本中不得出现被测项的 `value` 字符串（对于长度 ≥ 2 位或带小数的维度值）以及 `case["part_numbers"]`、`drawing_error` 字样。
2. **不同源家族判定（共用模块 `model_family`）**
   - `project_model_profile.provider_type` 包含 `openrouter` 与 `custom`（见 `backend/app/model_config.py:20`），仅凭 `provider_type` 无法识别实际模型家族（例如 OpenRouter 可路由 `deepseek/*`、`anthropic/*`、`google/*`）。
   - **判定顺序**：① 解析 `model_name`（去除 `<vendor>/` 前缀后转小写，匹配规范家族词表：`deepseek`、`claude`→`anthropic`、`gpt`/`o1`/`o3`/`o4`→`openai`、`gemini`→`google`、`qwen`→`qwen`、`glm`→`zhipu`、`kimi`/`moonshot`→`moonshot`）；② 若未命中且 `provider_type` 为单一厂商（`deepseek`/`anthropic`/`openai`/`qwen`），采用 `provider_type`；③ 其余归为 `unknown`。
   - **判定规则**：仅当 `family(modeling) != "unknown"`、`family(reviewer) != "unknown"` 且两者不等时，才认定为“不同源”；同家族不同档位（如 `deepseek-flash` 与 `deepseek-reasoner`）明确判为同源并拒绝。
   - 阶段 1 先实现在 `eval/model_family.py`，阶段 3B 提升至 `backend/app/model_family.py` 供产品复用。
3. **核对判定规则（严格按评审决定：不投票）**
   - `extent` / `pitch`：`|reviewer_value - item["value"]| <= item["tol"]` → `consistent`，否则 `disputed`。
   - `count`：`reviewer_value == item["value"]` → `consistent`，否则 `disputed`。
   - `exists` / `touch`：评审模型独立确认图纸存在该特征或按接线表应有该连接 → `consistent`，否则 `disputed`。
   - `manual`：不参与自动数值打分，标记 `review.status = "manual_skip"`，原样保留为人工项。
   - `part_numbers`：评审读出的规范化料号（去空格大写）命中 `case["part_numbers"]` → `consistent`，否则 `disputed`。
   - 评审模型返回 `uncertain` / 无法辨认 / 解析失败 → 一律标记 `disputed`，绝不静默通过。
4. **按项统计与防缩分母指标**
   - `eval/score.py` 默认模式（不加 `--include-drafts`）：
     - 仅 `review.status == "consistent"` 的非 `manual` 项进入 `drawing` / `omitted` / `drawing_error` 通过率分母。
     - `review.status == "disputed"` 的项输出状态 `disputed`（中文“存疑”），单独成表，不计入通过率。
     - 报告新增两项防缩分母指标：**有效核对占比**（`consistent / (consistent + disputed)`）与**自动可测占比**（`scored / total_items`）。
     - 报告头部同时记录**建模模型列表**与**答案评审模型列表**，若检测到两者存在同源家族，在报告顶部输出显著警告并可在 `--strict-cross-family` 模式下以非零码退出。

### 2.3 数据结构变更（`eval/cases/*.json` 向后兼容）

```json
{
  "id": "wl-b21-672",
  "verified_by": "ai-crosscheck:<reviewer_model>@2026-12-02",
  "draft_model": null,
  "part_number_review": {
    "status": "consistent",
    "model": "<reviewer_model>",
    "model_family": "anthropic",
    "reviewed_at": "2026-12-02",
    "read_value": "WL-B21-672",
    "note": ""
  },
  "items": [
    {
      "id": "overall_length",
      "kind": "extent",
      "value": 848,
      "tol": 20,
      "source": "drawing",
      "review": {
        "status": "consistent",
        "model": "<reviewer_model>",
        "model_family": "anthropic",
        "reviewed_at": "2026-12-02",
        "read_value": 848.0,
        "unit": "mm",
        "evidence_page": 1,
        "evidence_bbox": [0.318, 0.143, 0.693, 0.166],
        "note": ""
      }
    }
  ]
}
```

### 2.4 文件改动清单

| 文件路径 | 操作 | 职责 |
|---|---|---|
| `eval/model_family.py` | 新增 | 模型家族识别与不同源校验（支持 OpenRouter / custom 模型名解析） |
| `eval/crosscheck.py` | 新增 | 评审模型盲读脚本：读取 `eval/cases/*.json` + `eval/drawings/`，脱敏构造 prompt + 局部放大图，复用 `DeepSeekClient` 协议调用评审模型，回写 `review` / `verified_by` 并生成核对差异报告 `output/eval/<ts>-crosscheck/crosscheck_report.md` |
| `eval/make_negatives.py` | 新增 | 负例生成器：基于真实已发布 STEP（优先任务 36）与合成装配生成 ≥5 类故障 STEP（总长缩水、少 1 根插针、插针平移脱离导体 2 mm、删除锁紧螺母、针距偏移），放入 `output/eval/negatives/` |
| `eval/score.py` | 修改 | ① 校验新字段 `review` 与 `part_number_review`；② 按项状态过滤 `consistent` vs `disputed`；③ 报告增加存疑项明细表、有效核对占比、模型双角色与同源检查；④ 预留 `part_ids` 精确匹配接口（兼容阶段 3A） |
| `eval/run.py` | 修改 | ① 随阶段 0 取消 `--project`/`--ensure-project`，改调全局 `/api/batches`，`convert` 模式自动携带 `is_eval=true`；② 把实际建模模型信息、耗时、token 完整落盘；③ 透传 `--strict-cross-family` 给 `score.py` |
| `backend/tests/test_eval_score_unit.py` | 修改 | ① 将 `BUILD_STEP` 改为 `module` 级 fixture 解决重复启动 OCCT 超时问题；② 新增用例：按项 `consistent`/`disputed` 分流、同源模型告警、全部 5 类负例 STEP 判 `fail`、盲读脱敏器无答案泄漏、`model_family` 边界用例 |

### 2.5 实施步骤与运行命令

1. **先写/修测试（TDD Red）**：在 `backend/tests/test_eval_score_unit.py` 补全按项统计、同源检查、脱敏与负例断言，确认当前失败。
2. **实现与绿灯（TDD Green）**：实现 `eval/model_family.py`、`eval/crosscheck.py`、`eval/make_negatives.py` 并更新 `eval/score.py`、`eval/run.py`。
3. **验证单元测试**：
   ```powershell
   D:\projects\3D\.venv-cad\Scripts\python.exe -m pytest backend/tests/test_eval_score_unit.py -v
   ```
4. **验证负例回归**：生成负例运行目录并执行 `score.py`，确认全部注入故障项状态均为 `fail`（非 `pass`、非 `unmatched`）。
5. **执行盲读交叉核对**：在 `backend` 容器或具备 `poppler-utils`/`pypdf`/`pillow`/`httpx` 的环境中运行 `eval/crosscheck.py --reviewer-protocol <anthropic|openai> --reviewer-base-url <url> --reviewer-model <model> --modeling-model <modeling_model>`（API Key 通过环境变量传入，绝不入库）。核对完成后冻结 20 份答案并导出样本清单哈希。
6. **建立新基线（阶段 0 合并后立即接续）**：直接使用全局模型供应商（如合并后的 `公司的GPT` / `gpt-6.2-astra`，与评审模型 `deepseek-flash` 不同源），运行：
   ```powershell
   python eval/run.py convert --profile <全局建模配置id> --compare output/eval/20261202-existing-crosschecked/results.json --strict-cross-family
   ```
   记录成功、待确认、失败、料号、三类检查通过率、存疑率、未匹配率、平均耗时与 token；5 张代表性盲测保留集已冻结（见路线文档）。

### 2.6 验收条件
- `test_eval_score_unit.py` 全部通过且退出码为 0，单次运行耗时可控（无超时）。
- 5 类负例 STEP 全部被 `score.py` 判为 `fail`。
- 20 份用例全部完成评审模型盲读核对，`verified_by` 均按 `ai-crosscheck:<模型>@<日期>` 写入，存疑项明确列出且未计入通过率。
- 产出一份完整可复跑的 `convert` 对照报告（`results.json` + `report.md`），且已同步更新 `docs/2d-to-3d-accuracy-roadmap.md` 进度表。

---

## 3. 阶段 2（路线第 2 步）：通用几何内部自查（主）与投影定性比对（辅）

### 3.1 前置说明：与 `feat/plug-internal-wiring` (`a571120`) 的衔接
- 提交 `a571120` 在 `cad_runner/scripts/build_cad.py` 中新增了面向插脚/导体的 `check_electrical_continuity()`。
- 阶段 2 开工前，应确认是否已将 `a571120` 合并或将其中已验证的导电连通逻辑抽入通用 `internal_audit.py`（并保留直角插头正反例 STEP 作为阶段 2 回归测试样例）。

### 3.2 设计取舍（Brainstorming 对比）

| 检查方向 | 方案 A（放弃） | 方案 B（采用） | 选择理由 |
|---|---|---|---|
| 内部悬空检测 | 沿用 `check_engineering_sanity` 的部件级 AABB 间距 ≤2.0 mm | **实体级精确距离接触图（≤0.05 mm）+ 虚拟剥离外模/护套后的连通图检查** | 部件级 AABB 无法发现“包在包胶里但悬空”的插脚，也无法发现复合件内单根悬空实体 |
| 投影比对 | 用 `getSVG` 投影与原图做像素/边缘自动配准 | **只做可选旁路试验：生成标准正交+隐蔽视图拼图，交评审模型做定性疑点判断** | 工程图普遍含断线、非等比、局部放大与尺寸线干扰，像素自动配准误报率高且不具备尺寸证明力 |
| 上线方式 | 直接改 `/build` 阻塞发布 | **先只读旁路（CLI + `POST /audit`），在首批正反例验证 0 误报后再另提门禁提案** | 避免误报拖垮现有发布成功率 |

### 3.3 子阶段 2A：通用几何内部自查（核心交付）

#### 核心算法（`cad_runner/scripts/internal_audit.py`）
输入：交付 STEP 路径 + `part_labels`（可选 `part_manifest` / `harness` 元数据）。

1. **实体清单展开**：通过 `placed_parts()` 加载 STEP，为每个零件的每个独立 `Solid` 分配节点 `(part_name, solid_idx)`，记录体积、AABB、面数及语义角色（`outer_shell` / `pin` / `conductor` / `cable_jacket` / `other`；阶段 3A 之前按标签与材质推断，3A 之后直接读 `part_manifest.role`）。
2. **精确接触边（Exact Contact Graph）**：
   - 先用 `_aabb_gap(ba, bb) <= 1.0` 粗筛，再调用 OCCT `solid_a.distance(solid_b)`。
   - 若距离 `<= 0.05 mm`，连一条精确接触边；若实体完全嵌入另一实体内，`BRepExtrema_DistShapeShape` 返回 `0.0`，同样计为接触。
   - 对全部实体计算连通分量：若存在主分量以外的孤立实体（即使其所属部件 AABB 与外壳重叠），记入 `floating_solids`。
3. **虚拟剥离外壳检查（Virtual Strip Check）**：
   - 仅当装配中同时存在外包覆件（`outer_shell` / `overmold` / `housing` / `cable_jacket`）与内部功能件（`pin` / `conductor` / `insert`）时触发。
   - 从接触图中临时移除外包覆件节点，重新检测内部功能件的连通性：
     - 若某插针/端子实体在剥离外模后既未接触任何导体实体，也未接触任何金属连接件（且未在读图清单中标为 NC 空针），记入 `virtual_strip_isolated` 并列出距最近导体的精确距离。
     - 对于无导体的纯板端连接器（如 PCB 排针、法兰板），不要求插针接导体，避免误报。
4. **精细穿插检查（Interference Audit）**：
   - 仅对 AABB 重叠且 `distance == 0` 的异部件实体对计算 `solid_a.intersect(solid_b).Volume()`（保留总耗时上限如 6 秒与单对高面数保护，但跳过对须明确写入 `skipped_pairs`，不静默忽略）。
   - 分级输出：
     - `minor_overlap`：重叠体积 ≤ 0.5 mm³ 且 ≤ 较小实体体积 5%（允许焊点/过盈嵌入，记为提示）。
     - `severe_interference`：普通件重叠 > 0.25 mm³ 且占较小实体 > 15%；线束芯线间 > 0.05 mm³ 且 > 5%（记为故障）。
5. **输出结构（`internal-audit-v1`）**：
   ```json
   {
     "schema": "internal-audit-v1",
     "status": "fail",
     "part_count": 6,
     "solid_count": 14,
     "floating_solids": [],
     "virtual_strip_isolated": [
       {"part": "Pins", "solid_idx": 0, "nearest_conductor": "Conductors#0", "gap_mm": 4.21}
     ],
     "severe_interference": [],
     "minor_overlaps": [],
     "pin_conductor_summary": {"total_pins": 4, "connected_pins": 0},
     "skipped_pairs": 0,
     "elapsed_ms": 312
   }
   ```

#### 服务与 CLI 入口
- CLI：`D:\projects\3D\.venv-cad\Scripts\python.exe cad_runner/scripts/internal_audit.py <model.step> [--labels <detail.json>] [--out audit.json]`
- 旁路批跑脚本：`eval/audit_internal.py <run_dir>`，对测试集目录中全部已发布 STEP 跑几何自查并生成汇总报告。
- `cad_runner/server.py`（可选只读扩展）：新增 `POST /audit` 接收 `step_b64` + `part_labels` 返回 `internal-audit-v1`，**不改动 `POST /build` 行为**。

### 3.4 子阶段 2B：投影定性比对（辅助试验，不接入门禁）

1. **模型正交视图生成（`cad_runner/scripts/render_views.py`）**：
   - 使用 CadQuery 2.8 `cq.exporters.export(compound, ..., exportType="SVG", opt={...})` 生成标准正交视图（前、右、顶、轴测）与“隐藏外模/护套后的内部正交视图”。
   - **SVG 转 PNG 方案取舍**：`cad_runner` 镜像基于 `python:3.11-slim-bookworm`，默认未装 Cairo。建议优先在评测侧用 Playwright Edge headless（项目已有 Edge 环境）或轻量化独立工具将 SVG 栅格化为 PNG，避免污染 `cad_runner` 生产镜像依赖；若后续需在服务端常驻，再在单独提案中评估 `librsvg2-bin` (`rsvg-convert`)。
2. **并排定性评审（`eval/projection_check.py`）**：
   - 将原图页面与模型正交视图拼图发给**评审模型**（不同源），提示词明确禁止估测像素尺寸，仅判断：
     - 整体拓扑与端部朝向（直头/弯头、出线方向、键位时钟方向）
     - 明显缺失或多余的外部结构特征（锁紧螺母滚花、安装法兰孔、防折套等）
     - 断线图或非等比视图标记 `broken_view_skipped: true`。
   - 输出结构化 `suspects[]` 及在 20 张图上的误报率统计，**绝不接入门禁**。

### 3.5 首批正反例与验收条件
- **反例（必须全部检出问题）**：
  1. 任务 13 `WL-B21-672`（插针未接导芯）
  2. 任务 18 `WL-B21-417-12100`（插针未接铜芯）
  3. 直角插头悬空插脚样例（取自 `feat/plug-internal-wiring` 修复前）
  4. 合成穿插 STEP（未掏空外壳与内部金属件重叠 >30%）与合成悬空实体 STEP
- **正例（几何自查误报必须为 0）**：
  1. 任务 36 国标电源线
  2. 直角插头接线专项（`a571120`）修复后的模型
  3. 纯板端连接器/法兰板（无导体，不误触发虚拟剥离插针告警）
- **门禁升级前置条件**：只有当几何自查在正例上达到 **0 误报**、反例检出率 100%、单模型耗时可控后，才另提阶段提案将其接入 `build_cad.py` / `POST /build` 阻塞门禁，促使建模模型自修复。

---

## 4. 阶段 3（路线第 3 步）：零件身份约定、评审模型接入与独立校验闭环

本阶段拆分为 **3A、3B、3C 三个独立提案子阶段**，按顺序实施、各自独立验收。

### 4.1 子阶段 3A（独立提案 #1）：零件身份约定（Part Identity Contract）

#### 关键冲突识别与化解（重要！）
- 现有 `cad_runner/scripts/build_cad.py:122-158`（`check_ux_quality`）强制限制：普通装配独立部件 ≤16 个（线束 ≤20 个），且同类编号前缀（如 `pin_1`..`pin_8`）超过 5 个会被系统直接拦截打回，要求合并为复合部件 `cq.Compound.makeCompound`。
- 若 3A 直接要求每根插针都做独立 STEP 节点（如 `pin_1`..`pin_12`），会与 `check_ux_quality` 直接冲突！
- **解决设计**：采用 **语义零件组 ID（`part_id`）+ 实体计数契约**：
  1. `part_id` 格式：`^[a-z][a-z0-9_]{1,47}$`（纯 ASCII 小写蛇形命名）。
  2. 独立功能件使用单数 ID（如 `plug_body`、`coupling_nut`、`rear_gland`、`cable_jacket`、`flange_plate`）；同类重复阵列件（>3 个同色同功能零件）使用复数集合 ID（如 `pins`、`conductors`、`heat_shrinks`），并在清单中声明 `expected_solids`；仅当针数 ≤4 且具备独立功能语义（如 `pin_l`、`pin_n`、`pin_e`）时允许拆成独立 ID（不超过 `MAX_REPEAT_PREFIX_PARTS`）。
  3. 新增 CAD 作业契约字段 `PART_MANIFEST`（向后兼容旧脚本：旧脚本无 `PART_MANIFEST` 时降级沿用 `LABELS`；新流程由系统提示词与平台校验强制要求）：
     ```python
     PART_MANIFEST = {
         "plug_body": {"label": "插头主体", "role": "outer_shell", "expected_solids": 1},
         "coupling_nut": {"label": "锁紧螺母", "role": "metal_shell", "expected_solids": 1},
         "pins": {"label": "插针组 (4针)", "role": "pin", "expected_solids": 4},
         "conductors": {"label": "铜芯导体组 (4芯)", "role": "conductor", "expected_solids": 4},
         "cable_jacket": {"label": "线缆外被", "role": "cable_jacket", "expected_solids": 1},
     }
     ```
     规范 `role` 枚举：`outer_shell`、`metal_shell`、`insulator`、`pin`、`conductor`、`cable_jacket`、`cable_core`、`fastener`、`sleeve`、`plate`、`other`。
  4. **平台强校验（`cad_runner/scripts/build_cad.py` & `sandbox.py`）**：
     - 当传入 `expected_part_manifest`（来自读图阶段）或脚本声明 `PART_MANIFEST` 时，校验：① STEP `restored.keys()` 与声明的 `part_id` 集合完全一致（缺失或多余直接打回并列出差集）；② 每个 `part_id` 的封闭实体数等于 `expected_solids`；③ 所有 `part_id` 符合正则。
     - `build_cad.py` 将 `part_manifest` 写入 `validation`，并确保 `viewer.html` 的 `data.parts[].stepPart` 与 `part_id` 严格一致。
  5. **回馈阶段 1 评测**：升级 `eval/score.py` 支持在检查项中填写 `part_ids: ["pins"]`，优先按 `part_id` 精确匹配，仅在旧产物的兼容模式回退关键词匹配；上线后用新契约重算基线。

#### 3A 影响范围与 TDD 用例
- 涉及文件：`backend/app/agent_runner.py`（提示词与验收报告）、`cad_runner/sandbox.py`、`cad_runner/scripts/build_cad.py`、`eval/score.py`、`backend/tests/test_cad_runner_unit.py`、`backend/tests/test_agent_runner_unit.py`。
- 必测负向用例：缺少声明的 `part_id` 被拒绝；多出未声明的零件被拒绝；`part_id` 非法字符被拒绝；某 `part_id` 实际实体数与 `expected_solids` 不符被拒绝；与现有 `check_ux_quality` 和 `HARNESS` 兼容无冲突。

---

### 4.2 子阶段 3B（独立提案 #2）：产品内评审模型选择与逐次不同源校验

#### 架构与数据模型
1. **复用并提升 `backend/app/model_family.py`**：从阶段 1 的 `eval/model_family.py` 提升为后端公共模块，提供 `detect_model_family(model_name, provider_type, base_url)` 与 `assert_cross_family(modeling_cfg, reviewer_cfg)`。
2. **数据库迁移 `backend/migrations/versions/013_reviewer_model.py`**（接在阶段 0 的 `012_single_workspace` 之后）：
   - `project_model_profile` 表新增列：
     - `is_default_reviewer BOOLEAN NOT NULL DEFAULT FALSE`（全局可独立指定默认评审供应商，与默认建模供应商 `is_default` 解耦）。
   - `dynamic_run` 表新增列：
     - `reviewer_profile_id BIGINT NULL`（外键关联 `project_model_profile(id) ON DELETE SET NULL`）
     - `reviewer_provider_name VARCHAR(120) NULL`
     - `reviewer_model_protocol VARCHAR(32) NULL`
     - `reviewer_model_name VARCHAR(160) NULL`
   - 保持 `downgrade()` 遵循现有迁移规范（抛出需备份恢复的 `RuntimeError`）。
3. **API 与配置接口**：
   - `backend/app/model_config.py`：
     - 全局供应商新增/修改支持 `is_default_reviewer`（全局互斥）；新增 `resolve_reviewer_config(conn, workspace_id, *, reviewer_profile_id=None)`；序列化结果返回 `model_family` 供前端提示。
     - 若系统仅配置了同源供应商，允许保存配置，但当任务请求启用评审模型时给出清晰报错。
   - `backend/app/ingest.py`（`POST /api/batches/{batch_id}/files`）与 `backend/app/dynamic_routes.py`（`POST /api/tasks/{task_id}/dynamic/rerun`）：
     - 新增可选表单/JSON 字段 `reviewer_profile_id: int | None`。
     - 校验：`reviewer_profile_id` 必须存在且 `enabled=TRUE`；若同时解析出建模模型与评审模型且两者同源（或任一方家族 `unknown`），返回 **HTTP 422**（中文提示须选择不同厂商/家族的评审模型）。
     - `GET /api/tasks/{task_id}/dynamic` 返回 `reviewer_profile_id`、`reviewer_provider_name`、`reviewer_model_name`、`reviewer_model_family`。
4. **前端界面与权限红线**：
   - `ModelConfigPanel.tsx`：全局供应商列表增加「默认评审」标记与切换操作，并显示自动识别的模型家族标签。
   - `Workbench.tsx` / `DynamicDetail.tsx`（重跑）：仅在当前用户具备管理员供应商选择权限（保持非管理员隐藏供应商导航和下拉框的既有权限契约！）时，展示「评审模型」下拉框，自动禁用与当前建模模型同源的选项并标注原因；任务详情页并列展示「建模模型」与「评审模型」。

#### 3B 验收与 TDD 用例
- 后端单测（`test_model_config_unit.py`、`test_multi_provider.py`、`test_permissions.py`）：
  - 同家族不同档位（如 `deepseek-flash` + `deepseek-reasoner`、OpenRouter 路由的 `anthropic/claude-sonnet-4` + 直连 `claude-opus`）提交返回 422。
  - 不同源（如 `deepseek-flash` + `claude-sonnet-4` 或 `gemini-2.5-pro`）提交成功并写入 `dynamic_run`。
  - 停用/不存在的 `reviewer_profile_id` 提交返回 422；非管理员界面不泄露供应商配置。
- Edge E2E：验证管理员设置默认评审模型、上传时切换模型触发同源禁用提示、任务详情显示双模型名称。

---

### 4.3 子阶段 3C（独立提案 #3）：预处理坐标校准、读写分离、双读与独立校验

#### 架构总览（四段式转化管线）

```mermaid
flowchart LR
  P0["0. 预处理\npdftotext -bbox-layout\n+ 旋转/页码一致渲染"]
  P1["1. 读图阶段（建模模型）\n输出 reading_spec v1\n矢量坐标自动校准 + 自洽检查"]
  P2["2. 关键项盲读（评审模型）\n料号 / 关键尺寸 / 针数与接线"]
  CONF["既有 needs_confirmation\n展示双方读数 + 原图裁切\n用户答复生成 reading_spec v2"]
  P3["3. 建模阶段（建模模型）\n只读消费冻结 reading_spec\n严禁改读图/删检查项"]
  P4["4. 独立验收（cad_runner）\nSTEP 回读 + 3A 零件清单\n+ 2A 几何自查 + 平台派生测量\n+ 覆盖检查"]

  P0 --> P1 --> P2
  P2 -->|一致且无冲突| P3
  P2 -->|分歧或自洽冲突| CONF --> P3
  P3 --> P4
  P4 -->|阻塞失败 + 证据| P3
  P4 -->|通过| PUB["发布交付物\nHTML + STEP + 溯源验收报告"]
```

#### 核心模块设计

1. **矢量 PDF 文本与坐标提取（`backend/app/drawing_input.py`）**：
   - 利用 `backend/Dockerfile` 已内置的 `poppler-utils`，调用 `pdftotext -bbox-layout -r 72`（按 cropbox 坐标系，处理页面 `/Rotate` 旋转矩阵）解析出每页全部文字块的文本与归一化坐标 `[x0, y0, x1, y1]`（0~1，原点在渲染图左上角，与 `zoom_region` 坐标系严格一致）。
   - 判定页面类型：单页有效文本块 < 5 个或无数字标注时标为 `raster_or_outlined`（扫描件或文字转曲）；否则为 `vector`。
   - 提供坐标校准器 `calibrate_bbox(value_text, approx_bbox, page_text_boxes)`：在矢量页中按数值文本匹配最近文本框，把视觉模型给的粗略框校准到精确矢量文字框，标记 `bbox_confidence = "vector_calibrated"`；无法唯一匹配或扫描件保留视觉框并标记 `bbox_confidence = "low_confidence_vision"`。
   - **约束**：文字提取仅用于检索定位与坐标校准，原图局部裁切图才是最终复核事实。
2. **版本化读图产物 `reading_spec_v1`（内容寻址持久化）**：
   - 数据库迁移 `014_reading_spec_and_independent_checks.py`：在 `dynamic_run` 新增 `reading_sha BINARY(32) NULL`、`reading_version INT UNSIGNED NOT NULL DEFAULT 0`、`review_diff_sha BINARY(32) NULL`（均关联 `file_bytes(sha)`，并在 `task_deletion.py` 中纳入引用检查与清理！）。
   - `reading_spec` 核心结构：
     ```json
     {
       "schema": "reading-spec-v1",
       "version": 1,
       "revision_reason": "initial_read",
       "part_number": {"value": "WL-B21-672", "source": "drawing", "page": 1, "bbox": [0.612, 0.857, 0.680, 0.874], "bbox_confidence": "vector_calibrated"},
       "views": [{"id": "V1", "kind": "main", "broken": true, "page": 1, "bbox": [0.22, 0.14, 0.90, 0.35]}],
       "parts": [
         {"part_id": "plug_body", "label": "插头主体", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1, "bbox": [0.228, 0.190, 0.418, 0.300]}
       ],
       "dimensions": [
         {"id": "D3", "desc": "插头长度", "value": 48.0, "tol": [-0.35, 0.35], "unit": "mm", "measure": "extent", "rank": "max", "of": "plug_body", "source": "drawing", "page": 1, "bbox": [0.318, 0.143, 0.334, 0.166], "bbox_confidence": "vector_calibrated"}
       ],
       "technical_notes": [
         {"id": "N1", "text": "线尾平齐裁断，不带端子", "page": 1, "bbox": [0.632, 0.467, 0.662, 0.488]}
       ],
       "consistency_checks": [
         {"id": "C1", "rule": "segment_sum_equals_overall", "status": "pass", "detail": "48 + 800 = 848"}
       ],
       "conflicts": []
     }
     ```
   - **不可倒改约束**：一旦 `reading_spec` vN 落盘冻结，进入建模阶段后，建模模型没有任何工具可以修改 `reading_spec`；仅当人工确认或显式修订流程触发时才生成 v(N+1) 并记录 `revision_reason` 与证据。
3. **关键项评审模型二次盲读（`backend/app/reading_review.py`）**：
   - 从 `reading_spec` 提取关键项子集：`part_number`、总长/关键外形尺寸、主要孔径/外径、针数/芯数、接线对应关系。
   - 复用阶段 1 的盲读脱敏思路：只给评审模型原图、各关键项对应的局部放大图与目标描述，**不传建模模型读出的数值**。
   - 差异比对：
     - 数值超出公差、料号不一致、针数/芯数不一致，或 `consistency_checks` 存在 `fail` / `conflicts` 非空 → 立即暂停任务进入既有 `needs_confirmation`，在 `pending_question` 中结构化附上：冲突项列表、建模模型读数、评审模型读数、对应局部放大图 `image_key`。
     - 用户答复后，按答复生成 `reading_spec` v2（标 `source: "user_confirmed"`）继续建模。
4. **平台派生独立验收与覆盖检查（`cad_runner/scripts/independent_verify.py`）**：
   - `POST /build` 新增可选请求字段 `reading_spec`（由后端传入，建模脚本无法伪造或覆盖）。
   - `build_cad.py` 完成 STEP 导出和 `read_back` 后，依次运行：
     1. 建模脚本自带 `checks()`（标记 `origin: "model_extra"`，允许补充但不能覆盖平台检查）。
     2. **平台独立测量**：逐条执行 `reading_spec.dimensions`：
        - 可自动测量的类型（`extent`、`count`、`pitch`、`exists`、`touch`）：严格按 `of` 对应的 `part_id` 在 `restored` STEP 上测量，与 `value` 和非对称公差 `[tol_low, tol_high]` 比对。
        - 无法可靠自动测量的类型（如局部倒角、文字工艺、无可靠特征映射）：明确标记 `status: "manual_required"`，**严禁计为 `pass`**。
        - `of` 找不到对应 `part_id`：标记 `status: "unmatched"`（若属必需零件则在 3A 零件清单校验阶段已判失败）。
     3. **覆盖检查（Coverage Matrix）**：遍历 `reading_spec.dimensions` + `reading_spec.technical_notes`，每条必须落入五态之一：`verified_pass`、`verified_fail`、`manual_required`、`unmatched`、`not_applicable`（须填原因）。验收报告须明示“覆盖率基于已识别标注清单，不代表原图全部标注均已检出”。
5. **渐进上线策略**：
   - **3C-Shadow（先旁路）**：完整运行读写分离、双读和独立验收，但将独立验收结果与双读分歧以只读报告写入 `validation`，暂不阻塞发布；用阶段 1 的 20 张测试集跑一轮完整对照，统计漏报、误报、人工确认触发率、耗时与 token。
   - **3C-Gate（另行审批后启用门禁）**：确认误报率和人工介入率可接受后，开启“关键分歧进人工确认 + 独立校验失败打回重做”闭环。

#### 3C 负向测试用例（TDD 必覆盖）
- 漏掉关键尺寸未进入覆盖清单 → 覆盖检查报错。
- 建模模型把有证据的尺寸建错但自己写的 `checks()` 返回通过 → 平台独立验收判 `verified_fail` 并打回。
- 建模脚本试图忽略或覆盖平台检查项 → 独立检查项条数不变且照常执行。
- 故意交换视图尺寸或制造分段之和 ≠ 总长 → 自洽校验识别并进入 `needs_confirmation`。
- 建模模型与评审模型读出不同数值或不同料号 → 触发 `needs_confirmation` 并保留双方读数与原图裁切证据。
- `manual_required` / `unmatched` 项 → 绝不计入 `passed` 统计。
- 删除任务时 `task_deletion.py` 正确清理/检查 `reading_sha` 与 `review_diff_sha` 的 `file_bytes` 引用（防孤儿或误删共享 blob）。

---

## 5. 阶段 4（路线第 5 步）：常见系列参数化生成器（独立提案）

### 5.1 启动前提与系列选择
- **前提**：阶段 1 基线冻结且阶段 3A（`part_id`）与 3C（`reading_spec` + 独立验收）已落地。
- **数据选型**：先统计已审核/测试集任务中出现频次最高的系列（从当前 20 张测试集可见 `M8` 圆形连接器与 `WL*` 系列线束占比较高），优先挑选 **1 个** 订购代码规则清晰、几何变体有限的高频系列做首个生成器试点，不做大而全的模板库。

### 5.2 架构设计（可选快车道，非强制前提）

```mermaid
flowchart LR
  RS["冻结的 reading_spec\n（含已确认 part_number）"] --> M{"生成器注册表匹配\nmatch_generator()"}
  M -->|未知系列| DYN["回退动态 LLM 建模"]
  M -->|已知系列但缺关键参数/非法组合| CONF["needs_confirmation\n严禁猜测变体"]
  M -->|合法型号且参数齐全| GEN["参数化生成器\ncad_runner/generators/<series>.py"]
  GEN --> PIPE["统一独立验收通道\nSTEP 回读 + 3A 清单 + 2A 自查 + 3C 测量 + HTML"]
  DYN --> PIPE
```

1. **生成器接口（`cad_runner/generators/base.py`）**：
   - `series_id: str`、`generator_version: str`
   - `parse_order_code(part_number: str, reading_spec: dict) -> MatchResult`：返回 `no_match` / `incomplete_or_invalid(reason, missing_fields)` / `matched(params)`。
   - `generate_job_code(params: dict, reading_spec: dict) -> str`：输出标准 CadQuery 作业脚本（包含 `PRODUCT`、`EXPECTED_SOLIDS`、`PART_MANIFEST`、`HARNESS`、`build()`、`checks()`），而不是绕过沙箱直接吐 STEP！
   - **为什么输出作业脚本而非直接吐 STEP？** ① 复用完全相同的 `sandbox.py` + `build_cad.py` + 独立验收 + HTML 导出管道，零双轨维护成本；② 生成的 `job_code` 照常落盘可追溯、可复用 `refresh_html`；③ 与“不恢复写死模板作为通用前提”的契约一致。
2. **安全回退规则**：
   - 仅当 `part_number` 经读图或人工确认且全部必需参数落在声明范围内时才走生成器。
   - 已知系列存在非标改动（如读图发现额外图纸标注尺寸与系列默认规格冲突）→ 自动放弃生成器，回退动态建模或在冲突严重时进 `needs_confirmation`。
   - 任何生成器产物若未通过阶段 3C 独立验收，记录失败原因并可配置回退动态建模，绝不跳过验收。

### 5.3 验收条件
- 针对选定高频系列，至少验证：① 多个合法变型；② 至少 1 个**未参与生成器提炼的保留合法变型**（防过拟合）；③ 非法订购代码组合（必须拦截或进确认，不乱生成）；④ 未知系列（正确回退动态建模）。
- 与纯动态建模在阶段 1 评测口径下对比：料号准确率、三类检查通过率、覆盖率、平均耗时与 token，证实速度提升的同时未牺牲覆盖率或准确性。

---

## 6. 阶段 5（路线第 6 步）：审核页面尺寸与 3D 联动（独立提案）

### 6.1 前置依赖
- 强依赖阶段 3A（稳定 `part_id` 贯穿 STEP 与 `viewer.html`）与阶段 3C（每条检查项带 `page`、`bbox`、`bbox_confidence`、`source`、`of`、`expected`、`tol`、`measured`、`status`、`note`）。

### 6.2 技术方案

1. **离线 3D 查看器联动桥（`cad_runner/assets/viewer.html`）**：
   - **修复现有映射限制**：当前 `viewer.html:191` 仅在 `if(data.harness)` 时将网格写入 `meshes.set(p.stepPart, mesh)`。改为无条件写入 `meshes.set(p.stepPart, mesh)`，并保存每个网格的原始材质参数与可见性状态。
   - **保持 100% 离线单文件独立可用**：新增只监听父窗口指令的 `window.addEventListener('message', ...)`，严格校验协议前缀（如 `type: 'cad3d:...'`）与同源/父窗口身份；离线双击打开时无父窗口消息，行为与现在完全一致。
   - 支持指令：
     - `cad3d:highlight` `{ partIds: string[], focus?: boolean }`：高亮匹配 `stepPart` 的网格（提高自发光/描边强调，非目标零件适度降不透明度或变灰），并可选聚焦包围盒；若 `partIds` 为空或未命中，**不猜测高亮任何零件**，返回 `{ type: 'cad3d:highlightResult', matched: [] }`。
     - `cad3d:internalView` `{ enabled: boolean, hidePartIds?: string[] }`：一键隐藏 `role` 为 `outer_shell`/`cable_jacket` 的外包覆零件（或在无外包覆件时开启剖切面 `clipEnabled = true`），切换外观与内部结构视图。
     - `cad3d:reset`：恢复全部零件可见性与原始材质。
2. **原图定位组件（`frontend/src/DrawingViewer.tsx`）**：
   - 新增 props：`activeHighlight?: { page: number; bbox: [number, number, number, number]; confidence: 'vector_calibrated' | 'low_confidence_vision'; label: string } | null`。
   - 收到 `activeHighlight` 变更时：自动切换至对应 `page-N`，在图片坐标系叠绘高亮框（矢量校准用实线钴蓝 `#2563eb`，低置信视觉框用虚线琥珀色并附提示），自动平移并将该区域缩放至视口中心。
3. **审核联动工作区（`frontend/src/DynamicDetail.tsx`、`PreviewModal.tsx`、`style.css`）**：
   - 在验收核对区（采用已有极简工程白 Linear Light 视觉规范）展示独立校验清单：
     - **出处视觉与文字双区分**：四类独立徽章——`图纸事实`（实底蓝）、`已审核规则`（青色，附规则版本）、`人工确认`（绿色）、`模型推断/未示`（琥珀虚框）。
     - 并列展示：检查项、期望与公差、实测值、判定结果、未通过/未匹配原因。
     - 点击任意一行：同时驱动左侧 `DrawingViewer` 切页定位 `bbox` + 右侧 3D iframe 发送 `cad3d:highlight` 高亮 `of` 对应零件；当该项无可靠 `part_id` 对应或状态为 `unmatched`/`manual_required` 时，明确显示“无可靠零件对应”标识，清空 3D 高亮，绝不猜测零件。
     - 工具栏新增「外观 / 内部视图」切换按钮，一键透视插头/包胶内部结构。
   - **权限保护**：复用既有全局只读权限，只读用户可完整执行定位、高亮与内部查看，不暴露任何编辑/重跑/模型配置入口。

### 6.3 验收条件（Microsoft Edge）
- 使用 Playwright 指定 `channel="msedge"` 编写并运行 E2E 测试，覆盖：
  1. 多页 PDF 跨页点击检查项 → `DrawingViewer` 自动切页并定位至目标 `bbox`。
  2. 点击带有效 `part_id` 的检查项 → 3D 视口正确高亮对应零件（验证 `cad3d:highlightResult` 与截图变化）。
  3. 切换「外观 / 内部视图」 → 外包覆零件隐藏或剖切生效，内部插针与导体可见。
  4. 点击 `unmatched` / `manual_required` 项 → 显式展示“无可靠零件对应”，不错误高亮任何零件。
  5. 四类出处徽章文字与样式区分清晰；全局只读用户权限下审查可用且无写操作入口。
  6. 导出离线 3D HTML 本地直接用 Edge 打开，无控制台报错，原有视图/剖切/省略按钮全部正常。

---

## 7. 阶段 6（路线第 4 步，推迟）：规则库和修正闭环（独立提案）

### 7.1 触发启动门槛
- 在阶段 3C 上线并运行积累足够真实数据后启动，建议触发门槛满足其一：
  - 累计完成审核/确认的任务 ≥ 50 个；或
  - 同一产品系列、同一漏画内部结构问题出现 ≥ 3 次经审核一致的纠正记录。
- 严禁基于当前 20 张去重图纸中的孤例直接提炼全局默认规则。

### 7.2 预留架构蓝图（供届时细化提案）
1. **纠正归档表（`reading_correction_log`）**：在用户完成 `needs_confirmation` 或审核纠正时自动归档：`task_id`、`drawing_sha`、`page`、`bbox`、`part_number`、`drawing_version`、`field_path`、`before_json`、`after_json`、`reason`、`operator_id`、`created_at`。未经人工审核的 LLM 输出绝不写入。
2. **版本化规则表（`engineering_rule`）**：字段含 `rule_key`、`version`、`status`（`draft` / `approved` / `revoked`）、`series_scope`（适用系列与型号模式）、`preconditions_json`（生效前提，如必须具备接线表和特定外壳形态）、`exceptions_json`（例外条件）、`supplement_json`（补足的零件/接触关系或默认公差）、`source_correction_ids`、`approved_by`。
3. **规则匹配与防误用引擎**：
   - 在 3C 读图阶段执行：仅加载 `status = 'approved'` 规则；仅当 `series_scope` 命中、`preconditions` 全部满足、`exceptions` 均不命中、且**不与图纸已有事实冲突**时才注入补全项。
   - 补全项带 `source: "rule"`、`rule_key`、`rule_version`，在验收报告与阶段 5 审核页可一键追溯。
   - 历史交付在 `reading_sha` 中固化当时的规则快照，撤回（`revoked`）某条规则**不影响任何历史交付记录与复现**。

### 7.3 验收条件
- 至少 1 条经审核规则在适用例（包含未参与提炼的验证例）上可复现地提升通过率。
- 在不适用系列或存在图纸冲突的负例上严格不触发（0 误用）。
- 撤回该规则后，新任务不再生效，历史任务详情与验收报告展示保持不变。

---

## 8. 跨阶段风险登记与缓解措施

| 风险 | 影响阶段 | 缓解措施 |
|---|---|---|
| 盲读核对时 `desc`/`where` 泄露答案导致“假一致” | 阶段 1、3C | 强制通过脱敏器构造评审 prompt，并用单元测试断言 prompt 中不含期望值与料号 |
| OpenRouter / custom 供应商导致建模与评审实际同源 | 阶段 1、3B、3C | 统一按 `model_name` 优先识别规范家族，未知家族拒绝认定不同源 |
| `part_id` 拆分过细触发 `check_ux_quality` 重复部件拦截 | 阶段 3A | 采用“单件单数 ID + 阵列复数集合 ID + `expected_solids`”契约，保留查看器简洁性 |
| 通用几何自查误报过高阻塞正常模型发布 | 阶段 2A | 先以只读旁路运行，硬性要求已知正例 0 误报后再单独审批接入门禁 |
| 通过把困难项标为 `disputed` 或 `unmatched` 变相抬高通过率 | 阶段 1、3C | 报告强制并列输出有效核对占比、未匹配数、存疑数与负例回归结果 |
| `dynamic_run` 新增内容寻址 SHA 字段导致删任务留孤儿或误删共享文件 | 阶段 3C | 同步修改 `backend/app/task_deletion.py` 的引用计数检查与删除集合并补单元测试 |
| 离线 3D HTML 联动改造破坏本地离线打开体验 | 阶段 5（第 6 步） | `postMessage` 仅作被动监听，零外部网络请求，Edge 本地文件打开回归验证 |

---

## 9. 文档维护与阶段交接约定

1. **每次阶段开工前**：若该阶段在“审批门禁”表中标记为独立提案，需从本文对应章节派生出聚焦的阶段提案（补充最新代码行号与具体工期），经用户明确审批后建独立工作分支实施。
2. **每次阶段完成或中断后**：同步更新 [2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md) 的日期、状态表、实际执行的验证命令与退出码、未验证范围及产物路径。
3. **当前最新进展（2026-12-05）**：前置阶段 0（单工作区合并）、阶段 1（基线）、阶段 2A（几何自查及 `/build` 阻塞门禁）、阶段 3 全部子阶段（3A 零件身份契约、3B 产品内不同源评审模型、3C 矢量校准/读写分离/零泄漏盲读/独立 STEP 5 态校验与默认 `gate` 门禁）及阶段 6（审核页面尺寸、原图与 3D 联动）均已完成并合并推送至 `origin/dev`（`f61914b`、`51f4a2b`、`d002a63`）及同步部署上线。最新模块索引、契约与后续第 5/4/2B 步启动前提见[平台架构与开发交接指南](../../architecture-and-handoff.md)与[主路线图](../../2d-to-3d-accuracy-roadmap.md)。
