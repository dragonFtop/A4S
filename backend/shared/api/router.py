"""共用路由聚合（PRD_v2 §5）。

只挂 v1 保留的端点：健康检查、知识库、资料、笔记、概览、回顾。
账号、空间、共享、主题、目录抓取、知识库体检已随 v1 删除。
"""

from __future__ import annotations

from fastapi import APIRouter

from shared.api import (
    documents,
    health,
    knowledge_bases,
    models,
    notes,
    overview,
    reviews,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(knowledge_bases.router)
api_router.include_router(documents.router)
api_router.include_router(notes.router)
api_router.include_router(models.router)
api_router.include_router(overview.router)
api_router.include_router(reviews.router)
