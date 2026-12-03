# 提案与实施方案：阶段 3C —— 矢量坐标校准、读写分离、评审二次盲读与平台独立验收（3C-Shadow 先行）

- **日期**：2026-12-02
- **状态**：已完成 3C-Shadow 本地实现、全量测试与 20 图实测（2026-12-03）；开 `gate` 前 5 项收敛修复见 [2026-12-03-reading-spec-v2-convergence.md](2026-12-03-reading-spec-v2-convergence.md)
- **变更类型**：预处理矢量坐标提取与旋转校准 + 数据库迁移（`014_reading_spec_and_independent_checks`）+ 任务删档引用更新 + 读写分离两段式代理管线 + 评审模型关键项盲读模块 + 平台派生独立 STEP 测量与 5 态覆盖矩阵 + 验收报告/任务详情只读展示 + `eval/run.py` 可选双模型评测支持
- **前置基础**：
  - 阶段 0（单工作区合并，`012_single_workspace`）
  - 阶段 1（冻结 20 图测试集与 `20261202-122412-convert` 基线）
  - 阶段 2A（通用几何内部自查 `/build` 门禁，`20261202-165144-convert`：图纸未示项 `25% → 80%`）
  - 阶段 3A（零件身份约定，`20261202-190339-convert`：20/20 发布、`part_manifest` 100%、图纸标注 `99%`、未匹配 `0`）
  - 阶段 3B（产品内评审模型配置与逐次不同源校验，`013_reviewer_model`、容器 97 项/宿主机 43 项/Edge 5 场景全绿）
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-accuracy-roadmap-implementation.md](2026-12-02-accuracy-roadmap-implementation.md)

---

## 1. 背景与动机

截至阶段 3B，平台已具备**稳定零件身份（`PART_MANIFEST`）**、**通用几何内部自查门禁（2A）**以及**产品内跨家族评审模型配置与三级不同源拦截（3B）**。但核心动态主流程 [backend/app/agent_runner.py](../../../backend/app/agent_runner.py) 仍存在“**自己读图、自己写检查、自己判通过**”的结构性盲区：

1. **读图与建模未解耦**：同一轮对话中，模型可以先随便建出一个偏差尺寸（或漏掉一条图纸要求），再把 `checks()` 写得与自己建出的错误几何自洽，平台无法察觉“自洽地做错”。
2. **图纸出处缺失与坐标不准**：当前没有固定版本的读图规格产物；视觉模型直接口述的区域框误差大，尚未利用镜像内已安装的 `poppler-utils`（`pdftotext -bbox-layout`）对矢量 PDF 做坐标校准。
3. **3B 绑定的评审模型尚未实际执行关键项盲读**：若建模模型把料号、总长或针数读错，目前缺乏第二双不同源眼睛在建模前发现分歧并转人工确认。
4. **缺少平台派生独立测量与 5 态覆盖矩阵**：无法统计已识别尺寸/技术要求里分别有多少真正由平台回读通过、失败、需人工核对、未匹配或不适用。

本阶段完成整个 3C 核心引擎建设与全量自动化测试（覆盖 `shadow` 与 `gate` 两种模式及全部负向用例），并严格遵循路线图**“先旁路量化、误报合格后再审批开闸”**的原则：运行期默认 `READING_PIPELINE_MODE=shadow`，先在 20 张冻结测试集上拿到真实的双读分歧率、独立验收分布、误报率、耗时与 token 数据，再决定何时审批切换为 `gate`。

---

## 2. 目标与非目标

### 目标
1. **旋转安全的矢量 PDF 文字与坐标提取 + 校准（`backend/app/drawing_input.py`）**：
   - 使用 `pdftotext -bbox-layout -cropbox -r 72` 提取逐页文字与词级边界框，**修正实测发现的 Poppler 22.12 旋转页面 `<page width/height>` 未互换缺陷**，确保 `0° / 90° / 180° / 270°` 下归一化 `[x0, y0, x1, y1]` 与 `pdftoppm`/`zoom_region` 坐标系 100% 一致；
   - 自动识别 `vector` 与 `raster_or_outlined` 页面，提供 `calibrate_bbox()` 将视觉框校准到精确矢量文字框并标记 `bbox_confidence`（`vector_calibrated` / `low_confidence_vision`）。
2. **数据库迁移 `014_reading_spec_and_independent_checks.py` 与删档引用闭环**：
   - `dynamic_run` 新增 `reading_sha`、`reading_version`、`review_diff_sha`（内容寻址指向 `file_bytes`）；
   - [backend/app/task_deletion.py](../../../backend/app/task_deletion.py) 纳入 `reading_sha` / `review_diff_sha` 的引用保护与孤儿清理，杜绝共享 blob 误删或孤儿泄漏；
   - 顺手补齐 3B 审查记录的 1 处边缘一致性小点：[backend/app/model_config.py](../../../backend/app/model_config.py) 的 `_create_profile()` / `_update_profile()` 在 `make_reviewer=True` 且 `ciphertext is None` 时同样返回 422（与 `_activate_reviewer()` 口径一致）。
3. **读写分离两段式主流程 + 冻结 `reading_spec_v1`（`backend/app/reading_spec.py`、`agent_runner.py`、`dynamic_work.py`）**：
   - **阶段 1（读图阶段）**：仅暴露 `get_drawing_text`、`zoom_region`、`submit_reading_spec`、`request_user_confirmation`（**不暴露建模工具**），输出结构化 `reading-spec-v1`（料号、视图、零件表、带出处尺寸、技术要求、分段关系与冲突），经平台自动坐标校准与确定性**自洽校验**（分段之和、针数与清单一致、`part_id` 合规、同目标矛盾检测）后冻结写入 `reading_sha`（`reading_version=1`）；
   - **阶段 2（建模阶段）**：只读接收冻结 `reading_spec`（+ 原图与读图期局部放大图），**没有任何工具可修改 `reading_spec`**；
   - 支持 `READING_PIPELINE_MODE` 环境变量：`shadow`（默认，旁路观测不阻断发布）、`gate`（完整门禁模式，供全量单测/集成测试验证，并在后续审批后启用）、`legacy`（紧急回退单循环开关）。
4. **评审模型关键项零泄漏盲读（`backend/app/reading_review.py`）**：
   - 仅当任务绑定了跨家族 `reviewer_config` 时触发；抽取料号与关键尺寸/针数子集（至多 8 项），构造**单轮批量零泄漏盲读请求**（附原图 + 带红框标注的局部放大图，**严禁泄露建模读数、公差、建模料号或 `source` 分类**）；
   - 严格遵循“不投票”规则比对分歧，生成 `review-diff-v1` 写入 `review_diff_sha`；
   - `shadow` 模式下仅记录分歧不暂停；`gate` 模式下遇到分歧或自洽失败立即挂起进入既有 `needs_confirmation`（结构化对比双方读数与局部放大图），用户答复后生成冻结 `reading_spec` **v2**（标 `source: "user_confirmed"`）并直接续跑建模阶段。
5. **平台派生独立 STEP 测量与 5 态覆盖矩阵（`cad_runner/scripts/independent_verify.py`、`build_cad.py`、`sandbox.py`、`server.py`）**：
   - `POST /build` 新增可选参数 `reading_spec` 与 `independent_verify_mode`（`shadow` / `gate`，默认 `shadow`）；
   - 平台严格依据冻结 `reading_spec.dimensions` 与 `technical_notes`，按规范 `part_id` 在回读 `restored` STEP 上执行独立测量（`extent` / `count` / `pitch` / `exists` / `touch` / `manual`），生成 5 态覆盖矩阵（`verified_pass`、`verified_fail`、`manual_required`、`unmatched`、`not_applicable`），模型自写 `checks()` 标记 `origin: "model_extra"` 且绝不可覆盖或删除平台检查项；
   - `shadow` 模式下写入 `validation["independent_verification"]` 供观测；`gate` 模式下存在 `verified_fail`、关键 `unmatched` 或漏覆盖项时直接打回建模模型自修复。
6. **验收报告、详情 API 与前端轻量只读展示**：
   - `GET /api/tasks/{task_id}/dynamic` 新增返回 `reading_version`、`reading_spec`、`review_diff`；
   - `render_acceptance_report()` 如实输出读图版本、评审盲读结论（未指定评审时绝不虚标“已双读”）、平台独立校验 5 态表（含出处/页码/置信度/实测）、覆盖率免责声明及建模脚本补充校验（`model_extra`）；
   - `frontend/src/DynamicDetail.tsx` 在「STEP 校验」页签与头部摘要只读展示读图版本、双读摘要、平台独立校验 5 态表与冲突确认对照，保持极简工程白与非管理员权限隔离。
7. **20 图冻结测试集 Shadow 实测对比**：
   - 扩展 `eval/run.py convert` 支持可选 `--reviewer-profile <id>`（默认仍发 `disable_reviewer=true` 保持向后兼容）；
   - 以 `gpt-6.2-astra`（建模）+ `deepseek-flash`（评审）在 `shadow` 模式下跑完 20 张冻结测试集，产出含双读分歧率、矢量校准率、独立验收 5 态分布、耗时与分阶段 token 的实测报告，与阶段 3A 基线（`20261202-190339-convert`）逐项对照。

### 非目标
- **本阶段默认不启用 `gate` 阻塞生产发布**（生产/本地 Compose 默认 `READING_PIPELINE_MODE=shadow`，待 Shadow 20 图实测报告审阅通过后再另行批准切换 `gate`）；
- 不做阶段 5（路线第 6 步）的 3D iframe 零件高亮联动与 `DrawingViewer` 跨页缩放定位（本阶段先把带校准 `bbox` 与 `part_id` 的数据结构打牢）；
- 不做参数化生成器（路线第 5 步）或规则库（路线第 4 步）；
- 不触碰 FCStd、不削弱既有 CAD 沙箱 / 2A 几何自查 / 3A `PART_MANIFEST` 门禁、不恢复多项目。

---

## 3. 领域契约与红线检查

1. **交付物契约**：仍仅交付离线单文件 3D HTML、STEP 和验收报告；**不涉及 FCStd**；线束 STEP 严格 1:1 真实全长。
2. **禁止缩小分母与虚标**：
   - `manual_required`、`unmatched`、`not_applicable` 项绝不计入通过数；
   - 覆盖率统计必须同时输出有效自动检查占比，并附强制提示：“覆盖率基于已识别标注清单，不代表原图全部标注均已检出”；
   - 未绑定评审模型时，验收报告明确标注“未指定评审模型，未执行二次盲读”，严禁宣称已双读。
3. **评审模型不投票、不做决定**：评审模型只产生独立读数和分歧记录，不得覆盖 `reading_spec`、不得删除检查项、不得自行宣布通过；分歧在 `gate` 模式下进入既有 `needs_confirmation` 由工程师裁决。
4. **权限隔离红线**：非管理员仍彻底隐藏模型供应商导航、上传/重跑模型下拉框；只读查看员可在任务详情查看读图规格与独立校验结果，不可触发重跑或确认。
5. **浏览器验证红线**：前端 E2E 统一使用 Microsoft Edge（Playwright 显式指定 `channel="msedge"`），并回归检查 Linear Light 样式与 125%–175% 布局。

---

## 4. 关键架构取舍（Brainstorming 结论）

| 设计议题 | 备选方案 | 采用方案 | 选择理由 |
|---|---|---|---|
| 读图与建模解耦方式 | A. 单对话内切换工具列表<br>B. 独立两段对话（各自独立 `messages`） | **B. 独立两段式（`run_reading_phase` → `run_reviewer_crosscheck` → `run_modeling_phase`）**，读图期 `zoom` 裁切图落盘透传给建模期 | 支持在 `needs_confirmation` 挂起后跨进程直接从冻结 `reading_spec v2` 续跑建模（无需序列化厂商私有的 `messages`），彻底隔离篡改通道，且分阶段 token/耗时统计天然清晰 |
| 评审模型盲读调用粒度 | A. 每条检查项 1 次 LLM 调用（如离线 `crosscheck.py`）<br>B. 单轮批量盲读（1 次多图多目标 JSON 调用 + 1 次格式兜底重试） | **B. 单轮批量盲读（料号 + 至多 8 项关键尺寸）** | 产品内单图耗时从 60–120 s 压至 5–15 s，整页图只发一次节省约 80% 输入 token；配合带编号红框局部放大图与单元测试级零泄漏守卫，兼顾速度与严格盲读 |
| `pdftotext -bbox-layout` 旋转坐标系 | A. 直接用 `<page width/height>` 除 `<word>` 坐标<br>B. 依据 `rotation % 180 == 90` 与 `pdftoppm` 实际渲染宽高比校正分母 | **B. 渲染宽高比校正分母** | **实测容器内 Poppler `22.12.0` 发现**：`/Rotate 90` 或 `270` 的 PDF，`<word>` 已旋转至视觉左上坐标系（与 `pdftoppm` 一致），但 `<page width/height>` 未互换！若直接相除会导致所有旋转图纸的归一化框整体错位越界（>1.0）；按 `rendered_w/rendered_h` 校正则同时兼容当前与未来修复后的 Poppler |
| 3C 冻结零件清单与 2A 内部补全的关系 | A. 强制模型部件集与 `reading_spec.parts` 完全相等（禁增内部件）<br>B. `shadow` 仅记录 `part_manifest_diff`；`gate` 要求图纸零件齐备，允许合规增补 `inferred` 内部接线件 | **B. 图纸零件强校验 + 允许合规内部接线补全** | 避免与阶段 2A 要求“包胶内转弯导线独立建件（如 `plug_wires`）”冲突；所有增补件仍须满足 3A `PART_MANIFEST` 规范与 2A 内部自查门禁 |
| 平台独立测量原语 | A. 由模型在读图里写 Python 表达式<br>B. 平台封闭声明式原语词表（`extent`/`count`/`pitch`/`exists`/`touch`/`manual`） | **B. 封闭声明式原语词表** | 彻底杜绝模型塞入恒真表达式；采用方向无关的 `extent(rank=min/mid/max)` 并与 `eval/score.py` 语义完全对齐，零坐标轴朝向误报 |

---

## 5. 详细技术方案

### 5.1 矢量 PDF 文本坐标提取与校准（`backend/app/drawing_input.py`）

1. **提取函数 `extract_pdf_text_boxes(source_bytes, page_rotations, rendered_sizes)`**：
   - 调用容器内置 `pdftotext -bbox-layout -cropbox -r 72 <pdf> -`，使用标准库 `xml.etree.ElementTree` 解析 `<page>` 与 `<word xMin yMin xMax yMax>`（无需新增任何第三方依赖）。
   - **旋转宽高校正规则**：
     - 读取 `<page width="W" height="H">` 与该页 `pdftoppm` 渲染图实际尺寸 `(img_w, img_h)`；
     - 当 `rotation % 180 == 90` 且 `(W - H) * (img_w - img_h) < 0` 时，交换可视化分母 `vis_w, vis_h = H, W`（否则 `vis_w, vis_h = W, H`）；
     - 每个词归一化为 `[clamp(xMin/vis_w), clamp(yMin/vis_h), clamp(xMax/vis_w), clamp(yMax/vis_h)]`（保留 4 位小数），保证与 `zoom_region` 坐标系完全重合。
   - **页面类型判定**：
     - 对 PDF 页面：有效词数 `>= 5` 且包含至少 1 个数字词（匹配 `\d`）→ `text_kind = "vector"`；否则 `text_kind = "raster_or_outlined"`。
     - 对图片输入（PNG/JPG/WEBP）：固定 `text_kind = "raster_or_outlined"`，`text_boxes = []`。
   - 将 `text_kind` 与精简 `text_boxes`（每项 `{"t": text, "b": [x0, y0, x1, y1]}`，单页上限 1500 词防极端图膨胀）挂在 `PreparedDrawing.pages[i]` 上；落盘 `manifest["pages"]` 时保留 `text_kind` 与 `word_count`（不把大数组 `text_boxes` 写进高频轮询接口，避免前端列表卡顿）。
2. **坐标校准器 `calibrate_bbox(target_text, approx_bbox, page_text_boxes, *, text_kind)`**：
   - 若 `text_kind != "vector"` 或 `page_text_boxes` 为空：直接返回 `(normalized_approx_bbox, "low_confidence_vision", None)`。
   - 构造规范化匹配规则：
     - **数值匹配**（如 `value=800.0` / `4.5` / `48.0`）：去掉词内常见工程前后缀（`φΦØ±#*()[]M:ODIDREFmm` 等）并比对数值相等（允许 `48` 匹配 `48.0` / `48.00`，但严格区分 `4.5` 与 `45`）；同时支持相邻两词合并匹配（处理 PDF 中 `800` 与 `±20` 拆成两个 `<word>` 的情况）。
     - **料号/字符串匹配**（如 `WL-B21-672`）：去空白大写子串精确匹配。
   - **空间消歧**：
     - 若存在多个候选词，按词框中心到 `approx_bbox` 中心的归一化欧氏距离排序；仅当最近候选距离 `<= 0.25`（或在无 `approx_bbox` 时全页唯一命中）才采纳，返回 `(matched_bbox, "vector_calibrated", matched_text)`；
     - 未命中或距离超限时保留原视觉框，返回 `(normalized_approx_bbox, "low_confidence_vision", None)`。
3. **红框辅助裁切方法 `PreparedDrawing.render_annotated_crop(page, bbox, *, pad=0.06)`**：
   - 将目标 `bbox` 四周外扩 `pad`（裁切到 `[0, 1]`）生成高分辨率局部放大图，并在图上用细红色矩形框标出 `bbox` 原位（复用 `PIL.ImageDraw`，与 `eval/crosscheck.py` 一致），供评审模型盲读与人工确认弹窗展示。

### 5.2 数据库迁移 `014_reading_spec_and_independent_checks.py` 与删档闭环

1. **新增迁移 [backend/migrations/versions/014_reading_spec_and_independent_checks.py](../../../backend/migrations/versions/014_reading_spec_and_independent_checks.py)**：
   - `revision = "014_reading_spec_and_independent_checks"`，`down_revision = "013_reviewer_model"`。
   - 采用 `INFORMATION_SCHEMA` 幂等检查，在 `dynamic_run` 新增：
     - `reading_sha BINARY(32) NULL AFTER validation_sha`
     - `reading_version INT UNSIGNED NOT NULL DEFAULT 0 AFTER reading_sha`
     - `review_diff_sha BINARY(32) NULL AFTER reading_version`
     - 索引：`idx_dynamic_run_reading_sha (reading_sha)`、`idx_dynamic_run_review_diff_sha (review_diff_sha)`（加速删档引用检查）。
   - `downgrade()` 沿用规范抛出 `RuntimeError`。
2. **更新 [backend/app/task_deletion.py](../../../backend/app/task_deletion.py)**：
   - `cleanup_orphan_blobs()` 的 `ref_sql` 中 `dynamic_run` 查询扩展为：
     `SELECT 1 FROM dynamic_run WHERE job_code_sha=:s OR validation_sha=:s OR reading_sha=:s OR review_diff_sha=:s`
   - `_collect_task_shas()` 的 `dynamic_run` 查询同步收集 `reading_sha` 与 `review_diff_sha`。
3. **顺手修复 3B 边缘一致性（[backend/app/model_config.py](../../../backend/app/model_config.py)）**：
   - 在 `_create_profile()` 与 `_update_profile()` 中，当 `make_reviewer` 为 `True` 且 `ciphertext is None` 时抛出 `HTTPException(422, "该供应商尚未配置独立 API Key，无法设为默认评审模型")`，与 `_activate_reviewer()` 完全统一。

### 5.3 版本化读图规格与自洽校验（`backend/app/reading_spec.py`，新增）

1. **规范数据结构（`schema: "reading-spec-v1"`）**：
   ```json
   {
     "schema": "reading-spec-v1",
     "version": 1,
     "revision_reason": "initial_read",
     "part_number": {
       "value": "WL-B21-672",
       "source": "drawing",
       "page": 1,
       "bbox": [0.612, 0.857, 0.680, 0.874],
       "bbox_confidence": "vector_calibrated",
       "matched_text": "WL-B21-672"
     },
     "title": "DP1310/P4 公头带0.3平方非屏蔽线-0.8M",
     "unit": "mm",
     "views": [
       {"id": "V1", "kind": "main", "broken": false, "page": 1, "bbox": [0.18, 0.12, 0.92, 0.42]}
     ],
     "parts": [
       {"part_id": "plug_body", "label": "插头主体", "role": "outer_shell", "expected_solids": 1, "source": "drawing", "page": 1, "bbox": [0.228, 0.190, 0.418, 0.300], "bbox_confidence": "low_confidence_vision"},
       {"part_id": "pins", "label": "插针组 (4针)", "role": "pin", "expected_solids": 4, "source": "drawing", "page": 1, "bbox": [0.228, 0.210, 0.270, 0.280], "bbox_confidence": "low_confidence_vision"},
       {"part_id": "conductors", "label": "铜芯导体组", "role": "conductor", "expected_solids": 4, "source": "inferred", "page": 1, "bbox": null, "bbox_confidence": "not_applicable"}
     ],
     "dimensions": [
       {
         "id": "D1",
         "desc": "整体总长（插芯前端面到线尾端面）",
         "value": 848.0,
         "tol": [-20.0, 20.0],
         "unit": "mm",
         "measure": "extent",
         "rank": "max",
         "of": "*",
         "to": null,
         "source": "drawing",
         "page": 1,
         "bbox": [0.624, 0.143, 0.693, 0.166],
         "bbox_confidence": "vector_calibrated",
         "segment_ids": ["D2", "D3"],
         "critical": true
       }
     ],
     "technical_notes": [
       {"id": "N1", "text": "线尾平齐裁断，不带端子", "page": 1, "bbox": [0.632, 0.467, 0.662, 0.488], "bbox_confidence": "vector_calibrated", "status_hint": "manual_required", "reason": "工艺要求需目视确认"}
     ],
     "consistency_checks": [
       {"id": "C1", "rule": "segment_sum_equals_overall", "status": "pass", "detail": "D2(48) + D3(800) = 848，与 D1(848 ±20) 一致"}
     ],
     "conflicts": []
   }
   ```
   - `source` 合法枚举：`drawing`（图纸直接标注）、`user_confirmed`（人工确认）、`inferred`（图纸未示按工程常识推断）、`rule`（为阶段 4 预留）。
   - `measure` 合法枚举：`extent`、`count`、`pitch`、`exists`、`touch`、`manual`、`not_applicable`。
   - `tol` 统一规范化为 `[low, high]` 二元数组（满足 `low <= 0 <= high`；单标量 `t >= 0` 自动归一化为 `[-t, t]`）。
2. **平台归一化与校验 `normalize_and_validate_reading_spec(raw_spec, drawing, *, version=1, revision_reason="initial_read")`**:
   - 校验所有 `parts[].part_id` 符合 3A `PART_ID_RE`、`role` 属于 13 个规范角色、`expected_solids >= 1`（缺失或不合法时在读图阶段返回清晰工具报错让模型修正后再冻结）；
   - 自动遍历 `part_number`、`parts`、`dimensions`、`technical_notes` 执行 `calibrate_bbox()`，产出统计 `calibration_summary`（`vector_calibrated` / `low_confidence_vision` / `total`）；
   - 自动执行 4 类确定性**自洽检查**（结果写入 `consistency_checks`，不通过项同时汇总到 `conflicts`）：
     1. `segment_sum_equals_overall`：若某尺寸声明了 `segment_ids`，检查分段值之和与目标值之差是否在合并公差范围内；
     2. `count_matches_part_solids`：若 `measure == "count"` 的尺寸指向单一 `part_id`，检查 `int(value) == part["expected_solids"]`；
     3. `dimension_part_ref_valid`：检查所有非 `"*"`、非 `manual`/`not_applicable` 尺寸的 `of`（及 `touch` 的 `to`）均已在 `parts` 中声明；
     4. `conflicting_same_target_dimensions`：检测同一 `(of, measure, rank)` 上是否存在相互超出公差的重叠数值声明。
3. **版本修订函数 `apply_user_confirmation_to_reading_spec(prev_spec, answer_text, resolved_updates)`**：
   - 生成新副本 `version = prev_spec["version"] + 1`，`revision_reason = "user_confirmed"`，写入 `confirmation_answer`，将用户裁定的料号或尺寸更新为 `source = "user_confirmed"` 并清空已解决的对应冲突；历史版本不可变（内容寻址保留在 `file_bytes`）。

### 5.4 评审模型关键项零泄漏盲读（`backend/app/reading_review.py`，新增）

1. **关键项抽取 `select_key_review_items(reading_spec, *, max_items=8)`**：
   - 永远包含 `part_number`（除非为空）；
   - 从 `reading_spec["dimensions"]` 筛选 `source == "drawing"` 且 `measure in ("extent", "count", "pitch", "exists", "touch")` 的条目，按优先级排序取前 `max_items` 条：
     1. 整体外形（`of == "*"`）或显式 `critical == True`；
     2. 数量项（`measure == "count"`，如针数、芯数、孔数）；
     3. 关键连接/触点项（`measure == "touch"`）；
     4. 其余 `extent` / `pitch` 尺寸按原文顺序补齐。
2. **零泄漏脱敏提示词构造 `build_blind_review_payload(drawing, reading_spec, key_items)`**：
   - 复用 [eval/crosscheck.py](../../../eval/crosscheck.py) 经验证的脱敏规则，提供 `sanitize_review_desc(desc, *, forbidden_values, part_number)`：彻底清除数值、算式、公差 `±...`、料号及 `source` 分类词；
   - **单元测试强制零泄漏守卫**：构造完 prompt 后执行自检断言（或在单测中显式覆盖），确保 `reading_spec["part_number"]["value"]` 及全部关键项的数值字符串（长度 ≥ 2 或含小数点）不出现在发给评审模型的任何文本中；
   - 附带整页图 + 每项对应的 `render_annotated_crop()` 红框局部放大图（编号 `review-crop-1`..`N`，同时可复用落盘供确认界面展示），要求评审模型单轮返回严格 JSON：
     ```json
     {
       "part_number": {"status": "ok|uncertain", "value": "...", "page": 1, "note": "..."},
       "items": [
         {"id": "D1", "status": "ok|uncertain", "value": 848.0, "present": null, "page": 1, "note": "..."}
       ]
     }
     ```
   - 若首次返回无法解析为合法 JSON，自动重试 1 次提醒仅输出 JSON；仍失败则全部标为 `disputed`（`note: "评审响应解析失败"`），绝不静默通过。
3. **分歧判定 `compare_reading_and_review(reading_spec, key_items, review_json, *, reviewer_model, reviewer_family)`**：
   - 输出 `schema: "review-diff-v1"`：
     - `status`: `"consistent"` | `"disputed"` | `"skipped_no_reviewer"` | `"reviewer_error"`；
     - `part_number_diff`: 规范化去空格大写比对，记录 `modeling_value`、`reviewer_value`、`status`、`note`；
     - `item_diffs[]`: 逐项记录 `id`、`desc`、`measure`、`of`、`modeling_value`、`tol`、`reviewer_value`、`status`（`consistent` / `disputed`）、`page`、`bbox`、`crop_image_key`、`note`；
       - `extent` / `pitch`：判断 `tol_low <= (reviewer_value - modeling_value) <= tol_high`（若 spec 公差为 `[0, 0]` 则用 `±0.05` 浮点安全容差）；
       - `count`：`int(reviewer_value) == int(modeling_value)`；
       - `exists` / `touch`：`bool(reviewer_present) is True`；
       - 评审 `status != "ok"` 或值为 `null` → 统一 `disputed`；
     - `conflicts[]`: 汇总所有 `disputed` 项（含料号），供 `gate` 模式直接生成 `pending_question` 或 `shadow` 模式写入统计。

### 5.5 平台派生独立 STEP 校验与 5 态覆盖矩阵（`cad_runner/scripts/independent_verify.py`，新增）

1. **接入 `cad_runner` 管道**：
   - [cad_runner/server.py](../../../cad_runner/server.py) `POST /build` 新增可选 JSON 字段：
     - `reading_spec: dict | None = None`
     - `independent_verify_mode: str = "shadow"`（仅允许 `"shadow"` | `"gate"`，非法返回 HTTP 400）
   - [cad_runner/sandbox.py](../../../cad_runner/sandbox.py) `run_cad_job()` 新增透传 `--reading-spec <json_path>` 与 `--verify-mode <shadow|gate>` 给 `build_cad.py`；
   - [cad_runner/scripts/build_cad.py](../../../cad_runner/scripts/build_cad.py) `build_pair()`：
     - 模型自写 `measure(job, restored)` 结果每条追加 `"origin": "model_extra"`（既有键 `label`/`expected`/`measured`/`tolerance` 不变，100% 向后兼容）；
     - 若传入 `reading_spec`：在 `measure()` 之后调用 `verify_against_reading_spec(restored, reading_spec, part_manifest=part_manifest)`；
     - 将结果写入 `report["independent_verification"]`；
     - 当 `verify_mode == "gate"` 时：若 `summary["blocking_failures"] > 0`（包含 `verified_fail`、关键图纸标注 `unmatched`、必需图纸零件缺失或遗漏覆盖），抛出清晰中文 `ValueError`（列出逐项 ID、目标零件、期望与实测值），打回建模模型修复重做！
     - 当 `verify_mode == "shadow"` 时：不抛异常，完整记录全部结果与偏差供旁路分析。
2. **核心测量逻辑 `verify_against_reading_spec(restored, reading_spec, *, part_manifest=None)`**：
   - **零件对照（`part_manifest_diff`）**：
     - 核对 `reading_spec["parts"]` 中每条 `source in ("drawing", "user_confirmed")` 零件是否存在于 `restored` 且 `len(solids) == expected_solids`；
     - 列出 `missing_drawing_parts`、`solid_count_mismatches`、`extra_in_model`（模型按 2A 常识补全的内部接线件归入 `extra_in_model`，不误判为错误）。
   - **尺寸逐条独立测量（`items[]`，严格按 `part_id` 精确匹配，不做关键词猜测）**：
     - 解析目标形状：`of == "*"` → 合并 `restored` 全部形状；`of` 为单个 `part_id` 或 `list[part_id]` → 精确查找 `restored[pid][0]`。
     - 各 `measure` 类型：
       - `not_applicable` → 状态 `not_applicable`，保留 `reason`；
       - `manual` → 状态 `manual_required`，`measured = null`；
       - `exists` → 命中且实体数 ≥ 1 判 `verified_pass`，否则判 `verified_fail`；
       - `count` → 目标不存在判 `unmatched`；否则 `measured = sum(len(s.Solids()))`，等于 `int(value)` 判 `verified_pass`，否则 `verified_fail`；
       - `extent` → 目标不存在判 `unmatched`；否则计算合并包围盒三边排序值按 `rank`（`min`/`mid`/`max`）取值 `measured`（保留 3 位小数），判断 `value + tol[0] - 1e-6 <= measured <= value + tol[1] + 1e-6`；
       - `pitch` → 目标不存在判 `unmatched`；否则计算全部实体质心最小两两距离（实体数 `< 2` 判 `verified_fail`），按 `[value + tol[0], value + tol[1]]` 判定；
       - `touch` → `of` 或 `to` 任一方不存在判 `unmatched`；否则调用 OCCT `solid.distance(target) <= 0.05`（AABB 间距 ≤ 1.0 粗筛），检查 `of` 中全部实体是否接触 `to` 中至少 1 个实体，全接触判 `verified_pass`，否则 `verified_fail`（附未接触明细）。
   - **技术要求纳入覆盖矩阵（`technical_notes[]`）**：
     - 每条技术要求默认按其 `status_hint` 落入 `manual_required` 或 `not_applicable`（必须带 `reason`），绝不计入 `verified_pass`。
   - **5 态汇总（`schema: "independent-verify-v1"`）**：
     ```json
     {
       "schema": "independent-verify-v1",
       "mode": "shadow",
       "reading_version": 1,
       "disclaimer": "覆盖率基于已识别标注清单，不代表原图全部标注均已检出。",
       "part_manifest_diff": {"missing_drawing_parts": [], "solid_count_mismatches": [], "extra_in_model": []},
       "counts": {
         "total": 10,
         "verified_pass": 7,
         "verified_fail": 0,
         "manual_required": 2,
         "unmatched": 0,
         "not_applicable": 1
       },
       "auto_checked_rate": 0.7,
       "auto_pass_rate": 1.0,
       "blocking_failures": 0,
       "items": [ ... ]
     }
     ```
     - 严格防缩分母：`auto_pass_rate = verified_pass / (verified_pass + verified_fail)`（分母为 0 时为 `null`），`auto_checked_rate = (verified_pass + verified_fail) / total`，两项并列展示。

### 5.6 主流程编排、接口与前端轻量展示

1. **`backend/app/agent_runner.py` & `backend/app/dynamic_work.py`**：
   - 读取环境变量 `READING_PIPELINE_MODE`（默认 `"shadow"`；可选 `"shadow"` | `"gate"` | `"legacy"`）。
   - `legacy` 模式保持原有单循环 `run_drawing_agent()` 零改动；
   - `shadow` / `gate` 模式在 `dynamic_work.py` 中执行四段编排：
     1. **检查续跑状态**：若 `row["reading_sha"]` 已存在且 `row["answer_text"]` 非空 → 读取既有 `reading_spec`，调用一次短修订（或确认整合）生成 `reading_spec` v(N+1) 落盘冻结，跳过重复初次读图与已确认项的盲读，直入建模阶段；
     2. **初次读图**：运行 `run_reading_phase()`（默认最大 5 轮，调用 `get_drawing_text`/`zoom_region`/`submit_reading_spec`）→ 平台校准坐标与自洽检查 → 落盘 `reading_sha`（`reading_version=1`）；
     3. **评审盲读**：若绑定了 `reviewer_config`（已在启动前通过 3B 不同源校验）→ 调用 `run_reviewer_crosscheck()` → 落盘 `review_diff_sha`（并把红框裁切图存入 `manifest["images"]`）；
        - 若模式为 `gate` 且存在评审分歧或自洽失败 → 立即挂起进入 `needs_confirmation`（`pending_question` 带 `kind: "reading_review_conflict"`、`conflicts[]`、推荐 `choices` 与首项 `image_key`）；
     4. **建模阶段**：运行 `run_modeling_phase()`，将冻结 `reading_spec`（只读文本摘要 + JSON）与读图期放大图传入，透传 `reading_spec` 与 `independent_verify_mode=pipeline_mode` 给 `_cad_runner_build()`；
   - 合并三阶段 token 统计：`usage = {"input_tokens": total_in, "output_tokens": total_out, "cache_read_input_tokens": total_cache, "phases": {"reading": {...}, "review": {...}, "modeling": {...}}}`（顶层字段完全兼容既有 UI 与 `eval/score.py`）。
   - `render_acceptance_report()` 新增：
     - 读图规格版本与出处统计；
     - 评审模型盲读结果段（有 `review_diff` 时如实列出建模 vs 评审结果与分歧项；无评审模型时明确写明未执行二次盲读）；
     - 平台派生独立 STEP 校验表（5 态结论 + 出处 + 原图页码/坐标置信度 + 覆盖率与免责声明）；
     - 既有 `checks` 段重命名为「建模脚本补充校验（`model_extra`）」。
2. **`backend/app/dynamic_routes.py`**：
   - `GET /api/tasks/{task_id}/dynamic` 新增返回 `reading_version`、`reading_spec`（从 `reading_sha` 读取）、`review_diff`（从 `review_diff_sha` 读取）；
   - `POST /api/tasks/{task_id}/dynamic/rerun` 在重置任务状态时同步清零 `reading_sha=NULL, reading_version=0, review_diff_sha=NULL`（防止换模型重跑时错误复用旧模型的读图结果）。
3. **前端轻量只读展示（`frontend/src/DynamicDetail.tsx`、`style.css`）**：
   - 在 `DynamicDetailData` 中声明可选字段 `reading_version`、`reading_spec`、`review_diff`、`validation.independent_verification`；
   - 头部摘要区：若 `reading_version > 0` 显示读图版本标签 `读图 v{N}` 及双读摘要徽标（`双读一致` / `双读存疑 N 项` / `未执行双读`）；
   - 「STEP 校验」页签：当存在 `validation.independent_verification` 时，在既有表格上方优先展示「平台独立校验（5 态覆盖矩阵）」摘要条、免责声明与明细表（出处徽章 + 原图页码与置信度 + 关联 `part_id` + 期望/实测 + 5 态结论），下方保留既有「建模脚本补充校验（`model_extra`）」表格；历史任务无此字段时界面完全不变；
   - 人工确认条（`.confirm-box`）：当 `pending_question.conflicts` 存在时，以紧凑表格并列展示冲突项的「建模读数」与「评审读数」，方便工程师一键裁决。
   - **权限红线**：上述均为只读展示，不新增任何非管理员可见的供应商配置或重跑入口。
4. **评测工具最小扩展（`eval/run.py`）**：
   - `convert` 子命令新增可选参数 `--reviewer-profile <id>`：
     - 未传时保持 3B 行为（传 `disable_reviewer="true"`，兼容所有历史命令）；
     - 传入时传 `reviewer_profile_id=<id>`（并在上传前做跨家族预检），且将 `reading_spec`、`review_diff`、`independent_verification` 摘要一并保存到 `detail.json`，供 3C-Shadow 20 图实测汇总报告使用。

---

## 6. 风险与缓解

| 风险 | 缓解措施 |
|---|---|
| 读图阶段模型输出不规范 JSON 或非法 `part_id`，导致进入建模前反复失败 | 读图阶段提供清晰 `submit_reading_spec` tool schema 与最多 5 轮自动纠错反馈（报错精准指出字段或 `part_id` 问题）；若读图阶段未产出合法 `reading_spec`，在 `shadow` 模式下记录 `reading_failed` 警告并**安全回退单轮建模**不拖垮发布成功率（`gate` 模式则直接报错失败） |
| 读写分离导致单图耗时与 token 上升 | 评审盲读采用单轮批量调用（+1 次请求），建模阶段复用读图期已生成的 `zoom` 裁切图减少重复放大；在 3C-Shadow 20 图报告中精确量化三阶段耗时与 token，作为是否开启 `gate` 的决策依据 |
| 视觉模型在 `reading_spec` 中把非关键/复杂特征误标为 `extent` 造成独立校验误报 | 提示词明确指导：仅对可通过包围盒/实体数/针距/贴合可靠自动测量的关键项填 `extent`/`count`/`pitch`/`exists`/`touch`，局部倒角/圆角/复杂孔系标 `manual`；并通过 20 图 Shadow 实测核查误报率后再决定开启 `gate` |
| 旋转 CAD PDF 坐标错位 | 已实测发现 Poppler 22.12 缺陷并在方案 5.1 给出渲染宽高比校正算法，且在单测中强制覆盖 `0° / 90° / 180° / 270°` 四角度合成 PDF |
| 新 `file_bytes` SHA 列导致删档泄漏或误删共享 blob | 同步更新 `task_deletion.py` 的 `ref_sql` 与 `_collect_task_shas`，并补齐共享 blob 负向回归测试 |

---

## 7. TDD 测试计划与验收条件

### 7.1 自动化测试（严格先写失败测试 Red，再实现 Green）

1. **矢量坐标提取与校准单测（新增 `backend/tests/test_drawing_input_unit.py`）**：
   - 使用 `pypdf` 动态构造含文字的 `0° / 90° / 180° / 270°` 旋转 PDF，验证 `extract_pdf_text_boxes()` 归一化框均落在 `[0, 1]` 且与 `pdftoppm` 像素位置精确重合；
   - 验证纯图片与无文字扫描 PDF 正确标为 `raster_or_outlined` 且 `calibrate_bbox()` 返回 `low_confidence_vision`；
   - 验证数值变体匹配（`48` ↔ `48.00`、`φ6.7±0.1` ↔ `6.7`、同页重复数值按空间最近消歧、超距离回退低置信）。
2. **读图规格与评审盲读单测（新增 `backend/tests/test_reading_spec_and_review_unit.py`）**：
   - 自洽检查负向用例：分段之和 ≠ 总长（`segment_sum_equals_overall` 失败）、`count` 尺寸与 `parts[].expected_solids` 不一致、`of` 引用未声明 `part_id`、同目标矛盾数值；
   - 盲读脱敏**零泄漏断言**：发给评审模型的文本中绝不出现建模 `part_number` 与关键尺寸数值；
   - 评审比对边界：公差内 `consistent`、超公差/料号不一致/针数不一致/评审返回 `uncertain` 或坏 JSON 均判 `disputed`（不做投票）；
   - 用户确认修订生成 `reading_spec` v2（`version=2`、`source="user_confirmed"`、原 v1 不可变）。
3. **平台独立 STEP 校验与覆盖矩阵单测（新增 `backend/tests/test_independent_verify_unit.py`）**：
   - 真实 CadQuery STEP 覆盖全部 5 种自动原语（`extent` / `count` / `pitch` / `exists` / `touch`）及非对称公差 `[low, high]`；
   - **必测负向用例**：
     - 模型把有证据的尺寸建错但自己写的 `checks()` 通过 → 平台独立校验判 `verified_fail`（`gate` 模式阻塞，`shadow` 模式记录失败）；
     - 建模脚本无法覆盖或删除独立检查项（模型 `checks()` 标为 `model_extra`，独立检查条数不变）；
     - `of` 缺失对应 `part_id` → 判 `unmatched`（`exists` 判 `verified_fail`）；
     - `manual_required`、`unmatched`、`not_applicable` 绝不计入 `verified_pass` 或通过率分子；
     - 缺图纸必需零件在 `gate` 模式报错，增补合法 `inferred` 内部接线件不误报。
4. **迁移 `014`、删档 GC 与两段式管线集成测试（新增 `backend/tests/test_reading_pipeline_migration.py`，扩展 `test_dynamic_pipeline.py`、`test_task_deletion.py`、`test_model_config_unit.py`）**：
   - `013_reviewer_model → 014_reading_spec_and_independent_checks → head` 幂等升级验证；
   - `task_deletion.py` 删除单任务清理孤儿 `reading_sha` / `review_diff_sha`，两任务共享同一 `reading_sha` 时删其一不误删另一方引用；
   - 两段式端到端（Mock LLM + Mock/真实 CAD）：
     - `shadow` 模式：读图冻结 v1 → 评审盲读（含分歧）→ 建模透传 `reading_spec` → 正常发布且 `GET /api/tasks/{id}/dynamic` 与验收报告完整呈现 `reading_spec`、`review_diff`、`independent_verification`；
     - `gate` 模式：评审分歧触发 `needs_confirmation` → `/dynamic/confirm` 提交用户答复 → 生成 `reading_spec` v2 直接续跑建模成功发布；独立校验失败在 `gate` 模式打回重做；
     - 未绑定评审模型时验收报告明示未执行二次盲读，不虚标；
     - `rerun` 重置 `reading_sha` / `reading_version` / `review_diff_sha`；
     - `_create_profile` / `_update_profile` 补齐无独立密钥不能设默认评审（422）单测。
5. **既有全量回归**：容器集成测试与宿主机 CAD/评测单测 100% 全绿无退化。

### 7.2 前端构建与 Microsoft Edge E2E 验收
- `npm --prefix frontend run build`（含 `tsc --noEmit`）退出码 `0`。
- Playwright 显式指定 **`channel="msedge"`** 验证：
  1. 含 `reading_spec` + `review_diff` + `independent_verification` 的任务详情页：头部展示 `读图 v1` 与双读状态，「STEP 校验」页签展示 5 态独立校验表、出处徽章、原图页码/置信度与免责声明，下方展示 `model_extra` 补充校验；
  2. 含结构化 `conflicts[]` 的 `needs_confirmation` 任务：确认卡片内清晰并列展示建模读数 vs 评审读数与局部放大图；
  3. 历史旧任务（无 `reading_spec` / `independent_verification`）：详情页与「STEP 校验」零报错、展示与此前一致；
  4. 普通操作员 / 只读用户视角：仍严格隐藏模型供应商导航与双模型选择控件，且可正常只读查看独立校验结果；
  5. `1024×768` / `900×700` 布局无溢出回归。

### 7.3 20 张冻结测试集 3C-Shadow 实测验收
- 本地服务以 `READING_PIPELINE_MODE=shadow` 重建并升级至 `014_reading_spec_and_independent_checks`；
- 执行 20 图实测（建模 `gpt-6.2-astra` [`#5`] + 评审 `deepseek-flash` [`#3`]）：
  ```powershell
  python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family
  ```
- 产出并核对以下量化指标（写入 `output/eval/<ts>-convert/shadow_3c_report.md` 并同步路线图）：
  1. 转换发布成功率不低于阶段 3A（目标仍为 `20/20`），图纸标注/图纸未示/未匹配指标无退化；
  2. `reading_spec_v1` 产出率、`vector_calibrated` 校准命中率；
  3. 评审盲读覆盖率、一致率、分歧率及逐条分歧样本归因（真错误 vs 误报）；
  4. 平台独立校验 5 态计数分布（`verified_pass` / `verified_fail` / `manual_required` / `unmatched` / `not_applicable`）及 `verified_fail` 样本误报分析；
  5. 分阶段平均耗时与 token（`reading` / `review` / `modeling`）与 3A 基线对比。

---

## 8. 获批后可直接复制的执行提示词

> 若你批准本提案，直接将下面这段发给执行方开工即可（提醒：当前 `feat/eval-testset` 上已累积阶段 0 + 1 + 2A + 3A + 3B 未提交改动；若想在 3C 大改动前先做一笔本地 `git commit` 保底，可先另行授权提交再发送本提示词）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-02-reading-spec-and-independent-verify.md`（阶段 3C：矢量坐标校准、读写分离、评审二次盲读与平台独立验收，默认 3C-Shadow 旁路模式）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

1. **分支、模式与红线保护**：
   - 先运行 `git status --short --branch`，确认不在 `dev`/`local`/`master` 上直接修改；保护 `feat/eval-testset` 上已完成的阶段 0 + 1 + 2A + 3A + 3B 改动，严禁覆盖、还原或删除无关文件（含根目录 `nul`）。
   - **默认运行模式**：本地与 Compose 默认 `READING_PIPELINE_MODE=shadow`（旁路观测不阻断发布）；`gate` 模式完整实现并在单测/集成测试中严格覆盖全部负向阻断场景，但不默认开启生产阻断。
   - **严格边界**：不涉 FCStd、不削弱既有 CAD 沙箱 / 2A 内部自查 / 3A `PART_MANIFEST` 门禁、不把 `manual_required`/`unmatched`/`not_applicable` 计入通过数、未绑定评审模型时严禁在验收报告虚标“已双读”；**严禁执行 `git commit`、`git push` 或线上 GCP 部署**。

2. **先写失败测试（Red），再按提案第 5 节分模块实现（Green）**：
   - **5.1 矢量坐标提取与旋转校准（`backend/app/drawing_input.py`）**：
     - 基于容器内 `pdftotext -bbox-layout -cropbox -r 72` 实现 `extract_pdf_text_boxes()`，按 `rotation % 180 == 90` 与 `pdftoppm` 渲染宽高比校正 Poppler `<page width/height>` 未互换问题；判定 `vector` / `raster_or_outlined`；实现 `calibrate_bbox()` 与带红框的 `render_annotated_crop()`。
     - 先写并跑通 `backend/tests/test_drawing_input_unit.py`（覆盖 `0°/90°/180°/270°` 旋转 PDF、扫描/图片、数值变体与空间消歧）。
   - **5.2 迁移 `014`、删档闭环与 3B 小修**：
     - 新增幂等迁移 `backend/migrations/versions/014_reading_spec_and_independent_checks.py`（`down_revision = "013_reviewer_model"`，`dynamic_run` 新增 `reading_sha`、`reading_version`、`review_diff_sha` 与索引，`downgrade()` 抛 `RuntimeError`）。
     - 更新 `backend/app/task_deletion.py`（`cleanup_orphan_blobs` 与 `_collect_task_shas` 纳入 `reading_sha` / `review_diff_sha`）。
     - 顺手统一 `backend/app/model_config.py` 中 `_create_profile()` / `_update_profile()` 对无独立 `api_key_ciphertext` 设默认评审返回 422。
   - **5.3 冻结读图规格（`backend/app/reading_spec.py`）与 5.4 评审模型零泄漏盲读（`backend/app/reading_review.py`）**：
     - 实现 `reading-spec-v1` 校验、坐标自动校准、4 类确定性自洽检查及人工确认升版 `v2`（`source="user_confirmed"`）。
     - 实现单轮批量关键项零泄漏盲读（`part_number` + 至多 8 项关键尺寸，附带编号红框裁切图与零泄漏守卫）及不投票差异比对 `review-diff-v1`。
     - 先写并跑通 `backend/tests/test_reading_spec_and_review_unit.py`。
   - **5.5 平台派生独立 STEP 校验与 5 态覆盖矩阵（`cad_runner/scripts/independent_verify.py`、`build_cad.py`、`sandbox.py`、`server.py`）**：
     - `POST /build` 新增可选 `reading_spec` 与 `independent_verify_mode`（`shadow` | `gate`）；模型 `checks()` 标记 `origin: "model_extra"`；平台对 `extent` / `count` / `pitch` / `exists` / `touch` / `manual` / `not_applicable` 执行严格 `part_id` 独立测量并输出 `independent-verify-v1` 5 态覆盖矩阵与免责声明；`gate` 模式遇阻塞失败抛中文修复指导，`shadow` 模式仅落盘记录。
     - 先写并跑通 `backend/tests/test_independent_verify_unit.py`（含全部负向用例）。
   - **5.6 主流程编排、接口、报告、前端展示与评测支持**：
     - 更新 `backend/app/agent_runner.py`、`dynamic_work.py`、`dynamic_routes.py`：实现 `shadow` / `gate` / `legacy` 三模式调度、`needs_confirmation` → `reading_spec v2` 续跑、`rerun` 清空旧读图字段、`usage.phases` 分阶段统计、详情接口返回 `reading_version`/`reading_spec`/`review_diff`、验收报告如实呈现双读与 5 态独立校验。
     - 更新 `frontend/src/DynamicDetail.tsx`、`style.css`：轻量只读展示读图版本、双读状态、5 态独立校验表、免责声明与确认冲突对比表，严格保持非管理员权限隔离与 Linear Light 布局。
     - 更新 `eval/run.py`：`convert` 新增可选 `--reviewer-profile <id>`（默认仍传 `disable_reviewer="true"` 保持兼容）。
     - 补齐 `backend/tests/test_reading_pipeline_migration.py` 并扩展 `test_dynamic_pipeline.py`、`test_task_deletion.py`、`test_model_config_unit.py`、`test_eval_score_unit.py`。

3. **全量自动化验证与 20 图 3C-Shadow 实测（全部记录命令与退出码）**：
   - 容器后端与迁移测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py`
   - 宿主机 CAD 与评测单测：`python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py -v`
   - 前端编译构建：`npm --prefix frontend run build`
   - 本地重建与迁移：`docker compose up -d --build`（确认 `alembic_version = 014_reading_spec_and_independent_checks`、`/api/health` 200，且默认 `READING_PIPELINE_MODE=shadow`）。
   - Microsoft Edge E2E（Playwright 显式指定 `channel="msedge"`）：逐项验证提案第 7.2 节全部 5 项场景，并清理临时 E2E 测试数据。
   - **20 张冻结测试集 3C-Shadow 全流程实测**：运行 `python -u eval/run.py convert --profile 5 --reviewer-profile 3 --compare output/eval/20261202-190339-convert/results.json --strict-cross-family`（`gpt-6.2-astra` 建模 + `deepseek-flash` 评审），并生成 `shadow_3c_report.md` 汇总 `reading_spec` 产出率、矢量校准率、双读分歧归因、平台独立校验 5 态分布与三阶段耗时/token。

4. **收尾汇报**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、第 3C-Shadow 状态、20 图对照结果、测试命令与退出码、Edge 验证与未开 `gate` 边界说明）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查 3C-Shadow 实测数据后再决定是否审批开启 3C-Gate，切勿执行 `git commit` 或 `git push`。
```
