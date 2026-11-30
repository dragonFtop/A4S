"""回顾报告接口的请求 / 响应模型（PRD_v2 §4.7）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime


class ReviewCreateIn(BaseModel):
    """生成一份回顾报告。`kb_id` 为空表示跨库汇总。"""

    kb_id: str | None = None
    window_days: int = Field(default=7, ge=1, le=365)
    trigger: Literal["manual", "schedule"] = "manual"


class ReviewOut(BaseModel):
    id: str
    kb_id: str | None = None
    window_days: int
    period_start: UtcDateTime
    period_end: UtcDateTime
    markdown: str
    metrics: dict[str, Any] = Field(default_factory=dict)
    trigger: str = "manual"
    push_status: str = "pending"
    created_at: UtcDateTime


class ReviewPushOut(BaseModel):
    ok: bool
    message: str = ""
    push_status: str = "pending"
