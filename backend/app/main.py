"""A4S 唯一入口。

启动命令（在 backend 目录）：

    uvicorn app.main:app --host 127.0.0.1 --port 8000

`build_app()` 负责装配：CORS、`/api` 前缀路由、根路由与启动迁移。
不再有客户端/服务端之分，也没有 `APP_ROLE`。
"""

from __future__ import annotations

from shared.app_factory import build_app

app = build_app()
