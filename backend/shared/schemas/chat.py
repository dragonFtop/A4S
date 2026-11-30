"""问答的请求/响应数据模型（PRD_v2 · 按知识库）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatIn(BaseModel):
    # 允许只传图片（question 为空），服务层会补一句默认提问。
    question: str = Field(default="", max_length=2000)
    # 当前选中的知识库；不传时由路由决定（规则 / LLM / 默认库）。
    kb_id: str | None = None
    # 显式圈定多个知识库（优先级高于单库）。
    kb_ids: list[str] = Field(default_factory=list)
    # 搜索全部 ready 知识库。
    search_all: bool = False
    history: list[HistoryItem] = Field(default_factory=list)
    # 本次提问附带的上传图片（先走 /chat/images 上传拿 img_id）。
    image_ids: list[str] = Field(default_factory=list)
    # 指定本次问答使用的对话模型（模型注册表 id）；不传走默认模型。
    model_id: str | None = None
    # 继续已有会话；不传时后端自动新建并把 id 通过 SSE `conversation` 事件下发。
    conversation_id: str | None = None


class CitationOut(BaseModel):
    """引用条目，与 SSE `sources.items` 的结构一致。

    SSE 不用 response_model 校验（流式响应），保留本模型供文档与前端类型参考。
    """

    index: int
    chunk_id: str
    document_id: str | None = None
    document_name: str | None = None
    snippet: str
    page: int | None = None
    score: float
    vector_sim: float | None = None
    kb_id: str
    kb_name: str


class ConversationBrief(BaseModel):
    id: str
    title: str
    kb_id: str | None = None
    created_at: datetime
    updated_at: datetime
    message_count: int = 0


class StoredMessageOut(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    citations: list[dict] = Field(default_factory=list)
    created_at: datetime


class ConversationOut(ConversationBrief):
    messages: list[StoredMessageOut] = Field(default_factory=list)
