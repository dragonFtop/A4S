"""桌面版后端入口：由 Tauri 以 sidecar 方式启动。

只监听 127.0.0.1，端口通过 A4S_PORT 传入；数据目录通过 A4S_DATA_DIR 传入。
PyInstaller 以 windowed 模式打包时没有控制台，这里把 stdout/stderr 落到
数据目录的 backend.log，保证 uvicorn 日志不会因为句柄为空而报错。
"""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

import uvicorn


def _ensure_streams() -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return
    data_dir = Path(os.getenv("A4S_DATA_DIR", ".")).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    stream = open(data_dir / "backend.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main() -> None:
    multiprocessing.freeze_support()
    _ensure_streams()

    data_dir = os.getenv("A4S_DATA_DIR", "").strip()
    if data_dir:
        # 本地 BGE / 解析模型的缓存也放进应用数据目录，卸载后好清理。
        os.environ.setdefault("HF_HOME", str(Path(data_dir) / "hf"))

    from app.main import app

    port = int(os.getenv("A4S_PORT", "18765"))
    log_level = os.getenv("LOG_LEVEL", "info").lower()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level=log_level)


if __name__ == "__main__":
    main()
