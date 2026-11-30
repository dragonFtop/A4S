"""学习计划的请求 / 响应模型（单 Agent）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime


class PlanCreateIn(BaseModel):
    goal: str = Field(min_length=1, max_length=500)
    kb_id: str | None = None
    horizon_days: int = Field(default=14, ge=1, le=90)


class PlanOut(BaseModel):
    id: str
    kb_id: str | None = None
    goal: str = ""
    markdown: str = ""
    meta: dict = Field(default_factory=dict)
    created_at: UtcDateTime


class PlanKbOut(BaseModel):
    id: str
    name: str


class PlanMetaOut(BaseModel):
    """页面提示：可选知识库、只读工具清单、模型是否可用。"""

    kbs: list[PlanKbOut] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    llm_configured: bool = False
