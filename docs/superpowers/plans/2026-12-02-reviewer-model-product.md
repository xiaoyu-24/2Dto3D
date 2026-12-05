# 提案与实施方案：阶段 3B —— 产品内评审模型配置与逐次不同源校验

- **日期**：2026-12-02
- **状态**：已完成并合入 `origin/dev`（`f61914b`，迁移 `013_reviewer_model` 已同步上线）
- **变更类型**：数据库迁移（`013_reviewer_model`）+ 后端模型家族公共模块与供应商/上传/重跑 API 扩展 + 前端管理员侧双模型选择与展示（不改动现有 CAD 建模主循环，评审模型二次盲读在阶段 3C 接入）
- **前置基础**：阶段 0（单工作区合并，`012_single_workspace`）、阶段 1（冻结测试集与基线）、阶段 2A（几何内部自查门禁）、阶段 3A（零件身份约定，`20261202-190339-convert`：20/20 发布、`part_manifest` 100%、图纸标注 99%、未匹配 0）
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-accuracy-roadmap-implementation.md](2026-12-02-accuracy-roadmap-implementation.md)

---

## 1. 背景与动机

按方案评审决定，系统将模型划分为**建模模型**与**评审模型**两个角色，且每次转化都须保证两者**不同源**（不同厂商或模型家族，同家族不同档位不算不同源）。目前：

1. 现有系统（单工作区合并后）仅维护单一默认建模供应商（`project_model_profile.is_default`）与上传/重跑时的单模型字段 `profile_id`；
2. 模型家族识别与跨家族校验逻辑仅存在于评测脚本 [eval/model_family.py](../../../eval/model_family.py)，产品后端与前端尚无法识别 `model_family`（尤其是 OpenRouter / `custom` 供应商路由的真实模型家族），也无法在上传或重跑时为任务绑定并持久化不同源的评审模型；
3. 阶段 3C（带出处读图、评审模型关键项二次盲读、平台派生独立校验）需要产品层先具备双模型持久化记录与强制不同源护栏。

本阶段先把产品侧的双模型配置、逐次不同源校验与界面展示做扎实、单独验证通过，再在 3C 中让读图管线直接消费 `reviewer_config`，降低单次改动风险。

---

## 2. 目标与非目标

### 目标
1. **统一模型家族判定模块**：将 [eval/model_family.py](../../../eval/model_family.py) 提升为后端公共模块 `backend/app/model_family.py`，`eval/model_family.py` 改为薄重导出层（零重复逻辑、100% 兼容现有评测与单测）。
2. **数据库迁移 `013_reviewer_model.py`**：
   - `project_model_profile` 新增全局互斥的默认评审标记 `is_default_reviewer`；
   - `dynamic_run` 新增评审模型引用与运行快照字段（`reviewer_profile_id`、`reviewer_provider_name`、`reviewer_model_protocol`、`reviewer_model_name`）。
3. **全局供应商与上传/重跑 API 升级**：
   - 管理员可在「模型供应商」中指定或取消全局默认评审供应商；所有供应商接口返回自动识别的 `model_family` 与 `is_default_reviewer`；
   - `POST /api/batches/{batch_id}/files` 与 `POST /api/tasks/{task_id}/dynamic/rerun` 支持选择 `reviewer_profile_id`（及显式不启用评审的标记 `disable_reviewer` / `clear_reviewer`）；
   - 上传、重跑与 Worker 执行前均严格执行逐次不同源校验：同源（含同家族不同档位、OpenRouter/直连同家族）或任一方家族为 `unknown` 时，接口直接返回 **HTTP 422**（中文写明双方模型与家族原因）；
   - `GET /api/tasks/{task_id}/dynamic` 返回建模模型与评审模型的完整名称与家族信息。
4. **前端界面适配（严守权限与 Linear Light 红线）**：
   - 管理员在「模型供应商」页看到家族标签、默认评审徽标与「设为/取消默认评审」操作；若默认评审与默认建模同源则展示醒目提示条；
   - 管理员在工作台上传区与任务详情「换模型重跑」弹层中可选择本次评审模型，自动禁用与当前建模模型同源或家族未知的选项；
   - 任务详情页并列展示「建模模型」与「评审模型」；
   - **普通用户（操作员 / 只读查看员）界面保持不变**：继续完全隐藏「模型供应商」导航与上传/重跑下拉框，上传时由后端自动继承全局默认建模与默认评审（若已配置且不同源）。

### 非目标
- **不拆分读图与建模流程，也不在 Worker 中实际调用评审模型发 LLM 请求**（留待阶段 3C，避免提前增加耗时与 token）；
- 不在验收报告中宣称“已通过评审模型二次读图”（3C 启用双读后再如实写入）；
- 不改变现有 CAD 沙箱、STEP 回读、2A 几何自查、3A `PART_MANIFEST` 门禁及交付物契约（仍不涉及 FCStd）；
- 不恢复多项目功能。

---

## 3. 领域契约与红线检查

1. **权限隔离红线**：
   - 仅全局管理员（`role == "admin"`）可管理模型供应商、切换默认建模/默认评审，并在工作台和任务详情看到模型选择下拉框；
   - 操作员/只读用户调用供应商写接口（含新增的 `activate-reviewer` / `clear-default-reviewer`）均返回 `403`，读接口不返回 `base_url` 和密钥提示。
2. **单工作区契约**：继续使用无项目前缀全局路由（`/api/model-profiles*`、`/api/batches` 等），不新增任何多项目概念。
3. **向后兼容现有单供应商部署与测试**：
   - 当系统未设置默认评审供应商（`is_default_reviewer=TRUE` 为空）且调用方未传 `reviewer_profile_id` 时，上传、重跑与 Worker 正常运行（`reviewer_profile_id=NULL`），现有 `93` 项后端集成测试与单供应商环境零破坏。
   - `eval/run.py convert` 默认传 `disable_reviewer=true`（评测阶段 1 的离线评审答案已冻结，不因产品默认评审配置与被测建模模型撞家族而误拦截）。
4. **浏览器验证红线**：前端自动化验证统一使用 Microsoft Edge（Playwright 显式指定 `channel="msedge"`），并回归检查极简工程白样式、顶栏无状态胶囊与 `?` 按钮、125%–175% 并排布局。

---

## 4. 详细技术方案

### 4.1 公共模型家族模块：`backend/app/model_family.py`（新增）与 `eval/model_family.py`（改为薄代理）

- 将 `eval/model_family.py` 的全部实现迁移至 `backend/app/model_family.py`（仅依赖标准库 `re`，无 Web/DB 依赖），并补充：
  - 保留 `CANONICAL_FAMILIES`、`detect_model_family(model_name, provider_type=None, base_url=None)`、`check_cross_family(...)`、`is_cross_family(...)`；
  - 扩展 `detect_model_family` 补充常见 `base_url` 兜底（仅当 `model_name` 和单一厂商 `provider_type` 均未命中时，如 `api.deepseek.com` → `deepseek`、`api.anthropic.com` → `anthropic`、`api.openai.com` → `openai`、`generativelanguage.googleapis.com` → `google`、`dashscope.aliyuncs.com` → `qwen`；对 `openrouter.ai` 和自定义中转域名绝不凭域名猜家族，仍判 `unknown`）；
  - 新增 `assert_cross_family(...) -> tuple[str, str]`：校验失败直接抛出含中文详细原因的 `ValueError`，通过则返回 `(modeling_family, reviewer_family)`。
- `eval/model_family.py` 改为从 `backend.app.model_family` 重导出全部公开符号，确保评测脚本与产品后端共享唯一真值。

### 4.2 数据库迁移：`backend/migrations/versions/013_reviewer_model.py`（新增）

- `revision = "013_reviewer_model"`，`down_revision = "012_single_workspace"`。
- 采用与 `012_single_workspace.py` 一致的 `INFORMATION_SCHEMA` 幂等检查：
  1. `project_model_profile`：
     - `ADD COLUMN is_default_reviewer BOOLEAN NOT NULL DEFAULT FALSE AFTER is_default`
     - `ADD KEY idx_project_default_reviewer (project_id, is_default_reviewer, enabled)`
  2. `dynamic_run`：
     - `ADD COLUMN reviewer_profile_id BIGINT NULL AFTER provider_name`
     - `ADD COLUMN reviewer_provider_name VARCHAR(120) NULL AFTER reviewer_profile_id`
     - `ADD COLUMN reviewer_model_protocol VARCHAR(32) NULL AFTER reviewer_provider_name`
     - `ADD COLUMN reviewer_model_name VARCHAR(160) NULL AFTER reviewer_model_protocol`
     - `ADD CONSTRAINT fk_dynamic_run_reviewer_profile FOREIGN KEY (reviewer_profile_id) REFERENCES project_model_profile(id) ON DELETE SET NULL`
- `downgrade()` 沿用规范抛出 `RuntimeError`。

### 4.3 全局供应商配置升级（`backend/app/model_config.py`）

1. **输入与序列化**：
   - `ModelProfileInput` 新增可选字段 `is_default_reviewer: bool = False`；
   - `_serialize_profile()` 新增返回字段：
     - `is_default_reviewer: bool`
     - `model_family: str`（通过 `detect_model_family(row["model_name"], row["provider_type"], row["base_url"])` 计算）
   - `_serialize_default_config()` 新增默认评审摘要字段：
     - `model_family: str`
     - `default_reviewer: dict | None`（含 `profile_id`、`provider_name`、`provider_type`、`protocol`、`model_name`、`model_family`、`cross_family_ok`、`cross_family_message`）
2. **互斥与边界逻辑**：
   - 当创建/更新供应商设置 `is_default_reviewer=True` 且 `enabled=True` 时，清空同工作区其他行的 `is_default_reviewer=FALSE`；若更新时将某配置设为 `enabled=False`，同步清除其 `is_default_reviewer=FALSE`。
   - **允许保存同源默认评审，不阻塞切换过渡**（例如管理员先把 DeepSeek 设为默认评审，再把默认建模切到 GPT），但 `_serialize_default_config()` 立即给出 `cross_family_ok: false` 与中文告警文案，前端醒目提示；真正上传/重跑启用时再按第 4.4 节严格 422 阻断。
   - 删除 `is_default_reviewer=True` 的供应商时，直接清为空（不自动盲推一个可能同源的供应商为默认评审）。
3. **新增管理员路由**（均要求 `admin=True`）：
   - `POST /api/model-profiles/{profile_id}/activate-reviewer`：将该供应商设为启用并置为全局默认评审（同工作区互斥）；
   - `DELETE /api/model-profiles/default-reviewer`：取消当前全局默认评审设置（允许系统回退为无默认评审状态）。
4. **新增运行时解析函数**：
   - `resolve_reviewer_config(conn, project_id: int | None = None, *, reviewer_profile_id: int | None = None) -> RuntimeModelConfig | None`：
     - 指定 `reviewer_profile_id` 时仅匹配 `enabled=TRUE` 行，否则返回 `None`；
     - 未指定时查询 `is_default_reviewer=TRUE AND enabled=TRUE` 行（**不兜底回退到环境变量 `DEEPSEEK_API_KEY`**，避免在不知情时与默认 DeepSeek 建模模型撞同源）。

### 4.4 上传、重跑与 Worker 逐次不同源校验

1. **校验矩阵（公共函数 `resolve_and_validate_reviewer_selection()`，供 `ingest.py` 与 `dynamic_routes.py` 共用）**：

   | 调用参数 | 行为与校验结果 |
   |---|---|
   | `disable_reviewer=True`（或重跑 `clear_reviewer=True`） | 不绑定评审模型（`reviewer_profile_id=None`），直接放行 |
   | 显式传入 `reviewer_profile_id=<id>` | 必须存在且 `enabled=TRUE`（否则 HTTP 422）；解析本次实际建模模型（传入的 `profile_id` 或全局默认建模配置）并与评审模型执行 `check_cross_family()`；同源或家族未知 → **HTTP 422** |
   | 均未传（`reviewer_profile_id=None` 且未禁用） | 查找全局默认评审（`is_default_reviewer=TRUE AND enabled=TRUE`）：<br>① 若系统无默认评审 → `reviewer_profile_id=None`，正常放行；<br>② 若系统有默认评审且与本次建模模型不同源 → 自动绑定该默认评审；<br>③ 若系统有默认评审但与本次建模模型同源/未知 → **HTTP 422**（提示“当前建模模型与默认评审模型同源，请改选不同源的评审模型或选择不指定评审模型”） |

2. **接口变更**：
   - `backend/app/main.py` `POST /api/batches/{batch_id}/files`：新增 Form 参数 `reviewer_profile_id: Annotated[int | None, Form(gt=0)] = None` 与 `disable_reviewer: Annotated[bool, Form()] = False`，透传给 `accept_file()`。
   - `backend/app/ingest.py` `accept_file()`：对 `workflow == "dynamic"` 执行上述校验，并将 `reviewer_profile_id`、`reviewer_provider_name` 写入 `dynamic_run`（同时 `reviewer_model_protocol`、`reviewer_model_name` 写入所选配置的初始值或在 Worker 启动时二次确认落盘）。
   - `backend/app/dynamic_routes.py`：
     - `RerunRequest` 新增 `reviewer_profile_id: int | None = Field(default=None, gt=0)` 与 `clear_reviewer: bool = False`；
     - `POST /api/tasks/{task_id}/dynamic/rerun` 执行同一套逐次不同源校验，更新 `dynamic_run` 评审字段并在 `stage_event` 记录 `reviewer_profile_id` / `reviewer_provider_name`；
     - `GET /api/tasks/{task_id}/dynamic` 返回新增字段：`model_family`、`reviewer_profile_id`、`reviewer_provider_name`、`reviewer_model_protocol`、`reviewer_model_name`、`reviewer_model_family`。
   - `backend/app/dynamic_work.py` `run_dynamic_stage()`：
     - 启动执行前，若 `row["reviewer_profile_id"]` 非空，重新通过 `resolve_reviewer_config()` 解析并再次执行 `check_cross_family(config, reviewer_config)`（防止排队期间管理员篡改供应商模型导致运行期同源）；若失败则 `fail_dynamic_stage()` 给出清晰中文原因；通过后将 `reviewer_profile_id`、`reviewer_provider_name`、`reviewer_model_protocol`、`reviewer_model_name` 快照写入 `dynamic_run`。
   - `eval/run.py`：`convert` 模式上传时默认附加 `disable_reviewer="true"`，防止评测跑 `convert` 时受产品默认评审设置干扰。

### 4.5 前端管理员侧双模型 UI（保持 Linear Light 规范与非管理员隐藏红线）

| 文件 | 改动说明 |
|---|---|
| `frontend/src/ModelConfigPanel.tsx` | ① `ModelProfile` 类型新增 `is_default_reviewer`、`model_family`，`ModelConfigState` 新增 `model_family`、`default_reviewer`；② 供应商列表每项显示规范家族标签（如 `openai` / `deepseek` / `unknown`），默认评审项显示 `REVIEWER` 徽标；③ 管理员卡片操作区增加「设为默认评审」/「取消默认评审」按钮；④ 若 `default_reviewer && !default_reviewer.cross_family_ok`，在顶部显示琥珀色告警提示条。 |
| `frontend/src/Workbench.tsx` | ① 仅在 `isAdmin` 且存在已启用供应商时，在新建上传区的建模模型下拉框旁新增「评审模型」下拉框（默认选项：`跟随默认评审（...）` 或 `不指定评审模型`；并列给出 `本次不指定评审模型` 选项）；② 实时比对当前有效建模模型的 `model_family`：下拉中同家族或 `unknown` 的供应商标为 `disabled` 并附注 `（同源不可选）`/`（家族未知）`；③ 若当前选择与默认评审撞同源，展示行内错误提示并拦截提交；④ 上传表单按选择传递 `reviewer_profile_id` 或 `disable_reviewer=true`。 |
| `frontend/src/DynamicDetail.tsx` | ① 详情类型新增 `model_family` 及 `reviewer_*` 5 个字段；② 头部信息区在「建模模型」旁并列显示「评审模型」（有则显示供应商/模型名与家族，无则显示 `未指定`）；③ 管理员「换模型重跑」弹层同步增加「评审模型」下拉框与同源禁用逻辑，提交时传 `reviewer_profile_id` 或 `clear_reviewer`。 |
| `frontend/src/main.tsx`、`style.css` | `main.tsx` 透传 `default_reviewer` 及上传参数；`style.css` 仅补充轻量的家族标签、默认评审徽标与同源提示条样式（遵循极简工程白配色，不破坏 125%–175% 响应式并排布局）。 |

---

## 5. 风险与缓解

| 风险 | 缓解措施 |
|---|---|
| 排队期间管理员修改了供应商的 `model_name`，导致原本合法的建模+评审在执行期变成同源 | `dynamic_work.py` 在 Worker 拉起执行前二次调用 `check_cross_family()` 兜底校验，杜绝运行期同源 |
| 单供应商部署或老测试未设置默认评审，升级后上传全报 422 | 仅当显式指定 `reviewer_profile_id` 或系统配置了 `is_default_reviewer=TRUE` 时才执行校验；无默认评审时完全放行 |
| OpenRouter / `custom` 供应商绕过同源校验（如直连 `claude-opus` + OpenRouter `anthropic/claude-sonnet-4`） | 沿用 `detect_model_family` 模型名优先规则，两者均解析为 `anthropic` 并在 API 层 422 阻断；未知名称归 `unknown` 同样阻断 |
| 普通操作员被意外暴露模型配置或无法正常上传 | 前端严格按 `isAdmin` 隐藏全部供应商选择控件；操作员上传时后端自动继承全局默认建模与默认评审 |

---

## 6. TDD 测试计划与验收条件

### 6.1 后端自动化测试（先写失败测试 Red，再实现 Green）
1. **模型家族单测**（新增/扩展 `backend/tests/test_model_config_unit.py`）：
   - 同家族不同档位（`deepseek-flash` vs `deepseek-reasoner`、`gpt-4.1` vs `gpt-6.2-astra`）、OpenRouter 与直连同家族（`anthropic/claude-sonnet-4` vs `claude-opus-4`）、未知自定义模型名（`my-private-model`）均被 `check_cross_family` 拒绝；
   - 不同家族（`gpt-6.2-astra` vs `deepseek-flash`、`claude-sonnet-4` vs `gemini-2.5-pro`）通过；
   - `eval/model_family.py` 兼容导入回归通过。
2. **迁移 `013_reviewer_model` 专项测试**（新增 `backend/tests/test_reviewer_model_migration.py` 或并入迁移测试）：
   - 从 `012_single_workspace` 升级到 `013_reviewer_model` 再重跑 `head` 验证幂等；验证新列、索引与 `ON DELETE SET NULL` 外键生效。
3. **API 与权限测试**（扩展 `backend/tests/test_multi_provider.py`、`test_permissions.py`、`test_dynamic_pipeline.py`）：
   - 管理员设置/切换/取消 `is_default_reviewer` 互斥生效，非管理员调用返回 `403`；
   - 删除/停用默认评审供应商后自动清除标记，历史 `dynamic_run` 快照字段不丢失；
   - 上传与重跑：不同源成功写入 `dynamic_run` 并在 `GET /api/tasks/{id}/dynamic` 返回双模型与家族；同源或 `unknown` 返回 **HTTP 422**；`disable_reviewer=true` / `clear_reviewer=true` 正常清空放行；
   - Worker 运行期二次同源校验：排队期间篡改供应商为同源后 Worker 拦截失败并写入清晰 `error_text`；
   - 既有全部单测（`test_cad_runner_unit.py`、`test_internal_audit_unit.py`、`test_eval_score_unit.py`、`test_agent_runner_unit.py`、`test_single_workspace_migration.py` 等）全绿不回归。

### 6.2 前端构建与 Microsoft Edge E2E 验收
- `npm --prefix frontend run build`（含 `tsc --noEmit`）退出码 `0`。
- Playwright 显式指定 **`channel="msedge"`** 验证：
  1. 管理员进入「模型供应商」：各供应商显示模型家族标签，可设为/取消默认评审；当默认评审与默认建模同源时可见警告提示条，切换为异源后警告消失；
  2. 管理员工作台上传区：切换建模模型时，评审模型下拉框实时禁用同源选项并标注原因；选择异源评审上传后，任务详情页并列展示「建模模型」与「评审模型」及各自家族；
  3. 管理员任务详情「换模型重跑」弹层：同源评审选项被禁用，切换异源评审提交成功；
  4. 普通操作员登录：左侧与上传区、详情页仍完全隐藏「模型供应商」与双模型选择下拉框，上传正常走默认配置；
  5. 既有红线未回归：顶栏无状态胶囊与 `?` 按钮，125%–175%（`1024×768` / `900×700`）左右并排布局正常。

---

## 7. 获批后可直接复制的执行提示词

> 若你批准本提案，直接将下面这段发给执行方开工即可（提醒：执行前若想先给阶段 0 + 1 + 2A + 3A 做一笔本地 `git commit` 保底，可先另行授权再运行本提示词）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-02-reviewer-model-product.md`（阶段 3B：产品内评审模型配置与逐次不同源校验）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

1. **分支与保护**：
   - 先运行 `git status --short --branch`，确认不在 `dev`/`local`/`master` 上直接修改；保护当前 `feat/eval-testset` 上已完成的阶段 0 + 1 + 2A + 3A 改动，严禁覆盖、还原或删除无关文件（包括根目录 `nul`）。
   - **严格边界**：本阶段不拆分读图与建模、不在 Worker 里实际调用评审模型发 LLM 请求、不在验收报告里虚标“已双读”、不修改 CAD 门禁、不涉 FCStd；**严禁执行 `git commit`、`git push` 或线上 GCP 部署**。
2. **先写失败测试（Red），再按提案第 4 节实现（Green）**：
   - 新增 `backend/app/model_family.py`（从 `eval/model_family.py` 提升，补充单一厂商 `base_url` 兜底与 `assert_cross_family()`），并将 `eval/model_family.py` 改为薄重导出层保证零重复与完全兼容。
   - 新增 Alembic 迁移 `backend/migrations/versions/013_reviewer_model.py`（`down_revision = "012_single_workspace"`，采用 `INFORMATION_SCHEMA` 幂等写法）：`project_model_profile` 新增 `is_default_reviewer` 与索引；`dynamic_run` 新增 `reviewer_profile_id`（外键 `ON DELETE SET NULL`）、`reviewer_provider_name`、`reviewer_model_protocol`、`reviewer_model_name`。
   - 修改 `backend/app/model_config.py`：支持 `is_default_reviewer` 互斥与 `model_family` / `default_reviewer` 序列化；新增 `POST /api/model-profiles/{profile_id}/activate-reviewer`、`DELETE /api/model-profiles/default-reviewer`（均仅管理员可用）与 `resolve_reviewer_config()`（不兜底回退 `.env` 密钥）；停用或删除默认评审时自动清除标记。
   - 修改 `backend/app/main.py`、`backend/app/ingest.py`、`backend/app/dynamic_routes.py`、`backend/app/dynamic_work.py`：
     - 上传接口支持 `reviewer_profile_id` 与 `disable_reviewer`，重跑接口支持 `reviewer_profile_id` 与 `clear_reviewer`；
     - 严格按提案第 4.4 节校验矩阵在上传、重跑及 Worker 执行前执行逐次不同源校验（同源或 `unknown` 在 API 层返回 HTTP 422）；
     - `GET /api/tasks/{task_id}/dynamic` 返回 `model_family` 及 `reviewer_*` 字段；Worker 执行前落盘评审模型快照。
   - 修改 `eval/run.py`：`convert` 上传时附带 `disable_reviewer="true"`，避免评测任务与产品默认评审冲突。
   - 修改前端 `frontend/src/ModelConfigPanel.tsx`、`Workbench.tsx`、`DynamicDetail.tsx`、`main.tsx`、`style.css`：按提案第 4.5 节实现管理员侧模型家族标签、默认评审切换与同源告警、上传/重跑评审模型选择与实时同源禁用、任务详情双模型展示；严格保持普通用户隐藏所有供应商入口与下拉框、极简工程白风格与 125%–175% 并排布局红线。
   - 补齐提案第 6.1 节全部后端单测与迁移测试。
3. **全量验证（必须全部运行并记录命令与退出码）**：
   - 容器后端集成与迁移测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py`
   - 宿主机评测与 CAD 单测回归：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v`
   - 前端构建：`npm --prefix frontend run build`
   - 重建并迁移本地服务：`docker compose up -d --build`（确认 `013_reviewer_model` 迁移成功且 `/api/health` 200）。
   - Microsoft Edge E2E（Playwright 显式指定 `channel="msedge"`）：逐项验证提案第 6.2 节全部 5 项场景（含管理员设置/取消默认评审与同源提示、上传/重跑同源禁用与详情双模型展示、普通操作员隐藏供应商配置且正常上传、125%–175% 布局回归）。
4. **收尾汇报**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、第 3B 步状态、实测命令与退出码、迁移及 Edge 验证结果）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查，切勿执行 `git commit` 或 `git push`。
```
