# 提案与实施方案：阶段 3A —— 零件身份约定（Part Identity Contract）

- **日期**：2026-12-02
- **状态**：已完成并合入 `origin/dev`（`f61914b`，`20261202-190339-convert` `part_manifest` 20/20 合规）
- **变更类型**：CAD 作业契约与沙箱校验增强 + 建模提示词与验收报告升级 + 评测打分精确 ID 匹配升级（不改数据库、不改业务 API 路由、不改前端、不改权限）
- **前置基础**：阶段 0（单工作区合并）、阶段 1（冻结测试集与基线）、阶段 2A（通用几何内部自查与 `/build` 阻塞门禁，`20261202-165144-convert`：20/20 发布、图纸未示项 80%、图纸标注项 94%、未匹配 3 项）
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-accuracy-roadmap-implementation.md](2026-12-02-accuracy-roadmap-implementation.md)

---

## 1. 背景与动机

目前系统在零件命名上完全依赖模型自由发挥（如同一类零件在不同轮次被分别起名为 `CouplingNut` / `Collar` / `FrontNut`、`SocketWires` / `P1Leads` / `Copper`），造成三类实际问题：

1. **评测漏匹配与漂移**：在最新基线 [20261202-165144-convert/report.md](../../../output/eval/20261202-165144-convert/report.md) 中，仍有 `3` 项检查因命名漂移落入「未匹配」（`m08xxx-02-011` `coupling_nut_od`、`wldbf0-1561g1208` `pin_count` 与 `pin_pitch`）而退出分母。
2. **内部自查依赖关键词启发式猜角色**：[internal_audit.py](../../../cad_runner/scripts/internal_audit.py) 不得不维护上百条中英文关键词规则猜测哪个部件是插针、导体或外包覆件（此前已出现 `SocketWires` 被 `"socket"` 误判为 `pin` 的问题）。
3. **卡住后续第 3C 步与第 6 步**：第 3C 步独立尺寸校验的 `of` 字段需要确定的零件对象，第 6 步审核页 3D 高亮与「内部视图」一键隐藏外模也需要稳定的零件 ID 与语义角色贯穿 STEP、`validation.json` 和 `viewer.html`。

本阶段不依赖读图/建模拆分即可先行落地，先建立贯穿全链路的稳定零件身份契约，既立刻提升当前评测与内部自查的确定性，又为 3C 和第 6 步铺平接口。

---

## 2. 目标与非目标

### 目标
1. **定义规范零件身份契约（`PART_MANIFEST`）**：
   - 统一小写蛇形 ASCII `part_id` 格式（`^[a-z][a-z0-9_]{1,47}$`）与 13 个规范语义角色 `VALID_PART_ROLES`；
   - 化解与现有 `check_ux_quality()` 重复部件上限的冲突：独立件用单数 ID、同类阵列（>3 个同色同功能）用复数集合 ID + `expected_solids`；
   - 提供面向常见连接器/线束/法兰板的推荐标准 `part_id` 词表（非封闭模板，非常见部件仍按规则自定义蛇形 ID）。
2. **在 CAD 沙箱与 `build_cad.py` 强制校验**：
   - `POST /build` 与 `run_cad_job()` 新增可选参数 `require_part_manifest: bool` 与 `expected_part_manifest: dict | None`（为 3C 外部读图清单预留强约束入口）；
   - 在线动态建模默认开启 `require_part_manifest=True`，确保所有新产出必须声明并通过 `PART_MANIFEST` 校验；同时**保持历史脚本、`refresh_html` 和既有单测 100% 向后兼容**；
   - 强校验缺失/多余部件、非法 `part_id`、非法 `role`、单部件实体数与 `expected_solids` 一致、以及总实体数等于 `EXPECTED_SOLIDS`。
3. **打通全链路透传**：
   - `part_id` 严格一致贯穿 CadQuery 装配 → STEP 部件路径 → `validation["part_manifest"]` / `part_labels` → `viewer.html`（`data.parts[].stepPart` 与新增 `data.parts[].partRole`）→ 验收报告部件清单表；
   - `build_pair()` 将规范化 `part_manifest` 传入 `check_internal_audit()`，让 `internal_audit.py` 直接按声明角色判定，不再猜关键词。
4. **回馈升级第 1 步评测（`eval/score.py`）**：
   - 优先按 `part_ids` / `to_part_ids` 精确匹配，同时保留对 3A 前旧基线的兼容回退与 `--strict-part-ids` 严格模式；报告新增 `part_manifest` 合规率与精确 ID 命中统计，不破坏已冻结答案的数值与 `review` 状态。

### 非目标
- 不拆分读图与建模流程（留待 3C）；不引入评审模型产品化配置（留待 3B）；
- 不修改数据库表结构、业务 HTTP API 路由、前端页面或 `viewer.html` 脚本交互逻辑（`viewer.html` 仅自动透传 JSON 中的 `partRole` 字段，交互改造留待第 6 步）；
- 不涉及 FCStd；不削弱现有任何 CAD 门禁（`check_solids`、`read_back`、`check_ux_quality`、`check_engineering_sanity`、`check_internal_audit` 全部保留）。

---

## 3. 领域契约与既有门禁兼容性检查

1. **与 `check_ux_quality()` 零冲突**：
   - [build_cad.py](../../../cad_runner/scripts/build_cad.py#L122-L158) 限制普通装配最多 16 个部件、同类编号前缀最多 5 个（线束最多 48 个部件、同前缀最多 8 个）。
   - 本契约明确规定：同类重复阵列（如 15/32/60 根插针、多根同色导体、多段热缩管）必须合并为单一复数 `part_id`（如 `pins`、`conductors`、`heat_shrinks`），在 `PART_MANIFEST` 中以 `expected_solids` 记录真实实体数；仅当针数 ≤4 且各针功能语义不同（如国标三插 `pin_l`、`pin_n`、`pin_e`）时才允许拆成独立 ID。
   - 线束分色芯线使用描述性蛇形 ID（如 `core_red`、`core_black`、`core_blue`、`core_green`），天然不触发同前缀编号限制，且与 `HARNESS["cable_parts"]` 完全兼容。
2. **与历史产物和现有测试兼容**：
   - `validate_job_source(source, *, require_part_manifest=False)` 默认不强制旧脚本声明 `PART_MANIFEST`（只要声明了就强制校验）；
   - `backend/app/dynamic_work.py` 在调用 `cad_runner` `POST /build` 时显式传 `require_part_manifest=True`，确保全部新转化任务强制遵守新契约。
   - `refresh_html()` 对历史无 `part_manifest` 的 `validation.json` 照常运行不报错。
3. **交付物与红线**：继续仅交付离线单文件 3D HTML、STEP 和验收报告，绝不引入 FCStd。

---

## 4. 零件身份契约规范（核心设计）

### 4.1 公共契约模块：`cad_runner/scripts/part_contract.py`（新增）

将校验逻辑与常量抽为独立轻模块，供 `sandbox.py`、`build_cad.py`、`internal_audit.py` 共用，避免多处复制：

- **`PART_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")`**（2–48 位小写 ASCII 蛇形标识，禁止大写、连字符、斜杠、空格和中文）。
- **`VALID_PART_ROLES`**（13 个规范角色）：
  | `role` | 工程含义 | 在 `internal_audit` 中的归一化角色 / `is_wire_core` |
  |---|---|---|
  | `outer_shell` | 塑胶胶壳、包胶外模、护罩、连接器本体 | `outer_shell` / `False` |
  | `metal_shell` | 金属外壳、锁紧螺母、尾压紧螺母、屏蔽壳 | `other` / `False` |
  | `insulator` | 内部绝缘针座、PE 内模、绝缘隔芯 | `outer_shell` / `False` |
  | `pin` | 插针、插脚、母插孔、触点簧片、压接端子 | `pin` / `False` |
  | `conductor` | 铜导体、芯线裸铜、接头内转弯导线段 | `conductor` / `True` |
  | `cable_jacket` | 线缆外被、护套、编织外包扎带 | `cable_jacket` / `False` |
  | `cable_core` | 带绝缘层的单根分色芯线 | `cable_jacket` / `True`（芯线间穿插走严格 `>5%` 门禁） |
  | `shield` | 金属编织屏蔽网、铝箔、排流线 | `other` / `False` |
  | `seal` | O 形密封圈、线缆密封塞、防水垫圈 | `other` / `False` |
  | `sleeve` | 热缩套管、压线套、防折护套 | `cable_jacket` / `False` |
  | `fastener` | 螺钉、卡箍、焊脚固定片、压线扣 | `other` / `False` |
  | `plate` | 法兰板、安装板、中板隔片 | `other` / `False` |
  | `other` | 其他无法归类的辅助结构件 | `other` / `False` |

- **`PART_MANIFEST` 顶层字典格式**：
  ```python
  PART_MANIFEST = {
      "plug_body": {"label": "插头主体", "role": "outer_shell", "expected_solids": 1},
      "coupling_nut": {"label": "前端锁紧螺母", "role": "metal_shell", "expected_solids": 1},
      "pins": {"label": "镀金插针组 (4针)", "role": "pin", "expected_solids": 4},
      "conductors": {"label": "铜芯导体组 (4芯)", "role": "conductor", "expected_solids": 4},
      "cable_jacket": {"label": "PVC 外被", "role": "cable_jacket", "expected_solids": 1},
  }
  ```
  可选扩展字段：`expected_wired_solids`（仅对 `role == "pin"` 生效，整数 `0 <= v <= expected_solids`，用于显式声明排除 NC 空针后的应接线数，直接对接 `internal_audit.py:805` 已有接口！）。

- **校验函数 `validate_part_manifest(manifest, restored, *, expected_total_solids=None, external_manifest=None) -> dict`**：
  1. 校验 `manifest` 为非空 `dict`；
  2. 逐条检查 `part_id` 匹配 `PART_ID_RE`、`label` 为非空字符串（≤120 字）、`role in VALID_PART_ROLES`、`expected_solids` 为正整数（排除 `bool`）、可选 `expected_wired_solids` 合法；
  3. 校验 `sum(expected_solids) == expected_total_solids`（若提供 `EXPECTED_SOLIDS`）；
  4. 若提供 `external_manifest`（阶段 3C 传入）：校验 `manifest` 不得删除任何 `external_manifest` 声明的 `part_id`，且关键 `role` 与 `expected_solids` 不得篡改；
  5. 校验 `set(restored.keys()) == set(manifest.keys())`：缺失部件报「缺少 `PART_MANIFEST` 声明的部件：…」，多余部件报「STEP 中存在未在 `PART_MANIFEST` 声明的多余部件：…」；
  6. 逐部件校验 `len(restored[pid][0].Solids()) == manifest[pid]["expected_solids"]`：不符直接打回并给出期望值与实测值；
  7. 返回规范化后的字典（按 `restored` 顺序排列）。

### 4.2 推荐标准 `part_id` 词表（写入 `SYSTEM_PROMPT`）

为减少同一零件在不同图纸上的命名随意性（直接降低评测未匹配数），在提示词中给出常用部件推荐 `part_id`（其余特有件按小写蛇形自定义）：

- **主体与外壳**：`housing`、`plug_body`、`overmold`、`inner_mold`、`insulator`、`metal_shell`、`cap`、`cover`、`flange_plate`、`midplate`
- **螺母与紧固/压接件**：`coupling_nut`、`rear_nut`、`gland_nut`、`clamp`、`solder_tabs`、`splices`
- **触点与导体**：`pins`、`contacts`、`terminals`、`sockets`、`center_pin`、`pin_l`、`pin_n`、`pin_e`、`conductors`、`plug_wires`、`socket_wires`
- **线缆与防护件**：`cable_jacket`、`cable_shield`、`drain_wire`、`heat_shrinks`、`strain_relief`、`o_ring`、`cable_seal`、`core_<color>`（如 `core_red`、`core_black`、`core_blue`、`core_green`）

同时更新提示词示例（将 `Plate` 示范升级为 `flange_plate` + `PART_MANIFEST`，明确要求 `PART_MANIFEST` 与 `assembly.add(..., name=...)` 的 `name` 逐字一致；`LABELS` 可省略或与 `PART_MANIFEST` 保持一致）。

### 4.3 全链路集成改动清单

| 文件路径 | 操作 | 改动说明 |
|---|---|---|
| `cad_runner/scripts/part_contract.py` | 新增 | `PART_ID_RE`、`VALID_PART_ROLES`、`validate_part_manifest_schema()`、`validate_part_manifest()`、`manifest_labels()` |
| `cad_runner/sandbox.py` | 修改 | `validate_job_source(source, *, require_part_manifest=False)` 在 `require_part_manifest=True` 时检查顶层定义了 `PART_MANIFEST`；`run_cad_job()` 支持透传 `require_part_manifest` 与 `expected_part_manifest`（写入临时 JSON 通过 `--expected-manifest` 传给 `build_cad.py`） |
| `cad_runner/server.py` | 修改 | `POST /build` 读取可选布尔字段 `require_part_manifest`（默认 `False` 兼容外部旧调用）和可选字典 `expected_part_manifest`，透传给 `run_cad_job()` |
| `cad_runner/scripts/build_cad.py` | 修改 | ① CLI 支持 `--require-manifest` 与 `--expected-manifest <json>`；② `build_pair()` 在 `check_solids()` 后执行 `validate_part_manifest()`；③ `effective_labels` 优先取 `PART_MANIFEST[pid]["label"]` 并与 `LABELS` 合并；④ 将规范化 `part_manifest` 传入 `check_internal_audit()` 并写入 `validation["part_manifest"]`；⑤ `write_html()` 为每个部件同时写入 `mesh["stepPart"] = name` 与 `mesh["partRole"] = role`（供第 6 步内部视图使用） |
| `cad_runner/scripts/internal_audit.py` | 修改 | `_normalize_manifest_role()` 对齐 13 个 `VALID_PART_ROLES`（重点修正 `cable_core` → `("cable_jacket", True)` 与 `cable_jacket`/`sleeve` → `("cable_jacket", False)`，使角色判定完全确定性） |
| `backend/app/dynamic_work.py` | 修改 | 调用 `cad_runner` `POST /build` 时显式传入 `"require_part_manifest": True` |
| `backend/app/agent_runner.py` | 修改 | ① 更新 `SYSTEM_PROMPT` 强制声明 `PART_MANIFEST`、蛇形 `part_id` 规则、推荐词表及与复合件合并规则的配合；② `render_acceptance_report()` 的「部件清单」表增加 `部件角色` 与 `实体数` 列（兼容无 `part_manifest` 的旧产物） |
| `eval/score.py` | 修改 | ① `matching()` 在命中 `part_ids` 时返回匹配模式 `"part_id"`；未命中时默认兼容回退关键词匹配（标记 `"keyword_fallback"`，且关键词匹配对 `_` 与空字符做兼容规范化），加 `--strict-part-ids` 时禁用回退；② `score_case()` 记录 `has_part_manifest`、`part_manifest_valid`（验证所有 `part_id` 合规）与每项 `match_mode`；③ 报告与 `results.json` 新增 `part_manifest` 合规率及「ID 精确命中 / 关键词回退」计数 |
| `eval/README.md` | 修改 | 补充 `part_ids`、`to_part_ids` 与 `--strict-part-ids` 说明，注明给用例补写 `part_ids` 不得改变 `value`/`tol`/`review` |
| `backend/tests/test_cad_runner_unit.py`、`test_internal_audit_unit.py`、`test_agent_runner_unit.py`、`test_eval_score_unit.py` | 修改 | 新增 3A 全套正负向 TDD 单元测试 |

---

## 5. 评测用例 `part_ids` 补充与基线重算策略

- **不破坏冻结答案可信度**：为本地 `eval/cases/*.json` 中对应检查项补充规范 `part_ids` / `to_part_ids`（映射至第 4.2 节推荐词表中的标准蛇形 ID，例如 `coupling_nut`、`rear_nut`、`pins`、`conductors`、`cable_jacket`、`cable_shield`、`heat_shrinks`、`midplate`、`cap`、`housing`、`o_ring`、`cable_seal`），**严格禁止修改任何 `value`、`tol`、`source`、`part_numbers`、`review` 或 `verified_by`**。
- **可对比性保障**：
  - 默认模式打分时，对旧基线（`20261202-165144-convert`，无 `part_manifest`）自动回退关键词匹配，确保 `--compare` 口径完全连续；
  - 对 3A 新重跑结果同时产出默认口径报告和 `--strict-part-ids` 严格 ID 匹配统计，量化展示「未匹配数」与「关键词依赖度」的下降效果。

---

## 6. 风险与缓解

| 风险 | 缓解措施 |
|---|---|
| 建模模型仍习惯性输出 PascalCase（如 `Housing`、`Pins`）导致大量打回 | 在提示词中给出清晰示例与推荐词表，且 `validate_part_manifest` 的中文报错直接给出不合规 ID 与蛇形示例，模型可在 1 次自修复内纠正 |
| 模型为满足 `PART_MANIFEST` 把多根插针拆成 `pin_1`..`pin_15` 触发 `check_ux_quality` | 提示词与错误提示均明确强调：>3 个同类重复件用复数集合 ID + `expected_solids` |
| 历史旧脚本或既有测试未写 `PART_MANIFEST` 导致大面积测试回归失败 | `require_part_manifest` 默认 `False` 仅在在线动态建模（`dynamic_work.py`）开启 `True`，既有单测与历史 `refresh_html` 零破坏 |
| `eval/cases/*.json` 加了 `part_ids` 后，对旧基线跑 `--compare` 全变未匹配 | `score.py` 默认兼容回退关键词匹配并显式区分 `part_id` 与 `keyword_fallback`，仅加 `--strict-part-ids` 时严格禁用回退 |

---

## 7. TDD 测试清单与验收条件

### 7.1 必覆盖单元测试（先写失败测试 Red，再实现 Green）
1. **`test_cad_runner_unit.py`**：
   - 正向：声明合法 `PART_MANIFEST`（含单件与复数组 `pins` 8 实体 + `HARNESS` 线束），通过 `build_pair()` 且 `validation["part_manifest"]`、`part_labels`、HTML `stepPart`/`partRole` 全部一致；
   - 负向 1：`require_part_manifest=True` 且脚本缺少 `PART_MANIFEST` → `validate_job_source` 拒绝；
   - 负向 2：非法 `part_id`（大写 `Housing`、中文、连字符 `plug-body`、单字母 `a`）→ 拒绝；
   - 负向 3：非法 `role` / `expected_solids <= 0` / 空 `label` / `sum(expected_solids) != EXPECTED_SOLIDS` → 拒绝；
   - 负向 4：STEP 缺少声明的 `part_id` 或多出未声明 `part_id` → 拒绝并列出精确差集；
   - 负向 5：总实体数一致但单部件实体数与 `expected_solids` 不符（如 A 声明 2 实测 1、B 声明 1 实测 2）→ 拒绝；
   - 负向 6：传入外部 `expected_part_manifest` 时脚本漏建或篡改 `role`/`expected_solids` → 拒绝；
   - 回归：不传 `require_part_manifest` 的既有老测试作业全部保持通过。
2. **`test_internal_audit_unit.py`**：
   - 无任何关键词线索的部件（如 `part_id="part_alpha"` 声明 `role="pin"`、`part_id="part_beta"` 声明 `role="conductor"`、`part_id="part_gamma"` 声明 `role="outer_shell"`）通过 `part_manifest` 确定性触发虚拟剥离检查，悬空必判 `fail`、接触必判 `pass`；
   - `role="cable_core"` 确定性走 `is_wire_core=True`（>5% 穿插判 `fail`），`role="cable_jacket"` 走 `is_wire_core=False`。
3. **`test_agent_runner_unit.py`**：
   - 断言 `SYSTEM_PROMPT` 包含 `PART_MANIFEST`、小写蛇形 ID 规则与推荐词表；
   - 断言 `render_acceptance_report()` 在含 `part_manifest` 时输出角色与实体数列，无 `part_manifest` 时保持旧版兼容。
4. **`test_eval_score_unit.py`**：
   - `part_ids` 精确命中记为 `match_mode="part_id"`；
   - 默认模式在旧无 manifest 产物上兼容回退 `keyword_fallback`，`--strict-part-ids` 模式禁用回退判未匹配/缺件；
   - `summary` 正确统计 `part_manifest_compliant` 与 `part_id` 精确命中数。

### 7.2 端到端实测验收
- 重建 `cad-runner`、`api`、`worker` 后，用同一全局 `公司的GPT`（`profile 5`）跑完 20 张图 `eval/run.py convert --profile 5 --compare output/eval/20261202-165144-convert/results.json --strict-cross-family`：
  - `20/20` 产出均带合法 `part_manifest`（100% 合规，无大写或非法 ID）；
  - 全部通过 `eval/audit_internal.py`（`20/20 pass`）；
  - 与 `20261202-165144-convert` 对比：转换成功率保持 `20/20`，图纸标注项（94%）与图纸未示项（80%）不倒退，未匹配数显著下降或清零，并同步记录 `--strict-part-ids` 统计。

---

## 8. 获批后可直接复制的执行提示词

> 若你批准本提案，直接将下面这段发给执行方开工即可（仅涉及代码与评测改造，不涉及数据库迁移和前端改动）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-02-part-identity-contract.md`（阶段 3A：零件身份约定 `Part Identity Contract`）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

1. **分支与保护**：
   - 先运行 `git status --short --branch`，确认不在 `dev`/`local`/`master` 上直接修改；保护当前 `feat/eval-testset` 上已完成的阶段 0 + 1 + 2A 改动，严禁覆盖、还原或删除无关文件（包括根目录 `nul`）。
   - 不改数据库、业务 API 路由、前端页面和 `viewer.html` 交互脚本；不涉及 FCStd；**严禁执行 `git commit`、`git push` 或线上 GCP 部署**。
2. **先写失败测试（Red），再按提案第 4 节实现（Green）**：
   - 新增 `cad_runner/scripts/part_contract.py`：定义 `PART_ID_RE`（`^[a-z][a-z0-9_]{1,47}$`）、13 个 `VALID_PART_ROLES` 及 `validate_part_manifest_schema()` / `validate_part_manifest()` / `manifest_labels()`。
   - 修改 `cad_runner/sandbox.py` 与 `cad_runner/server.py`：`validate_job_source()`、`run_cad_job()`、`POST /build` 支持可选 `require_part_manifest`（默认 `False` 保持历史兼容）与 `expected_part_manifest`（为 3C 预留）。
   - 修改 `cad_runner/scripts/build_cad.py` 与 `cad_runner/scripts/internal_audit.py`：
     - `build_pair()` 校验 `PART_MANIFEST`（缺件、多余件、非法 ID/role、单部件实体数、总实体数一致性与外部清单不可篡改），以 `PART_MANIFEST` 生成权威 `part_labels`，将 `part_manifest` 传入 `check_internal_audit()` 并落盘至 `validation["part_manifest"]`；
     - `write_html()` 为每个部件写入 `stepPart` 与 `partRole`；
     - `internal_audit.py` 的 `_normalize_manifest_role()` 完整对齐 13 个角色（区分 `cable_core` `is_wire_core=True` 与 `cable_jacket`/`sleeve` `is_wire_core=False`）。
   - 修改 `backend/app/dynamic_work.py`：调用 `POST /build` 时显式传 `"require_part_manifest": True`。
   - 修改 `backend/app/agent_runner.py`：更新 `SYSTEM_PROMPT` 强制要求 `PART_MANIFEST`、小写蛇形 ID、复合阵列集合规则与推荐词表；更新 `render_acceptance_report()` 在部件清单表输出角色与实体数（兼容旧产物）。
   - 修改 `eval/score.py` 与 `eval/README.md`：优先精确匹配 `part_ids`/`to_part_ids` 并记录 `match_mode`（`part_id` / `keyword_fallback`），新增 `--strict-part-ids` 参数，报告新增 `part_manifest` 合规率与精确 ID 命中统计；为本地 `eval/cases/*.json` 补充对应标准 `part_ids`/`to_part_ids`（**严禁修改任何 `value`、`tol`、`source`、`part_numbers`、`review` 或 `verified_by`**）。
   - 补齐提案第 7.1 节全部正负向单元测试（`test_cad_runner_unit.py`、`test_internal_audit_unit.py`、`test_agent_runner_unit.py`、`test_eval_score_unit.py`）。
3. **全量验证与基线对照（必须全部运行并记录退出码）**：
   - 宿主机单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v`
   - 容器后端集成测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py`
   - 重建本地服务：`docker compose up -d --build cad-runner api worker`。
   - 用全局 `公司的GPT`（`profile 5`）跑 20 张图全流程对照：`python -u eval/run.py convert --profile 5 --compare output/eval/20261202-165144-convert/results.json --strict-cross-family`，并对新产出目录分别跑 `eval/audit_internal.py` 和 `D:\projects\3D\.venv-cad\Scripts\python.exe eval/score.py <新目录> --strict-part-ids` 记录严格 ID 匹配指标。
4. **收尾汇报**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、第 3A 步状态、基线对照表新增本轮结果、验证命令与退出码、`part_manifest` 合规率与 ID 匹配率）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查，切勿执行 `git commit` 或 `git push`。
```
