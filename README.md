<p align="center">
  <img src="frontend/public/logo.png" alt="A4S" width="160" />
</p>

<h1 align="center">A4S · Agent For Students</h1>

<p align="center">
  面向大学生的个人学习助手：把课程资料变成可问答、可出题、可复习的知识底座。
</p>

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-0.2.0-2563EB?style=flat-square" />
  <img alt="local first" src="https://img.shields.io/badge/Data-Local--First-0EA5E9?style=flat-square" />
  <img alt="python" src="https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white" />
  <img alt="fastapi" src="https://img.shields.io/badge/FastAPI-0.115-009688?style=flat-square&logo=fastapi&logoColor=white" />
  <img alt="react" src="https://img.shields.io/badge/React-18-61DAFB?style=flat-square&logo=react&logoColor=20232A" />
  <img alt="typescript" src="https://img.shields.io/badge/TypeScript-5.7-3178C6?style=flat-square&logo=typescript&logoColor=white" />
  <img alt="vite" src="https://img.shields.io/badge/Vite-6-646CFF?style=flat-square&logo=vite&logoColor=white" />
  <img alt="tauri" src="https://img.shields.io/badge/Tauri-2-24C8DB?style=flat-square&logo=tauri&logoColor=white" />
  <img alt="sqlite" src="https://img.shields.io/badge/SQLite-FTS5%20%2B%20vec-003B57?style=flat-square&logo=sqlite&logoColor=white" />
  <img alt="windows" src="https://img.shields.io/badge/Desktop-Windows%20x64-0078D4?style=flat-square&logo=windows&logoColor=white" />
  <img alt="status" src="https://img.shields.io/badge/status-active-22C55E?style=flat-square" />
  <img alt="prs" src="https://img.shields.io/badge/PRs-welcome-8B5CF6?style=flat-square" />
</p>

<p align="center">
  全部数据留在本机——资料、笔记、练习、报告都写进单个 SQLite（开发态 <code>backend/data/app.db</code>，桌面版 <code>%APPDATA%\com.a4s.client\app.db</code>），只有调用模型时才会联网。
</p>

<p align="center">
  <a href="#系统架构">系统架构</a> ·
  <a href="#能做什么">能力</a> ·
  <a href="#界面与使用说明">界面</a> ·
  <a href="#技术栈">技术栈</a> ·
  <a href="#桌面版windows">桌面版</a> ·
  <a href="#常见问题">FAQ</a>
</p>

> 本项目按 **SDD（规约驱动开发）** 推进：先写规约再写代码，实现与规约冲突时先改规约。产品规约见 [docs/PRD_v2.md](./docs/PRD_v2.md)，旧版 [docs/PRD.md](./docs/PRD.md) 作为历史基线保留。

<p align="center">
  <img src="docs/screenshots/01-overview.png" alt="A4S 学习概览" width="920" />
</p>

## 系统架构

浏览器（开发态）或 Tauri 内嵌 WebView（桌面版）调用本地 FastAPI 进程，进程内直接读写 SQLite（关系表 + FTS5 + sqlite-vec），不经过独立服务端。知识库（KB）是索引隔离单位：一个 KB 一套嵌入模型、维度与检索阈值；资料、题目、笔记、回顾都按 `kb_id` 归属。

原文件落在数据目录的 `uploads/`，解析图片落在 `images/`；嵌入默认走本地 BGE，LLM 与 SMTP 是外部依赖。桌面版由 Tauri 拉起 Python sidecar，监听 `127.0.0.1:18765`。

---

## 能做什么

| 能力 | 说明 |
|---|---|
| **知识库** | 新建 / 改名 / 归档 / 删除 / 重建索引 / 测试连接；侧栏始终可切换当前知识库（单库时也保留入口） |
| **资料入库** | PDF / Word / PPTX / PPT / Markdown / 粘贴文本；同 KB 按内容指纹去重；删除前提示影响的 chunk 与错题溯源 |
| **检索与问答** | 向量 + 全文双路召回（RRF），回答带 `[n]` 角标，可点开原文片段；`empty` / `no_match` 分状态提示；按问题自动路由到相关 KB |
| **错题提醒** | 命中片段若关联未掌握错题，文末附注提醒，可打开错题卡片重练或标记已掌握 |
| **电子笔记** | 从已入库资料的内容段、粘贴文本或上传文件起草，模板固定结构（章节摘要 / 概念卡 / 代码笔记 / 公式清单），草稿→定稿两态，支持 Markdown 编辑与双栏预览 |
| **检测题** | 单选 / 多选 / 判断 / 简答四种题型，按 KB / 手动文档 / 近 N 天出题，每题附解析与来源校验 |
| **作答与判分** | 客观题自动判分，简答题自评；支持断点续答、自动保存、未答提醒 |
| **错题本** | 答错自动收录，按题目去重累加次数；快照自包含；可按 KB 筛选 |
| **复习调度** | 新错题次日进到期队列，按 FSRS 推进一步间隔；可标记已掌握移出队列 |
| **回顾报告** | 聚合 7 / 14 / 30 天的资料与练习，按 KB 输出新增资料、练习情况、错题整理、薄弱点与复习建议 |
| **定时与邮件** | 每周定时生成回顾并发送到邮箱；可关闭；失败会记录原因并在界面提示 |
| **可配置** | LLM / Embedding / SMTP / 定时任务均可在界面配置，密钥打码显示，支持「测试连接」与「测试登录」 |

## 界面与使用说明

以下截图来自当前版本（默认浅色主题），按日常使用顺序排列。

### 概览：今天先学什么

![概览](./docs/screenshots/01-overview.png)

- 打开即落在概览：顶部是问候与当前知识库，中间五个数字分别是知识库、资料、题目、错题和今日到期。
- 「最近资料 / 最近到期」直接列出要处理的文件与错题，点「全部」进入对应页面。
- 今日到期可以直接去复习，进入错题本的到期队列。

### 知识库：把课程资料放进来

![知识库](./docs/screenshots/02-library.png)

- 左上角切换知识库；同一门课的资料放同一个库，问答和出题都从这里取。
- 「导入资料」支持 PDF / Word / Markdown / PPTX 和粘贴文本；重复文件按内容指纹自动跳过。
- 资料列表显示大小、片段数与解析状态；删除前会提示影响的片段与错题溯源。

### 问答：回答带来源

![问答](./docs/screenshots/03-chat.png)

- 顶部选择会话、提问范围与模型，也可以直接输入问题；支持上传图片提问。
- 回答里的 `[n]` 角标对应资料原文，点击即可展开来源片段；问题涉及多个知识库时会自动路由。
- 支持新建 / 删除会话；删除会话会连同消息和图片一起清掉。

### 练习：出题、作答与判分

![练习](./docs/screenshots/04-practice.png)

- 按知识库、手动选题或近 N 天出题，题量 1–30 道，题型可选单选 / 多选 / 判断 / 简答。
- 作答过程自动保存，支持断点续答；交卷后客观题自动判分，简答题自评。
- 右侧「未完成的练习」可以继续上次进度。

### 错题本：到期复习

![错题本](./docs/screenshots/05-wrongbook.png)

- 「今日到期」按 FSRS 给出今天该复习的题；「错题记录」保留全部错题。
- 选择题直接标出正确选项，并用「你的答案 → 正确答案」对比；答错自动收录，同一题只累加次数。
- 可以单题重练、批量重练、标记已掌握，或「已会，不再练」直接移出错题本。

### 笔记：从草稿到定稿

![笔记](./docs/screenshots/09-notes.png)

- 从已入库资料的内容段、粘贴文本或上传文件起草，按固定结构生成章节摘要、概念卡、代码笔记和公式清单。
- 支持草稿 / 定稿两态，可编辑 Markdown、切换编辑 / 双栏 / 预览；笔记不会回灌知识库，避免自己写的内容被当作资料引用。

### 回顾：7 / 14 / 30 天报告

![回顾](./docs/screenshots/06-review.png)

- 选择时间窗生成回顾，汇总新增资料、练习情况、错题整理、薄弱点与复习建议。
- 可以推送到设置里的邮箱；SMTP 未配置时只保存在本地。

### 设置：模型与通知

![设置](./docs/screenshots/07-settings.png)

- 管理对话模型（可标记「支持视图解析」）与资料检索用的嵌入模型，支持测试连接、设为默认。
- 邮件推送、定时回顾与默认嵌入都在这里配置；密钥保存后打码显示，只存在本机 `.env`。

### 深色主题与移动端

| 深色主题 | 移动端 |
|---|---|
| ![深色概览](./docs/screenshots/08-overview-dark.png) | ![移动端概览](./docs/screenshots/11-mobile.png) |

- 左下角切换明暗主题；深色复用同一套设计令牌，不另做配色。
- 窄屏下侧栏收成顶部横向导航（可左右滑动），列表与表单改为单列。

### 视觉与交互约定

- **默认浅色「白盆地」**：浅蓝灰底 + 实心白面板 + 品牌蓝作唯一信号色；深色主题为深海军蓝，使用同一套令牌。
- **面板是实心的**：层次靠底色差与 1px 描边，不叠玻璃；解释性文字收进标题旁的小问号，首屏留给数据。
- **响应式**：断点 1180 / 900 / 720 / 600 / 460；宽度 ≤900 时侧栏改为顶部横向导航（≤720 折成两行），
  1600 / 1920 / 2200 以上内容区、侧栏与字号分档放大，大屏不会出现一条窄内容挂在中间。
- 正文 14.5px，元信息 11.5–13px，长时间阅读不费眼。

## 技术栈

| 层 | 选型 |
|---|---|
| 前端 | React 18 + TypeScript + Vite 6 + react-markdown（KaTeX / 代码高亮） |
| 后端 | Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic |
| 关系库 | 单个 SQLite 文件（开发态 `backend/data/app.db`，桌面版在应用数据目录） |
| 全文检索 | SQLite FTS5（`unicode61`） |
| 向量库 | sqlite-vec（按 512 / 768 / 1024 维度分表，KB 分区过滤；仅 SQLite） |
| 解析 | MinerU（可选，PDF / DOCX 表格、公式、OCR）+ 内置解析器（pypdf / pymupdf / python-docx / python-pptx） |
| 格式转换 | headless LibreOffice（可选）：PPTX → PDF 后复用解析流程 |
| 模型 | LLM 走 OpenAI 兼容 API（DeepSeek / 通义 / OpenAI / Moonshot）；Embedding 默认本地 BGE |
| 复习调度 | FSRS（`py-fsrs`，未安装时使用等价简化调度） |
| 调度 | APScheduler（进程内，无系统级计划任务） |
| 桌面外壳 | Tauri 2（`frontend/src-tauri/`，Windows 安装包） |

## 环境要求

- Python **3.11+**（在 3.13 验证）
- Node.js **18+**（在 22 / 24 验证）
- Windows / macOS / Linux，脚本示例为 Windows
- 桌面版仅提供 Windows x64 安装包，运行不需要 Python / Node

## 安装

以下为源码开发态的依赖安装；直接使用 Windows 安装包的用户可跳过本节。

```bash
# 1. 后端
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt      # 核心依赖
.venv/Scripts/python.exe -m pip install -r requirements-rag.txt  # RAG / 解析 / FSRS 依赖（含 torch、MinerU，首次较慢）

# 2. 前端
cd ../frontend
npm install
```

MinerU 与 LibreOffice 都是可选项：

- **MinerU** 用于 PDF / DOCX 的高质量解析；未安装或不可用时自动回退内置解析器，接口仍可用，`/api/health` 的 `mineru_available` 为 `false`。
- **LibreOffice** 用于 PPTX → PDF；未安装时内置解析器改用 `python-pptx` 抽文本框，`libreoffice_available` 为 `false`。旧版 `.ppt` 仍建议安装 LibreOffice。
- MinerU 模型在首次解析扫描件 / 表格时下载，不影响启动时间。

## 配置

复制 `.env.example` 为 `.env`。最小可用配置只需 LLM 三项：

```ini
LLM_PROVIDER=deepseek
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=你的密钥
LLM_MODEL=deepseek-chat
```

其余可全部省略，之后在「设置」页里配。配置优先级：**`.env` < 界面保存的值**，界面保存会写回 `.env`，重启后仍生效。默认嵌入为本地 `BAAI/bge-small-zh-v1.5`（dim 512），新建 KB 时可改为 768 / 1024 维或云端 embedding。

可选开关：`MINERU_ENABLED=true`、`LIBREOFFICE_PATH=`（空 = 自动探测 `soffice`）、`FSRS_ENABLED=true`。

密钥只存在本地 `.env`，已列入 `.gitignore`，界面展示时打码（`sk-***abc`）。

## 启动

**方式一（推荐）**：双击项目根的 `start.bat`，自动拉起前后端并打开浏览器。

**方式二（手动）**：

```bash
# 终端 1：后端（在 backend 目录）
cd backend
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 终端 2：前端
cd frontend
npm run dev
```

- 前端 http://localhost:5173
- 接口文档 http://127.0.0.1:8000/docs
- 健康检查 http://127.0.0.1:8000/api/health，返回 `status / version / env / db / llm_configured / mineru_available / libreoffice_available`

> 若 8000 端口被占用，uvicorn 会以 10048 静默退出。先 `netstat -ano | findstr :8000` 找 PID，再 `taskkill /F /PID <pid>`。

## 桌面版（Windows）

Tauri 2 + Python sidecar：安装后双击 A4S 即可使用，后端随应用启动和退出，不需要命令行或浏览器。桌面外壳只影响运行方式，Web 端仍可按上面的「启动」方式使用。

- **安装与启动**：运行 `A4S_0.2.0_x64-setup.exe`，按当前用户安装到 `%LOCALAPPDATA%\A4S`，不需要管理员权限；开始菜单与桌面均可启动。
- **后端 sidecar**：Tauri 从安装目录拉起 `a4s-backend.exe`，只监听 `127.0.0.1:18765`，关闭窗口时一并结束。
- **数据目录**：`%APPDATA%\com.a4s.client`，包含 `app.db`、`uploads/`、`images/`、`models.json`、`.env` 与 `backend.log`；本地嵌入模型缓存在 `hf/`。
- **首次使用**：在「设置」页填写模型 Key，保存后写入上述 `.env`；本地嵌入模型首次使用时会联网下载。
- **界面**：主窗口不显示标题文字；任务栏与托盘仍可识别为 A4S。
- **系统要求**：Windows 10 1809+ / 11 x64；安装包未做代码签名，SmartScreen 可能提示「未知发布者」。

桌面版通过 `VITE_API_BASE=http://127.0.0.1:18765/api` 访问本地后端，Web 版仍走 `/api` 代理；两者的数据目录互不影响。

## 五分钟上手

上面的「界面与使用说明」已经按页面走了一遍；文字版清单：

1. **打开首页**：默认落在概览，五个数字显示知识库 / 资料 / 题目 / 错题 / 今日到期；零数据时给出引导。
2. **建 / 选知识库**：默认已有「我的知识库」，可在「知识库」页改名或新建。
3. **导入资料**：拖入 PDF / Word / PPTX / PPT / Markdown 或粘贴正文；重复文件会按内容指纹跳过。
4. **问一句**：进「问答」，默认查当前 KB；问题涉及其他库时会自动路由，回答带来源角标。
5. **做题**：进「练习」，按 KB / 文档 / 近 N 天出 1~30 道，交卷即出分数与逐题回顾。
6. **复习**：进「错题本」看到期队列与错题卡片；「标记已掌握」移出队列，「重练这一题」复用快照。
7. **回顾**：「回顾」生成报告并可邮件推送；设置里可开启每周定时回顾。

## 目录结构

```
backend/
├── app/main.py              # 唯一入口：uvicorn app.main:app
├── desktop_entry.py         # 桌面版 sidecar 入口（A4S_PORT / A4S_DATA_DIR）
├── shared/                  # 单库共用的内容栈
│   ├── api/                 # 健康 / 知识库 / 资料 / 笔记 / 概览 / 回顾
│   ├── services/            # 入库 / 索引 / 检索 / 路由 / 判分 / FSRS
│   ├── repositories/        # 资料 / 片段 / 题目 / 练习 / 错题 / 笔记 / 回顾
│   ├── domain/              # 领域对象与枚举
│   ├── infrastructure/      # db / llm / parsers / splitters / vectorstore / mail
│   ├── schemas/             # 接口 DTO
│   └── app_factory.py       # 应用装配：CORS、路由、启动建库
├── client/                  # 本地功能（问答 / 练习 / 回顾 / 设置）
│   ├── api/                 # chat / practice / schedule / settings
│   └── services/            # 问答 / 练习题 / 回顾
├── migrations/versions/     # 仅 0001_v1.py 一份 v1 baseline
├── scripts/                 # 开发与维护脚本
├── data/                    # 开发态数据：app.db、uploads/、images/
└── tests/                   # 后端测试
frontend/
├── src/api/client.ts        # 全部接口封装
├── src/components/          # 布局、Toast、基础件与各业务组件
├── src/context/             # KBContext：当前知识库
├── src/pages/               # 概览 / 知识库 / 笔记 / 问答 / 练习 / 错题本 / 回顾 / 设置
├── src/styles/              # tokens（令牌）+ base / layout / components / pages + 业务分页样式
└── src-tauri/               # Tauri 2 桌面外壳与安装包配置
start.bat                    # 开发态一键启动前后端
```

## 可替换能力

不做插件机制。每类能力由**一个工厂函数**构造，配置决定走哪个分支，业务代码不 import 具体类：

| 能力 | 工厂函数 | 现有实现 |
|---|---|---|
| 对话模型 | `build_llm()` | `deepseek` / `qwen` / `openai` / `moonshot`（全走 OpenAI 兼容协议） |
| 向量化 | `build_embedding_for(...)` | 本地 BGE（`local`）/ 云端 API（`cloud`），按 KB 配置 |
| 文档解析 | `parse_document(...)` | MinerU（可用时）→ 内置 PDF / DOCX / PPTX / PPT / Markdown / 粘贴；扫描版 PDF 走视觉模型逐页转写 |
| 邮件推送 | `build_notifier()` | SMTP |

`/api/health` 会回显 `mineru_available` 与 `libreoffice_available`，可直接确认解析降级状态。

## 验证

```bash
cd backend
.venv/Scripts/python.exe -c "from app.main import app; print(app.title)"
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000
# 另开终端
curl http://127.0.0.1:8000/api/health
```

前端构建：`cd frontend && npm run build`。

## 数据库迁移

开发环境启动时自动执行 `alembic upgrade head`。v1 只有一份 baseline `backend/migrations/versions/0001_v1.py`，不保留历史版本：

```bash
cd backend
.venv/Scripts/alembic revision --autogenerate -m "描述"
.venv/Scripts/alembic upgrade head
```

数据库是单文件 `backend/data/app.db`（桌面版在应用数据目录），直接复制该文件即可备份 / 迁移。当前版本只支持 SQLite：全文检索依赖 FTS5，向量检索依赖 sqlite-vec，不能直接换成 PostgreSQL。

## 常见问题

**Q：`/api/health` 里 `llm_configured: false`？**
`.env` 没填 `LLM_API_KEY`。填完重启后端，或直接在「设置」页填并点「测试连接」。

**Q：`mineru_available` / `libreoffice_available` 为 false 有影响吗？**
不影响启动。PDF / DOCX / PPTX 会回退内置解析器；PPTX 在无 LibreOffice 时用 python-pptx 抽文本框。扫描版 PDF 会用 pymupdf 渲染后交给「支持视图解析」的模型逐页转写（最多 40 页），未配置视觉模型时会明确报错。复杂表格与版面建议装 MinerU。

**Q：出题 / 生成回顾很慢？**
它们都在等模型。出题约 20~60 秒（走后台任务 + 轮询），回顾约 10~30 秒（同步返回，界面有明确的生成中状态）。模型慢不是卡死，别重复点。

**Q：数据太少能生成回顾 / 出题吗？**
回顾可以：数据少时报告会如实说明，并给出「从哪开始」的建议。出题要求当前范围至少有 3 个候选片段（`MIN_CHUNKS = 3`），不足会直接提示「资料不足，无法出题」；题目数量固定为 1–30 道。

**Q：邮件发不出去？**
先点「测试登录」，它只校验账号与授权码，不发信。常见原因：用了登录密码而不是 **SMTP 授权码**；465 端口要开 SSL、587 端口要关 SSL 走 STARTTLS。要验证真实发送，可在「回顾」里生成报告后点推送，或在设置里「立即执行一次」定时任务。失败原因会写在提示里，报告不会丢。

**Q：定时任务关机后会补发吗？**
不会。应用未运行时不会触发（补发列为 P1）。想在启动时立刻补一份，去「回顾」点「立即跑一次」。

**Q：换 Embedding 模型后检索结果不对？**
每个 KB 有自己的嵌入模型与维度。指纹不一致时检索会被拒绝，在该 KB 的「索引」里重建即可，重建会重新向量化该库全部片段。

## 已知限制

- **扫描件依赖视觉模型**：内置解析器会把扫描版 PDF 逐页渲染后交给「支持视图解析」的模型转写，最多 40 页；没有可用视觉模型时直接报错，不会塞进空片段。
- **简答题不自动判分**：只看自评「掌握 / 未掌握」。本地模型判主观题不可靠，宁可不判。
- **单机单用户**：没有账号、空间与多机同步；数据在本机（开发态 `backend/data/app.db`，桌面版 `%APPDATA%\com.a4s.client\app.db`）。
- **笔记不回灌知识库**：笔记是学习产物，不参与检索，避免「自己写的话被当成资料引用」。
- **定时任务不持久**：进程内调度，重启后按配置重新装载，关机期间不补发。
- **模型输出需容错**：所有解析路径都有校验（来源编号白名单、答案归一化、JSON 容错），但极端情况下可能少出几道题。
- **桌面版仅 Windows x64**：安装包未做代码签名，SmartScreen 可能提示「未知发布者」；macOS / Linux 没有现成安装包。
- **移动端是响应式适配**：窄屏可用，但没有独立的移动 App，也不做手势与离线缓存。

## 版本状态

**当前（PRD_v2，v0.2.0）**：单进程 `app.main` + 单库（开发态 `backend/data/app.db`，桌面版在应用数据目录），KB 为索引隔离单位；笔记 / 回顾按 `kb_id` 保留；错题用 FSRS 调度。账号、空间、共享、联邦、网页抓取、标签与知识库体检均已删除。

**历史**：v0.2.x 的客户端 / 服务端拆分与多角色教练版本已由本次改造取代，详见 [docs/PRD.md](./docs/PRD.md)。

后续迭代方向：AI 讲义、Anki `.apkg` 导出、OCR 增强、补发机制、错题转笔记、题型自定义、日历排期。
