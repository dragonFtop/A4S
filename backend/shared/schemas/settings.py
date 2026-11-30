"""设置相关的请求 / 响应模型（PRD_v2 §5 / §6）。

分四组：LLM、SMTP、定时回顾、默认嵌入。
- 出参不含密钥明文，只用 `*_set` 表示「是否已配置」，避免把密钥回传给前端；
- 入参全部可选，按组做部分更新；密钥传空字符串表示「不修改」。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class LlmSettingsOut(BaseModel):
    provider: str
    base_url: str
    model: str
    temperature: float
    timeout: int
    api_key_set: bool


class LlmSettingsIn(BaseModel):
    """`api_key` 留空 = 保持原值。"""

    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    timeout: int | None = Field(default=None, ge=5, le=300)
    api_key: str | None = None


class SmtpSettingsOut(BaseModel):
    host: str
    port: int
    use_ssl: bool
    user: str
    password_set: bool
    from_addr: str
    to: str


class SmtpSettingsIn(BaseModel):
    """`password` 留空 = 保持原值。"""

    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    use_ssl: bool | None = None
    user: str | None = None
    password: str | None = None
    from_addr: str | None = None
    to: str | None = None


class SchedulerSettingsOut(BaseModel):
    enabled: bool
    day_of_week: str
    hour: int
    minute: int


class SchedulerSettingsIn(BaseModel):
    enabled: bool | None = None
    day_of_week: str | None = None
    hour: int | None = Field(default=None, ge=0, le=23)
    minute: int | None = Field(default=None, ge=0, le=59)


class EmbeddingDefaultsOut(BaseModel):
    """仅作为「新建 KB 的默认值」；已有 KB 的维度以 KB 自身记录为准。

    `provider=cloud` 时使用这里的 `base_url` 与全局 `embedding_api_key`
    调用 OpenAI 兼容的嵌入接口；`local` 时走 sentence-transformers。
    """

    provider: str
    model: str
    dimension: int
    base_url: str = ""
    api_key_set: bool = False


class EmbeddingDefaultsIn(BaseModel):
    provider: str | None = None
    model: str | None = None
    dimension: int | None = Field(default=None, ge=64, le=4096)
    base_url: str | None = None
    """`api_key` 留空 = 保持原值。"""
    api_key: str | None = None


class SettingsOut(BaseModel):
    llm: LlmSettingsOut
    smtp: SmtpSettingsOut
    scheduler: SchedulerSettingsOut
    embedding_defaults: EmbeddingDefaultsOut


class SettingsIn(BaseModel):
    """部分更新：只提交有改动的分组与字段。"""

    llm: LlmSettingsIn | None = None
    smtp: SmtpSettingsIn | None = None
    scheduler: SchedulerSettingsIn | None = None
    embedding_defaults: EmbeddingDefaultsIn | None = None
