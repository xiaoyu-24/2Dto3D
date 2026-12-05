# 2D 图纸转 3D：准确性改进六步方案

**进度快照：2026-12-05。前置阶段 0（单工作区合并，`012_single_workspace`）、第 1 步（`20261202-122412-convert` 基线）、第 2 步 2A 通用几何内部自查及 `/build` 阻塞门禁（`20261202-165144-convert`）、第 3 步全部子阶段（3A、3B `013_reviewer_model`、3C-Shadow `014_reading_spec_verify`、3C-v2 与 3C-Gate 默认启用 `READING_PIPELINE_MODE=gate`）以及第 6 步 **审核页面尺寸、原图与 3D 联动**（宿主机 `65 passed`、容器 `120 passed, 10 skipped`、`npm run build` 0、Microsoft Edge 6 场景 E2E 全通过）已全部完成、合并并推送至 `origin/dev`（提交 `f61914b`、`51f4a2b`、`d002a63`），且已同步部署至线上演示环境（迁移至 `014_reading_spec_verify`，默认 `READING_PIPELINE_MODE=gate`）。后续开发速览与现行模块地图见[平台架构与开发交接指南](architecture-and-handoff.md)；第 2B 步投影比对及第 4、5 步未开工。** 本文保存整体方案和历史验证轨迹，不代表后续未开工功能已获实施审批；详细架构蓝图见[总体实施方案](superpowers/plans/2026-12-02-accuracy-roadmap-implementation.md)。

## 方案评审决定（2026-12-02）

| # | 决定 |
|---|---|
| 1 | 答案不安排工程师签核，改由评审模型盲读交叉核对，结果如实标为“AI 交叉核对基线” |
| 2 | 模型分为**建模模型**和**评审模型**两个角色，评审模型必须与建模模型不同源（见下文“模型角色”） |
| 3 | 评审读数与答案草稿不一致的项一律标“存疑”，不做投票；只有“双读一致”的项计入正式指标 |
| 4 | 核对和重新转换不设 token 上限（原“新建准确率测试项目”决定已由第 9 条取代） |
| 5 | 第 2 步以几何内部自查为主、投影比对为辅；首批正反例和可接受误报按第 2 步所列 |
| 6 | 零件身份约定作为第 3 步首个子阶段，单独提案 |
| 7 | 第 4 步规则库推迟到样本量足够后，安排在第 5 步之后 |
| 8 | 同步修正 [评测说明](../eval/README.md) 中“工程师核对”及单工作区评测方式的表述 |
| 9 | **取消多项目（前置重构）**：采用单一全局工作区（方案 A），合并现有全部项目数据与模型供应商；角色统一为全局三角色（管理员 / 操作员 / 只读查看员 + `own`/`all`）；评测批次以 `is_eval=TRUE` 轻量标记且在日常工作台/成品库默认隐藏（见[单工作区合并提案](superpowers/plans/2026-12-02-single-workspace-unification.md)） |

## 目标与现状

交付离线单文件 3D HTML、STEP 和验收报告。提高的不只是建模成功率，还包括型号、关键尺寸、结构特征、装配关系和图纸未展示的必要内部结构的准确性。图纸不能唯一确定的内容要标明依据和不确定性，不能把猜测当作图纸事实。FCStd 不纳入交付、验收或发布。

当前动态流程由同一轮模型读图、写 CadQuery 作业和 `checks()`；[建模与 STEP 回读通过后](../backend/app/agent_runner.py#L406)，代理即返回成功。现有回读能验证生成几何和声明的检查项是否相符，但不能独立证明读图正确、关键项齐全，即模型可以“自洽地做错”。典型问题是直角插头外形合理，隐藏包胶后却能看到插脚悬空。另两类问题是图纸与实物版本不同，以及图纸内部标注矛盾，不能用同一套默认补全处理。

## 路线如何提升准确性

第 1 步本身不提升准确性，它让后续每一步的效果可以量化。准确性靠两类机制提升：**拦截并退回重做**（第 2、3 步的独立检查），以及**建模前读准和补全**（第 3 步读图、第 4 步规则、第 5 步生成器）。第 6 步提升人工把关效率。

```mermaid
flowchart LR
  A[原图] --> R["读图：建模模型，带出处"]
  R --> X["评审模型二次读图（关键项）"]
  X -->|分歧| H[人工确认]
  H --> R
  R --> B["建模：零件按 ID 命名；已知系列可走生成器"]
  B --> V["独立验收：尺寸回读 + 几何自查 + 覆盖检查"]
  V -->|失败项及证据| B
  V -->|通过| D["发布 + 审核页联动"]
```

| 现有典型错误 | 解决步骤 | 机制 |
|---|---|---|
| 内部插脚悬空、漏件、零件穿插（任务 13、18） | 第 2 步几何自查 | 实体接触图查出孤立件和穿插，退回重建内部结构 |
| 尺寸建错，模型自写检查也跟着错 | 第 3 步独立校验 | 检查项由平台从读图结果派生，模型不能修改或删除 |
| 总长严重缩水（任务 13 为 144 mm，图纸约 848 mm） | 第 3 步自洽校验与独立校验 | 读图时核对分段之和等于总长，再对交付 STEP 实测 |
| 标注漏读 | 第 3 步覆盖检查 | 每个已识别标注须标明已采用、待确认或不适用 |
| 读错数值或料号 | 第 3 步评审模型二次读图 | 两次独立读数不一致即进入人工确认，不静默采用 |
| 端部方向反、缺外部特征 | 第 2 步投影比对 | 评审模型对比原图与模型视图，给出疑点提示 |
| 同系列型号每次结果不一致 | 第 5 步生成器 | 型号匹配且参数齐全时用参数化生成器，结果稳定 |
| 同类错误反复出现 | 第 4 步规则库 | 审核过的纠正成为规则，读图时补足图纸未示信息 |
| 人工难以发现模型错误 | 第 6 步审核联动 | 点击尺寸即可定位原图与 3D 零件 |

预期收益从大到小：第 3 步打破“自己检查自己”，收益最大；第 2 步直接针对内部结构短板；第 5 步提升稳定性和速度；第 4、6 步靠长期积累。**第 2、3 步初期只做旁路记录、不拦截发布；只有在误报验证合格并单独审批接入发布门禁、能把失败项退回建模模型重做之后，交付准确率才会真正提升。** 在此之前提升的是发现错误的能力，由第 1 步的基线对照量化。

## 模型角色

| 角色 | 职责 | 当前配置 |
|---|---|---|
| 建模模型 | 读图、写 CadQuery 作业、按失败项重做 | 每次上传图纸时选择本次使用的模型；未选择时用模型供应商设置的默认模型（系统内置缺省为 `deepseek-flash`，见 [model_config.py](../backend/app/model_config.py#L19)） |
| 评审模型 | 第 1 步答案盲读核对；第 2 步投影疑点判断；第 3 步关键项二次读图 | 从已配置的模型供应商中选择，须与本次建模模型不同源 |

- **按次判断不同源：** 建模模型每次上传可以不同，所以“不同源”按每次运行判断：评审模型须与该次实际使用的建模模型不同源。评测报告和任务记录须同时记下两者的实际模型名。
- **不同源的含义：** 不同厂商或不同模型家族，同一家族的不同档位（如 flash 与 pro）不算不同源。目的是避免评审与建模共享同一类读图盲区；若评审模型与建模模型同源，测试集会把建模模型的系统性误读“核对”成正确答案，评测失去意义。
- **与答案起草者的关系：** 核心风险由“评审与建模不同源”覆盖，不再单独追溯草稿起草模型；若已知起草模型，在核对报告中注明即可。
- **评审模型不做决定：** 它只产生读数、疑点和分歧，不能自行宣布检查通过，也不能修改读图结果或删除检查项；分歧走“存疑”或既有人工确认流程。
- **实施边界：** 第 1 步在评测脚本中按参数选择评审模型，属于评测工具，不改产品。第 2、3 步若要在产品里使用评审模型，需要在现有“供应商默认模型 + 上传时选择模型”的基础上增加评审模型的选择和不同源校验，涉及配置、数据模型和上传流程，须单独提案。

## 目标流程与约束

1. **预处理。** 保持页码、旋转和坐标一致。矢量 PDF 优先提取文字与位置；扫描件或文字转曲时按需 OCR 和局部放大。原图区域是复核依据，OCR 结果不是原图事实。
2. **先读图，再建模。** 识别目标料号和视图，记录零件、尺寸、公差、接线、技术要求以及未决冲突。读图结果先固定版本，再交给建模；修改读图要记录原因和证据，不能为让模型过检而倒改目标。
3. **独立验收。** 从读图结果生成可测量的检查项，对交付 STEP 回读测量，再做几何内部自查和同视向投影比对。模型可补充检查，不能删除独立检查。人工项、无法匹配项和未测量项均保留状态，不能当作通过。
4. **审核与积累。** 审核人可从异常回到原图证据和对应 3D 零件。只把审核通过、型号和版本明确的模型纳入正式库；可复用的纠正另行审核成规则或生成器。

保留现有 CAD 沙箱、STEP 回读、几何门禁、人工确认续跑和多模型配置。线束 STEP 必须按真实尺寸交付，HTML 断线总览只是展示。外观照片可辅助判断方向和外露特征；没有比例基准、型号或版本对应关系的照片不能定尺寸，也不能证明不可见接线。图纸与实物或料号冲突时先核对版本和制造商资料；影响关键尺寸、型号或接线的冲突走既有人工确认流程，不静默覆盖原图。规则只在适用条件成立时补足图纸未示信息。

## 路线与当前进度

| 步骤 | 交付目标 | 当前状态 |
|---|---|---|
| 0. 取消多项目、合并为单一全局工作区（前置） | 合并现有项目与模型供应商、统一全局三角色、评测批次 `is_eval` 默认隐藏 | 已完成并合入 `origin/dev`（`f61914b`、`012_single_workspace`、全局三角色与路由、`410 Gone` 下线多项目、前端开关与徽标、`eval/run.py`、`msedge` E2E 全部通过） |
| 1. 测试集和准确率指标 | 评审模型交叉核对的答案、可重复评分、含负例的可比较基线 | 已完成并合入 `origin/dev`（`f61914b`；11 项单测 + 5 类负例回归 + 20 份答案 `deepseek-flash` 盲读冻结 + `20261202-existing-crosschecked` 重算 + `20261202-122412-convert` 全流程 20/20 `gpt-6.2-astra` 基线） |
| 2. 内部自查和投影比对 | 几何检查发现悬空、漏件和穿插；投影辅助发现缺特征和方向错误 | **2A 通用内部自查 + `/build` 阻塞门禁已完成并合入 `origin/dev`**（`f61914b`；[internal_audit.py](../cad_runner/scripts/internal_audit.py)、[build_cad.py](../cad_runner/scripts/build_cad.py)、[agent_runner.py](../backend/app/agent_runner.py)、[audit_internal.py](../eval/audit_internal.py)；`20261202-165144-convert` 实测 `20/20` 通过、图纸未示项 `2/8 (25%) → 8/10 (80%)`）；2B 暂未开工 |
| 3. 零件身份约定、带出处读图、自动校验和覆盖检查 | 零件 ID 贯穿读图到交付；关键尺寸和结构从原图到验收可追溯 | **全部子阶段（3A/3B/3C-Shadow `f61914b`；3C-v2 + 3C-Gate `51f4a2b`）已完成、合入 `origin/dev` 并同步上线，默认启用 `READING_PIPELINE_MODE=gate`**（[3C-Gate 提案](superpowers/plans/2026-12-04-stage-3c-gate-readiness.md)；20 图实测 [gate_3c_report.md](../output/eval/20261204-220351-convert/gate_3c_report.md)：`17 published / 2 nc / 1 fail`、盲审 `19/20` 一致、尺寸项 `71/71=100%`、缺项假分歧 `0/20`、独立 STEP 校验 `66/66=100%` (`verified_fail=0`, `unmatched=0`)；保留 `.env` 一键回退 `shadow`） |
| 4. 规则库和修正闭环 | 经审核的纠正可复用，冲突可追踪 | 推迟，待线上积累足够真实审核纠正样本后再启动 |
| 5. 常见系列参数化生成器 | 同系列不同合法型号稳定生成，未知系列仍动态建模 | 未开工，待选定高频系列并补充 3–5 份完整选型表图纸后启动 |
| 6. 审核页面尺寸与 3D 联动 | 在原图、实测值和对应零件之间定位 | **已完成、合入 `origin/dev` 并同步上线（`d002a63`）**（[阶段 6 提案](superpowers/plans/2026-12-04-stage-6-review-linkage.md)；宿主机 `65 passed`、容器 `120 passed, 10 skipped`、`npm run build` 0、Microsoft Edge `channel="msedge"` 6 场景 E2E 全通过） |

### 1. 测试集和准确率指标

从 29 个已发布任务按原图 SHA-256 去重得到 20 张图，覆盖板端连接器、M8/M12、线束、电源线和法兰板。答案由 AI 从图纸起草，检查项按「图纸标注」「图纸未示」「图纸有误」分别统计。[评测说明](../eval/README.md)记录用例格式、[打分脚本](../eval/score.py)和[采集脚本](../eval/run.py)的用法。打分只读交付 STEP，不执行原建模脚本。

[参考报告](../output/eval/20261201-155117-existing/report.md)和[结构化结果](../output/eval/20261201-155117-existing/results.json)是本机运行产物；原图、答案和运行结果均不随 Git 检出。为避免本地报告丢失后无法恢复上下文，关键结果记录如下：

| 指标 | 现有 STEP（草稿口径 `20261201-155117`） | 现有 STEP（AI 交叉核对基线 `20261202-existing-crosschecked`） | `gpt-6.2-astra` 阶段 1 基线（`20261202-122412-convert`） | 接入 2A 门禁 + 内部接线提示词（`20261202-165144-convert`） | 阶段 3A 零件身份约定（`20261202-190339-convert`） | 阶段 3C-Shadow（`20261203-001914-convert`） | 阶段 3C-v2 Shadow（`20261203-092902-convert`） | 阶段 3C-Gate 默认门禁（`20261204-220351-convert`） |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 纳入/转换成功数 | 20/20（样本来自已发布任务，不是全流程成功率） | 20/20 | 20/20（停在待确认 `0`） | **20/20**（停在待确认 `0`） | **20/20**（停在待确认 `0`；`part_manifest` 合规 **20/20**） | **19/20**（停在待确认 `0`；`part_manifest` 合规 **19/19**；`wl-b03-y50` 支路端子被 `HARNESS` 阻塞） | **16/20**（`part_manifest` 合规 **16/16**；2 件 `needs_confirmation` 为真实图面矛盾；`e200916071b` / `wl-b03-y50` 遭 `harness_view` 误杀） | **17/20**（`part_manifest` & 2A 自查 **17/17**；`e200916071b` 恢复发布；2 件 `needs_confirmation` 为真实图面错标/料号位数分歧；`wl-b03-y50` 消除假贴片误杀并在 `gate` 独立校验自修复后因跨省略区复合件止步） |
| 料号正确 | 18/20 | 10/10（另有 10 份料号存疑不计分母） | 10/10（另有 10 份料号存疑不计分母） | **10/10**（另有 10 份料号存疑不计分母） | **10/10**（另有 10 份料号存疑不计分母） | **10/10**（另有 10 份料号存疑不计分母） | **7/10**（已发布集 **7/7**，3 缺均因未发布；跨家族盲审 **20/20 = 100%**） | **9/10**（已发布集 **9/9**；盲审用例 **19/20 = 95%**、关键尺寸 **71/71 = 100%**、缺项假分歧 **0/20**） |
| 图纸标注项通过 | 110/115（96%） | 97/101（96%） | 93/102（91%） | **95/101（94%）** | **103/104（99%）**（`--strict-part-ids`：`95/95 = 100%`） | **92/102（90%）**（缺 `wl-b03-y50` 占 5 项；M8 关键词未命中 4 项/未匹配 2 项） | **77/102（75%）**（已发布 16 件 **`77/83 = 92.8%`**；独立 STEP 校验 **`63/63 = 100%`**、`verified_fail = 0`、`unmatched = 0`） | **84/102（82%）**（已发布 17 件 **`84/89 = 94.4%`**；独立 STEP 校验 **`66/66 = 100%`**、`verified_fail = 0`、`unmatched = 0`） |
| 图纸未示项通过 | 5/11（45%） | 5/10（50%） | 2/8（25%） | **8/10（80%）** | **8/10（80%）**（`--strict-part-ids`：`7/9 = 78%`） | **7/10（70%）** | **5/10（50%）**（4 件未发布占缺） | **6/10（60%）**（已发布集 `6/9 = 66.7%`） |
| 图纸有误项通过 | 2/3（67%） | 1/2（50%） | 0/1（0%） | **1/2（50%）** | **1/2（50%）** | **1/2（50%）** | **1/2（50%）** | **1/2（50%）** |
| 人工核对 / 未匹配 / 存疑 | 106 / 4 / – | 106 / 3 / 17（存疑与未匹配不计入通过率） | 106 / 5 / 17（存疑与未匹配不计入通过率） | 106 / 3 / 17（存疑与未匹配不计入通过率） | 106 / **0** / 17（ID 精确命中 `80` / 回退 `10`；`--strict-part-ids` 未匹配 `10`） | 106 / 2 / 17（ID 精确命中 `44` / 回退 `33`） | 106 / 2 / 17（ID 精确命中 `51` / 回退 `10`；独立验证 `unmatched = 0`） | 106 / 2 / 17（ID 精确命中 **`61`** / 回退 `10`；独立验证 `unmatched = 0`） |
| 有效核对占比 / 自动可测占比 | – | 116/133（87.2%） / 113/239（47.3%） | 116/133（87.2%） / 111/239（46.4%） | 116/133（87.2%） / 113/239（47.3%） | 116/133（87.2%） / **116/239（48.5%）** | 116/133（87.2%） / 114/239（47.7%） | 116/133（87.2%） / 114/239（47.7%） | 116/133（87.2%） / 114/239（47.7%） |
| 平均输入 / 输出 token 与耗时 | – | – | 61,484 / 2,130 token · 60 秒/图（平均建模失败 `0.7` 次） | 66,090 / 2,112 token · 70 秒/图（平均建模失败 **`0.6` 次**） | 65,174 / 2,205 token · **62 秒/图**（平均建模失败 `0.6` 次） | **98,114 / 6,589 token · 147.4 秒/图**（含读图 65.3s + 盲读 13.2s + 建模 60.9s，建模失败 `0.5` 次） | **99,155 / 6,659 token · 133.1 秒/图**（总耗时 2662.8s，较初版 3C 提速 ~9.7%，建模失败 `0.5` 次） | **87,145 / 6,301 token · 155.0 秒/图**（总耗时 3100.9s；总输入 Token 较 3C-v2 **-12.1%**，建模失败 `0.5` 次） |

- `WL-B21-672`（任务 13）的 STEP 最长边为 144 mm，图纸所标插头和露出线缆长度合计约 848 mm（注：该项因评审模型未加分段 48 mm 读为 800 mm 而标为存疑）；试跑也未测到插针组与导芯接触。`WL-B21-417-12100`（任务 18）的总长通过，但也未测到插针组与铜芯接触。国标电源线（任务 36）的 7 项双读一致自动检查全部通过（`cable_length` 标为存疑），可作为正例。组级几何接触不是逐针接线正确或电气连通的证明；复核失败项时要排除零件命名和分组误差。
- **阶段 1 本次执行与验证记录（2026-12-02）：**
  - 单测：`python -m pytest --noconftest --basetemp=... backend/tests/test_eval_score_unit.py -v`（内部调用 `D:\projects\3D\.venv-cad\Scripts\python.exe` 执行 STEP 与 `score.py`；注：`.venv-cad` 未安装 `pytest`，故由系统 Python 驱动 `pytest`）→ 11 项全通过，退出码 `0`（26.79 s）。
  - 负例回归：`D:\projects\3D\.venv-cad\Scripts\python.exe eval/make_negatives.py --out output/eval/negatives` 后执行 `eval/score.py output/eval/negatives --cases output/eval/negatives/cases` → 退出码 `0`，5 类注入故障（总长缩水、少 1 根插针、插针脱离导体、缺锁紧螺母、针距偏移）全部判为 `fail`（0 通过、0 未匹配、0 存疑）。
  - 盲读交叉核对：`eval/crosscheck.py`（评审模型 `deepseek-flash` [`deepseek` 家族]，对照建模模型 `gpt-6.2-astra` [`openai` 家族]）完成 20 份答案盲读并补跑 3 项 `ConnectTimeout`（`--retry-api-errors`），总计 156 次调用、输入 286,773 / 输出 15,532 token（缓存命中 5,120）；自动项 116/133 `consistent`、17 `disputed`、106 `manual_skip`，料号 10/20 `consistent`、10 `disputed`；`verified_by` 已写为 `ai-crosscheck:deepseek-flash@2026-12-02`，差异报告见 [20261202-105748-crosscheck/crosscheck_report.md](../output/eval/20261202-105748-crosscheck/crosscheck_report.md) 与 [20261202-crosscheck-retry/crosscheck_report.md](../output/eval/20261202-crosscheck-retry/crosscheck_report.md)，冻结哈希与清单见 [20261202-frozen-testset.json](../output/eval/20261202-frozen-testset.json)，重算基线见 [20261202-existing-crosschecked/report.md](../output/eval/20261202-existing-crosschecked/report.md)（其中任务 3 `flg-8050` 旧产物因使用 `deepseek-flash` 生成而被同源检测器如实告警）。
  - 盲测保留集（5 张代表性图纸，后续规则/生成器调优禁用）：`b040108m0`（超细间距 SMT 双排公座）、`m08axx-01-010`（M8 圆形直头）、`e200916071b`（带屏蔽及图纸矛盾标注线束）、`wlu3f0-181xxx190`（双层 USB 3.0 金属壳母座）、`0119-0570-001`（6 芯双胶壳线束）。
  - **前置单工作区合并与阶段 1 `convert` 完成记录（2026-12-02）：**
    - 后端集成测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py` → `88 passed, 10 skipped`（退出码 `0`；跳过的 10 项均为未配置 `M3_SIM_URL` 的 M3 外部桩仿真/冷却用例，含 `test_single_workspace_migration.py` 2 项、`test_permissions.py` 2 项、`test_multi_provider.py`、`test_task_deletion.py` 等全部通过）。
    - 宿主机评测与 CAD 单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_eval_score_unit.py backend/tests/test_cad_runner_unit.py -v` → `23 passed`（退出码 `0`）。
    - 前端构建：`npm --prefix frontend run build`（含 `tsc --noEmit && vite build`）→ 退出码 `0`（`✓ built in 224ms`）。
    - 本地迁移与 Edge E2E：执行 `docker compose up -d --build`（运行 `012_single_workspace` 迁移及 `bootstrap`），Microsoft Edge Playwright（`channel="msedge"`）验证提案第 9.2 节全部 4 项场景（无项目下拉框与全局「公司的GPT」、操作员 `own` 隔离/强制改密/只读查看员、`is_eval` 默认隐藏与切换「评测」徽标、1024×768 / 900×700 并排布局无溢出）均通过（退出码 `0`）。
    - 阶段 1 `convert` 全流程对照：`python eval/run.py convert --profile 5 --compare output/eval/20261202-existing-crosschecked/results.json --strict-cross-family` → 退出码 `0`，跨家族前置与评分校验通过（`gpt-6.2-astra` [`openai`] vs `deepseek-flash` [`deepseek`]），总计输入 `1,229,671` token、输出 `42,594` token、耗时 `1278.46` 秒，生成 [20261202-122412-convert/report.md](../output/eval/20261202-122412-convert/report.md)。与 `20261202-existing-crosschecked` 相比共有 19 项检查状态变化（`wl-b21-672` 的 `cable_length`、`wl-b03-y50` 的 `splice_exists`/`shield_exists` 等 5 项转通过；`e200916077b`、`gb-power-cord` 等部分线缆接通及外观件检查新暴露为未通过/未匹配）。当前所有改动留在本地 `feat/eval-testset`，未提交、未推送、未部署线上 GCP。
- **评分局限：** 零件按名称关键词匹配，名称由建模模型给出，命名偏差会把检查变成未匹配而退出分母；`extent` 取匹配零件的整体包围盒，`pitch` 取实体中心最小距离，只能发现大错，不能证明分段长度、孔位等特征级尺寸；`touch` 用精确距离（≤0.05 mm），可信度较高。样本全部来自已发布任务，存在幸存者偏差；部分答案放宽了公差（如线缆长度 ±50）。约 44% 的检查项为人工项，自动通过率只代表可自动测量的部分。

**交叉核对流程：**

1. 评审模型只拿原图、检查项描述和出处区域，不给预期值、公差和草稿结论，逐项盲读数值、数量、料号或是否存在。
2. 读数在答案公差内（无公差的计数、存在性和料号要求完全一致）标“双读一致”；否则标“存疑”，记录两份读数和评审模型给出的依据区域。不做第三次读取或投票。
3. 每项记录核对状态（建议字段 `review`：`consistent` / `disputed`）；用例级 `verified_by` 记为 `ai-crosscheck:<评审模型>@<日期>`，不得写成工程师签核。
4. 正式指标只计“双读一致”的项；“存疑”项在报告中单列，等待人工确认或下次复核，不计入通过率和分母（`eval/score.py` 已改为按项级状态 `consistent` / `disputed` 统计）。
5. 已知局限：评审模型与起草模型犯同一种读图错误时无法发现。日后如能人工抽查两三份，用于估计该盲区。

**负例：** 为若干用例制作故意改错的 STEP（如缩短总长、删掉一根插针、把插针移离导体），评分必须判为失败，证明评分不会全部放行。

**重新转换：** 不再新建独立测试项目；在完成单工作区合并后，运行 `eval/run.py convert` 直接指定全局建模模型（须与答案评审模型不同源），并自动给评测批次打 `is_eval=TRUE` 标记（日常工作台与成品库默认隐藏），一轮实测约 123 万输入 token（平均 61,484/图），不设上限。评审模型在评测脚本侧按参数选择，不污染日常配置。

- **验收条件：** 评审模型覆盖全部自动检查项和料号，冻结答案版本及样本清单，记录存疑、未匹配和人工项；负例全部判失败；打分单元测试复跑通过并记录退出码。用合并后的全局建模模型与记录的流程版本重新转换同一批图纸（评测批次带 `is_eval=TRUE`），记录成功、待确认、失败、料号、检查通过率、覆盖率、耗时和 token；按相同口径与旧流程逐项对照；为后续规则和生成器预留未参与调优的验证样本。第 3 步零件身份约定上线后，评分改为按零件 ID 匹配，并重算基线。

### 2. 内部自查和投影比对

先做只读旁路检查，不改变发布行为。**以几何内部自查为主：** 对交付 STEP 建立实体接触图，用精确距离和交集体积检查孤立零件（悬空）、意外穿插和必要接触对（如插针与导体），并核对零件数量与读图清单是否一致。结果确定、成本低，直接对应隐藏包胶后插脚悬空这类问题。

**投影比对为辅，降为可选试验：** 难点不在生成模型投影（CAD 执行器的 CadQuery 2.8 `getSVG` 即可），而在原图中定位视图、判断视向和比例、处理断线与局部放大，像素级配准误报会很多。因此改为把模型同视向渲染图与原图局部并排交给评审模型做定性判断（端部方向、缺失特征、孔位布局），只输出疑点，不拿图像像素当尺寸，不作为门禁依据。

- **当前证据与已落地实现（2026-12-02）：** 直角插头接线专项提交 `a571120` 的通用能力与规则已完整合入主代码路径：
  - [internal_audit.py](../cad_runner/scripts/internal_audit.py)：优先将 `SocketWires`/`PlugWires`/`P1Leads`/`PinLeads` 等显式铜引线归为 `conductor`；实施双阈值（导电接通 `ELECTRICAL_CONTACT_GAP_MM = 0.05`，机械防悬空 `MECHANICAL_CONTACT_GAP_MM = 0.10`）；普通异部件 `> 0.25 mm³ & > 25%` 阻断、`15%–25%` 归入 `interference_warnings`（不阻断），线芯间保持 `> 0.05 mm³ & > 5%` 阻断；拆分 `audit_restored(restored, ...)` 供 `build_pair()` 零重复加载调用；结合 `BRepBndLib.Add_s` 快速面包围盒预筛、`BRepClass3d_SolidClassifier` 替代超重全实体距离、优先验证导电对与轻部件、`box_vol` 穿插上界预过滤及 `contact_time_budget_seconds`（5 s）/ `time_budget_seconds`（5 s）双时间护栏优化高密连接器耗时（预算触发时不误判悬空或未接插脚）。
  - [build_cad.py](../cad_runner/scripts/build_cad.py)：在 `build_pair()` 中接在 `check_engineering_sanity()` 之后调用 `check_internal_audit()`，失败时抛出单行自修复中文指导，通过后将精简摘要写入 `validation["internal_audit"]`（所有既有门禁原样保留）。
  - [agent_runner.py](../backend/app/agent_runner.py)：`SYSTEM_PROMPT` 补充线芯伸入接头接插脚、`HARNESS` 内转弯导线段独立建件不入 `cable_parts`、`NOTES` 写「图纸未示，按常识补全：…」及门禁规则说明；`render_acceptance_report()` 输出内部自查、导电连通、重叠预警及跳过/超时如实说明。
  - [audit_internal.py](../eval/audit_internal.py)：汇总并展示 `interference_warnings` 与 `contact_budget_exceeded`。
- **首批样例：** 反例为任务 13 `wl-b21-672`、任务 18 `wl-b21-417-12100`、新基线 4 个未接导体例（`e200916077b`、`gb-power-cord`、`wl-b21-417-12100`、`wl-b21-672`）及复合件内悬空/外壳严重穿插/线芯穿插/清单不符/直角插头悬空；正例为任务 36 国标电源线、带 1 根 NC 空针的 `a571120` 式直角插头、`0119-0570-001`、纯板端/法兰板（`flg-8050`、`b040108m0` 等）及微小过盈重叠。
- **阶段 2A 只读旁路及接入门禁改造完整验证与对比（2026-12-02）：**
  - 宿主机单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_internal_audit_unit.py backend/tests/test_cad_runner_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v` → **`37 passed`**（退出码 `0`，`175.59 s`；含 `SocketWires`/`PinLeads` 角色、0.075 mm 机械 vs 导电双阈值、19.7% 预警、`audit_restored`、超时护栏、`build_pair()` 门禁正反例与提示词/报告回归）。
  - 容器后端集成测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py` → **`90 passed, 10 skipped`**（退出码 `0`，`88.12 s`；含 `agent_runner` 新增提示词与验收报告单测，跳过的 10 项均为未配置 `M3_SIM_URL` 的 M3 外部桩仿真/冷却用例）。
  - **两套历史 20 张基线优化前后复验（`eval/audit_internal.py`）：**
    - 旧基线 `output/eval/20261202-existing-crosschecked`（退出码 `0`）：**17 pass / 3 fail**（优化前 16/4），均耗时由 `5351.6 ms` 降至 **`2381.2 ms`**（满足 `≤ 2.5 s` 目标；`b040108m0` `22984 ms → 3890 ms`，`m08xxx-02-010` `17547 ms → 4829 ms`，`b200528f0` `21703 ms → 10125 ms`，最大值受 65 实体 STEP 加载与重面计算影响仍高于 6 s 期望值）。任务 14 `wldbf0-1561g1208`（`0.075 mm`）已通过；任务 36 `gb-power-cord` `SocketWires` 已正确识为 `conductor`（`6/6`）；任务 11 `wl-b03-y50`、任务 18 `wl-b21-417-12100`、任务 13 `wl-b21-672` 仍 100% 检出（见 [20261202-existing-crosschecked/internal_audit_report.md](../output/eval/20261202-existing-crosschecked/internal_audit_report.md)）。
    - 阶段 1 基线 `output/eval/20261202-122412-convert`（退出码 `0`）：**15 pass / 5 fail**（优化前 14/6），均耗时由 `3115.7 ms` 降至 **`2446.9 ms`**（满足 `≤ 2.5 s` 目标；`b040108m0` `14468 ms → 6656 ms`，`e200916071b` `16313 ms → 8187 ms`，`e200916071b` 的 `19.7%` 交叠已转入 `interference_warnings` 不阻断，且 `wl-b03-y50` 及全部 4 份未接导体反例仍 100% 检出；见 [20261202-122412-convert/internal_audit_report.md](../output/eval/20261202-122412-convert/internal_audit_report.md)）。
  - **接入门禁后全流程 20 张图实测对比：**
    - 重建本地服务：`docker compose up -d --build cad-runner api worker`（退出码 `0`），确认 `/api/health` 200 及容器内门禁参数 `0.05 / 0.1 / 0.25`。
    - 执行 `python -u eval/run.py convert --profile 5 --compare output/eval/20261202-122412-convert/results.json --strict-cross-family`（`gpt-6.2-astra` [`openai`] vs 评审 `deepseek-flash` [`deepseek`]，退出码 `0`，耗时 `1487.8 s`）生成 [20261202-165144-convert/report.md](../output/eval/20261202-165144-convert/report.md)：
      - **转换成功**：**20/20**（停在待确认 `0`，门禁 0 误杀）；
      - **图纸未示项通过率**：**`2/8 (25%) → 8/10 (80%)`**（`e200916077b` `terminal_conductor_touch`、`gb-power-cord` `plug_pin_touch` 与 `c13_contact_touch`、`wl-b03-y50` `terminal_conductor_touch`、`wl-b21-417-12100` `pin_conductor_touch`、`wl-b21-672` `pin_conductor_touch` 全部转通过，且如 `gb-power-cord` 已在 `NOTES` 规范写明「图纸未示，按常识补全：…」）；
      - **图纸标注项通过率**：**`93/102 (91%) → 95/101 (94%)`**；**图纸有误项**：**`0/1 (0%) → 1/2 (50%)`**；平均建模失败次数 **`0.7 → 0.6` 次**（平均耗时 70 秒、输入 `66,090` / 输出 `2,112` token）。
    - 对新产出目录复跑 `D:\projects\3D\.venv-cad\Scripts\python.exe eval/audit_internal.py output/eval/20261202-165144-convert`（退出码 `0`）：**20 pass / 0 fail**（`floating_solids=0`、`disconnected_pin_parts=0`、`severe_interference=0`，均耗时 `2882.1 ms` / 最大 `10563 ms`，`skipped_pairs=1018` 主要为高密多芯线束 `wl-b03-y50` [680] 与 `e200916071b` [330] 在优先验证完 `18/18` 与 `7/7` 导电触点后触发 5 s 接触图时间预算护栏所致；见 [20261202-165144-convert/internal_audit_report.md](../output/eval/20261202-165144-convert/internal_audit_report.md)）。
- **可接受误报与剩余注意项：** 通用内部自查在已知正例上误报已验证为 0，并已正式合入 `/build` 阻塞门禁；超 50 实体线束在 5 s 接触预算内可能触发 `contact_budget_exceeded` 与 `skipped_pairs`，已在验收报告中如实明示，不伪装全量完成；投影比对（2B）暂未实施，不作为门禁依据。
- **验收条件：** 几何自查在首批反例上全部报出问题、在正例上零误报，并能发现穿插和漏件（**2A 已通过并在审批后合入 `/build` 阻塞门禁**）；若后续启动 2B 投影试验，报告须给出原图与模型视图、疑点和检查范围及误报率，投影比对不接入门禁。

### 3. 零件身份约定、带出处读图、自动校验和覆盖检查

**首个子阶段：零件身份约定（阶段 3A 已完成实现与全量验证，见[阶段 3A 提案](superpowers/plans/2026-12-02-part-identity-contract.md)）。**
- **已落地实现（2026-12-02）：**
  - [part_contract.py](../cad_runner/scripts/part_contract.py)：定义 `PART_ID_RE`（`^[a-z][a-z0-9_]{1,47}$`）、13 个规范角色（`outer_shell`、`metal_shell`、`insulator`、`pin`、`conductor`、`cable_jacket`、`cable_core`、`shield`、`seal`、`sleeve`、`fastener`、`plate`、`other`）及 `validate_part_manifest_schema()` / `validate_part_manifest()` / `manifest_labels()` / `is_valid_part_manifest()`。
  - [sandbox.py](../cad_runner/sandbox.py)、[server.py](../cad_runner/server.py) 与 [dynamic_work.py](../backend/app/dynamic_work.py)：`POST /build` 新增可选参数 `require_part_manifest`（默认 `False` 保留历史兼容）与 `expected_part_manifest`（为 3C 预留）；线上工作流 `_cad_runner_build()` 强制传 `"require_part_manifest": True`。
  - [build_cad.py](../cad_runner/scripts/build_cad.py) 与 [internal_audit.py](../cad_runner/scripts/internal_audit.py)：`build_pair()` 校验 `PART_MANIFEST` 与 STEP 部件、单件实体数、总实体数一致性，并将 `stepPart` / `partRole` 写入 HTML 网格、将 `validation["part_manifest"]` 落盘；`infer_part_role()` 通过 `ROLE_TO_AUDIT` 决定性识别全部 13 个角色（`cable_core` `is_wire_core=True`，`cable_jacket`/`sleeve` `is_wire_core=False`），不再受中文显示名关键词影响。
  - [agent_runner.py](../backend/app/agent_runner.py)：`SYSTEM_PROMPT` 强制声明 `PART_MANIFEST`、小写蛇形 ID、复合阵列集合规则与标准词表；`render_acceptance_report()` 新增「部件角色」「实体数」列并保留历史产物三列表兼容。
  - [eval/score.py](../eval/score.py)、[eval/README.md](../eval/README.md) 与 `eval/cases/*.json`：新增 `part_ids` / `to_part_ids` 优先精确匹配、关键词回退与 `--strict-part-ids` 模式，报告新增 `part_manifest` 合规率与精确 ID 命中统计（20 份本地用例已完成 `part_ids` 补充且保持原有冻结指标字段不变）。
- **阶段 3A 完整验证结果（2026-12-02）：**
  - 宿主机单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v` → **`42 passed`**（退出码 `0`，`190.54 s`）。
  - 容器后端回归：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py` → **`93 passed, 10 skipped`**（退出码 `0`，`61.77 s`；跳过 10 项均为未配置 `M3_SIM_URL` 的 M3 外部桩仿真/冷却用例）。
  - 全流程 20 张图对照：重建本地服务 `docker compose up -d --build cad-runner api worker`（退出码 `0`）后运行 `python -u eval/run.py convert --profile 5 --compare output/eval/20261202-165144-convert/results.json --strict-cross-family`（`gpt-6.2-astra` vs `deepseek-flash`，退出码 `0`，耗时 `1311.83 s`，生成 [20261202-190339-convert/report.md](../output/eval/20261202-190339-convert/report.md)）：
    - **转换成功 20/20**（停在待确认 `0`），**`part_manifest` 合规 20/20（100.0%）**；
    - 标准口径 `part_id` 精确命中 **`80`** / 关键词回退 `10` / **未匹配项由 `3` 降为 `0`**，图纸标注项通过 **`95/101 (94%) → 103/104 (99%)`**，图纸未示项保持 **`8/10 (80%)`**；
    - `--strict-part-ids` 严格复核（[report.strict_part_ids.md](../output/eval/20261202-190339-convert/report.strict_part_ids.md)，退出码 `0`）：精确命中 `80 / 0`、图纸标注 `95/95 (100%)`、图纸未示 `7/9 (78%)`、未匹配 `10`（暴露多端/细分件命名映射仍可随 3C 读图规范进一步收敛）；
    - `eval/audit_internal.py` 独立复核（[internal_audit_report.md](../output/eval/20261202-190339-convert/internal_audit_report.md)，退出码 `0`）：**20 pass / 0 fail**（平均耗时 `2250.8 ms`，`floating_solids=0`、`disconnected_pin_parts=0`、`severe_interference=0`、`manifest_issues=0`）；
    - 全部 20 份已发布验收报告均含「部件角色」「实体数」列，全部 20 份离线 3D HTML 均已嵌入 `"stepPart"` 与 `"partRole"`。本阶段未修改数据库结构、业务 API 路由、前端页面或 `viewer.html` 交互脚本，所有改动留在本地 `feat/eval-testset`（未提交/推送/部署）。

**第二个子阶段：产品内评审模型配置与逐次不同源校验（阶段 3B 已完成实现与全量验证，见[阶段 3B 提案](superpowers/plans/2026-12-02-reviewer-model-product.md)）。**
- **已落地实现（2026-12-02）：**
  - [model_family.py](../backend/app/model_family.py) 与 [eval/model_family.py](../eval/model_family.py)：提升为后端公共模块，补充唯一可信单厂商官方 `base_url` 兜底（OpenRouter/自定义中转域名保持 `unknown`）与 `assert_cross_family()`；`eval/model_family.py` 改为薄重导出层实现零重复。
  - [013_reviewer_model.py](../backend/migrations/versions/013_reviewer_model.py)：基于 `INFORMATION_SCHEMA` 幂等为 `project_model_profile` 增加 `is_default_reviewer` 与 `idx_project_default_reviewer`，为 `dynamic_run` 增加 `reviewer_profile_id`（外键 `ON DELETE SET NULL` 保留文本快照）、`reviewer_provider_name`、`reviewer_model_protocol`、`reviewer_model_name`。
  - [model_config.py](../backend/app/model_config.py)：支持 `is_default_reviewer` 全局互斥与 `model_family` / `default_reviewer`（含 `cross_family_ok` 与告警文案）序列化；新增管理员路由 `POST /api/model-profiles/{profile_id}/activate-reviewer` 与 `DELETE /api/model-profiles/default-reviewer`；停用/删除默认评审自动清除；`resolve_reviewer_config()` 严格不回退 `.env` 密钥；新增公共校验函数 `resolve_and_validate_reviewer_selection()`。
  - [main.py](../backend/app/main.py)、[ingest.py](../backend/app/ingest.py)、[dynamic_routes.py](../backend/app/dynamic_routes.py)、[dynamic_work.py](../backend/app/dynamic_work.py) 与 [eval/run.py](../eval/run.py)：上传支持 `reviewer_profile_id` / `disable_reviewer`、重跑支持 `reviewer_profile_id` / `clear_reviewer`，API 层对同源或 `unknown` 直接 HTTP 422；`GET /api/tasks/{task_id}/dynamic` 返回 `model_family` 与 `reviewer_*` 5 字段；Worker 在拉起建模前执行二次不同源校验（同源或缺失密钥直接 `fail_dynamic_stage()`，零 LLM 请求）并落盘评审快照；`eval/run.py convert` 自动附带 `disable_reviewer="true"`；本阶段未拆分读图与建模、未发实际评审 LLM 请求，也未在验收报告中虚标“已双读”。
  - 前端 [ModelConfigPanel.tsx](../frontend/src/ModelConfigPanel.tsx)、[Workbench.tsx](../frontend/src/Workbench.tsx)、[DynamicDetail.tsx](../frontend/src/DynamicDetail.tsx)、[main.tsx](../frontend/src/main.tsx) 与 [style.css](../frontend/src/style.css)：管理员「模型供应商」新增家族标签、`REVIEWER` 徽标、设为/取消默认评审按钮与同源琥珀色告警条；工作台上传与详情「换模型重跑」新增评审模型下拉框并实时禁用同源/`unknown` 选项及拦截冲突提交；详情头部并列展示建模与评审双模型；非管理员严格隐藏全部模型配置入口与下拉框，继续自动继承全局默认双模型。
- **阶段 3B 完整验证结果（2026-12-02）：**
  - 容器后端与迁移测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py` → **`97 passed, 10 skipped`**（退出码 `0`，`89.23 s`；包含 `013_reviewer_model` 幂等与外键保留、`model_family` 家族与不回退 `.env`、`is_default_reviewer` 互斥/RBAC/422 矩阵/Worker 篡改拦截全部通过；跳过的 10 项仍为未配置 `M3_SIM_URL` 的 M3 外部桩仿真/冷却用例）。
  - 宿主机评测与 CAD 单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v` → **`43 passed`**（退出码 `0`，`308.03 s`；含 `eval/model_family.py` 身份一致与 `eval/run.py` `disable_reviewer="true"` 回归）。
  - 前端编译与构建：`npm --prefix frontend run build`（`tsc --noEmit && vite build`）→ 退出码 `0`（`382 ms`）。
  - 本地重建与迁移：`docker compose up -d --build` → 退出码 `0`，`alembic_version = 013_reviewer_model`，`/api/health` 返回 `{"ok":true}`。
  - Microsoft Edge 端到端（Playwright 显式 `channel="msedge"`）：全部 5 项场景通过（退出码 `0`）——管理员家族标签与 `gpt-6.2-sol` 同源冲突横幅/切换 `DeepSeek OpenAI` 消除告警、工作台双下拉与实时同源禁用及详情双模型展示、「换模型重跑」同源禁用与异源提交、普通操作员严格隐藏配置入口/下拉框与重跑按钮并正常继承默认配置入队、`1024×768` / `900×700` 左右两栏并排零溢出。所有改动保留在本地 `feat/eval-testset`（未提交/推送/部署）。

**第三个子阶段：矢量坐标校准、读写分离、评审二次盲读与平台独立 STEP 校验（阶段 3C-Shadow 已完成实现、全量测试与 20 图实测，见[阶段 3C 提案](superpowers/plans/2026-12-02-reading-spec-and-independent-verify.md)）。**
- **已落地实现（2026-12-03，本地默认 `READING_PIPELINE_MODE=shadow` 旁路观测模式）：**
  - **矢量坐标校准（[drawing_input.py](../backend/app/drawing_input.py)）**：`extract_pdf_text_boxes()` 基于 `pdftotext -bbox-layout -cropbox -r 72` 并结合 `pdftoppm` 实际渲染宽高比自动修正 Poppler 旋转页宽高未互换缺陷；区分 `vector` / `raster_or_outlined`；`calibrate_bbox()` 实现数值/公差变体匹配、相邻两词合并与空间消歧；`PreparedDrawing.render_annotated_crop()` 输出带红框的局部放大图。
  - **迁移与删档闭环（[014_reading_spec_and_independent_checks.py](../backend/migrations/versions/014_reading_spec_and_independent_checks.py)、[task_deletion.py](../backend/app/task_deletion.py)、[model_config.py](../backend/app/model_config.py)）**：幂等迁移 `revision = "014_reading_spec_verify"` 为 `dynamic_run` 增加 `reading_sha`、`reading_version`、`review_diff_sha`、索引与外键；`cleanup_orphan_blobs()` 与 `_collect_task_shas()` 纳入新 SHA；同步统一 `_create_profile()` / `_update_profile()` 无独立密钥不能设默认评审（422）。
  - **版本化读图与零泄漏盲读（[reading_spec.py](../backend/app/reading_spec.py)、[reading_review.py](../backend/app/reading_review.py)）**：冻结 `reading-spec-v1`、4 类自洽检查及不可变人工确认升版 `v2`（`user_confirmed`）；单轮零泄漏关键项盲读与不投票差异比对 `review-diff-v1`（含零泄漏守卫与 JSON 重试失败标 `reviewer_error` 机制）。
  - **平台派生独立 STEP 校验（[independent_verify.py](../cad_runner/scripts/independent_verify.py)、[build_cad.py](../cad_runner/scripts/build_cad.py)、[sandbox.py](../cad_runner/sandbox.py)、[server.py](../cad_runner/server.py)）**：`POST /build` 接收可选 `reading_spec` 与 `independent_verify_mode`（`shadow`/`gate`）；模型自写 `checks()` 标记为 `origin="model_extra"`；平台对 `extent`/`count`/`pitch`/`exists`/`touch`/`manual`/`not_applicable` 执行严格 `part_id` 独立实测并输出 `independent-verify-v1` 5 态覆盖矩阵与免责声明（`manual_required`/`unmatched`/`not_applicable` 严格不计通过分母）。
  - **读写分离编排、验收报告与前端只读展示（[agent_runner.py](../backend/app/agent_runner.py)、[dynamic_work.py](../backend/app/dynamic_work.py)、[dynamic_routes.py](../backend/app/dynamic_routes.py)、[eval/run.py](../eval/run.py)、[DynamicDetail.tsx](../frontend/src/DynamicDetail.tsx)、[style.css](../frontend/src/style.css)）**：支持 `shadow` / `gate` / `legacy` 三模式与 `needs_confirmation` → `reading_spec v2` 续跑、`rerun` 清空旧读图字段、`usage.phases` 分阶段统计；验收报告如实展示读图/盲读（未绑定时明确标明未执行二次盲读）与 5 态独立校验；`eval/run.py convert` 新增 `--reviewer-profile`。
- **阶段 3C-Shadow 完整验证结果（2026-12-03）：**
  - 容器后端与迁移测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py` → **`109 passed, 10 skipped`**（退出码 `0`，`113.10 s`；跳过项为历史 M3/M5 桩测试；含 `0°/90°/180°/270°` 旋转 PDF 校准、`014` 幂等、删档 GC、读图自洽/零泄漏、`shadow`/`gate` 端到端全部通过）。
  - 宿主机 CAD 与评测单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v` → **`48 passed`**（退出码 `0`，`281.63 s`；含真实 OCCT 5 原语校验与 `gate` 负向阻断用例）。
  - 前端构建与本地部署：`npm --prefix frontend run build` 退出码 `0`（`442 ms`）；`docker compose up -d --build` 退出码 `0`，`alembic_version = 014_reading_spec_verify`，`/api/health` 返回 `{"ok":true}`，`api`/`worker` 均运行于 `READING_PIPELINE_MODE=shadow`。
  - Microsoft Edge 端到端（Playwright 显式 `channel="msedge"`）：全部 5 项场景通过（退出码 `0`、`EDGE_E2E_3C_ALL_5_PASSED`、`CLEANUP_OK`、已清理临时测试数据）。
  - 20 图 3C-Shadow 全流程实测（`python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family` → 退出码 `0`，`wall_seconds = 2948.48 s`）：`19/20` 发布（`wl-b03-y50` 停在建模阶段 `HARNESS` 校验）、`reading_spec` v1 **20/20**、盲读覆盖 **20/20**（一致 8 / 分歧 11 / JSON 错 1；其中 9 条分歧为通配料号模板 vs 具体展开，2 条成功检出真实图面错标 `1.25` vs `12.5` 与字符歧义）、独立校验 353 项（`verified_pass=64`, `verified_fail=2`, `manual_required=250`, `unmatched=14`, `not_applicable=23`，自动通过率 `64/66=97.0%`）。详细归因与开启 `gate` 前需先收敛的 3 项规则（`of="assembly"` 归一化、`extent.rank` 必填、`pins` 阵列外包络与通配料号比对口径）见 [shadow_3c_report.md](../output/eval/20261203-001914-convert/shadow_3c_report.md)。未执行 `git commit`、`git push` 或线上部署。

分离读图和建模。读图输出记录料号、结构、尺寸、单位、公差、关联零件和证据；图纸事实带页码和归一化区域坐标，规则或人工确认另带各自出处。视觉模型给出的坐标不精确：矢量 PDF 用提取到的文字位置校准，扫描件标为低置信。对关键尺寸回看局部原图；核对分段与总长、针数与接线表、线芯与外被是否自洽。覆盖检查以已识别的尺寸和技术要求为清单，逐条标明已采用、待确认或不适用及原因；不能把检测到的清单当作原图所有标注都已识别。

**读图本身的独立性：** 从读图结果派生的检查只能证明“模型符合读图”，不能证明“读图符合原图”。关键尺寸、料号和接线由评审模型做第二次独立读图，比对差异，有分歧的走既有人工确认流程。

```json
{"id":"D3","value":45.0,"tol":[-0.5,0.5],"unit":"mm","measure":"length","of":"plug_body","source":"drawing","page":1,"bbox":[0.31,0.42,0.35,0.44]}
```

示例为拟议内部记录，不是已上线的 API。校验由平台从固定读图结果派生，对交付 STEP 测量；不能可靠定位特征或确定测量方法时标成人工核对。沿用既有关键冲突人工确认机制，不用模型自行声明通过来替代。

- **验收条件：** 零件 ID 缺失或多余、漏掉关键标注、建错有证据的尺寸、交换视图或试图删除独立检查项，都有可复现的负向用例；评审模型二次读图的分歧能进入人工确认；报告能追溯到原图页和区域、对应零件、公差、实测值及结果。不可自动测量的项不计为通过。

- **阶段 3C-v2 收敛与 Shadow 复跑验证（2026-12-03）：**
  - 先完成阶段 0–3C-Shadow 纯本地保底提交（`feat/eval-testset` `f61914b`，未推送），随后按 [阶段 3C-v2 收敛提案](superpowers/plans/2026-12-03-reading-spec-v2-convergence.md) 完成 5 项修复：
    - [reading_spec.py](../backend/app/reading_spec.py)：`parse_confirmation_updates` 对齐「按评审读数修正」/「确认按建模读数执行」按钮语义并自动联动 `count` 对应 `parts[].expected_solids`；将数字型 `count` / `manual` 纳入矢量坐标校准；新增 `_OF_WHOLE_ALIASES`（`assembly`/`all`/`overall`/`whole`/`entire_assembly`/`product` → `*`）、拒绝 `of` 传对象字典、强制 `extent`/`single_solid_extent` 携带 `rank`、限制 `pitch` 仅用于 `expected_solids >= 2`；
    - [agent_runner.py](../backend/app/agent_runner.py)：抽取共用常量 `STANDARD_PART_ID_VOCABULARY` 同时注入 `SYSTEM_PROMPT` 与 `READING_SYSTEM_PROMPT`，在 `SUBMIT_READING_SPEC_TOOL` 与读图提示词加入 `single_solid_extent`；
    - [independent_verify.py](../cad_runner/scripts/independent_verify.py)：新增 `single_solid_extent` 逐实体包围盒测量与 `gate` 阻断；
    - [reading_review.py](../backend/app/reading_review.py)：支持 `single_solid_extent` 抽检与比对、单次 `max_tokens=8192`、双向受控系列料号通配模板匹配 `_matches_pn_template` / `_is_template_part_number_match`。
  - **全量测试验证（2026-12-03，均在最终编辑后运行）**：
    - 宿主机单测：`$env:PYTHONPATH="backend"; python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py backend/tests/test_reading_spec_and_review_unit.py -v` → **`55 passed, 5 warnings`**（退出码 `0`，`332.77 s`）；
    - 前端构建：`npm --prefix frontend run build` → 退出码 `0`（`860 ms`）；
    - 容器后端全量集成测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py` → **`113 passed, 10 skipped`**（退出码 `0`，`92.10 s`；跳过项为 `test_m3.py` 9 项 + `test_m5_repair.py` 1 项外部仿真/冷却用例，含 `test_dynamic_pipeline.py` 新增 `按评审读数修正` 端到端测试）。
  - **20 张 3C-v2 Shadow 基线实测与对比（保持默认 `READING_PIPELINE_MODE=shadow`）**：
    - 执行 `python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family`（退出码 `0`，总耗时 `2662.77 s`，输入 `1,983,092` / 输出 `133,189` token），生成 [report.md](../output/eval/20261203-092902-convert/report.md) 与三轮对比报告 [shadow_3c_report.md](../output/eval/20261203-092902-convert/shadow_3c_report.md)：
      - `part_manifest` 合规 `16/16 (100.0%)`（`missing_drawing_parts=0`、`solid_count_mismatches=0`）；
      - 独立 STEP 验证 **`verified_fail` `2 → 0`、`unmatched` `14 → 0`**（已发布集 `63/63` 100% 通过，`single_solid_extent` 在已发布集 `3/3` 通过）；
      - 料号跨家族盲审 `9/20 → 20/20 (100.0%)`、`reviewer_error` `1/20 → 0/20`、用例级盲审一致 `8/20 (40%) → 15/20 (75%)`；
      - 7 份矢量 PDF 校准率 `17/160 (10.6%) → 47/172 (27.3%)`（全集 `17/495 → 47/505`）；
      - 转换结果：`16 published`、`2 needs_confirmation`（`e200916077b` 套厚度口径矛盾、`wldbf0-1561g1208` 图面笔误 `1.25 mm` 物理孔干涉被诚实挂起）、`2 failed`（`e200916071b`、`wl-b03-y50` 建模未收敛）；`disputed` 剩余 `5/20`（4 例含 `deepseek-flash` 漏回部分 `items` 导致 `reviewer_value=None`）。
    - **Gate 准入建议**：独立 STEP 子门禁已零失配零误报；因存在 `4/20` 盲审漏回缺项引发的非真实分歧及复杂线束三阶段建模收敛问题，建议暂保持默认 `shadow`（等待用户审阅后再决策是否开启 `gate`）。

- **阶段 3C-Gate 收口修复、默认启用 `gate` 与 20 图实测验收（2026-12-04）：**
  - 按获批提案[阶段 3C-Gate 提案](superpowers/plans/2026-12-04-stage-3c-gate-readiness.md)以 TDD 方式完成 3 项最小化改动（不改数据库迁移，保持 `014_reading_spec_verify`，保留 `.env` 中 `READING_PIPELINE_MODE=shadow` 一键回退）：
    - [harness_view.py](../cad_runner/scripts/harness_view.py) 与 [build_cad.py](../cad_runner/scripts/build_cad.py)：`write_html()` 向 `prepare_harness()` 透传 `part_manifest=manifest`；改为以省略直线段 `z ∈ [0, span]` 截段包围盒 `span_box` 计算主缆轴心 `(cx, cy)` 与半径 `cable_r`；优先按 `part_manifest` 语义角色精确区分非缆层角色（放行 `sleeve`/`outer_shell`/`fastener`/`pin` 等）、内部缆层角色（`cable_core`/`shield`/`cable_jacket` 严格检查贯通）与 `conductor`（仅拦无壳包裹端头假片），无清单旧脚本排除 `sleeve|shrink|套管|热缩|tape|胶带|label|标签|clip|splice|压线`；
    - [reading_review.py](../backend/app/reading_review.py)：新增 `_extract_review_items_map()` 支持列表/字典型 `items` 及 `id` 大小写不敏感索引；`run_reviewer_crosscheck()` 首轮解析合法 JSON 后若遗漏 `part_number` 或任意 `key_items["items"]` ID 则自动触发 1 次经 `find_leaked_tokens()` 校验的零泄漏补全重试并合并首轮结果；重试后仍缺失项严格判 `disputed` 且写入 `note="评审未返回该检查项"`；
    - [compose.yaml](../compose.yaml) 与 [agent_runner.py](../backend/app/agent_runner.py)：将默认运行模式由 `shadow` 切换为 `gate`，并将 4 个单阶段集成测试（`test_dynamic_pipeline.py`、`test_multi_provider.py`、`test_permissions.py`、`test_task_deletion.py`）中隐式依赖 `shadow` 回退的用例显式声明 `READING_PIPELINE_MODE=shadow`。
  - **全量验证结果（2026-12-04，均在最终代码变更后执行）**：
    - 宿主机 CAD 与评测单测：`$env:PYTHONPATH='backend'; python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py backend/tests/test_reading_spec_and_review_unit.py -v` → **`63 passed, 5 warnings`**（退出码 `0`，`320.38 s`；含新增 3 项真实 CadQuery `harness_view` 正反例、4 项 `reading_review` 大小写/补全重试/零泄漏/缺项判分歧单测及默认 `gate` 模式单测）；
    - 容器后端全量集成测试：`$env:M12_PDF_PATH='D:/desktop/测试文件.pdf'; docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py` → **`118 passed, 10 skipped`**（退出码 `0`，`103.66 s`；跳过项为既有 M3/M5 外部仿真桩用例）；
    - 前端构建：`npm --prefix frontend run build` → 退出码 `0`（`476 ms`）；
    - 本地重建与默认 `gate` 校验：`docker compose up -d --build` → 退出码 `0`，确认 `api` 与 `worker` 内均为 `READING_PIPELINE_MODE=gate`、`/api/health` 返回 `{"ok":true}`、`alembic_version = 014_reading_spec_verify`；
    - Microsoft Edge 端到端（Playwright 显式指定 `channel="msedge"`）：全部 4 项场景通过（退出码 `0`：`EDGE_CHECK_1_CONFLICT_TABLE_OK`、`EDGE_CHECK_2_CONFIRM_SUBMIT_OK`、`EDGE_CHECK_3_UPGRADED_V2_OK`、`EDGE_CHECK_4_NON_ADMIN_REDLINE_OK`、`EDGE_E2E_3C_GATE_ALL_PASSED`、`CLEANUP_OK`、`WORKER_RESTARTED_OK`），验证了 `gate` 冲突对照表、点击「按评审读数修正」提交续跑升版 `读图 v2` 与非管理员隐藏红线，临时数据已清理完毕。
  - **20 张冻结测试集 `3C-Gate` 全流程实测（`READING_PIPELINE_MODE=gate`）**：
    - 执行 `python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family` → 退出码 `0`（总耗时 `3100.92 s`，总输入 `1,742,903` / 输出 `126,016` token，较 3C-v2 输入 Token **降低 12.1%**），生成 [report.md](../output/eval/20261204-220351-convert/report.md) 与四轮对比报告 [gate_3c_report.md](../output/eval/20261204-220351-convert/gate_3c_report.md)：
      - **转换状态**：**`17 published` / `2 needs_confirmation` / `1 failed`**；已发布 17 件实现 **`part_manifest` 17/17 (100%)**、**2A 内部自查 17/17 (100%)**、**独立 STEP 校验 `66/66 (100%)`（`verified_fail=0`、`unmatched=0`、`single_solid_extent` 3/3）**；
      - **复杂线束恢复与 `gate` 自修复实证**：`e200916071b` 恢复 `published`（图纸标注 `6/6` 全通过）；`wl-b03-y50` 彻底消除假贴片误杀，并在 Step 10 被 `gate` 独立校验精准拦截斜放 USB 热缩管单件包围盒偏差（`18.28 mm` vs `20 mm`）后于 Step 11–12 自修复通过全部 STEP 独立校验（最终因 P1/P3 跨省略区复合件 `speaker_sockets` 触发省略区保护及去省略后 26 部件超 16 上限而主动止步）；`gb-power-cord` `c13_length` 恢复全项满分通过；
      - **盲审缺项彻底清零**：用例级盲审一致 **`19/20 (95.0%)`**、关键尺寸项 **`71/71 (100.0%)`**、缺项型假争议由 `4/20 (14 项)` 降至 **`0/20 (0 项)`**、`reviewer_error = 0/20`；7 份矢量 PDF 校准率 **`46/165 (27.9%)`**（全集 `46/511 = 9.0%`）；
      - **2 例 `needs_confirmation` 全部为高价值真实分歧（零工具假阳性）**：`wldbf0-1561g1208`（图面错标 `1.25 mm` 装不下 `7.90 mm` 凸壳与 `Ø3.05` 孔）与 `wlu3f0-181xxx190`（`gate` 盲审拦截料号少读 1 位 `X`：`WLU3F0-1811G1190` vs `WLU3F0-181XX190`）；
      - **`score.py` 指标回升**：全集图纸标注 `77/102 (75%) → 84/102 (82%)`，已发布 17 件 **`84/89 (94.4%)`**，`part_id` 精确命中 `51 → 61`。

### 4. 规则库和修正闭环

**推迟启动：** 目前只有 29 个任务、20 张去重图纸，积累不出经多次验证的规则。待第 3 步上线并积累足够纠正记录后再启动，安排在第 5 步之后。

归档人工确认中的纠正：原图区域、目标型号和版本、改前改后及理由；把多次验证的纠正提炼成可版本化规则，写明适用系列、前提、例外和来源。优先积累漏画但必要的内部关系，如已知型号的插脚与导体如何相接；不要把某个供应商或型号的细节泛化到同类全部零件。相似图、正式库、照片或检索结果可找证据，但不能替代料号和版本核验。未经审核的生成结果不回写为规则。

- **验收条件：** 至少一条规则在经审核的适用例上提升效果，在不适用或证据冲突的例子上不误用；报告可追溯规则版本，撤回规则不影响历史交付。

### 5. 常见系列参数化生成器

只从审核通过且重复出现的系列提取参数化 CAD 生成器，明确合法订购代码、参数范围和端部变体。先由读图或人工确认目标型号；输入匹配且参数齐全时才调用生成器。未知系列继续走动态建模，已知系列缺关键参数时不乱选变体。生成器是可选快速通道，不恢复写死模板作为通用前提；产物仍通过同一套独立验收。

- **验收条件：** 选一个高频系列验证多个合法变型、至少一个未参与提炼的变型、非法组合及回退；比较尺寸、结构和料号准确性、耗时与模型消耗，确认没有以降低覆盖来换速度。

### 6. 审核页面尺寸与 3D 联动

复用第 3 步的图纸页码、区域和零件标识。在审核页点选标注或检查项，定位原图并高亮对应零件；支持切换外观与内部结构视图。将图纸事实、标准或已审核规则、推断与人工确认用文字和视觉区分；并列显示期望、公差、实测和未通过原因。无可靠对应关系时明确标记，不高亮猜测的零件。

- **验收条件：** 在既有全局角色权限内，用 Microsoft Edge（自动化指定 `msedge`）验证跨页定位、零件高亮、内部查看、未匹配和只读审查状态；核对人可以据此完成一次从发现偏差到确认依据的审核。
- **阶段 6 已落地实现与全量验证（2026-12-04，基于 `51f4a2b`，见[阶段 6 提案](superpowers/plans/2026-12-04-stage-6-review-linkage.md)）：**
  - **前置本地保底提交**：在 `feat/eval-testset` 完成阶段 3C-v2 + 3C-Gate 纯本地提交 **`51f4a2b`**（18 个文件，未推送、未部署）。
  - **4 项最小化代码实现（不改数据库迁移，保持 `014_reading_spec_verify`）**：
    - [m2_versions.py](../backend/app/m2_versions.py)：`GET /api/versions/{version_id}/drawing` 增量返回 `validation.{part_manifest, part_labels, independent_verification, internal_audit}` 与顶层 `reading_version`/`reading_spec`/`review_diff`（保留 `require_workspace_access` + `require_owner_if_own` 权限守卫与旧任务安全降级）。
    - [viewer.html](../cad_runner/assets/viewer.html)：无条件建立 `meshes.set(p.stepPart, mesh)` 零件索引、角色与 `userVisible` 快照；保留 CSP `default-src 'none'` 与零外网请求；仅在 `window.parent !== window` 且严格校验 `e.source === window.parent` 下支持 `cad3d:ping`/`cad3d:highlight`（精确匹配 `partIds`，钴蓝强调命中件、非目标件半透明虚化透现内部件并支持 `focus` 聚焦，命中为空清空高亮不猜测）、`cad3d:internalView`（隐藏 `outer_shell`/`cable_jacket` 或兜底剖切，退出还原用户勾选态）与 `cad3d:reset`。
    - [DrawingViewer.tsx](../frontend/src/DrawingViewer.tsx)：新增 `activeHighlight` prop，将 `<img>` 与 `.dv-bbox-overlay` 置于同一 `.dv-stage-layer` 变换层保证缩放/拖拽/旋转零漂移；视觉区分 `vector_calibrated`（实线钴蓝「矢量精准」）与 `low_confidence_vision`（虚线琥珀「视觉估测」），跨页加载后自动居中并适度缩放。
    - [reviewLinkage.ts](../frontend/src/reviewLinkage.ts)、[PreviewModal.tsx](../frontend/src/PreviewModal.tsx)、[DynamicDetail.tsx](../frontend/src/DynamicDetail.tsx)、[Workbench.tsx](../frontend/src/Workbench.tsx)、[main.tsx](../frontend/src/main.tsx) 与 [style.css](../frontend/src/style.css)：统一四类出处徽章（`图纸事实` / `已审核规则` / `人工确认` / `模型推断`）、精确不猜测 `resolveItemPartIds()`、`formatExpectedWithTol()`；`PreviewModal` 保持 `sandbox="allow-scripts"` 与 `event.source === iframeRef.current?.contentWindow` 严格鉴权，新增「外观/内部视图」切换、「清除联动」与可点选 `审核校验` 抽屉（无可靠映射明确显示「无可靠零件对应，未猜测高亮 3D 零件」，旧版 HTML 诚实降级）；`DynamicDetail` 独立校验表每行提供「定位原图」与「3D 联动」直达分屏，只读查看员 `reader` 完整可用且无写/模型配置入口。
  - **全量验证记录（2026-12-04）**：
    - 宿主机 CAD 与评测单测：`$env:PYTHONPATH='backend'; python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py backend/tests/test_reading_spec_and_review_unit.py -v` → **`65 passed, 5 warnings`**（退出码 `0`，`597.82 s`；含新增普通多部件与线束离线 HTML 联动桥、零外网 URL 与 Node.js 语法校验 2 项测试）；
    - 容器后端全量集成测试：`$env:M12_PDF_PATH='D:/desktop/测试文件.pdf'; docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py` → **`120 passed, 10 skipped`**（退出码 `0`，`203.24 s`；含新增 `GET /api/versions/{version_id}/drawing` 3C 完整返回/旧任务兼容/全局只读 `reader` 与 `own` 隔离 2 项测试；跳过项为既有 M3/M5 外部仿真桩）；
    - 前端构建：`npm --prefix frontend run build` → 退出码 `0`（`tsc --noEmit && vite build`，`590 ms`）；
    - 本地栈重建与健康检查：`docker compose up -d --build` → 退出码 `0`，`/api/health` 返回 `{"ok":true}`，`api`/`worker` 均为 `READING_PIPELINE_MODE=gate`，`alembic_version = 014_reading_spec_verify`；
    - Microsoft Edge 6 场景 E2E（Playwright 显式指定 `channel="msedge"`）：全部 6 项一次性通过（退出码 `0`：`SCENARIO_1_CROSS_PAGE_BBOX_OK`、`SCENARIO_2_3D_HIGHLIGHT_OK`、`SCENARIO_3_INTERNAL_VIEW_OK`、`SCENARIO_4_NO_GUESS_HIGHLIGHT_OK`、`SCENARIO_5_READER_BADGES_RESPONSIVE_OK`、`SCENARIO_6_OFFLINE_FILE_HTML_OK`、`EDGE_E2E_STAGE6_ALL_6_SCENARIOS_PASSED`、`CLEANUP_OK`、`WORKER_RESTARTED_OK`），覆盖多页跨页实/虚线 `bbox` 居中缩放、精确 3D 高亮与画布像素变化、外观/内部视图切换恢复、`unmatched`/`manual_required` 零猜测提示、四类出处徽章 + 全局只读 `reader` 完整审查联动 + `1024×768` / `900×700` 零溢出，以及直接以 `file://` 打开本地离线多部件与线束 `.html` 零报错零外网回归。

## 实施和验收原则

- **顺序：** 先完成前置 0 步（取消多项目并合并为单一全局工作区），随即将第 1 步剩余的 `convert` 对照基线跑完；第 2 步先做几何自查旁路试验；第 3 步先提零件身份约定，再把评审模型与证据、独立校验接入流程；之后第 5、6 步，第 4 步待样本足够后再做。不用看到的少数样本直接定全局规则。
- **风险与成本：** 投影比对能定位疑点，不能证明尺寸；目前包围盒、计数和组级接触也不能替代所有特征或接线检查。token 不设上限，但仍须记录每步的耗时、token、漏报、误报和人工复核量，作为是否启用到产品的依据。保留已知负例回归，避免靠缩小分母（包括把项标为存疑或未匹配）提高通过率。
- **待确认事项：** 前置 0 步、第 1、2A、3（3A/3B/3C-Gate）与第 6 步已全部合并推送至 `origin/dev`（`d002a63`）并同步部署至线上演示环境（数据库迁移至 `014_reading_spec_verify`，默认 `READING_PIPELINE_MODE=gate`；如需开启线上跨家族二次盲读，管理员在模型配置中新增不同家族供应商并设为默认评审即可）。后续待按业务积累择机启动：第 5 步参数化生成器（需选定高频系列并补充 3–5 份带完整选型编码表的图纸）、第 4 步规则库（需积累足够真实审核纠正样本）及可选的第 2B 步投影定性比对试验；系统全貌与开发交接见[平台架构与开发交接指南](architecture-and-handoff.md)。
- **进度维护：** 每阶段完成或中断时更新本文的日期、状态表、验证命令与退出结果、未验证范围及可复跑产物位置。本轮核心工程闭环（0 / 1 / 2A / 3 / 6）已完整收口上线，待后续业务反馈开启下一轮迭代。
