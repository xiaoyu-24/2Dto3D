# 平台架构、本轮升级汇总与开发交接指南

- **更新日期**：2026-12-14
- **基准代码**：`dev` 已集成核心闭环（前置 0 + 第 1、2A、3、6 步）、「减少不必要的人工确认」（`fb940b7`）、「逐文件描述与补充附件」（迁移 `015_task_supplements`）、「任务并发设置」（迁移 `016_worker_concurrency`）、**阶段 A 经审核正式库**（迁移 `017_approved_library`）、**阶段 B/B2 审核减负与新增自动测量**（默认 `NEW_MEASURES_MODE=shadow`）、**准确性后续三轮收敛**，以及 **阶段 C 受控外部资料检索**（迁移 `018_external_research`，默认关闭，基于模型供应商自带联网搜索与第六类出处 `external`）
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
| `backend/app/auth.py` & `admin_routes.py` | 全局三角色鉴权（`admin` / `operator` / `reader`）、`view_scope`（`own` / `all`）、`require_workspace_access` / `require_owner_if_own`、用户管理 `/api/admin/users*`、任务并发设置 `/api/admin/settings/concurrency`、外部资料检索配置 `/api/admin/settings/external-research`、强制首次改密 `/api/me/password` |
| `backend/app/model_family.py` | 模型家族归一化检测（`detect_model_family`）与跨家族断言（`assert_cross_family`），后端与评测共用同一口径 |
| `backend/app/model_config.py` & `deepseek_client.py` | 全局模型供应商 CRUD `/api/model-profiles*`、默认建模与默认评审激活、密钥对称加密、连通性探针与联网能力探针 `/api/model-profiles/{id}/probe-web-search`，以及 `DeepSeekClient.research()` 4 种供应商原生联网适配器（`anthropic_server_tool` / `openai_responses` / `qwen_enable_search` / `openrouter_web`）+ `none` 降级 |
| `backend/app/external_research.py` | 阶段 C 受控外部资料检索编排：5 条件平台触发门槛、外发数据红线净化（仅发料号/厂家/品名/缺口，严禁发图/标题栏/客户/附件）、三道平台核验（出处真实+白名单域名、料号匹配、与图纸一致且纯图片禁数值）、防 SSRF 存档抓取（仅 HTTPS、DNS 公网校验、禁自动重定向逐跳复验≤3 跳、≤10 MiB、仅 PDF/HTML，存档不进交付包）、180 天缓存、不可变规格升版（`vN+ext` / `revision_reason="external_research"`）与防提示词注入上下文块 |
| `backend/app/drawing_input.py` | `pdftotext -bbox-layout -cropbox -r 72` 矢量文字与坐标提取（兼容 `/Rotate 90/270`）、页类型判定（`vector` / `raster_or_outlined`）、`calibrate_bbox()` 矢量校准、红框裁切与补充附件渲染 `prepare_attachments()`（PDF 前 4 页、坏件跳过） |
| `backend/app/supplements.py` | 逐文件描述与补充附件校验、规范化与序列化（PDF/PNG/JPG/WEBP、≤5 个、≤32 MiB/个），供上传入口、详情 CRUD 与 Worker 共用 |
| `backend/app/reading_spec.py` | `reading-spec-v1` 校验、公差规范化、`_OF_WHOLE_ALIASES` 归一、4 类自洽校验、六类出处（含 `user_supplied` 与 `external` + `ext_ref`，均跳过主图矢量校准）、可选顶层 `manufacturer` 与 `knowledge_gaps` 校验、正式库推断依据 `basis="library:<id>"` 校验（仅限 `source=inferred`）、自动测量参数校验（原有 6 类 + B/B2 新增 6 类）、人工项分类 `manual_category` 及保守实体护栏关键词兜底、不可变人工确认升版 `apply_user_confirmation_to_reading_spec()` 与快捷按钮解析 `parse_confirmation_updates()` |
| `backend/app/reading_review.py` | 零泄漏盲读提示词构造 + `find_leaked_tokens()` 防泄露守卫（`user_supplied` 与 `external` 项及补充资料永不进入盲读，`PROVENANCE_RE` 覆盖 `external`）、用户指定料号 `user_specified` 与通配系列料号不等长受控匹配（`1..n+2`）、大小写/字典兼容 `_extract_review_items_map()`、缺项 1 次零泄漏补全重试与 `review-diff-v1` 比对 |
| `backend/app/agent_runner.py` | 三阶段编排（`READING_PIPELINE_MODE` 默认 `gate`，支持 `shadow` / `legacy`）、读图多规格自动选型（`variant_selection`）、补充资料与正式库 L2/L3 及外部资料（阶段 2.5）上下文注入（六级出处优先级：用户描述 > 主图纸标注 > 补充附件 > 外部资料 > 正式库参考 > 常识推断）、每任务最多 1 次人工确认预算与幻觉调用防御、共用词表 `STANDARD_PART_ID_VOCABULARY`、读图 schema 支持 `manufacturer` / `knowledge_gaps` / 全部自动测量与 `manual_category`、冻结规格/答复历史注入建模上下文与溯源验收报告生成（含正式库复用横幅/变化清单、「用户补充资料」、独立「外部资料」章节并注明未参与盲读、人工项分组统计且保持 `manual_required` 计数与分母不变） |
| `backend/app/dynamic_work.py` & `dynamic_routes.py` | Worker 消费、接入正式库 L1/L2/L3、阶段 2.5 受控外部资料检索（`usage.phases.research`、缓存命中、关键冲突确认预算联动与 `none` 降级）、附件预处理并入 `manifest["images"]`（`att-*`）、三阶段状态持久化（`reading_sha`/`reading_version`/`review_diff_sha`/`external_research_sha`/`refresh_external`/`library_mode`/`library_refs_json`）、描述与附件 CRUD 接口、人工确认续跑 `/confirm` 与重跑 `/rerun`（支持 `?bypass_library=1` 与 `?refresh_external=1`） |
| `backend/app/m2_versions.py` | 成品版本列表/详情 `/api/versions*`、审核分屏图纸（含 `att-*` 附件页分类）、外部资料引用摘要与校验元数据 `/api/versions/{id}/drawing`、HTML 预览 `/api/artifacts/{id}-html/preview`、单件下载与全局 ZIP `/api/zip`（附件与外部存档抓取文件均不进入交付包） |
| `backend/app/task_deletion.py` | 删任务/删版本内容寻址垃圾回收（已纳入 `reading_sha`、`review_diff_sha`、`external_research_sha`、`external_evidence_cache.snapshot_sha`、`external_archive_blob.blob_sha`、`dynamic_attachment.sha` 与 `library_entry` 引用计数检查；已入正式库任务/版本删除返回 `409`） |
| `backend/app/library.py` & `library_routes.py` | 阶段 A 经审核正式库：入库校验（排除 5 张盲测保留集与通配料号）、系列键推导、L1 精确零调用复用 / L2 同料号旧脚本与差异清单（含语义改名识别与单实体部件 `of` 在 `*`/整体别名/唯一 `part_id` 间互换等价去噪，多实体装配不归一）/ L3 同系列仅推断部件参考（`basis="library:N"`）、纠正日志（`reading_correction_log`）与自动回归集导出 |
| `backend/migrations/versions/011`～`018` | `011_user_and_project_permissions` → `012_single_workspace` → `013_reviewer_model` → `014_reading_spec_verify` → `015_task_supplements` → `016_worker_concurrency` → `017_approved_library` → `018_external_research`（新增 `project_model_profile.web_search_mode/web_search_probed_at`、`platform_setting` 外部检索列、`external_evidence_cache`、`external_archive_blob`、`dynamic_run.external_research_sha/refresh_external`） |
| `backend/app/worker.py` & `queue.py` & `db.py` | 两级任务并发模型：环境变量 `TASK_CONCURRENCY_LIMIT`（1–16，本地默认 4、GCP 默认 3）决定 Worker `ThreadPoolExecutor` 大小、SQLAlchemy 连接池（`pool_size=2×limit+2, max_overflow=5`）与界面可调硬上限；数据库单行表 `platform_setting.max_concurrent_tasks` 为全局软上限，在 `claim()` 事务开头以 `FOR UPDATE` 锁定并按 `state='running' AND lease_until>UTC_TIMESTAMP(6)` 计数，等待人工确认（`waiting`）与排队（`ready`）不占名额，保持先来先到（`ORDER BY ready_at, id`）；SIGTERM 后按 `WORKER_DRAIN_SECONDS`（默认 60s）优雅排空 |

#### 成品逐项复核（迁移 `019_version_item_review`）

`backend/app/item_reviews.py` 管理独立表 `version_item_review`。`(version_id, item_id)` 精确定位当前决定，`reviewed_by` 和 UTC `reviewed_at` 由服务端填写。重跑发布与 L1 复用会更新同一条 `m2_version`，所以读取和写入均校验由任务、版本、几何修订、发布时间、几何与校验摘要派生的 `revision_token`。新修订从待判断开始，旧决定不会自动套用。删除版本时外键级联清理。

| 接口 | 约定 |
|---|---|
| `GET /api/versions/{version_id}/drawing` | 返回 `revision_token`、按检查项编号索引的 `item_reviews` 以及 `item_review_summary`。原始 `validation.independent_verification` 单独返回。 |
| `PUT /api/versions/{version_id}/item-reviews/{item_id}` | 查询参数 `revision_token` 必填。正文含 `decision`（`confirmed` 或 `flagged`）和可选的 `note`（最多 4000 字）。 |
| `DELETE /api/versions/{version_id}/item-reviews/{item_id}` | 查询参数同 PUT。撤销后返回 `review: null`，可重复撤销。两种写操作都返回最新 `item_review_summary`。 |
| `GET /api/versions`、`GET /api/tasks/{task_id}/library/preview` | 共用 `item_review_summary`。入库预览的 `manual_required_count` 始终取原始人工总数，`unconfirmed_conflict_count` 仍按读图分歧计算。 |

分屏写入会同时传查询参数 `expected_reviewed_at`，首次决定传空串，后续用原值（含微秒）。服务端锁定版本后检查修订和决定时间，过期返回 409。`admin`、`operator` 按工作区及 `own` / `all` 范围写入，`reader` 只读。任务详情也返回同修订的 `item_reviews`。

`pending` 包括尚无决定的 `manual_required`、`verified_fail`、`unmatched`，含观测异常及默认折叠人工组。`confirmed` 与 `flagged` 分别汇总已人工确认和已标问题项，其他检查项也可标问题。人工子集的 `manual_pending + manual_confirmed + manual_flagged` 等于原始人工总数，未确认数为 `manual_pending + manual_flagged`。逐项复核独立于读图提问预算、自动校验分母和正式库准入条件。

### 3.2 无网隔离 CAD 执行器（`cad_runner/`）

| 文件 | 核心职责 |
|---|---|
| `cad_runner/server.py` & `sandbox.py` | 无外网沙箱 HTTP 服务（`/health`、`/build`、`/audit`），以模块级 `BoundedSemaphore(CAD_MAX_JOBS)`（默认 2）限制并发建模/审计作业并支持 `CAD_QUEUE_WAIT_SECONDS`（默认 180s）排队超时返回繁忙提示（`/health` 免限流），透传 `reading_spec`、`independent_verify_mode`、`new_measures_mode`（默认 `shadow`）与 `require_part_manifest` |
| `cad_runner/scripts/part_contract.py` | `PART_MANIFEST` 规范化与强校验（13 个规范 `role`、小写蛇形 `part_id`、`expected_solids` 核验） |
| `cad_runner/scripts/internal_audit.py` | 阶段 2A 通用几何内部自查（孤立悬空实体、插针-导体脱芯检测、严重穿插检测） |
| `cad_runner/scripts/independent_verify.py` | 阶段 3C、阶段 B/B2 与阶段 C 平台派生独立 STEP 5 态校验：原有 6 类 + B/B2 新增 6 类自动测量（受 `NEW_MEASURES_MODE` 控制）；对 `drawing`/`user_confirmed`/`user_supplied` 均执行实测并按门禁阻断；对 `external` 项照常实测并输出 `ext_ref` 与 `non_blocking_external=True`，但初期一律不阻塞发布、不写入 `blocking_details` |
| `cad_runner/scripts/harness_view.py` | 线束省略视图生成；按 `z ∈ [0, span]` 截段计算真实主缆半径并结合 `part_manifest` 角色精确拦截端头假贴片 |
| `cad_runner/scripts/build_cad.py` | STEP 导出与回读、2A/3A/3C 门禁串联、离线 HTML 生成（向 `data.parts` 写入 `stepPart` 与 `partRole`）与 `refresh_html` |
| `cad_runner/assets/viewer.html` | 离线单文件 Three.js 查看器：无条件 `meshes` 索引、CSP `default-src 'none'` 零外网，被动 `cad3d:` `postMessage` 联动桥（`ping`/`highlight`/`internalView`/`reset`） |

### 3.3 前端审核与工作台（`frontend/src/`）

| 文件 | 核心职责 |
|---|---|
| `frontend/src/reviewLinkage.ts` | 审核联动单一逻辑源：六类出处徽章（`图纸事实`/`已审核规则`/`人工确认`/`用户资料`/`外部资料`/`模型推断`）、`parseAttachmentRef()`、严格不猜测 `resolveItemPartIds()`（`external` 项严格返回 `none`，不猜测 3D 高亮）、`normalizeBbox()`、`formatExpectedWithTol()`、人工项分组归类 `resolveManualCategory()` / `partitionReviewItems()` 与「只看需要我判断的」判定 `needsHumanJudgment()` |
| `frontend/src/ManualItemGroups.tsx` | 阶段 B/C 独立校验分组与筛选组件（`DetailVerifyItemsView` / `PreviewGroupedRows`）：默认展开「几何疑点」与「接线与针位 / 其他人工项」、默认折叠「推荐 PCB 布局 / 焊盘（非模型实体）」与「非 3D 几何范畴（试验/合规/版本）」、提供「只看需要我判断的」等筛选器，同时展示 `shadow` 观测标签、`L2 变化` 行高亮与第六类 `外部资料` 引用标识 |
| `frontend/src/DrawingViewer.tsx` | 原图与附件查看器：平移/缩放/90° 旋转、像素锁定 `.dv-stage-layer` `bbox` 叠层（实线钴蓝「矢量精准」/ 虚线琥珀「视觉估测」）、附件页（`att-*`）无框展示与跨页居中缩放 |
| `frontend/src/PreviewModal.tsx` | 分屏 2D↔3D 审核弹窗：保留 `iframe sandbox="allow-scripts"` 与 `event.source` 鉴权、`cad3d:ping` 握手与旧 HTML 降级、外观/内部视图切换、分组可筛选 5 态审核抽屉、面向 `admin`/`operator` 的「审核通过，纳入正式库」入口、`user_supplied` 附件切换/无原图提示、`external` 项引用证据面板（不画原图 bbox、不猜测 3D 高亮、安全外链 `rel="noopener noreferrer"`）与「无可靠零件对应」显式提示 |
| `frontend/src/DynamicDetail.tsx` | 任务详情页：确认框、「补充资料」卡片、「外部资料」卡片（已采纳项、丢弃/冲突明细、缓存命中标识与 `canWrite` 专属「刷新外部资料并重跑」按钮）、正式库复用徽章与入库/强制重建模入口、双读徽标、冲突对照表、分组可筛选 5 态独立校验表每行提供「定位原图 / 查看引用」与「3D 联动」直达入口 |
| `frontend/src/LibraryPanel.tsx` | 正式库页面（搜索/筛选/撤回/查看引用任务）、入库弹窗（显示未核对项与未确认分歧提示）、复用标识徽章与管理员「系列规则」配置卡片 |
| `frontend/src/ModelConfigPanel.tsx`、`SystemConfigPanel.tsx`、`ExternalResearchSettings.tsx`、`ConcurrencySettings.tsx` & `AccessControlPanel.tsx` | 全局模型供应商与默认评审配置（含联网搜索模式配置与一键「探测联网能力」）、独立「系统配置」页（承载任务并发在线调节、「外部资料检索」总开关/模型/白名单/上限/存档抓取/缓存天数配置与正式库系列规则卡片，仅 `admin` 可见）、全局成员三角色与范围管理 |
| `frontend/src/Workbench.tsx`、`Versions.tsx`、`main.tsx` | 单一全局工作台、逐文件草稿上传面板（目标型号 / 描述 / 最多 5 个补充附件 + 统一描述批量填入）、评测记录默认隐藏开关与「评测」徽标、成品库与全局预览状态透传 |

从成品库「审核」进入后，原图和 3D 模型左右并排，下方为全宽清单，默认筛选「全部」。上下分隔条独立记忆高度，双击恢复 40%。行内可切换人工决定，修订弹窗集中维护已标问题、单项说明、正文、目标型号和附件。单项说明在保存意见或重跑时提交。模型选择仅对管理员展示。

### 3.4 离线评测套件（`eval/`）

| 文件 | 核心职责 |
|---|---|
| `eval/run.py` | 采集历史任务（`existing`）、批量重跑转换（`convert`，支持 `--cases-dir`、`--profile`、`--reviewer-profile`、`--compare`、`--strict-cross-family`、`--strict-part-ids`）与正式库自动回归集导出（`library-export --out`） |
| `eval/score.py` | 只读交付 STEP 独立打分（支持 `part_ids` 精确命中优先 + 关键词兼容回退；覆盖旧 6 类及 B/B2 新增 6 类自动测量；`disputed`/`unmatched`/`manual` 不计通过率分母） |
| `eval/crosscheck.py` | 跨家族盲读核对标准答案草稿（脱敏 + 红框裁切 + 同源检测） |
| `eval/audit_internal.py` & `make_negatives.py` | 2A 几何自查离线批跑与 10 类注入故障负例回归（原 5 类内部自查 + B 新增 3 类端面距/孔径/孔距 + B2 新增 2 类孔到端面距/多实体跨距） |

---

## 4. 不可违背的工程契约与红线（后续开发必读）

1. **禁止恢复已下线行为**：多项目路由（`/api/projects*`）保持 `410 Gone`；FCStd 永不进入产物、验收或发布；严禁恢复写死模板作为通用建模前提。
2. **权限隔离红线**：非管理员（`operator` / `reader`）绝不可看到模型供应商导航、配置页或上传/重跑模型下拉框；只读 `reader` 可完整使用审核联动，但零写入口。
3. **运行模式与快速回退**：
   - 主管线默认 `READING_PIPELINE_MODE=gate`（定义于 [compose.yaml](../compose.yaml#L15) 与 [agent_runner.py](../backend/app/agent_runner.py#L31)）；在 `.env` 设 `READING_PIPELINE_MODE=shadow` 并重启 `api`/`worker` 即可零代码退回旁路观测。
   - 阶段 B/B2 新增 6 类自动测量（`face_offset`、`gap`、`hole_diameter`、`hole_pitch`、`hole_to_face`、`solid_span`）默认 `NEW_MEASURES_MODE=shadow`（定义于 [compose.yaml](../compose.yaml#L16) 与 `cad_runner`），仅记录观测结果并标记 `shadow=true`，不阻塞发布；须满足真实评测 0 误报与负例 100% 检出并经单独审批后才可切换为 `gate`。
4. **统计与联动诚实原则**：
   - `manual_required`、`unmatched`、`not_applicable` 严禁计入自动通过率分母；人工项分组（`geometry`/`wiring`/`pcb_reference`/`test`/`compliance`/`revision`/`other`，其中 `pcb_reference`、`test`、`compliance`、`revision` 放默认折叠区）仅改变展示与折叠，**不得修改 `manual_required` 状态、计数或分母**；凡同时涉及模型实体零件的几何项不得归入 `pcb_reference`；
   - 未配置评审模型时验收报告与界面必须明确标注「未执行二次盲读」，不得冒充双读一致；
   - 审核联动找不到精确 `part_id` 时清空 3D 高亮并显示「无可靠零件对应」，绝不模糊猜测高亮零件。
5. **离线安全与浏览器验证**：
   - 离线 3D HTML 必须保持 `default-src 'none'` 与零外网请求，双击本地 `file://` 无报错；
   - `PreviewModal` iframe 必须维持 `sandbox="allow-scripts"`（不放宽 `allow-same-origin`），通过 `event.source` + `cad3d:` 前缀鉴权；
   - 所有浏览器自动化与人工验证统一使用 **Microsoft Edge**（Playwright 显式指定 `channel="msedge"`）。
6. **保密与运维边界**：线上演示环境连接与运维命令以本机忽略文件 `docs/gcp-server.local.md` 为准，**严禁**将其内容、服务器 IP、用户名或任何凭据写入受 Git 跟踪的文档或代码。
7. **每任务最多 1 次人工确认**：覆盖读图提问、评审分歧门禁与建模提问三个入口总和；预算用尽后未确认分歧须在报告和界面中如实标注；重跑重置预算。
8. **用户补充资料、外部资料、正式库与六类出处契约**：
   - 出处徽章固定为六类：`图纸事实`（`drawing`）、`已审核规则`（`rule`）、`人工确认`（`user_confirmed`）、`用户资料`（`user_supplied`）、`外部资料`（`external`）、`模型推断`（`inferred`）；正式库参考项仍归入 `inferred` 并带 `basis="library:<id>"`（仅 `source=inferred` 允许），报告与界面附注「参考正式库 #N」，不新增第七类徽章；
   - 信息冲突优先级严格为：**用户描述 > 主图纸标注 > 补充附件 > 外部资料 > 正式库参考 > 常识推断**；
   - **用户资料与外部资料均不参与盲读，必须单独标注**：`user_notes` 与补充附件仅注入建模模型的读图与建模阶段，绝不传给跨家族评审模型；`user_supplied` 与 `external` 条目均不进入 `select_key_review_items`；验收报告单列「用户补充资料」（注明未参与盲读）与「外部资料」（文档标题、URL、检索日期、引用原文片段、丢弃/冲突摘要，并明确注明「以下 N 项来自外部资料，未参与盲读」）；
   - **外部资料检索红线（阶段 C，迁移 `018_external_research`）**：默认关闭（`platform_setting.external_research_enabled=0`），使用模型供应商自带联网搜索（不接第三方搜索 API）；外发数据仅限「料号、厂家、品名、脱敏 `knowledge_gaps`」，图纸图片 base64、标题栏原文、客户名、用户描述与补充附件永不外发；所有外部项必须通过三道平台核验（出处真实+白名单域名、料号匹配、与图纸一致且纯图片禁数值）；`external` 尺寸项照常实测展示但初期一律不阻塞发布；前端点击 `external` 项展示引用面板、不画原图 bbox、不猜测 3D 高亮；
   - **附件与存档抓取不进入交付包**：离线 3D HTML（保持 `default-src 'none'` 零外链）、STEP 与批量 ZIP 不包含用户补充附件或外部规格书存档快照；`cad-runner` 继续保持无外网（`cad_internal`）。
9. **经审核正式库契约（阶段 A，迁移 `017_approved_library`）**：
   - **入库门禁与权限**：仅 `admin` / `operator` 可入库与撤回，`reader` 只读；仅 `admin` 可维护系列规则（`library_series_rule`）。入库要求任务为 `published`、料号具体无 `X`/`*` 通配、且按原图 SHA 硬排除 5 张盲测保留集；已入库任务/版本删除返回 `409`，必须先撤回；GC 引用计数保护 `reading_sha`、`job_code_sha` 与交付物 SHA。
   - **三档复用规则**：
     - **L1（精确复用）**：具体料号 + 原图 SHA 命中 `active` 条目、`pipeline_signature` 兼容（当前默认 `d2d-v1.0`，主版本兼容 `d2d-v1.*`）、且本次无补充描述/附件且未传 `bypass_library=1` 时，读图前直接复用交付物 SHA 发布（0 模型调用）；详情页提供「强制重新建模」。
     - **L2（同料号新版本）**：同料号不同图纸 SHA 命中时，照常执行读图与跨家族盲读，平台生成规格差异清单（含语义改名匹配；新旧两份规格均为同一单实体部件时将 `*`、`_OF_WHOLE_ALIASES` 与该唯一 `part_id` 视为等价去噪，多实体装配不得归一）并注入旧脚本，独立验收照常执行，详情页分组表中以 `L2 变化` 高亮差异项。
     - **L3（同系列参考）**：系列键命中（图纸通配模板优先，其次 `library_series_rule` 正则）时取最近 3 条 `active` 条目，**只注入 `source=inferred` 部件**，严禁注入任何图纸标注值；与本次图纸冲突时以图纸为准并写入报告；采纳项标记 `source=inferred` 与 `basis="library:<id>"`。
   - **不可变追溯与纠正日志**：每次复用固化在 `dynamic_run.library_refs_json`，后续撤回不影响历史交付复现；`reading_correction_log` 仅记录人工确认、修改资料重跑、入库备注与撤回原因，绝不记录未经人工确认的纯 LLM 输出。
10. **盲读比对受控归一与公式推算状态契约（不改动零泄漏盲读）**：
    - 零泄漏盲读（`build_blind_review_payload`、`sanitize_review_desc`、`find_leaked_tokens`）不可改动；
    - **`consistent_normalized`（料号前缀/前后缀受控归一）**：从评审读数中抽取由大写字母、数字及 `- / . _` 组成的连续料号片段，仅当抽取结果与归一化（大小写与全半角 NFKC）后的建模料号完全相等、且评审读数多出的部分**仅含** CJK 文字、空格或标点（无任何额外字母/数字差异）时判为 `consistent_normalized`，不触发挂起确认，并在报告和界面中写明「已归一：去除前缀『…』」；任何字母或数字差异仍判为 `disputed`；原有通配模板匹配与 `user_specified` 逻辑不变；
    - **`not_reviewable`（公式推算值不可盲读）**：读图 `dimensions` 可选字段 `derived_from`（`{formula, inputs}`）用于标注由图面公式与选型参数推算而非图纸直接出现的数值。仅当同时满足 ① 存在合法 `derived_from`、② 评审在缺项补全重试后读数仍为 `null`、③ 评审未给出与建模不同的具体数值时，该项记为 `not_reviewable` 而非 `disputed`（若评审给出不同具体数值仍判 `disputed`）。`not_reviewable` **严禁计为 `consistent`**，报告与界面须明确标注「未经二次盲读（公式推算值：…）」，若推算输入来自自动选型（`variant_selection.mode="auto"`）一并标明。

---

## 5. 本地开发、回归测试与评测速查

```powershell
# 1. 启动/重建本地全栈（默认 READING_PIPELINE_MODE=gate）
docker compose up -d --build mysql migrate api worker cad-runner web

# 2. 宿主机 CAD / 评测 / 读图 / 补充资料 / 正式库单测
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
  backend/tests/test_library_export_cli_unit.py -v

# 3. 容器后端全量集成测试（202 passed, 11 skipped）
$env:M12_PDF_PATH = "D:/desktop/测试文件.pdf"
docker compose -f compose.yaml -f compose.test.yaml run --rm `
  -v "${PWD}/cad_runner/scripts:/cad_runner/scripts:ro" tests `
  python -m pytest -v -p no:cacheprovider `
  --ignore=tests/test_cad_runner_unit.py `
  --ignore=tests/test_eval_score_unit.py `
  --ignore=tests/test_internal_audit_unit.py `
  --ignore=tests/test_independent_verify_unit.py `
  --ignore=tests/test_library_export_cli_unit.py

# 4. 前端类型检查与生产构建
node --test frontend/tests/reviewLinkage.test.mjs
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
