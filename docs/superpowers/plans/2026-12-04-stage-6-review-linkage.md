# 提案与实施方案：阶段 6（路线第 6 步）—— 审核页面尺寸、原图与 3D 联动

- **日期**：2026-12-04
- **状态**：已完成（2026-12-04；前置本地保底提交 `51f4a2b` 已落盘，阶段 6 4 项最小改动全部落地，宿主机 `65 passed`、容器 `120 passed, 10 skipped`、前端构建 `0`、Microsoft Edge 6 场景 E2E 全通过，改动留在 `feat/eval-testset` 待授权提交）
- **变更类型**：
  - 离线 3D 查看器新增被动 `postMessage` 联动桥与无条件零件索引（[cad_runner/assets/viewer.html](../../../cad_runner/assets/viewer.html)）
  - 版本图纸接口增量返回独立校验、零件清单与读图/盲审元数据（[backend/app/m2_versions.py](../../../backend/app/m2_versions.py)）
  - 前端原图定位高亮、分屏 2D↔3D 双向审核联动、四类出处徽章与「外观 / 内部视图」一键切换（[frontend/src/DrawingViewer.tsx](../../../frontend/src/DrawingViewer.tsx)、[PreviewModal.tsx](../../../frontend/src/PreviewModal.tsx)、[DynamicDetail.tsx](../../../frontend/src/DynamicDetail.tsx)、[main.tsx](../../../frontend/src/main.tsx)、[style.css](../../../frontend/src/style.css) + 新增纯工具模块 `frontend/src/reviewLinkage.ts`）
  - **不改数据库结构**（保持 `014_reading_spec_verify`）、**不改现有 `3C-Gate` 读图/盲审/建模管线**、**不涉及 FCStd**、**零额外建模 API Token 消耗**
- **前置基础**：阶段 0–3C-Gate 已全部完成并通过 20 图 `gate` 实测（[gate_3c_report.md](../../../output/eval/20261204-220351-convert/gate_3c_report.md)）；`build_cad.py`（[L389-L392](../../../cad_runner/scripts/build_cad.py#L389-L392)）已为全部部件写入 `stepPart`（即 `part_id`）与 `partRole`，`independent_verify.py`（[L172-L188](../../../cad_runner/scripts/independent_verify.py#L172-L188)）已为全部检查项（含技术要求）写入 `page`、`bbox`、`bbox_confidence`、`of`、`to`、`source`、`expected`、`tol`、`measured`、`status` 与 `detail`
- **关联文档**：[2d-to-3d-accuracy-roadmap.md](../../2d-to-3d-accuracy-roadmap.md)、[2026-12-02-accuracy-roadmap-implementation.md](2026-12-02-accuracy-roadmap-implementation.md)

---

## 1. 背景、核心痛点与设计原则

阶段 3A + 3C-Gate 已让每件新交付产物具备完整的结构化溯源信息（零件 `part_id` 与角色 `role`、原图页码与矢量/视觉 `bbox`、四类来源 `source` 与 5 态独立校验清单），但当前审核界面仍存在三处断点：

1. **分屏预览接口数据缺失**：[m2_versions.py](../../../backend/app/m2_versions.py#L292-L358) 的 `GET /api/versions/{version_id}/drawing` 仅返回旧版 `validation.{solids, checks, notes}`，未透出 `independent_verification`、`part_manifest`、`reading_version`/`reading_spec` 与 `review_diff`。
2. **原图无坐标框定位**：[DrawingViewer.tsx](../../../frontend/src/DrawingViewer.tsx) 支持平移、缩放、旋转，但尚不支持接收 `activeHighlight` 自动切页、在图纸坐标系叠绘 `bbox` 并居中缩放至目标标注。
3. **3D 预览无零件高亮与内外视图联动**：[viewer.html](../../../cad_runner/assets/viewer.html#L193) 仅在 `if(data.harness)` 时将网格写入 `meshes.set(p.stepPart, mesh)`，普通零件未建索引，也无被动联动接口；[PreviewModal.tsx](../../../frontend/src/PreviewModal.tsx#L454-L459) 中的 `<iframe>` 使用 `sandbox="allow-scripts"` 强隔离，必须设计适配沙箱 `opaque origin` 的安全 `postMessage` 通信机制。

### 关键领域契约与红线检查
- **离线单文件 100% 独立可用**：`viewer.html` 保持 CSP `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:`，零外网请求；双击本地 `.html` 时 `window.parent === window`，联动监听器完全静默，原有视角/棱线/剖切/线束省略按钮零回归。
- **严禁猜测高亮**：当检查项无可靠 `part_id` 对应（如 `unmatched`、`not_applicable`、`of=null` 的技术要求或 `part_id` 不在当前模型中）时，清空 3D 高亮并明确显示「无可靠零件对应」，**绝不按关键词或名称模糊猜测高亮任何零件**。
- **权限红线不变**：全局只读用户（`role="viewer"`）可完整使用跨页定位、3D 高亮、外观/内部视图切换与校验明细审查，不暴露确认、重跑、删除或模型供应商入口；非管理员依然不可见模型供应商配置。
- **不削弱沙箱隔离**：保留 `PreviewModal` iframe 的 `sandbox="allow-scripts"`（不放宽 `allow-same-origin`），通过严格校验 `e.source === window.parent`（子→父校验 `event.source === iframeRef.current?.contentWindow`）与 `cad3d:` 消息前缀实现双向鉴权。

---

## 2. 最小化技术方案

### 2.0 前置动作：本地保底提交阶段 3C-v2 + 3C-Gate（仅本地 commit，不 push、不部署）
- 在开工修改任何阶段 6 代码前，于 `feat/eval-testset` 上将已审查通过的阶段 3C-v2 + 3C-Gate 代码、测试与文档（共 17 个已修改文件 + `2026-12-04-stage-3c-gate-readiness.md`）做一笔干净的本地 `git commit` 保底；
- 严禁纳入 `nul`、`.env`、`eval/cases/`、`eval/drawings/`、`output/`、`*.local.md` 或本提案文件 `2026-12-04-stage-6-review-linkage.md`；严禁 `git push` 或线上部署。

### 2.1 后端接口增量扩展（[backend/app/m2_versions.py](../../../backend/app/m2_versions.py#L292-L358)）
在 `GET /api/versions/{version_id}/drawing` 中保持全部既有字段与权限守卫（`require_workspace_access` + `require_owner_if_own`）不变，做纯增量扩展：
1. SQL 同步查询 `r.validation_sha, r.reading_sha, r.reading_version, r.review_diff_sha, q.output_sha`。
2. `validation` 对象补充返回（存在时）：
   - `part_manifest`：`val_raw.get("part_manifest")`
   - `part_labels`：`val_raw.get("part_labels") or {}`
   - `independent_verification`：`val_raw.get("independent_verification")`
   - `internal_audit`：`val_raw.get("internal_audit")`
3. 顶层补充返回（旧任务安全降级为 `0` / `None`）：
   - `reading_version`：`int(dyn["reading_version"] or 0)`
   - `reading_spec`：`_read_checked_json(conn, dyn["reading_sha"])`
   - `review_diff`：`_read_checked_json(conn, dyn["review_diff_sha"])`

### 2.2 离线 3D 查看器联动桥（[cad_runner/assets/viewer.html](../../../cad_runner/assets/viewer.html#L176-L283)）
1. **无条件建立零件索引与原始态快照**：
   - 将 L193 `if(data.harness)meshes.set(p.stepPart,mesh);` 改为**无条件**写入 `meshes.set(p.stepPart, mesh)`，并同步维护 `partEntries`（记录 `stepPart`、`role: p.partRole || ''`、`mesh`、`edges`、`check`、`row`、初始材质色/透明/自发光/棱线参数及用户手工勾选状态 `userVisible`）。
2. **安全被动 `postMessage` 协议（零外网、兼容 `sandbox="allow-scripts"`）**：
   - 仅当 `window.parent !== window` 时启用双向消息；入站消息严格校验 `e.source === window.parent` 且 `e.data?.type?.startsWith('cad3d:')`；
   - 支持 4 条指令（均有明确回执，便于父页面状态同步与 Playwright 精确断言）：
     1. **`cad3d:ping`** → 立即回发 `{ type: 'cad3d:ready', partIds: [...meshes.keys()], partRoles: {...}, hasHarness: Boolean(data.harness) }`（消除 iframe 先于父监听器加载完的竞态）；启动完成时亦主动发送一次 `cad3d:ready`。
     2. **`cad3d:highlight`** `{ partIds: string[], focus?: boolean, requestId?: string }`：
        - 仅按 `meshes.has(id)` 精确匹配，**零模糊猜测**；
        - 命中非空时：目标零件施加钴蓝自发光强调（`emissive = 0x1f5fbf`, `emissiveIntensity = 0.42`, `opacity = 1`, 强调棱线并高亮 `#parts` 对应行），非目标零件统一半透明虚化（`opacity = 0.16`, `transparent = true`, `depthWrite = false`），使隐藏在胶壳/外模内部的插针与导体清晰透现；若 `focus !== false`，按当前世界坐标计算目标包围盒中心并平滑移动 `controls.target` 与适度缩放（兼容 `harnessView` 省略/全长态）；
        - 命中为空或 `partIds` 为空时：清空全部高亮并恢复原始材质，不猜测高亮任何零件；
        - 回发 `{ type: 'cad3d:highlightResult', requestId, requested, matched, unmatched }`。
     3. **`cad3d:internalView`** `{ enabled: boolean, hidePartIds?: string[], requestId?: string }`：
        - `enabled = true`：优先隐藏传入的有效 `hidePartIds`（前提是隐藏后仍至少保留 1 个可见零件）；否则自动按 `partRole` 隐藏 `outer_shell` / `cable_jacket`（若无则尝试 `metal_shell`，均保证至少保留 1 个内部零件可见）；若为单件或无外包覆件（如法兰板），自动开启剖切面 `clipEnabled = true`（位置 `0.50`）实现透视；同步更新 `#parts` 复选框与计数；
        - `enabled = false`：恢复各部件的 `userVisible` 与进入内部视图前的 `clipEnabled` 状态；
        - 回发 `{ type: 'cad3d:internalViewResult', requestId, enabled, mode: 'hide_outer' | 'clip' | 'appearance', hiddenPartIds }`。
     4. **`cad3d:reset`** `{ requestId?: string }`：清空高亮、退出内部视图、恢复全部可见性与原始视角 `setView(initialView)`，回发 `{ type: 'cad3d:resetResult', requestId, ok: true }`。

### 2.3 原图跨页定位与坐标框高亮（[frontend/src/DrawingViewer.tsx](../../../frontend/src/DrawingViewer.tsx)）
1. 新增导出类型 `DrawingHighlight` 与可选 prop `activeHighlight?: DrawingHighlight | null`：
   ```ts
   export type DrawingHighlight = {
     id: string;
     page: number;
     bbox: [number, number, number, number];
     confidence: 'vector_calibrated' | 'low_confidence_vision' | string;
     label: string;
   };
   ```
2. **与图像像素锁定的叠层容器**：将 `<img className="dv-img">` 与高亮框 `.dv-bbox-overlay` 置于同一个受 `transform: translate(...) scale(...) rotate(...)` 驱动的 `.dv-stage-layer` 内（尺寸等于 `imgSize.w × imgSize.h`），保证在缩放、拖拽与 90°/180°/270° 旋转下坐标框零漂移。
3. **置信度视觉双区分**：
   - `vector_calibrated`：实线钴蓝边框（`2px solid #2563eb`）+ 淡蓝底 + 标签标注「矢量精准」；
   - `low_confidence_vision`（或其他）：虚线琥珀边框（`2px dashed #d97706`）+ 淡琥珀底 + 标签标注「视觉估测」。
4. **自动居中与适度缩放**：当 `activeHighlight` 指向当前 `activeItem`（即 `activeItem.key === 'page-' + activeHighlight.page`）且图片已加载（含跨页切换触发 `onLoad` 场景），自动计算以 `bbox` 中心为视口中心、兼顾周边上下文的缩放倍数（夹紧在 `[fitScale * 1.35, 3.0]`）并定位平移；若当前不是目标页则不误绘框。

### 2.4 共享联动逻辑与审核工作区升级（`frontend/src/reviewLinkage.ts`、[PreviewModal.tsx](../../../frontend/src/PreviewModal.tsx)、[DynamicDetail.tsx](../../../frontend/src/DynamicDetail.tsx)、[main.tsx](../../../frontend/src/main.tsx)、[style.css](../../../frontend/src/style.css)）
1. **新增纯工具模块 `frontend/src/reviewLinkage.ts`**（逻辑单一来源，供 `PreviewModal` 与 `DynamicDetail` 共用）：
   - `getSourceBadgeMeta(source, ruleVersion?)`：统一四类出处文字与样式类：
     - `drawing` → `图纸事实`（实底钴蓝）
     - `rule` → `已审核规则`（青色，附版本号如 `规则 v1`）
     - `user_confirmed` → `人工确认`（绿色）
     - `inferred` → `模型推断`（琥珀虚框）
   - `resolveItemPartIds(item, availablePartIds)`：严格映射检查项到精确 3D `part_id`：
     - `status === 'unmatched' || status === 'not_applicable'` → `{ kind: 'none', partIds: [] }`；
     - `of === '*'` → `{ kind: 'whole', partIds: [] }`（整机整体尺寸，展示全模型而非局部高亮）；
     - 收集 `of`（字符串或数组）与 `touch` 的 `to`，严格按 `availablePartIds` 精确交集过滤；交集为空返回 `{ kind: 'none', partIds: [] }`，绝不模糊猜测。
   - `normalizeBbox(bbox)`：校验合法四元 `[x0, y0, x1, y1]` 并夹紧在 `[0, 1]`。
   - `formatExpectedWithTol(expected, tol)`：统一格式化期望值与对称/非对称公差（如 `48 ±0.35` 或 `150 +5/−0`）。
2. **升级 [PreviewModal.tsx](../../../frontend/src/PreviewModal.tsx)**：
   - 新增向后兼容的可选初始参数：`initialCompareOpen?: boolean`、`initialChecksOpen?: boolean`、`initialFocusItemId?: string | null`（[main.tsx](../../../frontend/src/main.tsx#L1295) 透传该可选配置，支持从任务详情一键带焦打开）；
   - 顶栏新增：
     - **「外观 / 内部视图」切换按钮**（`data-testid="toggle-internal-view"`，`aria-pressed`），驱动 `cad3d:internalView`，历史旧 HTML 未握手 `cad3d:ready` 时诚实禁用并给出提示；
     - 选中联动项或启用内部视图时显示**「清除联动 / 复位」**按钮（`data-testid="reset-linkage"`）；
     - 校验抽屉按钮文案升级为 `审核校验 (N)`（存在 `independent_verification` 时优先展示独立校验条数，并支持旧任务无缝回退到传统 `checks`）。
   - 校验抽屉升级为**可点选审核清单**：
     - 顶部展示覆盖摘要（`通过 / 未通过 / 人工确认 / 未匹配 / 不适用`）、`review_diff` 双读徽章、覆盖率免责声明及快速筛选（全部 / 异常与未匹配 / 人工确认 / 通过）；
     - 表格并列呈现：**检查项**（含 `P{page}`）、**出处**（四类徽章）、**期望与公差**、**实测**、**对应零件**（无可靠映射明确标 `无可靠零件对应`）、**结论与原因**；
     - 点击任意一行：同步触发左侧 `DrawingViewer` 跨页定位高亮 `bbox` + 右侧 3D iframe 发送 `cad3d:highlight`；若 `resolveItemPartIds` 返回 `none`，立即在联动状态条显式提示「无可靠零件对应，未猜测高亮 3D 零件」（`data-testid="linkage-no-part-notice"`）并清空 3D 高亮；若为历史旧版 HTML（未收到 `cad3d:ready`），原图定位照常生效且 3D 状态条如实提示旧视图暂不支持联动。
   - 保持 `iframe` `sandbox="allow-scripts"` 与 `ref` 严格来源校验（`event.source === iframeRef.current?.contentWindow`），挂载与 `onLoad` 时发送 `cad3d:ping` 握手。
3. **升级 [DynamicDetail.tsx](../../../frontend/src/DynamicDetail.tsx)**：
   - 统一 `STEP 校验` 页签内 `平台独立校验` 表格的四类出处徽章、期望/公差与原因展示；
   - 每行新增轻巧操作：**「定位原图」**（切至 `图纸对照` 并对 `DrawingViewer` 传递 `activeHighlight` 跨页高亮）与**「3D 联动」**（当 `data.version?.files.html` 存在时，一键打开分屏 `PreviewModal` 并自动选中该检查项完成 2D+3D 联动）。
   - 严格守住 `canWrite === false`（只读查看员）隐藏全部写入口、保留全部审查与联动交互的权限边界。

---

## 3. TDD 测试计划与验收条件

### 3.1 后端与 CAD 自动化测试（先 Red 后 Green）
1. **`backend/tests/test_cad_runner_unit.py`** 新增 2 项真实 CadQuery HTML 校验用例：
   - 非线束普通多部件模型生成的离线 HTML 中：`meshes.set(p.stepPart, mesh)` 无条件存在、每个部件含 `stepPart` 与 `partRole`、含 `cad3d:highlight`/`cad3d:internalView`/`cad3d:reset`/`cad3d:ping` 协议处理与 `e.source !== window.parent` 守卫、保持 CSP `default-src 'none'` 且不含任何外网 URL；
   - 线束模型生成的离线 HTML 同时保留 `harness-view.js` 与 `cad3d:` 联动桥，无语法冲突。
2. **`backend/tests/test_dynamic_pipeline.py`** 新增 2 项接口与权限用例：
   - `GET /api/versions/{version_id}/drawing` 对 3C 任务完整返回 `independent_verification`（含 `bbox`/`page`/`source`/`of`/`status`/`detail`）、`part_manifest`、`reading_version`、`reading_spec`、`review_diff` 与原有 `images`/`validation.checks`；对旧任务向后兼容不报错；
   - 全局只读用户（`role="viewer"`, `task_scope="all"`）可正常访问 `GET /api/versions/{version_id}/drawing` 返回 200，跨主 `own` 操作员仍返回 404。
3. **前端构建校验**：`npm --prefix frontend run build`（含 `tsc --noEmit && vite build`）退出码 `0`。

### 3.2 Microsoft Edge 全场景 E2E 验收（Playwright 显式指定 `channel="msedge"`）
搭建或复用真实多页 PDF（≥2 页）与多部件 3D 模型（含 `outer_shell`、`pins`、`conductors`，以及含 `verified_pass`、`verified_fail`、`manual_required`、`unmatched` 与四类 `source` 的独立校验数据），用 **Microsoft Edge（`channel="msedge"`）** 逐项验证路线图第 6 步全部 6 条验收条件：
1. **跨页原图定位**：点击位于第 2 页的检查项 → `DrawingViewer` 自动切换至 `page-2`、绘制正确类型的 `bbox` 高亮框（实线钴蓝 vs 虚线琥珀）并自动居中缩放。
2. **3D 零件精确高亮**：点击对应 `pins` 的检查项 → 验证父窗收到 `{ type: 'cad3d:highlightResult', matched: ['pins'] }` 且 3D 画布像素/状态发生预期变化。
3. **外观 / 内部视图一键切换**：点击「内部视图」→ 验证收到 `cad3d:internalViewResult`（`mode: 'hide_outer'` 且 `hiddenPartIds` 含 `outer_shell`，或在单件模型上为 `'clip'`），再次点击恢复外观视图。
4. **无可靠映射绝不猜测**：点击 `unmatched` 与 `of=null` 的 `manual_required` 项 → 显式呈现「无可靠零件对应」提示、收到 `matched: []`、未高亮任何零件。
5. **四类出处徽章 + 全局只读用户权限 + 响应式布局**：验证 4 类出处徽章区分清晰；以全局只读用户（`viewer`）登录走完“定位原图 → 高亮 3D → 切换内部视图 → 查看原因”完整审核流程且无任何编辑/重跑/模型供应商控件；`1024×768` 与 `900×700` 下无水平溢出；结束后清理临时 E2E 测试数据。
6. **离线单文件 HTML 本地直开回归**：直接以 `file://` 在 Microsoft Edge 中打开导出的离线 `.html` 文件，断言零 console error、零 page error、零外网请求，且原有视角下拉、棱线、剖切与（线束）省略按钮均正常工作。

---

## 4. 获批后可直接复制给执行方的开工提示词

> 若你批准本提案，直接复制以下提示词发给执行方即可（会先为阶段 3C-v2 + 3C-Gate 做本地保底提交，再按 TDD 实施阶段 6 并完成 Microsoft Edge 全场景验收；严禁推送与线上部署）。

```markdown
确定，开工执行提案 `docs/superpowers/plans/2026-12-04-stage-6-review-linkage.md`（先为已验收的阶段 3C-v2 + 3C-Gate 做一笔本地保底 `git commit`，再以 TDD 实施路线第 6 步：审核页面尺寸、原图与 3D 联动）。请严格遵循仓库 `AGENTS.md` 与 TDD 规范：

1. **分支核查与阶段 3 收口本地保底提交（仅本地提交，严禁 push / 部署）**：
   - 运行 `git status --short --branch`，确认位于 `feat/eval-testset`（非 `dev`/`local`/`master`）。
   - 仅暂存已审查通过的阶段 3C-v2 + 3C-Gate 改动文件（17 个已修改代码/测试/文档文件 + `docs/superpowers/plans/2026-12-04-stage-3c-gate-readiness.md`），**严禁暂存** `nul`、`.env`、`eval/cases/`、`eval/drawings/`、`output/`、`*.local.md` 或 `docs/superpowers/plans/2026-12-04-stage-6-review-linkage.md`。
   - 用 `git diff --cached --stat` 复核暂存列表纯净后，执行一笔本地保底 `git commit`（如 `feat(stage3c): converge reading spec v2, fix harness/review blockers, enable gate mode`），并记录新 commit hash。
   - **全程严禁 `git push`、线上 GCP 部署，不改数据库迁移（保持 `014_reading_spec_verify`），不涉 FCStd，严禁触碰根目录 `nul`。**

2. **先写失败测试（Red），再按提案第 2 节实施 4 项最小改动（Green）**：
   - **2.1 后端 `backend/app/m2_versions.py`**：
     - 扩展 `GET /api/versions/{version_id}/drawing`（保留全部既有字段与 `require_workspace_access` + `require_owner_if_own` 权限守卫），在 `validation` 增量返回 `part_manifest`、`part_labels`、`independent_verification`、`internal_audit`，顶层增量返回 `reading_version`、`reading_spec`、`review_diff`（旧任务安全降级）。
     - 先在 `backend/tests/test_dynamic_pipeline.py` 补全返回结构、旧任务兼容与全局只读 `viewer`/`own` 隔离测试。
   - **2.2 离线 3D 查看器 `cad_runner/assets/viewer.html`**：
     - 无条件将所有部件写入 `meshes.set(p.stepPart, mesh)`，记录 `partRole`、初始材质参数与用户勾选可见性 `userVisible`。
     - 保留 CSP `default-src 'none'` 与零外网请求；仅在 `window.parent !== window` 且 `e.source === window.parent` 下处理 `cad3d:ping`、`cad3d:highlight`（精确匹配 `partIds`，命中件钴蓝强调、非目标件半透明虚化透现内部件，支持 `focus` 聚焦；命中为空清空高亮，绝不猜测）、`cad3d:internalView`（隐藏 `outer_shell`/`cable_jacket` 或兜底开启剖切，恢复时还原用户勾选状态）与 `cad3d:reset`，并返回对应 `*Result` 回执。
     - 先在 `backend/tests/test_cad_runner_unit.py` 补全普通多部件与线束离线 HTML 的结构/协议/零外网测试。
   - **2.3 原图定位高亮 `frontend/src/DrawingViewer.tsx`**：
     - 新增可选 `activeHighlight` prop（`id`、`page`、`bbox`、`confidence`、`label`）；将 `<img>` 与 `.dv-bbox-overlay` 置于同一变换层内，保证缩放/拖拽/旋转零漂移；区分 `vector_calibrated`（实线钴蓝）与 `low_confidence_vision`（虚线琥珀）视觉与文字标注；切换至目标页加载后自动居中并适度缩放。
   - **2.4 共享联动逻辑与审核工作区（新增 `frontend/src/reviewLinkage.ts`，更新 `PreviewModal.tsx`、`DynamicDetail.tsx`、`main.tsx`、`style.css`）**：
     - `reviewLinkage.ts` 统一 `getSourceBadgeMeta()`（`图纸事实` / `已审核规则` / `人工确认` / `模型推断` 四类徽章）、`resolveItemPartIds()`（严守不猜测红线，`unmatched`/`not_applicable`/空映射返回 `none`，`of="*"` 返回 `whole`）、`normalizeBbox()`、`formatExpectedWithTol()`。
     - `PreviewModal.tsx` 保持 `iframe` `sandbox="allow-scripts"` 并严格校验 `event.source === iframeRef.current?.contentWindow`；挂载与 `onLoad` 触发 `cad3d:ping` 握手（旧 HTML 未握手时原图定位照常可用、3D 诚实降级提示）；新增「外观 / 内部视图」一键切换、`审核校验` 可点选抽屉（含 5 态摘要、双读徽章、状态筛选、四类出处徽章、期望/公差/实测/原因并列、点击同步定位原图与高亮 3D 零件，以及 `none` 时显式提示「无可靠零件对应，未猜测高亮 3D 零件」）。
     - `DynamicDetail.tsx` 统一四类出处徽章，并在独立校验表每行提供「定位原图」与「3D 联动」（带 `initialCompareOpen`/`initialChecksOpen`/`initialFocusItemId` 直达分屏联动）；只读 `viewer` 可完整审查联动且不暴露写/模型配置入口。

3. **全量验证与 Microsoft Edge 6 场景 E2E（全部记录命令与退出码）**：
   - 宿主机 CAD 与评测单测：`PYTHONPATH=backend python -m pytest --noconftest --basetemp=output/tmp-pytest backend/tests/test_cad_runner_unit.py backend/tests/test_internal_audit_unit.py backend/tests/test_independent_verify_unit.py backend/tests/test_agent_runner_unit.py backend/tests/test_eval_score_unit.py backend/tests/test_reading_spec_and_review_unit.py -v`
   - 容器后端全量集成测试：`docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest -v -p no:cacheprovider --ignore=tests/test_cad_runner_unit.py --ignore=tests/test_eval_score_unit.py --ignore=tests/test_internal_audit_unit.py --ignore=tests/test_independent_verify_unit.py`
   - 前端构建：`npm --prefix frontend run build`
   - 重建本地栈并健康检查：`docker compose up -d --build`（验证 `/api/health` 200、`READING_PIPELINE_MODE=gate`、`alembic_version = 014_reading_spec_verify`）。
   - **Microsoft Edge E2E（Playwright 显式指定 `channel="msedge"`）** 逐项验证提案第 3.2 节全部 6 条场景：
     1. 多页 PDF 跨页点击检查项 → 自动切至第 2 页、绘制实/虚线 `bbox` 并居中缩放；
     2. 点击有效 `part_id` 项 → 收到 `cad3d:highlightResult` 精确命中且 3D 视图高亮生效；
     3. 切换「外观 / 内部视图」→ 收到 `cad3d:internalViewResult`（外包覆隐藏或剖切生效）且可恢复；
     4. 点击 `unmatched` / 无零件 `manual_required` 项 → 明确显示「无可靠零件对应」、`matched: []` 不误高亮；
     5. 四类出处徽章清晰区分、全局只读 `viewer` 完整可用且无写/模型入口、`1024×768` & `900×700` 无溢出；
     6. 直接用 Edge 打开本地 `file://` 离线导出 `.html` → 零 console/page 报错、零外网请求、原有交互按钮全部正常。
     - 验证完毕后彻底清理临时 E2E 测试数据。

4. **收尾汇报**：
   - 同步更新 `docs/2d-to-3d-accuracy-roadmap.md`（进度快照、第 6 步状态、实际执行命令与退出码、验收摘要）。
   - 关键节点汇报完成百分比、预计剩余时间和下一步动作；完成后停下等待我审查，切勿执行阶段 6 的 `git commit`、`git push` 或线上部署。
```
