# 构建桌面版 Python sidecar：PyInstaller onedir -> src-tauri/binaries/a4s-backend
$ErrorActionPreference = "Stop"

$frontend = Split-Path -Parent $PSScriptRoot
$repo = Split-Path -Parent $frontend
$backend = Join-Path $repo "backend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
$dist = Join-Path $backend "dist-desktop"
$work = Join-Path $backend "build-desktop"
$target = Join-Path $frontend "src-tauri\binaries\a4s-backend"

if (-not (Test-Path $python)) {
  throw "未找到后端虚拟环境：$python"
}

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
  throw "未安装 PyInstaller，请先执行：$python -m pip install `"pyinstaller>=6.11,<7`""
}

Write-Host "[1/3] PyInstaller 打包后端..."
& $python -m PyInstaller `
  --noconfirm `
  --clean `
  --onedir `
  --windowed `
  --name a4s-backend `
  --distpath $dist `
  --workpath $work `
  --specpath $work `
  --paths $backend `
  --add-data "$backend\alembic.ini;." `
  --add-data "$backend\migrations;migrations" `
  --add-data "$repo\.env.example;." `
  --hidden-import app.main `
  --hidden-import client.api.router `
  --hidden-import shared.api.router `
  --hidden-import shared.infrastructure.db.models `
  --hidden-import sentence_transformers `
  --hidden-import transformers `
  --hidden-import torch `
  --hidden-import pymupdf `
  --hidden-import docx `
  --hidden-import pptx `
  --hidden-import fsrs `
  --collect-all sentence_transformers `
  --collect-all sqlite_vec `
  "$backend\desktop_entry.py"
if ($LASTEXITCODE -ne 0) {
  throw "PyInstaller 打包失败"
}

Write-Host "[2/3] 同步到 Tauri resources..."
New-Item -ItemType Directory -Force $target | Out-Null
Copy-Item -Path (Join-Path $dist "a4s-backend\*") -Destination $target -Recurse -Force

Write-Host "[3/3] 完成：$target"
