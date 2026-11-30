"""应用工厂：单进程、单库。

A4S v1（PRD_v2）只有一个入口（`app.main`），不再区分客户端/服务端角色，
也没有空间与「未分类」主题的初始化：启动时建表并保证至少一座知识库即可。

挂载两组路由：
- `shared.api.router`：所有端点共用的能力（当前只有健康检查）；
- `client.api.router`：问答、练习、计划等本地功能（P2–P4 重写后逐步挂回）。
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from client.api.router import api_router as client_router
from client.infrastructure import scheduler
from shared.api.router import api_router as shared_router
from shared.config import APP_VERSION, settings
from shared.infrastructure.db.session import init_db

CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    # Tauri 打包后的 WebView 来源（Windows / macOS / Linux）
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
]


def build_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db()  # 建表/迁移 + 空库时自动创建「我的知识库」
        scheduler.start()  # 未启用时只装载线程，不注册任务
        try:
            yield
        finally:
            scheduler.shutdown()

    app = FastAPI(
        title="A4S",
        description="Agent For Students：本地知识库、问答、练习与错题回顾。",
        version=APP_VERSION,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(shared_router, prefix="/api")
    app.include_router(client_router, prefix="/api")

    @app.get("/")
    def root() -> dict:
        return {
            "name": "A4S",
            "version": APP_VERSION,
            "docs": "/docs",
            "health": "/api/health",
            "env": settings.app_env,
        }

    return app
