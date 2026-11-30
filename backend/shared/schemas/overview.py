"""概览接口的响应模型（PRD_v2 §4.7）。

四卡 + 最近 5 份资料 + 最近 5 条到期；`empty` 供前端决定是否显示引导。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime


class OverviewCards(BaseModel):
    knowledge_bases: int = 0
    documents: int
    questions: int
    wrongs: int
    due_today: int


class RecentDocumentOut(BaseModel):
    id: str
    kb_id: str
    source_name: str
    source_type: str
    status: str
    chunk_count: int
    created_at: UtcDateTime
    ready_at: UtcDateTime | None = None


class RecentDueOut(BaseModel):
    wrong_answer_id: str
    kb_id: str
    stem: str
    wrong_count: int
    fsrs_due_at: UtcDateTime


class OverviewOut(BaseModel):
    cards: OverviewCards
    recent_documents: list[RecentDocumentOut] = Field(default_factory=list)
    recent_due: list[RecentDueOut] = Field(default_factory=list)
    empty: bool = False
