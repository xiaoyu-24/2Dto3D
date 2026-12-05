# 提案与实施方案：取消多项目，合并为单一全局工作区

- **日期**：2026-12-02
- **状态**：已完成并合入 `origin/dev`（`f61914b`，迁移 `012_single_workspace` 已同步上线）
- **变更类型**：数据库迁移 + 后端权限/路由重构 + 前端界面去项目化 + 评测采集脚本适配
- **定位**：作为准确性改进路线第 1 步 `convert` 续跑的**前置重构**；完成后，原项目 1 中已配置的 `公司的GPT`（`gpt-6.2-astra`）直接成为全局模型供应商，第 1 步可立即接续跑完 20 张图纸的全流程对照基线。
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-accuracy-roadmap-implementation.md](2026-12-02-accuracy-roadmap-implementation.md)

---

## 1. 背景与问题

当前系统将工作台批次、成品库、模型供应商和用户权限全部按“项目”隔离：

1. 每新建一个项目（例如第 1 步试跑时创建的「准确率测试」项目 ID=2），都需要重复配置模型供应商、重新填写加密存储的 API Key、重新分配成员，操作繁琐且无实际业务隔离诉求。
2. 界面顶部、模型供应商页、用户与权限页均暴露项目切换下拉框与项目成员矩阵，增加理解与使用负担。
3. 权限被拆成“系统管理员 (`app_user.is_admin`)”和“项目角色 (`project_member.role`)”两层，维护复杂。

## 2. 目标与非目标

### 目标（已与用户确认）
1. **方案 A（单一全局工作区）**：
   - 在界面、业务概念、权限体系、模型供应商和评测流程中**彻底取消“项目”概念**。
   - 编写幂等数据迁移，把现有全部项目（包括项目 1、项目 2「准确率测试」及其他任意历史项目）的数据安全合并到唯一隐式默认工作区（`DEFAULT_WORKSPACE_ID = 1`，表底层保留外键完整性以控风险，不再向用户展示项目）。
   - 下线创建/管理多项目的能力。
2. **合并为一套全局角色**：
   - 取消“系统管理员 vs 项目管理员”双层分裂，统一为三个全局角色：
     - **管理员 (`admin`)**：管理全部账号与全局模型供应商，查看/删除全部批次与成品（`view_scope` 固定为 `all`）。
     - **操作员 (`operator`)**：上传与转换图纸、管理自身权限范围内的任务，可选可见范围 `own`（仅看自己上传）或 `all`（看全部）；**继续对非管理员隐藏「模型供应商」配置**。
     - **只读查看员 (`reader`)**：仅查看与 3D 预览，可选可见范围 `own` 或 `all`。
   - 合并已有账号在各项目中的权限时，取**最高角色**（`admin > operator > reader`，原 `is_admin=TRUE` 一律归为 `admin`）与**最宽可见范围**（`all > own`）。
3. **评测批次轻量隔离（选项 ①）**：
   - 为 `upload_batch` 新增 `is_eval BOOLEAN NOT NULL DEFAULT FALSE`。
   - 日常工作台批次列表与成品库版本列表**默认隐藏 `is_eval=TRUE` 的记录**，前端提供显式筛选开关（如「显示评测记录」）供按需查看。
   - `eval/run.py convert` 不再创建或指定项目，直接复用全局模型供应商，上传时自动标记 `is_eval=TRUE`。

### 非目标
- **不删除底层历史表 `project` / `project_member` 及各表 `project_id` 列**（避免重写已冻结的 M1/M2/M3 全部旧 SQL 与 MySQL 大范围外键重建风险，保留零数据丢失迁移路径）。
- **不改变**核心 2D→3D 动态建模管线、CAD 沙箱、STEP 回读门禁、HTML 交付物格式，不引入 FCStd。
- **不恢复**任何历史已取消的 UI 元素（顶栏状态计数胶囊、右上角角色胶囊、`?` 快捷键弹窗等）。

---

## 3. 领域契约与红线检查

- **交付物契约**：继续只交付离线单文件 3D HTML、STEP 与验收报告，不涉及 FCStd。
- **既有权限与安全红线**：
  - 非管理员（`operator` / `reader`）仍隐藏左侧「模型供应商」导航、移动端对应入口、上传区供应商下拉框、任务详情供应商列表，以及「用户与权限」管理入口。
  - 新用户使用初始密码 `888888` 登录后仍须先进入工作台再弹出不可跳过的强制改密弹窗。
  - 删除限制保持：`admin` 可删全部任务，非 `admin` 仅可删本人上传任务；`view_scope='own'` 时访问他人任务返回 404（不泄露存在性）。
  - 写接口同源校验头 `X-Requested-With: drawing-web` 保持不变。
- **既有 UI 布局红线**：保留极简工程白（Linear Light）视觉规范、顶栏无状态胶囊与 `?` 按钮、右上角仅显示用户名 + `▾`、放大 125%–175%（`721px–1279px`）保持批次栏与任务表左右并排。
- **浏览器验证红线**：所有前端自动化验证必须使用 Microsoft Edge（Playwright 显式指定 `channel="msedge"`）。

---

## 4. 数据库迁移方案（`012_single_workspace.py`）

新增 Alembic 迁移 `backend/migrations/versions/012_single_workspace.py`（`down_revision = "011_user_and_project_permissions"`），`downgrade()` 沿用规范抛出 `RuntimeError`（须通过数据库备份恢复）。

### 4.1 结构变更
1. `upload_batch` 新增列与索引：
   - `ADD COLUMN is_eval BOOLEAN NOT NULL DEFAULT FALSE AFTER request_key`
   - `ADD KEY idx_batch_eval (project_id, is_eval, created_at, id)`
   - 若历史存在名为 `'准确率测试'` 的项目，其下全部已有批次自动标记 `is_eval = TRUE`。

### 4.2 多项目安全合并步骤（严格处理全部 UNIQUE / PRIMARY 冲突）

设目标默认空间 `target_id`：取 `SELECT MIN(id) FROM project`（正常环境下为 `1`；若表为空则先插入 `id=1, name='默认工作区'`）。若存在 `project.id <> target_id` 的记录，在同一事务内按外键依赖顺序执行：

| # | 表名 | 冲突约束 | 合并规则 |
|---|---|---|---|
| 1 | `project_member` | `PRIMARY KEY (project_id, user_id)` | 按 `user_id` 聚合所有 `app_user`：角色取最高（`app_user.is_admin=TRUE` 或任一项目为 `admin` → `admin`；否则有 `operator` → `operator`；否则 `reader`）；`view_scope` 在 `admin` 时强制 `all`，其余有任一项目 `all` → `all`，否则 `own`。同步回写 `app_user.is_admin = (role == 'admin')`。删除旧行并仅保留 `(target_id, user_id)` 唯一映射，确保每个用户都有且仅有 1 条工作区权限记录。 |
| 2 | `upload_batch` | `UNIQUE (project_id, request_key)` | 先找出 `project_id <> target_id` 且 `request_key` 与 `target_id` 冲突的批次，安全重命名为 `CONCAT(LEFT(request_key, 80), '-m', project_id, '-', id)`（不超过原列长度），再 `UPDATE upload_batch SET project_id = target_id`。 |
| 3 | `m2_version` | `UNIQUE (project_id, part_number, version)` | 先对 `project_id <> target_id` 中与 `target_id` 存在相同 `(part_number, version)` 的行，将 `version` 追加 `-m{old_project_id}-{id}`，再 `UPDATE m2_version SET project_id = target_id`。 |
| 4 | `project_model_profile` | `UNIQUE (project_id, name)` + `is_default` | 若 `target_id` 已有 `is_default=TRUE AND enabled=TRUE` 的供应商，将待迁入行全部 `is_default=FALSE`；若重名则把待迁入行 `name` 追加 ` (合并自#{old_project_id})`（截断至 120 字符），再 `UPDATE project_model_profile SET project_id = target_id`。`dynamic_run.profile_id` 指向主键 `id` 保持不变，零断链。 |
| 5 | `project_model_config` | `PRIMARY KEY (project_id)` | 若 `target_id` 已有记录，直接删除 `project_id <> target_id` 行；否则把最新一条改为 `target_id` 并删除其余行。 |
| 6 | `dynamic_run` | 无 `project_id` 唯一约束 | `UPDATE dynamic_run SET project_id = target_id WHERE project_id <> target_id`。 |
| 7 | `m1_call` | 无 `project_id` 唯一约束 | `UPDATE m1_call SET project_id = target_id WHERE project_id <> target_id`。 |
| 8 | `m3_route` | `PRIMARY KEY (project_id, route_sha)` | 先删除 `project_id <> target_id` 且 `route_sha` 已存在于 `target_id` 的重复行，再把剩余行 `UPDATE m3_route SET project_id = target_id`。 |
| 9 | `project` | — | `DELETE FROM project WHERE id <> target_id`；`UPDATE project SET name = '默认工作区' WHERE id = target_id`。 |

---

## 5. 后端 API 与权限改造

### 5.1 统一工作区常量与全局权限（`backend/app/auth.py`、`bootstrap.py`）
- 新增辅助函数 `default_workspace_id(conn) -> int`（取 `project` 表唯一记录 ID，缓存或单次查询，兼容单测中自建数据库）。
- `GET /api/me` 返回扁平化的全局权限字段：
  ```json
  {
    "id": 1,
    "login": "admin",
    "display_name": "管理员",
    "is_admin": true,
    "role": "admin",
    "view_scope": "all",
    "must_change_password": false
  }
  ```
- 新增 `require_workspace_access(conn, user_id, *, write=False, admin=False) -> dict`（内部读取唯一工作区对应的 `project_member` 记录，并与 `app_user.is_admin` 保持强一致）。
- `backend/app/bootstrap.py`：默认名称改为 `'默认工作区'`，输出文案不再强调多项目。

### 5.2 全局无项目前缀路由（主路由）与兼容性策略

新增语义干净的全局路由（前端与 `eval/` 全部切换到全局路由）：

| 新全局路由 | 替代原项目路由 | 关键变化 |
|---|---|---|
| `GET /api/batches` | `GET /api/projects/{id}/batches` | 新增查询参数 `include_eval: bool = False`、`eval_only: bool = False`；默认仅返回 `is_eval=FALSE` 的日常批次；响应项新增 `is_eval` 字段 |
| `POST /api/batches` | `POST /api/projects/{id}/batches` | 请求体 `{ "request_key": "...", "is_eval": false }` |
| `GET /api/versions` | `GET /api/projects/{id}/versions` | 新增查询参数 `include_eval: bool = False`、`eval_only: bool = False`；通过关联 `product_task -> source_file -> upload_batch.is_eval` 默认过滤评测产出；响应项新增 `is_eval` |
| `POST /api/zip` | `POST /api/projects/{id}/zip` | 批量打包下载全局成品 |
| `GET /api/model-profiles` | `GET /api/projects/{id}/model-profiles` | 全局模型供应商列表（仅管理员可编辑；非管理员保持受限） |
| `POST /api/model-profiles` | `POST /api/projects/{id}/model-profiles` | 新增全局供应商 |
| `PUT /api/model-profiles/{profile_id}` | `PUT /api/projects/{id}/model-profiles/{profile_id}` | 更新全局供应商 |
| `POST /api/model-profiles/{profile_id}/activate` | `POST /api/projects/{id}/model-profiles/{profile_id}/activate` | 切换默认全局供应商 |
| `DELETE /api/model-profiles/{profile_id}` | `DELETE /api/projects/{id}/model-profiles/{profile_id}` | 删除全局供应商 |
| `POST /api/model-profiles/test` | `POST /api/projects/{id}/model-profiles/test` | 测试全局供应商连通性 |
| `GET/PUT/POST /api/model-config*` | `/api/projects/{id}/model-config*` | 兼容现有默认配置摘要与连通测试 |

**多项目接口处理（`backend/app/admin_routes.py`）**：
- `GET /api/admin/users`：直接返回每个用户的全局 `role`、`view_scope`、`is_admin`、`is_active`、`must_change_password`（不再返回 `projects[]` 嵌套数组）。
- `POST /api/admin/users`：输入简化为 `{ login, display_name, role: "admin"|"operator"|"reader", view_scope: "own"|"all" }`；当 `role == "admin"` 时强制 `is_admin = True, view_scope = "all"`；自动在唯一工作区写入成员记录（新建用户立即可用，不再出现“无项目权限”空态）。
- `PATCH /api/admin/users/{target_id}`：支持修改 `display_name`、`is_active`、`role`、`view_scope`；保留“不可停用/降权最后一个管理员账号”的防锁死保护！
- **下线多项目增删改接口**：移除（或显式返回 `410 Gone` 并提示“系统已取消多项目”）`POST /api/projects`、`PATCH /api/projects/{id}`、`GET /api/admin/projects`、`GET/PUT/DELETE /api/projects/{id}/members*`。
- **历史路由兼容（内部单测与旧调用过渡）**：原 `/api/projects/{project_id}/batches|versions|model-profiles|model-config|zip` 若需短期兼容旧 M1/M2/M3 测试，只允许 `project_id == default_workspace_id`，其余 ID 返回 `404`；**所有前端和 `eval/` 必须切换为新全局路由，不再发送 `project_id`**。

---

## 6. 前端界面去项目化改造

仅修改现有前端模块，严守 Linear Light 风格与既有 UI 契约：

| 文件 | 改动清单 |
|---|---|
| `frontend/src/main.tsx` | ① 移除 `projects`、`projectId` 状态与 `/api/projects` 请求；② 移除顶部项目切换 `<select>` 控件与“未加入任何项目”空态分支；③ `user` 直接从 `/api/me` 读取 `role` 与 `view_scope` 判断导航可见性（仅 `role === 'admin'` 显示「模型供应商」与「用户与权限」）；④ 批次、供应商、成品库全部改调无项目前缀的全局接口。 |
| `frontend/src/AccessControlPanel.tsx` | ① 移除整个「项目管理 / 新建项目 / 项目成员分配」区块与项目下拉框；② 改为简洁的「用户与权限」单表：列含账号、姓名、全局角色（管理员 / 操作员 / 只读查看员）、可见范围（仅看自己 / 查看全部）、状态、操作（编辑角色/范围、重置密码、启停）；③ 新建用户弹窗直接选择全局角色与可见范围，不再选择项目。 |
| `frontend/src/ModelConfigPanel.tsx` | ① 移除 `projectId` prop 与页面顶部的项目切换下拉框（即截图中的控件彻底消失）；② 标题改为「模型供应商」，所有增删改查和测试改调 `/api/model-profiles*` 与 `/api/model-config*`。 |
| `frontend/src/Workbench.tsx` | ① 移除 `projectId` 依赖；② 在左侧批次栏顶部增加轻量筛选开关「显示评测记录」（默认关闭，调用 `GET /api/batches?include_eval=false`；开启后含 `is_eval=true` 批次并带 `评测` 小标签）。 |
| `frontend/src/Versions.tsx` | ① 移除 `projectId` prop，改调 `GET /api/versions` 与 `POST /api/zip`；② 在筛选栏增加轻量开关「显示评测记录」（默认关闭），评测产物带 `评测` 小标签。 |
| `frontend/src/DynamicDetail.tsx`、`PreviewModal.tsx`、`PasswordModal.tsx` | 同步 `AuthUser` 类型增加 `role` 与 `view_scope`，清理残留的 `projectId` 透传。 |

---

## 7. 评测工具适配与阶段 1 立即接续

1. **`eval/run.py` 改动**：
   - 移除 `--project` 与 `--ensure-project` 参数及创建项目逻辑。
   - `existing` 模式：直接调用 `GET /api/batches?include_eval=false` 收集每张图纸最新已发布的日常任务。
   - `convert` 模式：调用 `POST /api/batches` 并传入 `{"request_key": "eval-<ts>-convert", "is_eval": true}`；`--profile <id>` 直接选用全局模型供应商（如合并后原有的 `公司的GPT`），不再需要重复录入 API Key。
   - 若用户未传 `--profile`，支持 `--profile-name` 或自动列出当前全局已启用的供应商 ID/名称/模型家族供选择，并在上传前复用 `eval/model_family.py` 校验所选建模模型与答案评审模型严格不同源。
2. **阶段 1 接续动作（本提案实施验收通过后立即执行）**：
   - 查询全局模型供应商列表，获取 `公司的GPT`（`gpt-6.2-astra`，`openai` 家族）的 `profile_id`。
   - 运行：
     ```powershell
     python eval/run.py convert --profile <公司的GPT_id> --compare output/eval/20261202-existing-crosschecked/results.json --strict-cross-family
     ```
   - 跑完 20 张图纸后，回写第 1 步全流程基线数据到 `docs/2d-to-3d-accuracy-roadmap.md`，正式关闭阶段 1！

---

## 8. 风险与缓解

| 风险 | 缓解措施 |
|---|---|
| 数据合并时 `upload_batch.request_key`、`m2_version.(part_number,version)`、`project_model_profile.name` 撞车导致迁移失败 | 迁移脚本按第 4.2 节对全部 5 张含唯一约束的表做先冲突重命名/去重、后归并 `project_id`，并用专门的迁移单元测试（造多项目同名冲突脏数据）验证幂等通过 |
| 合并多个项目的成员权限时误把管理员降权或漏迁某用户 | 迁移按 `app_user` 全表左连接聚合，严格取最高角色与最宽范围，且 `is_admin=TRUE` 必为 `admin` + `all`；断言迁移后 `COUNT(project_member) == COUNT(app_user)` |
| 删掉项目相关 API 导致历史 M1/M2/M3 自动化测试大面积报错 | 保留默认工作区 `project_id=1` 兼容包装并优先更新测试到全局接口，同时对原多项目创建/跨项目隔离用例改为负向回归测试（验证多项目接口已下线） |
| 线上 GCP 演示库升级存在历史多项目数据 | 升级前备份 MySQL；迁移纯事务执行；保留无损合并逻辑不删除任何业务任务或产物字节 |

---

## 9. TDD 验证计划与验收标准

### 9.1 后端自动化测试（先写失败测试再实现）
1. **迁移合并专项测试**（新增 `backend/tests/test_single_workspace_migration.py`）：
   - 构造 2 个项目、含同名 `request_key` 批次、同名供应商、重叠成员（项目 1 `operator/own` + 项目 2 `admin/all`）、名称为「准确率测试」项目的历史批次；
   - 执行合并逻辑后断言：仅剩 1 个默认工作区；所有批次/任务/成品/供应商完整保留无丢失；冲突名称均安全改名；原「准确率测试」批次自动 `is_eval=TRUE`；用户权限取最高且 `app_user.is_admin` 一致。
2. **权限与全局 API 测试**（更新 `backend/tests/test_permissions.py`、`test_multi_provider.py`、`test_upload.py`）：
   - 全局三角色（`admin` / `operator(own|all)` / `reader(own|all)`）完整鉴权矩阵；
   - 不能停用或降权最后一个管理员；
   - `POST /api/projects` 等多项目接口返回 `404`/`410`（负向回归，防止未来恢复多项目）；
   - `is_eval=TRUE` 的批次与版本在默认 `GET /api/batches`、`GET /api/versions` 中被隐藏，传入 `include_eval=true` 时完整返回；
   - 现有 `test_dynamic_pipeline.py`、`test_task_deletion.py`、`test_m1.py`、`test_m2.py`、`test_m3.py`、`test_eval_score_unit.py` 全套回归通过。

### 9.2 前端编译与 Microsoft Edge 端到端验证
- `npm run build` / `tsc --noEmit` 零错误。
- 使用 Playwright（显式指定 `channel="msedge"`）验证：
  1. 管理员登录：顶部与侧栏**无任何项目下拉框**；「模型供应商」页直接显示合并后的供应商列表（含原项目 1 的 `公司的GPT`），顶部无项目选择器；「用户与权限」页仅显示全局用户与三角色管理，无项目管理区。
  2. 操作员（`own`）登录：看不到「模型供应商」和「用户与权限」入口，仅见自己上传的任务；只读用户无法上传或删除。
  3. 日常工作台与成品库默认不显示 `is_eval=TRUE` 的评测批次；勾选「显示评测记录」后可见带 `评测` 标签的批次与产物。
  4. 浏览器 125%–175% 缩放（`721px–1279px`）下工作台左右并排布局未破坏；顶栏无状态胶囊与 `?` 按钮。

---

## 10. 获批后可直接复制的执行提示词

> 若你批准本提案，直接把下面这段发给执行方即可开工（注意本提案同时覆盖产品代码与数据库迁移，执行前须你明确回复“确定，开工”）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-02-single-workspace-unification.md`（取消多项目，合并为单一全局工作区），完成后顺手接续跑完阶段 1 暂停的 `eval/run.py convert`。请严格遵循 `AGENTS.md` 与 TDD 规范：

1. **分支与保护**：先运行 `git status --short --branch`，确保不在 `dev`/`local`/`master` 上直接修改（当前若在 `feat/eval-testset` 可按约定评估继续或基于当前状态新开分支，严禁覆盖或还原 `eval/`、`docs/` 等已有未提交改动，也不要删除根目录 `nul`）。
2. **按提案落地改动（先写测试 Red，再实现 Green）**：
   - 新增迁移 `backend/migrations/versions/012_single_workspace.py`：给 `upload_batch` 加 `is_eval`，安全合并全部项目数据（含所有 UNIQUE/PRIMARY 冲突处理与权限最高级聚合），将原「准确率测试」项目批次标为 `is_eval=TRUE`，删掉多余项目行。
   - 重构后端权限与全局路由（`auth.py`、`bootstrap.py`、`admin_routes.py`、`main.py`、`model_config.py`、`ingest.py`、`m2_versions.py`）：统一为全局三角色（管理员 / 操作员 / 只读查看员 + `own`/`all`），提供无项目前缀全局 API，支持 `is_eval` / `include_eval` 过滤，下线新建/管理多项目接口并补负向回归测试。
   - 前端去项目化（`main.tsx`、`AccessControlPanel.tsx`、`ModelConfigPanel.tsx`、`Workbench.tsx`、`Versions.tsx` 等）：移除全部项目选择器与项目管理界面；工作台与成品库默认隐藏 `is_eval=TRUE` 记录并提供「显示评测记录」筛选开关；严格保留 Linear Light 样式、普通用户隐藏供应商配置、强制改密与 125%–175% 并排布局红线。
   - 适配 `eval/run.py`：移除 `--project`/`--ensure-project`，`convert` 模式自动传 `is_eval=true` 并直接使用全局模型供应商。
3. **验证要求**：
   - 运行迁移合并单测、全部后端 pytest（含权限、供应商、删除与 `test_eval_score_unit.py`）和前端 `tsc --noEmit` / `npm run build`，记录完整命令与退出码。
   - 对本地服务执行数据库迁移，用 Microsoft Edge（Playwright 指定 `channel="msedge"`）验证第 9.2 节全部 4 项场景。
   - 验证确认全局供应商中已包含原 `公司的GPT`（`gpt-6.2-astra`）且项目下拉框彻底消失后，立刻接续执行阶段 1 暂停的 `python eval/run.py convert --profile <公司的GPT_id> --compare output/eval/20261202-existing-crosschecked/results.json --strict-cross-family`，跑完 20 张图纸对照基线。
4. **收尾约束**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、基线对照表、验证命令与退出码）及 `eval/README.md`。
   - **严禁执行 `git commit`、`git push` 或线上 GCP 部署**，等我验收结果后另行授权。
```
