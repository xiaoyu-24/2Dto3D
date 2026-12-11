# 机械图纸批量转 3D 平台（多模态大模型 + CadQuery）

基于 `drawing-to-html` 技能、读写分离双读校验与无外网 CadQuery 2.8.0 隔离执行器的批量机械图纸转 3D Web 平台。支持批量上传 **PDF / PNG / JPG / WEBP** 机械图纸，经过矢量坐标校准读图、跨家族评审模型零泄漏二次盲读、人工确认修订、动态实体建模与平台独立 STEP 验收，最终交付可离线交互的单文件 **3D HTML**、封闭实体 **STEP** 与溯源 **验收报告**（FCStd 不纳入交付、验收或发布范围）。

> **后续开发速览**：完整模块地图、领域契约与下一步扩展前提请先阅读 [平台架构与开发交接指南](docs/architecture-and-handoff.md)；历次准确率演进与实测数据见 [准确性改进六步方案](docs/2d-to-3d-accuracy-roadmap.md)；评测脚本用法见 [eval/README.md](eval/README.md)。

## 核心特性

1. **单一全局工作区与三角色权限**：取消多项目隔离（旧 `/api/projects*` 接口返回 `410 Gone`），统一为全局 `admin` / `operator` / `reader` 三角色与 `own`/`all` 数据范围；评测批次自动标记 `is_eval=TRUE` 并在日常工作台与成品库默认隐藏。
2. **多模型供应商与按次跨家族评审校验（仅全局 `admin` 可见）**：支持配置多套 OpenAI 兼容或 Anthropic 兼容协议供应商（密钥对称加密存储、脱敏回显、连通性探针），可分别指定全局默认建模模型与不同家族的默认评审模型，并在前端、API（HTTP 422）与 Worker 三级拦截同源盲读。
3. **读写分离、零泄漏盲读与平台独立门禁（默认 `READING_PIPELINE_MODE=gate`）**：
   - 预处理利用 `pdftotext` 提取矢量坐标并与旋转渲染页对齐；
   - 阶段 1 建模模型先冻结带出处的 `reading_spec`（含自洽校验与矢量坐标校准）；
   - 阶段 2 不同源评审模型仅看脱敏描述与红框裁切盲读关键项，出现分歧或自洽冲突进入人工确认升版 `v2`；
   - 阶段 3 建模只读消费冻结规格并声明 `PART_MANIFEST`（13 个规范角色与实体数契约）；
   - 阶段 4 在无网 `cad-runner` 中依次执行 STEP 回读、零件清单校验、2A 通用几何内部自查（防悬空/插针脱芯/严重穿插）与平台独立 5 态校验（原有 6 类 + B/B2 新增 6 类自动测量；新增 6 类默认 `NEW_MEASURES_MODE=shadow` 仅观测不阻塞；未通过核心门禁直接退回自修；可在 `.env` 中设 `READING_PIPELINE_MODE=shadow` 一键回退旁路模式）。
4. **经审核正式库（L1/L2/L3 复用）与审核减负**：支持 `admin` / `operator` 将已发布具体料号任务审核入库（硬排除 5 张盲测保留集，可撤回与防误删），提供 L1 同图零调用精确复用、L2 同料号旧脚本与差异清单高亮（含语义改名匹配与单实体 `of` 互换去噪）、L3 同系列仅注入推断部件参考（`basis="library:<id>"`）及自动回归集导出（`eval/run.py library-export`）；详情页与分屏审核抽屉对人工确认项按「几何疑点 / 接线与针位及其他 / 推荐 PCB 布局 / 焊盘（非模型实体，默认折叠）/ 非 3D 几何范畴（试验/合规/版本，默认折叠）」分组并提供「只看需要我判断的」筛选，同时保持 `manual_required` 统计口径与分母不变。
5. **逐文件补充资料、受控外部资料检索与六类出处双向审核联动**：上传批次支持按图纸逐份填写目标型号、补充描述（≤4000 字）与最多 5 个补充附件（PDF/PNG/JPG/WEBP，≤32 MiB/个）；管理员可在「系统配置」按需开启基于模型供应商自带联网搜索的受控外部资料检索（默认关闭，仅外发料号/厂家/品名/缺口，经出处真实/料号匹配/与图纸一致三道核验及 180 天缓存，存档快照防 SSRF 且永不进入交付包）。在分屏预览与任务详情中并列呈现六类出处徽章（`图纸事实` / `已审核规则` / `人工确认` / `用户资料` / `外部资料` / `模型推断`）；点击检查项同步跨页定位原图 `bbox`（外部资料项展示引用证据面板、不画原图 bbox、不猜测 3D 高亮），一键切换「外观 / 内部视图」；离线导出 HTML 保持 `default-src 'none'` 零外网请求。

## 本地运行

需要 Docker Desktop / Docker Engine 与 Compose。复制 `.env.example` 为 `.env`，填写数据库密码与初始管理员账号密码（至少 12 位），然后执行：

```powershell
docker compose up -d --build mysql migrate api worker cad-runner web
docker compose ps
```

访问 <http://localhost:8080>，使用 `.env` 中的管理员账号登录：
1. 进入左侧 **「模型配置」** 配置并测试默认建模供应商；如需启用跨家族二次盲读，再新增 1 个不同家族供应商并设为 **「默认评审」**。
2. 进入 **「工作台」** 批量上传 PDF 或图片图纸，转化完成后即可在分屏中 **「预览 3D / 审核联动」**，或下载离线 `.html` / `.step` / `.md` 验收报告与批量 ZIP。

## 主要接口

所有写操作（`POST` / `PUT` / `PATCH` / `DELETE`）均要求同源会话 Cookie 与 `X-Requested-With: drawing-web`。原 `/api/projects*` 多项目路由已统一下线返回 `410 Gone`。

| 接口 | 权限 | 用途 |
|---|---|---|
| `GET /api/model-profiles` | 全局成员 | 查询已配置模型供应商列表（非管理员隐藏配置导航与密钥/地址） |
| `POST / PUT / DELETE /api/model-profiles` | 仅 `admin` | 新增、编辑、删除全局模型供应商（OpenAI / Anthropic 兼容协议） |
| `POST /api/model-profiles/{pid}/activate` | 仅 `admin` | 切换全局默认建模供应商 |
| `POST /api/model-profiles/{pid}/activate-reviewer` / `DELETE /api/model-profiles/default-reviewer` | 仅 `admin` | 设置或清除全局默认评审供应商 |
| `POST /api/model-profiles/test` | 仅 `admin` | 执行多模态视觉+工具连通性实测探针（可选 `probe_web_search=true` 追加联网能力探测） |
| `POST /api/model-profiles/{pid}/probe-web-search` | 仅 `admin` | 针对指定供应商发出限定白名单域名的轻量联网探针并写入 `web_search_mode` |
| `GET / POST / PATCH /api/admin/users` | 仅 `admin` | 全局成员账号、角色（`admin`/`operator`/`reader`）与范围（`own`/`all`）管理 |
| `GET / PUT /api/admin/settings/concurrency` | 仅 `admin` | 查询与在线调整全局任务并发上限（1～`TASK_CONCURRENCY_LIMIT`，无需重启）及当前运行/排队计数 |
| `GET / PUT /api/admin/settings/external-research` | 仅 `admin` | 查询与配置受控外部资料检索总开关、独立检索模型、域名白名单、搜索/抓取上限、存档抓取开关与缓存天数 |
| `POST /api/batches` & `POST /api/batches/{id}/files` | `operator` / `admin` | 创建批次并批量上传图纸（支持 `workflow=dynamic`、`profile_id`、`reviewer_profile_id`、`user_hint`、`user_notes`、`attachments`、`attachment_notes`、`is_eval`） |
| `GET /api/tasks/{id}/dynamic` | 全局成员（受 `own`/`all` 约束） | 查询转化轨迹、用户描述与附件清单、读图规格版本、双读差异、独立校验 5 态表与建模源码 |
| `PUT /api/tasks/{id}/dynamic/notes` | `operator` / `admin` | 更新任务补充描述（运行中返回 `409`，下次运行生效） |
| `GET / POST / DELETE /api/tasks/{id}/attachments*` & `GET .../content` | 读：全局成员 / 写：`operator`、`admin` | 查询、新增、删除与预览任务补充附件（最多 5 个、单文件 ≤32 MiB，运行中写操作返回 `409`） |
| `POST /api/tasks/{id}/dynamic/confirm` / `rerun` | `operator` / `admin` | 人工确认冲突升版 `v2` 续跑（写纠正日志），或切换建模/评审模型、更新目标型号/描述重新生成（支持 `?bypass_library=1` 绕过正式库 L1 复用、`?refresh_external=1` 跳过外部资料缓存重查） |
| `GET /api/tasks/{id}/library/preview` & `POST /api/tasks/{id}/library` | 读：全局成员 / 写：`operator`、`admin` | 正式库入库预检（返回版次/系列键建议与未核对提示）与审核纳入正式库（支持替换旧条目） |
| `GET /api/library` & `GET /api/library/{id}` & `POST /api/library/{id}/revoke` & `GET /api/library/export` | 读：全局成员 / 写：`operator`、`admin` | 正式库列表检索、条目详情与引用任务追溯、填写原因撤回与自动回归集导出 |
| `GET / POST / DELETE /api/admin/library/series-rules` | 仅 `admin` | 维护正式库系列键正则归属规则（用于 L3 同系列参考） |
| `GET /api/versions` & `GET /api/versions/{id}/drawing` | 全局成员（受 `own`/`all` 约束） | 查询成品库与分屏审核所需的原图页、`part_manifest`、`independent_verification` 与双读元数据 |
| `GET /api/artifacts/{id}-html/preview` | 全局成员（受 `own`/`all` 约束） | 安全沙箱预览离线单文件 3D HTML（支持 `cad3d:` 被动联动协议） |
| `GET /api/artifacts/{id}/download` & `POST /api/zip` | 全局成员（受 `own`/`all` 约束） | 下载离线 HTML / STEP / 验收报告或批量打包 ZIP |

## 自动化测试

```powershell
# 1. 宿主机 CAD / 评测 / 读图 / 正式库单测（需本地 CadQuery 环境）
$env:PYTHONPATH = "backend"
python -m pytest --noconftest --basetemp=output/tmp-pytest `
  backend/tests/test_cad_runner_unit.py `
  backend/tests/test_internal_audit_unit.py `
  backend/tests/test_independent_verify_unit.py `
  backend/tests/test_agent_runner_unit.py `
  backend/tests/test_eval_score_unit.py `
  backend/tests/test_reading_spec_and_review_unit.py `
  backend/tests/test_supplements_unit.py `
  backend/tests/test_library_unit.py `
  backend/tests/test_library_export_cli_unit.py `
  backend/tests/test_external_research_unit.py -v

# 2. 容器后端全量集成测试
$env:M12_PDF_PATH = "D:/desktop/测试文件.pdf"
docker compose -f compose.yaml -f compose.test.yaml run --rm tests `
  python -m pytest -v -p no:cacheprovider `
  --ignore=tests/test_cad_runner_unit.py `
  --ignore=tests/test_eval_score_unit.py `
  --ignore=tests/test_internal_audit_unit.py `
  --ignore=tests/test_independent_verify_unit.py `
  --ignore=tests/test_library_export_cli_unit.py

# 3. 前端类型检查与生产构建
npm --prefix frontend run build
```
