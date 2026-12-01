# 2Dto3D 前端视觉升级实施方案：极简工程白（Linear Light / Vercel）

- **日期**：2026-12-01
- **适用分支**：`feat/ui-workbench`（执行前先运行 `git status --short --branch` 确认，严禁覆盖或还原已有未提交改动）
- **变更类型**：纯前端视觉与布局精修（零后端 API、零数据库、零建模/3D 查看器逻辑改动）
- **前置参考**：本地服务地址 `http://localhost:8080`；完整风格对照原型见 `C:/Users/15692/.gemini/antigravity/brain/f0553672-cfc9-47c3-b37a-590206ea2ed0/style-proposals.html`（`linear-light` 方案）

---

## 1. 改造目标

1. **全站切换为「极简工程白（Linear Light / Vercel）」风格**：
   - 取消旧版深黑侧栏（`#15191f`）与传统 ERP 蓝（`#1f5fbf`）；
   - 采用柔和极浅灰画布 `#f7f8fa` + 纯白悬浮微影卡片 `#ffffff` + `12px` 卡片圆角 / `8px` 控件圆角 + 极细低对比边框 `#e6e8ec`；
   - 主操作按钮改用**石墨黑 `#111827`**，**电光钴蓝 `#2563eb`** 仅用于运行态、选中高亮与焦点环。
2. **移除顶栏全局状态胶囊（`.topbar-counts`）**：
   - 删除顶栏中间的「进行中 / 待确认 / 失败」三个状态胶囊，让顶栏仅保留左侧标题/项目信息与右侧用户名菜单。
3. **左侧主导航栏（`aside.rail`）下移 + 每个选择按钮加高**：
   - 侧栏改为浅色融合风格，与画布 `#f7f8fa` 浑然一体；
   - 导航列表 `.nav-list` 在顶部标志下方整体下移（默认 `margin-top: 28px`），不再贴顶显得过高；
   - 每一个导航按钮 `.nav-button` 加高至 `min-height: 50px`（间距 `gap: 8px`），点击更舒适、视觉节奏更舒展。

---

## 2. 影响范围与红线约束

### 仅修改以下 2 个文件
1. `frontend/src/main.tsx`
2. `frontend/src/style.css`

### 严禁改动与必须保留的既有约定
- **不得修改**后端代码、数据库迁移、`cad_runner/`、`PreviewModal.tsx` 内的深色 3D 视口区域。
- **保留全部已有 UI 精简与权限契约**：
  - 普通用户隐藏左侧「模型供应商」导航、移动端对应入口、新建批次区供应商下拉框及详情页供应商列表；
  - 顶栏无 `?` 快捷键速查按钮与弹窗；
  - 右上角账号按钮仅显示用户名 + `▾`（不恢复角色胶囊）；
  - 任务列表中仅 `stage_state === 'running'` 的任务行展示进度条，排队中任务不显示进度条；
  - 新用户用 `888888` 登录后先进入完整工作台再弹出不可跳过的强制改密弹窗；
  - 浏览器放大 125%–175%（视口宽 `721px–1279px`）仍保持左侧批次栏 + 右侧任务表左右并排布局，不堆叠到上方；
  - 不执行 `git commit` / `git push`（除非用户另行明确授权）。

---

## 3. 详细改动清单

### 3.1 `frontend/src/main.tsx`

1. **删除顶栏状态计数区**：
   - 移除 `<div className="topbar-counts" aria-label="全局任务状态计数">...</div>` 整个区块（原约 L1014–L1042）。
2. **清理仅服务于 `.topbar-counts` 的无用变量与函数**（避免 `tsc --noEmit` 报错）：
   - 删除 `globalFailedCount`（原约 L607）；
   - 删除 `jumpToWorkbenchFilter`（原约 L857–L861）；
   - **保留** `globalActiveCount`、`globalConfirmCount`、`sidebarActiveCount`，左侧「工作台」导航按钮上的 `.rail-badge` 仍继续使用它们。

---

### 3.2 `frontend/src/style.css`

#### A. 全局 `:root` 设计 Token
```css
:root {
  /* Brand / Accent: 石墨黑主操作 + 电光钴蓝点缀 */
  --brand-950: #090d16;
  --brand-900: #111827;
  --brand-800: #1f2937;
  --brand-700: #1d4ed8;
  --brand-600: #2563eb;
  --brand-500: #3b82f6;
  --brand-100: #dbeafe;
  --brand-50: #eff6ff;

  --primary-bg: #111827;
  --primary-hover: #27303f;

  /* Neutral Surfaces */
  --bg-canvas: #f7f8fa;
  --bg-surface: #ffffff;
  --bg-subtle: #f9fafb;
  --bg-muted: #f2f4f7;
  --border: #e6e8ec;
  --border-strong: #d0d5dd;

  /* Typography */
  --text-primary: #0f172a;
  --text-secondary: #475467;
  --text-muted: #8492a6;

  /* Semantic Status (柔底微胶囊 + 清晰文字) */
  --info-bg: #eff6ff;
  --info-text: #1d4ed8;
  --info-dot: #2563eb;
  --info-border: #bfdbfe;

  --ok-bg: #ecfdf3;
  --ok-text: #067647;
  --ok-dot: #17b26a;
  --ok-border: #abefc6;

  --warn-bg: #fffaeb;
  --warn-text: #b54708;
  --warn-dot: #f79009;
  --warn-border: #fedf89;

  --err-bg: #fef3f2;
  --err-text: #b42318;
  --err-dot: #f04438;
  --err-border: #fecdca;

  /* Radii */
  --r-sm: 6px;
  --r-md: 8px;
  --r-lg: 12px;
  --r-pill: 999px;

  /* Elevation */
  --shadow-sm: 0 1px 2px rgba(16, 24, 40, 0.04), 0 4px 12px rgba(16, 24, 40, 0.03);
  --shadow-md: 0 8px 24px rgba(15, 23, 42, 0.08), 0 1px 2px rgba(15, 23, 42, 0.04);
  --shadow-lg: 0 24px 60px rgba(15, 23, 42, 0.18);

  /* Layout Dimensions */
  --rail-w: 64px;
  --rail-w-expanded: 214px;
  --topbar-h: 56px;
  --row-h: 50px;
  --ctl-h: 36px;
  --ctl-h-sm: 32px;
  --fs-body: 14.5px;
  --fs-table: 14px;
  --fs-h1: 19px;
  --fs-h2: 16.5px;
}
```

#### B. 基础控件（按钮 / 输入框 / 焦点）
- **默认主按钮 `button`**：背景改用 `var(--primary-bg)`（`#111827`），悬停 `var(--primary-hover)`（`#27303f`），圆角 `var(--r-md)`（`8px`），轻阴影 `0 1px 2px rgba(16, 24, 40, 0.12)`。
- **次级按钮 `button.secondary` / `.button-link.secondary`**：白底 `#ffffff` + `1px solid var(--border)` + 文字 `var(--text-primary)`，悬停 `var(--bg-muted)` + `var(--border-strong)`。
- **输入框 `input`/`select`/`textarea`**：圆角 `var(--r-md)`，白底，聚焦边框 `var(--brand-600)` + 柔光环 `0 0 0 3px rgba(37, 99, 235, 0.12)`。
- **状态胶囊/标签**：统一 `white-space: nowrap`，避免“AI 读图建模中”等状态文字折行；圆角采用 `var(--r-pill)`。

#### C. 左侧主导航栏 `aside.rail`（核心要求：浅色 + 下移 + 按钮加高）
- **容器**：
  - `background: var(--bg-canvas)`（`#f7f8fa`），`color: var(--text-secondary)`，`border-right: 1px solid transparent`（或极淡 `rgba(15, 23, 42, 0.04)`），`padding: 0 10px 12px`。
- **顶部标志 `.wordmark`**：
  - 高度与顶栏齐平 `height: var(--topbar-h)`（`56px`），文字 `var(--text-primary)`，箭头/强调 `var(--brand-600)`。
- **导航组下移 `.nav-list`**：
  - `margin-top: 28px;`（让导航菜单明显低于顶栏与主卡片顶沿，不再贴顶显得过高）；
  - `gap: 8px;`（拉开每个按钮之间的纵向呼吸感）。
- **导航按钮加高 `.nav-button`**：
  - `min-height: 50px;`（原 `42px` → 加高至 `50px`）；
  - `border-radius: 10px;`；
  - 默认态：`background: transparent; color: #525866; font-weight: 500;`；
  - 展开态：`justify-content: flex-start; padding: 0 14px; gap: 11px;`；
  - 悬停态：`background: rgba(15, 23, 42, 0.05); color: var(--text-primary);`；
  - 选中态 `.nav-button.active`：
    - `background: #ffffff;`
    - `color: var(--text-primary);`
    - `border-color: var(--border);`
    - `box-shadow: 0 1px 3px rgba(16, 24, 40, 0.06), 0 1px 2px rgba(16, 24, 40, 0.04);`
    - `font-weight: 650;`
    - 图标颜色 `aside.rail .nav-button.active svg { color: var(--brand-600); }`；
  - 徽标 `.rail-badge`：在浅色侧栏上使用柔和蓝底 `var(--info-bg)` + 蓝字 `var(--info-text)`（警告时 `var(--warn-bg)` + `var(--warn-text)`），收起态保持醒目小圆点数字徽标。
- **底部收起/展开按钮 `.rail-footer` & `.rail-toggle`**：
  - 顶部分隔线改为 `1px solid var(--border)`；
  - `.rail-toggle` 改为浅色按钮（`color: var(--text-muted)`，`min-height: 42px`，悬停 `rgba(15, 23, 42, 0.05)` + `var(--text-primary)`）。
- **移动端导航抽屉 `.mobile-nav-drawer`**：
  - 同步改为白底 `var(--bg-surface)` + `border-bottom: 1px solid var(--border)` + 浅色项与 `var(--brand-50)` 激活态。

#### D. 顶栏 `.topbar`
- 移除 `.topbar-counts`、`.topbar-count` 及相关媒体查询样式。
- `.topbar` 背景改为 `rgba(247, 248, 250, 0.88)` + `backdrop-filter: blur(10px)` + `border-bottom: 1px solid var(--border)`，`padding: 0 20px`。
- `.account-trigger` 改为纯白圆角按钮（`background: #ffffff; border: 1px solid var(--border); border-radius: var(--r-md); padding: 5px 12px;`），仅展示用户名 + `▾`。

#### E. 工作台双栏悬浮卡片与任务表
- **外层容器 `.workbench`**：
  - 桌面态增加四周留白与栏间距：`padding: 12px 16px 16px 12px; gap: 14px; background: var(--bg-canvas);`；
  - 确保 `box-sizing: border-box; height: 100%; min-height: 0;`，不产生页面外层双滚动条。
- **左侧批次栏 `.batch-rail`**：
  - 升级为独立纯白悬浮卡片：`background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow-sm); overflow: hidden;`；
  - `.batch-rail-top`：`padding: 12px; border-bottom: 1px solid var(--border);`；
  - `.batch-new-btn`：`min-height: 42px; border-radius: var(--r-md);`（继承石墨黑主按钮）；
  - `.batch-item`：`padding: 11px 12px; border-radius: var(--r-md); border-left: 0;`；选中态 `.batch-item.is-selected` 使用柔底 `background: var(--brand-50); color: var(--brand-700);`，取消生硬左竖线。
- **右侧任务卡片 `.workbench-center`**：
  - 同样升级为独立纯白悬浮卡片：`background: var(--bg-surface); border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow-sm); overflow: hidden;`；
  - 工具栏 `.workbench-toolbar`：`padding: 12px 16px;`；分段筛选 `.segmented-filter` 圆角 `var(--r-md)`，激活态白卡加微影；
  - 表头 `.task-table thead th`：浅灰底 `var(--bg-subtle)`、字号 `12.5px`、上/下边柔细；
  - 表格行 `tr.task-tr`：行高 `50px`，悬停 `background: #f8fafc`，选中态柔蓝底 `var(--brand-50)`；
  - 行内运行进度条 `.task-inline-progress`：高度 `4px`、圆角 `999px`、宽度 `96px`，流光动画，仍仅对 `stage_state === 'running'` 渲染；
  - 操作列 `.task-actions-cell`：`gap: 6px; flex-wrap: nowrap;`，确保按钮不折行。

#### F. 其余页面与登录页统一适配
- **登录页（`.login-shell` / `.intro` / `.login-card`）**：
  - 左侧 `.intro` 背景改纯白 + 极淡灰网格 `rgba(15, 23, 42, 0.045)`，特性卡 `.spec-item` 改圆角 `10px` + 微影；
  - 右侧 `.login-card` 改圆角 `14px` + `var(--shadow-md)`，登录主按钮为石墨黑 `min-height: 42px`。
- **通用卡片 `.card`、成品库、模型供应商、用户与权限、各类弹窗**：
  - 自动继承新 `:root` Token（`--r-lg: 12px`、`--shadow-sm`、`--border`、`--primary-bg`），并检查 `.access-tab.is-active`、`.access-pill`、`.action-chip` 等细部确保对比度与圆角统一。
- **响应式断点检查**：
  - `max-width: 1279px`：保持两栏布局，适当收紧 `.workbench` padding（`10px 12px 12px 10px`）与 `gap: 10px`；
  - `max-width: 1120px`：侧栏自动收起宽度为 `var(--rail-w)`（`64px`），按钮仍维持 `min-height: 50px`；
  - `max-width: 720px`：保持移动端单栏与抽屉导航，`.workbench` 取消外层圆角边距防止小屏浪费空间。

---

## 4. 验证与验收标准

1. **类型与前端构建**：
   - 执行 `docker compose up -d --build web`（内部会执行 `tsc --noEmit && vite build`），必须退出码 `0` 且无 TypeScript 报错。
2. **补丁卫生检查**：
   - 执行 `git diff --check`，退出码 `0`。
3. **Microsoft Edge 实测（Playwright 必须显式指定 `channel="msedge"`，禁用 Chrome）**：
   - 打开 `http://localhost:8080`，分别截图并检查：
     - **登录页**：极简工程白风格、网格细腻、卡片微影、石墨黑主按钮；
     - **工作台（1440×900，侧栏展开 & 收起态）**：
       - DOM 断言 `.topbar-counts` 不存在（`count === 0`）；
       - 断言 `aside.rail` 背景为浅色（非深黑），`.nav-list` 顶部相对窗口下移明显（`rect.top >= 80px`）；
       - 断言所有可见 `.nav-button` 的实测高度 `>= 50px`；
       - 断言批次栏与任务表均为圆角悬浮白卡，无外层多余纵向滚动条；
       - 断言所有状态胶囊不折行、操作按钮单行整齐；
     - **工作台（1024×640，模拟浏览器放大 125%–150%）**：批次栏与任务表保持左右并排不堆叠；
     - **成品库 & 用户与权限页**：卡片、表格、弹窗视觉统一，无样式错位；
     - 全程 `console.error` 与 `pageerror` 为 `0`。
   - 肉眼查看每一张实测截图确认美观度后再交付汇报。
