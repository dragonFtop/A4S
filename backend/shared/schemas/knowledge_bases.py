"""知识库管理接口的请求 / 响应模型（PRD_v2 §2.1 / §4.1）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime

# 与 sqlite-vec 的活跃表一一对应（vec_512 / vec_768 / vec_1024）。
ALLOWED_DIMS = (512, 768, 1024)
ALLOWED_PROVIDERS = ("local", "cloud")


class KbCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    embedding_provider: str = "local"
    embedding_model: str = Field(min_length=1, max_length=128)
    dim: int
    metric: str = "cosine"
    normalized: bool = True


class KbUpdate(BaseModel):
    """只允许改名与改描述；嵌入参数变更必须走重建。"""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None


class KbOut(BaseModel):
    id: str
    name: str
    description: str
    embedding_provider: str
    embedding_model: str
    dim: int
    metric: str
    normalized: bool
    threshold: float
    threshold_meta: dict = Field(default_factory=dict)
    status: str
    index_build_id: str
    index_table: str
    created_at: UtcDateTime
    archived_at: UtcDateTime | None = None
    document_count: int = 0
    chunk_count: int = 0


class IndexStatusOut(BaseModel):
    enabled: bool
    dim: int
    chunk_count: int
    vector_count: int
    needs_rebuild: bool
    compatible: bool
    job: dict = Field(default_factory=dict)


class TestConnectionIn(BaseModel):
    """缺省项使用该 KB 当前配置。"""

    embedding_provider: str | None = None
    embedding_model: str | None = None
    dim: int | None = None
    base_url: str | None = None
    api_key: str | None = None


class TestConnectionOut(BaseModel):
    ok: bool
    dim: int | None = None
    message: str
