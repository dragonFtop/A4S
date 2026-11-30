"""客户端功能路由聚合（PRD_v2 §5）。

问答、练习、计划、定时、设置。联邦、服务端连接、知识库体检已随 v1 删除。
"""

from __future__ import annotations

from fastapi import APIRouter

from client.api import chat, plan, practice, schedule, settings

api_router = APIRouter()
api_router.include_router(chat.router)
api_router.include_router(practice.router)
api_router.include_router(plan.router)
api_router.include_router(schedule.router)
api_router.include_router(settings.router)
