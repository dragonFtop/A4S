"""资料导入与管理的请求 / 响应模型（PRD_v2 §2.2 / §4.1 / §5）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime


class DocumentOut(BaseModel):
    id: str
    kb_id: str
    source_name: str
    source_type: str
    doc_kind: str
    status: str
    char_count: int
    page_count: int
    size: int
    chunk_count: int
    error: str | None = None
    created_at: UtcDateTime
    ready_at: UtcDateTime | None = None
    generation_meta: dict = Field(default_factory=dict)


class UploadResultItem(BaseModel):
    """逐份结果：成功入库 / 命中重复跳过 / 失败（不整批回滚）。"""

    source_name: str
    status: Literal["ingested", "skipped", "failed"]
    document_id: str | None = None
    reason: str | None = None
    existing: DocumentOut | None = None


class UploadResult(BaseModel):
    items: list[UploadResultItem] = Field(default_factory=list)


class PasteIn(BaseModel):
    kb_id: str
    title: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1, max_length=100_000)


class ChunkImageOut(BaseModel):
    img_id: str
    page: int | None = None


class ChunkOut(BaseModel):
    id: str
    chunk_index: int
    content: str
    page: int | None = None
    char_start: int
    char_end: int
    heading_path: str
    is_table: bool
    is_code: bool
    # 该片段关联的课件图示（图片本体走 /api/documents/images/{img_id}）
    images: list[ChunkImageOut] = Field(default_factory=list)
