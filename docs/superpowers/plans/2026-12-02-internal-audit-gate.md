# 提案与实施方案：将通用几何内部自查升级接入 `/build` 阻塞门禁（含内部接线提示词闭环）

- **日期**：2026-12-02
- **状态**：已完成并合入 `origin/dev`（`f61914b`，`20261202-165144-convert` 图纸未示项 `25% → 80%`）
- **变更类型**：CAD 建模提示词增强 + `/build` 独立校验门禁增强 + 验收报告增强（不改数据库、不改 API 路由、不改前端、不改权限）
- **前置证据**：
  - 阶段 1 全流程基线 [20261202-122412-convert/report.md](../../../output/eval/20261202-122412-convert/report.md)（`gpt-6.2-astra`：图纸未示项仅 `2/8` = 25%，4 份线束/电源线插脚与导体均 `0` 接触）
  - 阶段 2A 旁路报告 [20261202-existing-crosschecked/internal_audit_report.md](../../../output/eval/20261202-existing-crosschecked/internal_audit_report.md) 与 [20261202-122412-convert/internal_audit_report.md](../../../output/eval/20261202-122412-convert/internal_audit_report.md)
  - 专项参考提交：`a571120`（本地 `feat/plug-internal-wiring` 分支）
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-accuracy-roadmap-implementation.md](2026-12-02-accuracy-roadmap-implementation.md)

---

## 1. 背景与动机

阶段 1 全流程基线（`20261202-122412-convert`）与阶段 2A 只读旁路实测共同证实了一个最突出、最容易立刻修复的准确率短板：

1. **内部接线高度不稳定**：在最新 `gpt-6.2-astra` 20 张图重跑中，`e200916077b`、`gb-power-cord`、`wl-b21-417-12100`、`wl-b21-672` 四份线束/电源线全部发布成功，但插脚/端子与导体接触数均为 **0**（连旧基线原本正常的国标电源线也出现回退），导致“图纸未示项”通过率跌至 **2/8（25%）**。
2. **现有 `/build` 门禁无法拦截隐蔽悬空**：[build_cad.py](../../../cad_runner/scripts/build_cad.py#L186) 的 `check_engineering_sanity()` 使用部件级 AABB 间距（最宽达 `2.0 mm`），包在包胶内的悬空插脚及复合部件内部单根悬空实体会被判作“连通”直接放行；同时提示词 [agent_runner.py](../../../backend/app/agent_runner.py#L51) 仍只要求芯线“从接头出线根部贯通到线缆末端”，未要求伸入接头接插脚。
3. **阶段 2A 旁路已证明检测可靠，但接入前须修 2 个实测细节**：
   - 2A 在两套 20 张真实图上对全部 6 份插脚未接导体反例达到 **100% 检出**，在任务 36、`0119-0570-001`、含 1 根 NC 空针的 `e200916071b` 及所有纯板端/法兰板上实现 **0 误报**；
   - 审查同时暴露了 4 处接入门禁前必须收敛的点：① `SocketWires` 被 `"socket"` 误归类为 `pin`；② 65 实体高密连接器（`b040108m0`、`b200528f0`）耗时 22–23 秒，接入门禁需压到预算内；③ 机械结构组装微缝（如 `wldbf0` `Clamp#0` `0.075 mm`）与导电接触（如 `e200916077b` 未接间距 `0.133 mm`）需要阈值分流；④ 普通非芯线擦碰占比（如 `e200916071b` 任务 45 `Jacket#1` 与 `P1Leads#1` 交叠 `0.3123 mm³` / `19.7%`）需要与 `build_cad.py` `> 25%` 门禁对齐并保留 `15%–25%` 预警。

---

## 2. 目标与非目标

### 目标
1. **吸收内部接线提示词规范（源自 `a571120`）**：更新 `SYSTEM_PROMPT`，要求芯线伸入接头接插脚/端子、包胶 `.cut()` 掏空通道、按常识补全写入 `NOTES`，并在 `HARNESS` 模式下将接头内转弯导线段独立建件避免触发线束外层误判。
2. **修正并加速 `cad_runner/scripts/internal_audit.py`**：
   - 修复 `infer_part_role()` 中导线/引线优先级（消除 `SocketWires` / `PlugWires` / `PinLeads` 误判）；
   - 实现双阈值分流与 `interference_warnings` 预警区；
   - 剖析并优化高密多实体耗时，补齐接触图与穿插阶段的耗时护栏，使单模型门禁审核控制在 ~3–6 秒内；
   - 抽离 `audit_restored(restored, ...)` 供 `build_pair()` 直接复用已回读的 `restored` 装配（避免重复加载 STEP）。
3. **接入 `/build` 阻塞门禁并形成自修复闭环**：在 `build_pair()` 中接在 `check_engineering_sanity()` 之后调用通用内部自查门禁；未通过时返回清晰中文物理故障原因与具体零件/间距，触发建模模型自动修复重试；通过后在 `validation.json` 与验收报告中输出结构化内部自查摘要与预警提示。
4. **用阶段 1 同口径重跑 `convert` 验证真实准确率提升**。

### 非目标
- 不做阶段 2B（投影定性比对）；不引入 FCStd；
- 不修改数据库表结构、后端 API 路由、前端页面或用户权限；
- 不做逐针极性/接线颜色顺序/电气短路校验（留给第 3 步带出处读图与独立校验）；
- 不删除、不放宽现有任何 CAD 门禁（`check_solids`、`read_back`、`check_ux_quality`、`check_engineering_sanity` 全部保留）。

---

## 3. 影响范围

| 文件路径 | 操作 | 改动说明 |
|---|---|---|
| `cad_runner/scripts/internal_audit.py` | 修改 | ① 修复 `infer_part_role()` 导线词优先于 `"socket"`/`"pin"`；② 分流机械悬空阈值 `0.10 mm` 与导电接触阈值 `0.05 mm`；③ 穿插分级：普通件 `> 0.25 mm³ & > 25%` 判 `severe_interference`、`15%–25%` 归 `interference_warnings`，线芯间 `> 0.05 mm³ & > 5%` 判 `severe_interference`；④ 拆分 `audit_restored()` 与 `audit_step()`；⑤ 性能优化（高密连接器耗时剖析、体积上界/贴合面预筛、阶段耗时护栏）与清理死分支 |
| `cad_runner/scripts/build_cad.py` | 修改 | 在 `build_pair()` 的 `check_engineering_sanity()` 之后调用 `check_internal_audit(restored, ...)`（封装 `audit_restored`）；出现 `floating_solids`、`disconnected_pin_parts` 或 `severe_interference` 时抛出面向模型自修复的明确 `ValueError`；结果写入 `validation["internal_audit"]`（同时保留向后兼容字段） |
| `backend/app/agent_runner.py` | 修改 | ① 更新 `SYSTEM_PROMPT` 第 51 行“从接头出线根部”的表述，并在第 4 节新增“图纸未示的内部结构按行业常识补全（内部自查与导电连通门禁）”规则（含 `HARNESS` 转弯导线段独立建件要求与 `NOTES` 格式）；② 更新 `render_acceptance_report()` 输出内部自查摘要行与 `interference_warnings` 预警提示（如有） |
| `eval/audit_internal.py` | 修改 | 同步输出新增的 `interference_warnings`（预警数与明细）与双阈值口径，兼容既有 `internal-audit-v1` 汇总字段 |
| `backend/tests/test_internal_audit_unit.py` | 修改 | 补齐 `SocketWires`/`PlugWires`/`PinLeads` 角色测试、双阈值边界（`0.075 mm` 机械微缝通过 vs `0.133 mm` 导电断连失败、`19.7%` 归预警不阻塞 vs `>25%` 阻塞）、性能预算与 `audit_restored` 测试 |
| `backend/tests/test_cad_runner_unit.py` | 修改 | 新增 `build_pair()` 门禁集成正反例（正常接线+NC 空针通过、包胶内悬空插脚打回并给出自修复提示、复合件单实体悬空打回、无导体板端件不误拦、严重穿插打回、19.7% 细引线擦碰写入预警不打回） |
| `backend/tests/test_agent_runner_unit.py` | 修改 | 新增提示词断言（含内部接线规则与 `HARNESS` 转弯独立建件说明，不再含“从接头出线根部”）及验收报告内部自查/预警行渲染测试 |

> **容器重建提示**：改动落盘后须重建并重启本地 `cad-runner`、`api`、`worker`（`docker compose up -d --build cad-runner api worker`），再跑端到端基线对照。

---

## 4. 领域契约与红线检查

- **交付物契约**：仅交付离线单文件 3D HTML、STEP 和验收报告，不涉及 FCStd。
- **不削弱既有门禁**：`check_solids`、`read_back`、`check_ux_quality`、`check_engineering_sanity` 全部保留且阈值不变；新增的内部自查门禁是叠加增强。
- **常识补全透明可追溯**：提示词硬性要求模型把图纸未示但按常识补全的内部结构写入 `NOTES`（「图纸未示，按常识补全：…」），避免把常识补全冒充图纸事实。
- **有意的打回与重试**：新门禁会把原本能蒙混过关的“空壳插头/悬空插脚”模型打回让建模模型在既有 `max_steps` 自修复循环中重建，预期平均建模失败/重试次数会略有上升，换取内部结构准确率大幅提升。

---

## 5. 详细技术方案

### 5.1 角色识别修正（`cad_runner/scripts/internal_audit.py`）

现状问题：`SocketWires`（插座内引线）因包含 `"socket"` 命中 `_CONTACT_HINTS` 而被误判为 `role="pin"`。

修正规则（在无 `part_manifest.role` 时）：
1. 保留现有屏蔽/排流线提前排除逻辑（`shield`/`xshield`/`屏蔽`/`引出线`/`drain` → `other`）。
2. **新增明确导线/内引线优先判定**：定义 `_EXPLICIT_WIRE_LEAD_HINTS = ("wires", "plugwire", "socketwire", "lead", "leads", "内引线", "引线", "导芯", "铜芯", "铜线", "铜丝", "分线铜芯", "浸锡端", "上锡线", "conductor", "copper")`；当文本命中导线词、未命中外被/绝缘词（`_OUTER_SHEATH_HINTS` / `_INSUL_WORD_HINTS`）、且未同时包含强端子主体词（排除纯 `"socket"`，仅当不含 `wires`/`leads`/`引线` 时 `"pin"`/`"contact"`/`"terminal"` 才归插脚）时，优先判定为 `("conductor", True)`。
3. 校验映射预期：
   - `SocketWires` / `PlugWires` / `P1Leads` / `Copper` / `Conductors` → `conductor`
   - `Sockets` / `Pins` / `Contacts` / `Terminals` / `黄铜镀金插针` → `pin`
   - `Jacket` / `Sleeves` / `Red`（绝缘芯线）→ `cable_jacket`
   - `Housing` / `Overmold` / `Body` / `Cap` → `outer_shell`

### 5.2 双阈值分流与穿插分级

```python
ELECTRICAL_CONTACT_GAP_MM = 0.05   # 导电接触（虚拟剥离：插针/端子 <-> 导体）严格阈值
MECHANICAL_CONTACT_GAP_MM = 0.10   # 整体装配防悬空机械接缝阈值（兼容 0.075 mm 微缝）

SEVERE_GENERAL_MIN_VOL_MM3 = 0.25
SEVERE_GENERAL_MIN_RATIO = 0.25    # 与 build_cad.py 对齐：> 25% 阻塞
WARN_GENERAL_MIN_RATIO = 0.15      # 15%–25% 记为 interference_warnings，不阻塞
SEVERE_WIRE_MIN_VOL_MM3 = 0.05
SEVERE_WIRE_MIN_RATIO = 0.05       # 线芯间保持严格 > 5% 阻塞
```

- **接触图构建（两套阈值分离）**：
  - 全局连通性 `uf_global`（判定 `floating_solids`）：使用 `MECHANICAL_CONTACT_GAP_MM = 0.10 mm`；
  - 虚拟剥离导电连通 `uf_cond`（判定 `disconnected_pin_parts` 与 `virtual_strip_isolated`）：仅连接 `pin` 与 `conductor` 节点，且严格使用 `ELECTRICAL_CONTACT_GAP_MM = 0.05 mm`。
- **阻塞条件（门禁打回）**：`floating_solids` 非空 **或** `disconnected_pin_parts` 非空 **或** `severe_interference` 非空 **或** `manifest_issues` 非空。
- **非阻塞预警（`interference_warnings`）**：普通异部件满足 `iv > 0.25 mm³ and 0.15 < ratio <= 0.25` 时记入 `interference_warnings`，不阻塞发布，写入 `validation["internal_audit"]` 与验收报告提示。
- 同时清理原代码 `internal_audit.py:662-665` 重复的 `elif/else` 死分支。

### 5.3 高密多实体性能优化（消除 23 秒瓶颈）

先用 `b040108m0`（任务 7，65 实体，原耗时 22.98 s）和 `e200916071b`（任务 45，44 实体，原耗时 16.31 s）定位各子阶段耗时（`load_ms` / `contact_ms` / `intersect_ms`），并实施以下确定性优化（不牺牲检出率）：

1. **穿插候选预过滤**：
   - 在调用 `na.solid.intersect(nb.solid)` 前，先算 AABB 交集体积上界 `box_vol = ox * oy * oz`：若 `box_vol <= MIN_OVERLAP_VOL_MM3`，或对普通对 `box_vol < 0.05 * min_vol` 且 `box_vol <= SEVERE_GENERAL_MIN_VOL_MM3`，直接跳过（不可能构成严重穿插或预警，与 `build_cad.py:256` 同理）。
   - 对于大量“面贴合但无实体互穿”的高密阵列（如 60 根插针齐平插在胶壳孔内），按面数和预算排序，优先检测 `box_vol / min_vol` 最大的实体对，确保真正的大面积互穿永远最先检出。
2. **接触图耗时护栏与重面体缓存**：
   - 为 `contact_candidates` 循环增加独立时间预算（如默认 `contact_time_budget_seconds = 5.0`，穿插默认 `time_budget_seconds = 4.0`），超时后跳过剩余低优先级对并记入 `contact_budget_exceeded: true`（不因超时误判悬空！）。
   - 同部件内多实体之间若均已与同一公共基座/外壳在 `tier 0` 连通，Union-Find 自动跳过所有同部件两两 `distance()`；确保基座/外壳优先于阵列内部两两组合参与 `tier 0` 排序。
3. **复用 `restored` 零重复加载**：
   - 拆分 `audit_restored(restored, ...)`，在 `build_pair()` 中直接传入 `read_back()` 产出的 `restored` 字典，省去二次解析 STEP 的时间。
4. **性能验收目标**：
   - 两套 20 张真实图上单模型平均耗时 ≤ 2.5 s，最大耗时（含 65 实体 `b040108m0`、`b200528f0`）显著低于旧值 23 s（目标 ≤ 6 s），且全部 6 份反例仍 100% 检出。

### 5.4 `build_pair()` 门禁接入与自修复错误文案（`cad_runner/scripts/build_cad.py`）

在 `build_pair()` 的 `sanity = check_engineering_sanity(...)` 之后调用 `internal_audit = check_internal_audit(restored, labels=job.get("LABELS", {}), materials=job.get("MATERIALS"), harness=harness)`：

- **插脚/端子 0 接触导体（`disconnected_pin_parts` 非空）**，抛出明确自修复指令：
  > 检测到插脚/端子未接到任何导体（`Pins` 与最近导体间距 `20.70 mm`）。包胶插头和连接器的 2D 图通常不画内部接线，请按常识补全：芯线从电缆伸入接头，末段剥去绝缘层，铜导体与对应插脚或端子的尾部贴合接触（间距 ≤ 0.05 mm）或少量嵌入；若使用 `HARNESS`，接头内转弯导线段请建成独立部件（不要列入 `cable_parts`），并在 `NOTES` 中写明「图纸未示，按常识补全：…」。
- **实体级悬空（`floating_solids` 非空）**：列出前 5 个悬空实体（`part#solid_idx` 与最近实体及间距，明确提示精度门槛 `0.10 mm`），提示检查坐标定位或连接结构。
- **严重穿插（`severe_interference` 非空）**：列出重叠对、体积与占比，提示用 `.cut()` 掏空外壳内腔或调整芯线排布。
- **通过后落盘字段**：`report["internal_audit"]` 保存精简可序列化摘要（`status`、`floating_solids`、`disconnected_pin_parts`、`pin_conductor_summary`、`severe_interference`、`interference_warnings`、`skipped_pairs`、`contact_budget_exceeded`、`elapsed_ms`）。

### 5.5 提示词与验收报告更新（`backend/app/agent_runner.py`）

1. **`SYSTEM_PROMPT`**：
   - 第 51 行将「必须从接头出线根部一直贯通延伸到线缆末端全长」改为「必须沿线缆全长同轴贯通，并在每个接头端继续伸入接头内部、接到对应插脚或端子」；
   - 在第 4 节下新增完整段落「图纸未示的内部结构按行业常识补全（内部自查与导电连通门禁）」（完整吸收 `a571120` 规则：包胶掏空 `.cut()`、铜导体 `metal_copper`、国标三插/M12/RJ45/D-SUB 常见接法、NC 空针不接、`HARNESS` 内转弯导线段独立命名不进 `cable_parts`、`NOTES` 标注格式「图纸未示，按常识补全：…」）。
2. **`render_acceptance_report()`**：
   - 读取 `validation.get("internal_audit")`，输出：
     - 通用内部自查行：`- 几何内部自查：通过（无实体级悬空、无严重穿插；耗时 X ms）`；
     - 若存在插针与导体且 `pin_conductor_summary.total_pins > 0`：`- 导电连通校验：通过（已确认 K/N 个插脚实体接到导体）`；
     - 若存在 `interference_warnings`：增加 `- 几何重叠预警（未阻断）：...` 明细，供审核人复查；
     - 若存在 `skipped_pairs > 0` 或 `contact_budget_exceeded`：如实标注跳过/超时数量，不伪装成全量通过。

---

## 6. 验证与基线对照计划

1. **TDD 单测全绿**：
   - `python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_internal_audit_unit.py backend/tests/test_cad_runner_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v`
   - 后端容器集成测试回归：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py`
2. **新旧两套 20 张图旁路复验（确认修正后 0 误报 + 性能提升）**：
   - 重跑 `eval/audit_internal.py` 于 `output/eval/20261202-existing-crosschecked` 与 `output/eval/20261202-122412-convert`：
     - 确认旧基线任务 14 `wldbf0-1561g1208`（`0.075 mm`）不再误判 `fail`；
     - 确认新基线任务 45 `e200916071b`（`19.7%`）降为 `interference_warnings` 不阻断；
     - 确认任务 36 `SocketWires` 角色已正确识别为 `conductor`；
     - 确认全部 6 份未接导体反例及 `wl-b03-y50` 真悬空/严重穿插仍 **100% 检出**；
     - 记录优化前后的单模型平均与最大耗时对比。
3. **重建本地服务并用阶段 1 基线实测准确率提升**：
   - `docker compose up -d --build cad-runner api worker`
   - 使用同一全局建模供应商（`公司的GPT / gpt-6.2-astra`）执行：
     ```powershell
     python eval/run.py convert --profile 5 --compare output/eval/20261202-122412-convert/results.json --strict-cross-family
     ```
   - 对新产出目录再跑一次 `eval/audit_internal.py`，与 `20261202-122412-convert` 同口径对比：
     - 成功率（目标仍 20/20，不因门禁误报导致失败）
     - **图纸未示项通过率**（基线 `2/8` = 25%，重点观察 `e200916077b`、`gb-power-cord`、`wl-b21-417-12100`、`wl-b21-672` 修复情况）
     - 图纸标注项通过率（基线 `93/102` = 91%）
     - 平均建模失败/重试次数、平均耗时、平均 token。

---

## 7. 获批后可直接复制的执行提示词

> 若你批准本提案，直接将下面这段提示词交给执行方开工即可（提醒：执行前可先决定是否单独授权把当前 `feat/eval-testset` 上已完成的阶段 0 + 1 + 2A 做一笔阶段性 `git commit` 保底，再改门禁）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-02-internal-audit-gate.md`（将通用几何内部自查升级接入 `/build` 阻塞门禁，并吸收 `a571120` 内部接线提示词闭环）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

1. **分支与保护**：
   - 先运行 `git status --short --branch`，确认不在 `dev`/`local`/`master` 上直接修改；保护已有未提交改动，严禁还原或删除无关文件（包括根目录 `nul`）。
   - 不改数据库、API 路由、前端和权限；不涉及 FCStd；**严禁执行 `git commit`、`git push` 或线上 GCP 部署**。
2. **先写/补失败测试（Red），再按提案第 5 节实现（Green）**：
   - 修改 `cad_runner/scripts/internal_audit.py`：
     - 修复 `infer_part_role()` 优先级，确保 `SocketWires`/`PlugWires`/`P1Leads` 等铜引线件识别为 `conductor` 而非 `pin`；
     - 实施双阈值分流：导电接触 `ELECTRICAL_CONTACT_GAP_MM = 0.05`，机械防悬空 `MECHANICAL_CONTACT_GAP_MM = 0.10`；普通异部件 `> 0.25 mm³ & > 25%` 判 `severe_interference`、`15%–25%` 归 `interference_warnings`（不阻塞）；线芯间保持 `> 0.05 mm³ & > 5%` 阻塞；清理 `minor_overlaps` 重复死分支；
     - 拆分 `audit_restored(restored, ...)` 供 `build_pair()` 零重复加载调用；
     - 先剖析 `b040108m0` 与 `e200916071b` 子阶段耗时，再落实 AABB 交集体积上界预过滤、优先检测高占比对与接触图时间护栏，把高密连接器审核耗时明显压低且不降低检出率。
   - 修改 `cad_runner/scripts/build_cad.py`：在 `build_pair()` 中接在 `check_engineering_sanity()` 之后调用通用内部自查门禁（不删不放宽任何既有门禁），失败时抛出提案第 5.4 节要求的自修复中文错误信息，通过后把精简结果写入 `validation["internal_audit"]`。
   - 修改 `backend/app/agent_runner.py`：按 `git show a571120 -- backend/app/agent_runner.py` 与提案第 5.5 节更新 `SYSTEM_PROMPT`（含线芯伸入接头、`HARNESS` 转弯导线段独立建件、`NOTES` 补全标注）与 `render_acceptance_report()`（输出内部自查、导电连通、重叠预警与跳过/超时说明）。
   - 同步更新 `eval/audit_internal.py` 输出 `interference_warnings`。
   - 补齐 `backend/tests/test_internal_audit_unit.py`、`backend/tests/test_cad_runner_unit.py`、`backend/tests/test_agent_runner_unit.py`。
3. **验证与基线对照（必须全部执行并记录退出码）**：
   - 宿主机单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_internal_audit_unit.py backend/tests/test_cad_runner_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v`
   - 后端集成测试回归：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py`
   - 重跑 `eval/audit_internal.py` 复验 `output/eval/20261202-existing-crosschecked` 与 `output/eval/20261202-122412-convert`，对比优化前后耗时，验证 `SocketWires`、`wldbf0`（0.075 mm）、`e200916071b`（19.7% 预警）及 6 份未接导体反例全部符合预期。
   - 重建本地服务：`docker compose up -d --build cad-runner api worker`。
   - 用全局 `公司的GPT`（`profile 5`）跑全流程对照基线：`python eval/run.py convert --profile 5 --compare output/eval/20261202-122412-convert/results.json --strict-cross-family`，并对新产出目录再执行一次 `eval/audit_internal.py`。
4. **收尾汇报**：
   - 更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、基线对照表新增本轮结果、第 2 步状态、实测命令与退出码、性能前后对比及未验证范围）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查，切勿执行 `git commit` 或 `git push`。
```
