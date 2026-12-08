# 平台架构、本轮升级汇总与开发交接指南

- **更新日期**：2026-12-06
- **基准代码**：`dev` / `origin/dev` 已涵盖核心闭环（前置 0 + 第 1、2A、3、6 步）、「减少不必要的人工确认」（`fb940b7`）以及「逐文件描述与补充附件」（迁移 `015_task_supplements`）
- **定位**：面向后续开发者与 AI 代理的**唯一现行真相入口**，汇总当前系统架构、核心模块地图、不可违背的领域契约、测试/评测命令与下一阶段扩展入口。历史各阶段详细提案见 `docs/superpowers/plans/`，历次 20 图实测数据演进见 [2d-to-3d-accuracy-roadmap.md](2d-to-3d-accuracy-roadmap.md)。

---

## 1. 本轮升级成果总览（`3b3cd1c → d002a63`）

本轮围绕「提升 2D 图纸转 3D 准确性与可审性」落地了完整核心闭环（**交付物仍严格限定为离线单文件 3D HTML、STEP 与验收报告，FCStd 不纳入任何范围**）：

| 阶段 | 交付内容 | 所在提交 | 数据库迁移 | 核心量化结果 / 验收 |
|---|---|---|---|---|
| **前置 0 步** | 取消多项目，合并为单一全局工作区；统一全局三角色（`admin` / `operator` / `reader` + `own`/`all`）；评测批次以 `is_eval=TRUE` 标记并默认隐藏 | `f61914b` | `012_single_workspace` | 多项目路由返回 `410 Gone`；Edge 4 场景全通过 |
| **第 1 步** | 20 张去重冻结测试集、跨家族盲读核对（`deepseek-flash` vs `gpt-6.2-astra`）、5 类负例回归与评分基线 | `f61914b` | 无 | 5 类注入故障 100% 判 `fail`；有效核对占比 87.2% |
| **第 2A 步** | 通用几何内部自查（悬空实体、插针-导体脱芯、严重互穿）并接入 `/build` 阻塞门禁 | `f61914b` | 无 | 图纸未示项（内部结构）`25% → 80%` |
| **第 3A 步** | 语义 `part_id` + `PART_MANIFEST` 零件身份与实体数强校验契约 | `f61914b` | 无 | `part_manifest` 20/20 合规；`score.py` 支持精确 ID 匹配 |
| **第 3B 步** | 产品内评审模型配置（`is_default_reviewer`）与按次不同源三级拦截（前端 / API 422 / Worker） | `f61914b` | `013_reviewer_model` | 同家族不同档位严格拦截；非管理员隐藏模型配置 |
| **第 3C 步** | 矢量 PDF 坐标校准、读写分离（冻结 `reading_spec`）、零泄漏二次盲读、平台独立 STEP 5 态校验，收敛并默认启用 `READING_PIPELINE_MODE=gate` | `f61914b` + `51f4a2b` | `014_reading_spec_verify` | 20 图 `gate` 实测：盲审用例一致 `19/20 (95%)`、尺寸项 `71/71 (100%)`、缺项假分歧 `0/20`、已发布 17 件独立 STEP 校验 `66/66 (100%)`（`verified_fail=0`、`unmatched=0`），总输入 Token 降 12.1% |
| **第 6 步** | 审核页面尺寸、原图跨页 `bbox` 定位、3D 零件精确高亮、「外观 / 内部视图」一键切换与四类出处徽章 | `d002a63` | 无（保持 `014`） | 宿主机 `65 passed`、容器 `120 passed, 10 skipped`、前端构建 `0`、Edge 6 场景（含本地 `file://` 离线 HTML）全通过 |

---

## 2. 现行系统架构与端到端管线

```mermaid
flowchart LR
  UP["1. 上传图纸\nPOST /api/batches/{id}/files\n可选建模模型 + 不同源评审模型"] --> PREP["2. 预处理\ndrawing_input.py\npdftotext 矢量坐标 + 旋转校准渲染"]
  PREP --> READ["3. 阶段1 · 读图冻结\nagent_runner.py + reading_spec.py\n输出 reading-spec-v1 (自洽校验+坐标校准)"]
  READ --> REV["4. 阶段2 · 跨家族零泄漏盲读\nreading_review.py\n红框裁切 + 缺项补全重试"]
  REV -->|分歧或自洽冲突| CONF["人工确认\nneeds_confirmation\n用户答复升版 reading_spec v2"]
  CONF --> BUILD
  REV -->|双读一致 / 未配评审| BUILD["5. 阶段3 · 建模执行\n只读消费冻结规格\n输出含 PART_MANIFEST 的 CadQuery 脚本"]
  BUILD --> VERIFY["6. 阶段4 · 独立验收 (cad-runner)\nSTEP 回读 + 3A 零件清单\n+ 2A 内部自查 + 3C 独立 5 态测量"]
  VERIFY -->|阻塞失败 + 证据| BUILD
  VERIFY -->|全部通过| PUB["7. 发布交付物\n离线 HTML + STEP + 溯源验收报告"]
  PUB --> LINK["8. 审核页 2D↔3D 联动\nDrawingViewer bbox 定位\n+ viewer.html cad3d: 协议高亮/内外视图"]
```

---

## 3. 核心模块地图（改功能先看这里）

### 3.1 后端（`backend/app/` 与 `backend/migrations/versions/`）

| 文件 | 核心职责 |
|---|---|
| `backend/app/main.py` | FastAPI 入口、健康检查 `/api/health`、登录/会话 `/api/login` `/api/me`、全局批次/任务路由（`/api/batches*`、`/api/tasks*`）；旧 `/api/projects/{id}/batches` 返回 `410 Gone` |
| `backend/app/auth.py` & `admin_routes.py` | 全局三角色鉴权（`admin` / `operator` / `reader`）、`view_scope`（`own` / `all`）、`require_workspace_access` / `require_owner_if_own`、用户管理 `/api/admin/users*`、任务并发设置 `/api/admin/settings/concurrency`、强制首次改密 `/api/me/password` |
| `backend/app/model_family.py` | 模型家族归一化检测（`detect_model_family`）与跨家族断言（`assert_cross_family`），后端与评测共用同一口径 |
| `backend/app/model_config.py` | 全局模型供应商 CRUD `/api/model-profiles*`、默认建模激活、默认评审激活（`activate-reviewer` / `DELETE /default-reviewer`）、密钥对称加密与连通性探针 |
| `backend/app/drawing_input.py` | `pdftotext -bbox-layout -cropbox -r 72` 矢量文字与坐标提取（兼容 `/Rotate 90/270`）、页类型判定（`vector` / `raster_or_outlined`）、`calibrate_bbox()` 矢量校准、红框裁切与补充附件渲染 `prepare_attachments()`（PDF 前 4 页、坏件跳过） |
| `backend/app/supplements.py` | 逐文件描述与补充附件校验、规范化与序列化（PDF/PNG/JPG/WEBP、≤5 个、≤32 MiB/个），供上传入口、详情 CRUD 与 Worker 共用 |
| `backend/app/reading_spec.py` | `reading-spec-v1` 校验、公差规范化、`_OF_WHOLE_ALIASES` 归一、4 类自洽校验、`user_supplied` 出处与 `ref` 校验（跳过主图矢量校准）、不可变人工确认升版 `apply_user_confirmation_to_reading_spec()` 与快捷按钮解析 `parse_confirmation_updates()` |
| `backend/app/reading_review.py` | 零泄漏盲读提示词构造 + `find_leaked_tokens()` 防泄露守卫（`user_supplied` 项与补充资料永不进入盲读）、用户指定料号 `user_specified` 与通配系列料号不等长受控匹配（`1..n+2`）、大小写/字典兼容 `_extract_review_items_map()`、缺项 1 次零泄漏补全重试与 `review-diff-v1` 比对 |
| `backend/app/agent_runner.py` | 三阶段编排（`READING_PIPELINE_MODE` 默认 `gate`，支持 `shadow` / `legacy`）、读图多规格自动选型（`variant_selection`）、补充资料注入读图与建模上下文（优先级：用户描述 > 主图纸标注 > 补充附件 > 常识推断）、每任务最多 1 次人工确认预算与幻觉调用防御、共用词表 `STANDARD_PART_ID_VOCABULARY`、冻结规格/答复历史注入建模上下文与溯源验收报告生成（含「用户补充资料」及未参与盲读清单） |
| `backend/app/dynamic_work.py` & `dynamic_routes.py` | Worker 消费、附件预处理并入 `manifest["images"]`（`att-*`）、三阶段状态持久化（`reading_sha`/`reading_version`/`review_diff_sha`）、描述与附件 CRUD 接口（`/dynamic/notes`、`/attachments*`）、人工确认续跑 `/confirm` 与重跑 `/rerun`（重跑清空旧读图字段并重置确认预算） |
| `backend/app/m2_versions.py` | 成品版本列表/详情 `/api/versions*`、审核分屏图纸（含 `att-*` 附件页分类）与校验元数据 `/api/versions/{id}/drawing`、HTML 预览 `/api/artifacts/{id}-html/preview`、单件下载与全局 ZIP `/api/zip`（附件不进入交付包） |
| `backend/app/task_deletion.py` | 删任务/删版本内容寻址垃圾回收（已纳入 `reading_sha`、`review_diff_sha`、`dynamic_attachment.sha` 与 `library_entry` 引用计数检查；已入正式库任务/版本删除返回 `409`） |
| `backend/app/library.py` & `library_routes.py` | 阶段 A 经审核正式库：入库校验（排除 5 张盲测保留集与通配料号）、系列键推导、L1 精确零调用复用 / L2 同料号旧脚本与差异清单 / L3 同系列仅推断部件参考（`basis="library:N"`）、纠正日志（`reading_correction_log`）与自动回归集导出 |
| `backend/migrations/versions/011`～`017` | `011_user_and_project_permissions` → `012_single_workspace` → `013_reviewer_model` → `014_reading_spec_verify` → `015_task_supplements` → `016_worker_concurrency` → `017_approved_library`（新增 `library_entry`、`library_series_rule`、`reading_correction_log` 与 `dynamic_run` 复用列） |
| `backend/app/worker.py` & `queue.py` & `db.py` | 两级任务并发模型：环境变量 `TASK_CONCURRENCY_LIMIT`（1–16，本地默认 4、GCP 默认 3）决定 Worker `ThreadPoolExecutor` 大小、SQLAlchemy 连接池（`pool_size=2×limit+2, max_overflow=5`）与界面可调硬上限；数据库单行表 `platform_setting.max_concurrent_tasks` 为全局软上限，在 `claim()` 事务开头以 `FOR UPDATE` 锁定并按 `state='running' AND lease_until>UTC_TIMESTAMP(6)` 计数，等待人工确认（`waiting`）与排队（`ready`）不占名额，保持先来先到（`ORDER BY ready_at, id`）；SIGTERM 后按 `WORKER_DRAIN_SECONDS`（默认 60s）优雅排空 |

### 3.2 无网隔离 CAD 执行器（`cad_runner/`）

| 文件 | 核心职责 |
|---|---|
| `cad_runner/server.py` & `sandbox.py` | 无外网沙箱 HTTP 服务（`/health`、`/build`、`/audit`），以模块级 `BoundedSemaphore(CAD_MAX_JOBS)`（默认 2）限制并发建模/审计作业并支持 `CAD_QUEUE_WAIT_SECONDS`（默认 180s）排队超时返回繁忙提示（`/health` 免限流），透传 `reading_spec`、`independent_verify_mode` 与 `require_part_manifest` |
| `cad_runner/scripts/part_contract.py` | `PART_MANIFEST` 规范化与强校验（13 个规范 `role`、小写蛇形 `part_id`、`expected_solids` 核验） |
| `cad_runner/scripts/internal_audit.py` | 阶段 2A 通用几何内部自查（孤立悬空实体、插针-导体脱芯检测、严重穿插检测） |
| `cad_runner/scripts/independent_verify.py` | 阶段 3C 平台派生独立 STEP 5 态校验（`extent`、`single_solid_extent`、`count`、`pitch`、`exists`、`touch`、`manual`、`not_applicable`；对 `drawing` / `user_confirmed` / `user_supplied` 均执行实测并透传 `ref`） |
| `cad_runner/scripts/harness_view.py` | 线束省略视图生成；按 `z ∈ [0, span]` 截段计算真实主缆半径并结合 `part_manifest` 角色精确拦截端头假贴片 |
| `cad_runner/scripts/build_cad.py` | STEP 导出与回读、2A/3A/3C 门禁串联、离线 HTML 生成（向 `data.parts` 写入 `stepPart` 与 `partRole`）与 `refresh_html` |
| `cad_runner/assets/viewer.html` | 离线单文件 Three.js 查看器：无条件 `meshes` 索引、CSP `default-src 'none'` 零外网，被动 `cad3d:` `postMessage` 联动桥（`ping`/`highlight`/`internalView`/`reset`） |

### 3.3 前端审核与工作台（`frontend/src/`）

| 文件 | 核心职责 |
|---|---|
| `frontend/src/reviewLinkage.ts` | 审核联动单一逻辑源：五类出处徽章（`图纸事实`/`已审核规则`/`人工确认`/`用户资料`/`模型推断`）、`parseAttachmentRef()`、严格不猜测 `resolveItemPartIds()`、`normalizeBbox()`、`formatExpectedWithTol()` |
| `frontend/src/DrawingViewer.tsx` | 原图与附件查看器：平移/缩放/90° 旋转、像素锁定 `.dv-stage-layer` `bbox` 叠层（实线钴蓝「矢量精准」/ 虚线琥珀「视觉估测」）、附件页（`att-*`）无框展示与跨页居中缩放 |
| `frontend/src/PreviewModal.tsx` | 分屏 2D↔3D 审核弹窗：保留 `iframe sandbox="allow-scripts"` 与 `event.source` 鉴权、`cad3d:ping` 握手与旧 HTML 降级、外观/内部视图切换、5 态可点选审核抽屉、`user_supplied` 附件切换/无原图提示与「无可靠零件对应」显式提示 |
| `frontend/src/DynamicDetail.tsx` | 任务详情页：确认框、「补充资料」卡片（描述编辑、附件增删预览、保存并重跑、运行中禁用、`reader` 只读）、双读徽标、冲突对照表、5 态独立校验表每行提供「定位原图」与「3D 联动」直达入口 |
| `frontend/src/LibraryPanel.tsx` | 正式库页面（搜索/筛选/撤回/查看引用任务）、入库弹窗（显示未核对项与未确认分歧提示）、复用标识徽章与管理员「系列规则」配置卡片 |
| `frontend/src/ModelConfigPanel.tsx`、`SystemConfigPanel.tsx`、`ConcurrencySettings.tsx` & `AccessControlPanel.tsx` | 全局模型供应商与默认评审配置、独立「系统配置」页（承载任务并发在线调节与正式库系列规则卡片，仅 `admin` 可见）、全局成员三角色与范围管理 |
| `frontend/src/Workbench.tsx`、`Versions.tsx`、`main.tsx` | 单一全局工作台、逐文件草稿上传面板（目标型号 / 描述 / 最多 5 个补充附件 + 统一描述批量填入）、评测记录默认隐藏开关与「评测」徽标、成品库与全局预览状态透传 |

### 3.4 离线评测套件（`eval/`）

| 文件 | 核心职责 |
|---|---|
| `eval/run.py` | 采集历史任务（`existing`）、批量重跑转换（`convert`，支持 `--cases-dir`、`--profile`、`--reviewer-profile`、`--compare`、`--strict-cross-family`、`--strict-part-ids`）与正式库自动回归集导出（`library-export --out`） |
| `eval/score.py` | 只读交付 STEP 独立打分（支持 `part_ids` 精确命中优先 + 关键词兼容回退；`disputed`/`unmatched`/`manual` 不计通过率分母） |
| `eval/crosscheck.py` | 跨家族盲读核对标准答案草稿（脱敏 + 红框裁切 + 同源检测） |
| `eval/audit_internal.py` & `make_negatives.py` | 2A 几何自查离线批跑与 5 类注入故障负例回归 |

---

## 4. 不可违背的工程契约与红线（后续开发必读）

1. **禁止恢复已下线行为**：多项目路由（`/api/projects*`）保持 `410 Gone`；FCStd 永不进入产物、验收或发布；严禁恢复写死模板作为通用建模前提。
2. **权限隔离红线**：非管理员（`operator` / `reader`）绝不可看到模型供应商导航、配置页或上传/重跑模型下拉框；只读 `reader` 可完整使用审核联动，但零写入口。
3. **运行模式与快速回退**：默认 `READING_PIPELINE_MODE=gate`（定义于 [compose.yaml](../compose.yaml#L15) 与 [agent_runner.py](../backend/app/agent_runner.py#L17)）；仅需在 `.env` 设 `READING_PIPELINE_MODE=shadow` 并重启 `api`/`worker` 即可零代码退回旁路观测。
4. **统计与联动诚实原则**：
   - `manual_required`、`unmatched`、`not_applicable` 严禁计入自动通过率分母；
   - 未配置评审模型时验收报告与界面必须明确标注「未执行二次盲读」，不得冒充双读一致；
   - 审核联动找不到精确 `part_id` 时清空 3D 高亮并显示「无可靠零件对应」，绝不模糊猜测高亮零件。
5. **离线安全与浏览器验证**：
   - 离线 3D HTML 必须保持 `default-src 'none'` 与零外网请求，双击本地 `file://` 无报错；
   - `PreviewModal` iframe 必须维持 `sandbox="allow-scripts"`（不放宽 `allow-same-origin`），通过 `event.source` + `cad3d:` 前缀鉴权；
   - 所有浏览器自动化与人工验证统一使用 **Microsoft Edge**（Playwright 显式指定 `channel="msedge"`）。
6. **保密与运维边界**：线上演示环境连接与运维命令以本机忽略文件 `docs/gcp-server.local.md` 为准，**严禁**将其内容、服务器 IP、用户名或任何凭据写入受 Git 跟踪的文档或代码。
7. **每任务最多 1 次人工确认**：覆盖读图提问、评审分歧门禁与建模提问三个入口总和；预算用尽后未确认分歧须在报告和界面中如实标注；重跑重置预算。
8. **用户补充资料与五类出处契约**：
   - 出处徽章固定为五类：`图纸事实`（`drawing`）、`已审核规则`（`rule`）、`人工确认`（`user_confirmed`）、`用户资料`（`user_supplied`）、`模型推断`（`inferred`）；
   - 信息冲突优先级严格为：**用户描述中明确给出的值 > 主图纸标注 > 附件中读出的信息 > 常识推断**；
   - **用户资料不参与盲读，必须单独标注**：`user_notes` 与补充附件仅注入建模模型的读图与建模阶段，绝不传给跨家族评审模型；`user_supplied` 条目不进入 `select_key_review_items`，且验收报告必须单列「用户补充资料」与「以下 N 项来自用户资料，未参与盲读」；
   - **附件不进入交付包**：离线 3D HTML、STEP 与批量 ZIP 不包含用户补充附件，交付物范围不变。

---

## 5. 本地开发、回归测试与评测速查

```powershell
# 1. 启动/重建本地全栈（默认 READING_PIPELINE_MODE=gate）
docker compose up -d --build mysql migrate api worker cad-runner web

# 2. 宿主机 CAD / 评测 / 读图 / 补充资料单测（当前 92 passed）
$env:PYTHONPATH = "backend"
python -m pytest --noconftest --basetemp=output/tmp-pytest `
  backend/tests/test_cad_runner_unit.py `
  backend/tests/test_internal_audit_unit.py `
  backend/tests/test_independent_verify_unit.py `
  backend/tests/test_agent_runner_unit.py `
  backend/tests/test_eval_score_unit.py `
  backend/tests/test_reading_spec_and_review_unit.py `
  backend/tests/test_supplements_unit.py -v

# 3. 容器后端全量集成测试（当前 156 passed, 11 skipped）
$env:M12_PDF_PATH = "D:/desktop/测试文件.pdf"
docker compose -f compose.yaml -f compose.test.yaml run --rm tests `
  python -m pytest -v -p no:cacheprovider `
  --ignore=tests/test_cad_runner_unit.py `
  --ignore=tests/test_eval_score_unit.py `
  --ignore=tests/test_internal_audit_unit.py `
  --ignore=tests/test_independent_verify_unit.py

# 4. 前端类型检查与生产构建
npm --prefix frontend run build

# 5. 20 图跨家族全流程评测（需本机 eval/cases 与 eval/drawings）
python -u eval/run.py convert --profile 5 --reviewer-profile 3 `
  --compare output/eval/20261204-220351-convert/results.json `
  --strict-cross-family
```

---

## 6. 后续开发路线与启动前提（待办积压）

当前核心闭环（前置 0 + 第 1、2A、3、6 步）已全部交付上线，后续按业务反馈按需开启以下扩展项（每项开工前须按 `AGENTS.md` 另提阶段提案并获授权）：

1. **路线第 5 步 · 常见高频系列参数化生成器**（详见 [总方案 §5](superpowers/plans/2026-12-02-accuracy-roadmap-implementation.md#L404-L435)）
   - **启动前提**：选定 1 个实际最高频系列，收集 3–5 份带完整订购编码表的正式图纸（严禁使用 5 张盲测保留集 `b040108m0`、`m08axx-01-010`、`e200916071b`、`wlu3f0-181xxx190`、`0119-0570-001` 参与提炼）。
   - **架构约定**：生成器输出标准 CadQuery 作业脚本（含 `PART_MANIFEST`），复用同一套 2A + 3C 独立验收与离线 HTML 管道，非法或非标型号安全回退动态建模。
2. **路线第 4 步 · 经审核工程规则库与修正闭环**（详见 [总方案 §7](superpowers/plans/2026-12-02-accuracy-roadmap-implementation.md#L474-L494)）
   - **启动前提**：线上积累足够真实审核纠正样本（累计 ≥50 审核任务，或同系列同问题 ≥3 次一致人工纠正）；撤回规则不影响历史交付。
3. **可选支线优化**：
   - **路线第 2B 步（正交投影定性比对试验）**：离线将模型正交视图与原图拼图交给不同源评审模型做方向/外观缺漏只读提示，不接门禁。
   - **复杂分支线束省略保护细化**：针对 `wl-b03-y50` 实测发现，可在 `harness_view.py` 中将跨省略区复合件的保护判定细化至单实体维度（或提示模型按端部分组命名），并评估复杂线束部件数上限。
