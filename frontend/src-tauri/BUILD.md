# A4S 桌面端打包（Tauri 2 + Python sidecar）

把 `frontend/` 的 Vite 应用与 `backend/` 的 FastAPI 服务一起打成 Windows 安装包：
安装后双击 A4S 即可使用，不需要另开命令行或浏览器。

## 一次性准备

1. 安装 Rust（stable-msvc）：
   ```powershell
   winget install Rustlang.Rustup
   rustup default stable-msvc
   ```
2. 安装 Visual Studio C++ Build Tools（含 Windows SDK）。
3. 安装前端依赖：
   ```powershell
   cd frontend
   npm install
   ```
4. 准备后端虚拟环境与依赖：
   ```powershell
   cd backend
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-rag.txt
   .venv\Scripts\python.exe -m pip install "pyinstaller>=6.11,<7"
   ```
5. 图标已由 `npx tauri icon logo/logo.png` 生成；换 logo 后重新执行一次。

## 开发

```powershell
# 终端 1：后端
cd backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 终端 2：桌面窗口（debug 模式不拉起 sidecar，走 Vite 的 /api 代理）
cd frontend
npm run tauri:dev
```

## 构建安装包

```powershell
cd frontend
npm run desktop:build
```

它分两步：

1. `npm run desktop:backend`：用 PyInstaller 把后端打成
   `src-tauri/binaries/a4s-backend/a4s-backend.exe`（onedir，含 `_internal`）。
2. `tauri build`：以 `--mode desktop` 构建前端（`.env.desktop` 指向
   `http://127.0.0.1:18765/api`），再把 sidecar 目录作为资源打进 NSIS 安装包。

产物：

```
frontend/src-tauri/target/release/bundle/nsis/A4S_0.2.0_x64-setup.exe
```

## 运行时约定

- Tauri 启动时从资源目录拉起 `a4s-backend.exe`，监听 `127.0.0.1:18765`，退出时结束进程。
- 数据、数据库、上传文件、模型列表与 `.env` 都写入
  `%APPDATA%\com.a4s.client`（Tauri `app_data_dir`）。
- 后端日志写到该目录下的 `backend.log`。
- 首次启动自动建库与默认知识库；模型 Key 在「设置」页填写后会持久化到该目录的 `.env`。

## 说明

- debug 构建（`npm run tauri:dev`）不会启动 sidecar，避免和开发用的 8000 端口后端冲突。
- 托盘左键点击显示并聚焦主窗口；关闭窗口会退出应用并结束后端进程。
- 安装包未做代码签名，Windows SmartScreen 可能提示「未知发布者」。
