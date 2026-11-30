"""笔记的请求 / 响应模型（kb 化）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime

TemplateLiteral = Literal["outline", "concept", "code", "formula"]
StatusLiteral = Literal["draft", "confirmed"]


class NoteSourceOut(BaseModel):
    chunk_id: str
    document_id: str | None = None
    snippet: str = ""


class NoteOut(BaseModel):
    id: str
    kb_id: str
    title: str
    markdown: str
    status: StatusLiteral
    source_type: str
    template: TemplateLiteral | None = None
    ai_model: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    confirmed_at: UtcDateTime | None = None
    sources: list[NoteSourceOut] = Field(default_factory=list)


class NoteCreate(BaseModel):
    kb_id: str
    title: str = Field(default="", max_length=200)
    markdown: str = ""
    template: TemplateLiteral | None = None
    # 问答页「存为笔记」标记 chat，用于后续区分来源
    source_type: Literal["manual", "chat", "document", "wrong_answer"] = "manual"


class NotePatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    markdown: str | None = None
    template: TemplateLiteral | None = None


class DraftIn(BaseModel):
    """起草请求：按 KB 与所选片段取材。"""

    kb_id: str
    chunk_ids: list[str] = Field(min_length=1, max_length=50)
    template: TemplateLiteral | None = None
    instruction: str = ""


class SourceDraftIn(BaseModel):
    """粘贴文本 + AI 整理起草。`text` 上限与资料入库的粘贴上限一致。"""

    kb_id: str
    title: str = Field(default="", max_length=200)
    text: str = Field(min_length=1, max_length=100_000)
    instruction: str = ""
    template: TemplateLiteral | None = None


class DraftJobOut(BaseModel):
    id: str
    state: Literal["running", "done", "failed"]
    note_id: str | None = None
    message: str = ""
    started_at: str | None = None
    finished_at: str | None = None
