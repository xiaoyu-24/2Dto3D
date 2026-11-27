# 机械图纸批量转 3D 平台（DeepSeek + CadQuery）

基于 `drawing-to-html` 技能与 DeepSeek 多模态视觉+工具推理的批量机械图纸转 3D Web 平台。支持批量上传 **PDF / PNG / JPG / WEBP** 机械图纸，由后台 Worker 自动驱动 DeepSeek 读图、局部放大核对、动态编写 CadQuery 2.8.0 实体脚本，在无外网隔离容器中导出封闭实体 **STEP**、独立回读校验尺寸，并生成可离线交互的单文件 **3D HTML** 与 **验收报告**。

## 核心特性

1. **网页端 DeepSeek 模型配置（仅项目管理员 `admin`）**：支持在页面配置 Anthropic 兼容（`/v1/messages`）或 OpenAI 兼容（`/v1/chat/completions`）协议、Base URL、模型名、API Key（服务端对称加密存储、仅脱敏回显）、思考模式与最大自修复步数，并内置一键多模态连通性探针测试。
2. **任意图纸动态建模闭环**：不再依赖写死模板；DeepSeek 通过受控工具（`get_drawing_text`、`zoom_region`、`build_and_verify_cad`、`request_user_confirmation`）自主精读图纸、编写建模代码并在校验报错时自动迭代修复。
3. **无网隔离 CAD 执行器（`cad-runner`）**：内置 `cadquery==2.8.0` 与 `drawing-to-html` 的 `build_cad.py` 及离线 Three.js 查看器，运行在 `internal: true` 无外网 Docker 网络、只读根文件系统和非 root（UID 65534）沙箱中，无需宿主机手工另启 CAD 进程。
4. **批量任务管理与在线 3D 预览**：支持多图批量上传、批次幂等防重、失败项局部重试、缺尺寸人工确认续跑、网页内安全沙箱 3D 交互预览，以及单件（HTML / STEP / 验收报告）与批量 ZIP 下载。

## 本地运行

需要 Docker Desktop / Docker Engine 与 Compose。复制 `.env.example` 为 `.env`，填写数据库密码与初始管理员账号密码（至少 12 位），然后执行：

```powershell
docker compose up -d --build mysql migrate api worker cad-runner web
docker compose ps
```

访问 <http://localhost:8080>，使用 `.env` 中的管理员账号登录：
1. 进入左侧 **「模型配置」** 填写并测试 DeepSeek API Key / 模型名（若已在 `.env` 中配置 `DEEPSEEK_API_KEY` 则自动作为回退可用）。
2. 进入 **「批量转化任务」** 批量上传 PDF 或图片图纸，等待后台自动转化完成后即可在页面 **「预览 3D」** 或下载 `.html` / `.step` / `.md` 验收报告与批量 ZIP。

## 主要接口

所有写操作（`POST` / `PUT` / `PATCH` / `DELETE`）均要求同源会话 Cookie 与 `X-Requested-With: drawing-web`。

| 接口 | 权限 | 用途 |
|---|---|---|
| `GET /api/projects/{id}/model-profiles` | 项目成员 | 查看项目已配置的多套模型供应商（仅 `admin` 可见地址与脱敏密钥） |
| `POST / PUT / DELETE /api/projects/{id}/model-profiles` | 仅 `admin` | 新增、编辑、删除多套模型供应商（支持 OpenAI 兼容与 Anthropic 兼容协议） |
| `POST /api/projects/{id}/model-profiles/{pid}/activate` | 仅 `admin` | 一键切换项目默认激活供应商 |
| `POST /api/projects/{id}/model-profiles/test` | 仅 `admin` | 执行多模态视觉+工具连通性实测探针 |
| `POST /api/batches/{id}/files` | `operator` / `admin` | 批量上传图纸（`workflow=dynamic` 支持 PDF/PNG/JPG/WEBP、可选 `profile_id` 与 `user_hint`） |
| `GET /api/tasks/{id}/dynamic` | 项目成员 | 查询动态转化步骤轨迹、局部放大图、STEP 回读校验表与生成源码 |
| `POST /api/tasks/{id}/dynamic/confirm` | `operator` / `admin` | 回答缺尺寸/多型号待确认问题并自动续跑 |
| `POST /api/tasks/{id}/dynamic/rerun` | `operator` / `admin` | 切换另一套已配置的模型供应商重新生成 3D（用于横向对比） |
| `GET /api/artifacts/{id}-html/preview` | 项目成员 | 在线安全沙箱预览离线单文件 3D HTML（`connect-src 'none'`） |
| `GET /api/artifacts/{id}/download` / `POST /api/projects/{id}/zip` | 项目成员 | 下载离线 HTML / STEP / 验收报告或批量打包 ZIP |

## 自动化测试

```powershell
$env:M12_PDF_PATH = 'D:/desktop/测试文件.pdf'
docker compose -f compose.yaml -f compose.test.yaml run --rm tests python -m pytest --ignore=tests/test_cad_runner_unit.py -v
```
