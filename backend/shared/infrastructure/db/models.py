"""ORM 模型（持久化层）——v1 单一 baseline。

注意：这里只负责"怎么存"，不承载业务规则。
业务语义在 shared.domain/models/entities.py，两者通过仓储实现互转。

v1 的隔离单位是知识库（knowledge_base）：所有资料、片段、题目、错题、笔记
都带 kb_id，不再有 space/topic/user 这些 v0.1 概念。
向量不在本文件：sqlite-vec 的虚拟表由 infrastructure/vectorstore 管理，
通过 chunk_id 与这里的 chunk 表关联。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class KnowledgeBaseORM(Base):
    """知识库：v1 的索引隔离单位。

    embedding_* / dim / metric 描述的是这座 KB **实测**的事实，
    而不是全局配置；threshold 是该 KB 标定出来的相似度下限。
    """

    __tablename__ = "knowledge_base"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # local | cloud
    embedding_provider: Mapped[str] = mapped_column(String(16), nullable=False, default="local")
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    dim: Mapped[int] = mapped_column(Integer, nullable=False, default=768)
    # cosine | ip | l2
    metric: Mapped[str] = mapped_column(String(16), nullable=False, default="cosine")
    normalized: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.42)
    # {method, samples, p95, mu, sigma, calibrated_at, calibrated}
    threshold_meta: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # ready | rebuilding
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")
    index_build_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    # 当前活跃向量表名
    index_table: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DocumentORM(Base):
    """资料元信息。正文按 document_id 拆进 chunk。"""

    __tablename__ = "document"
    __table_args__ = (Index("ix_document_kb_hash", "kb_id", "content_hash"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kb_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("knowledge_base.id", ondelete="CASCADE"), nullable=False
    )
    source_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # pdf | md | docx | pptx | paste
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="pdf")
    # original | ai_notes
    doc_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="original")
    derived_from_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    generation_meta: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # 文件原始字节 MD5 / 粘贴正文 MD5
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 原始文件相对 data/uploads 的路径（粘贴为空）
    storage_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # parsing | ready | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="parsing")
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ChunkORM(Base):
    """片段正文与定位信息。向量存在 vec_* 表，用 id 关联。"""

    __tablename__ = "chunk"
    __table_args__ = (
        Index("ix_chunk_document", "document_id"),
        Index("ix_chunk_kb", "kb_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("document.id", ondelete="CASCADE"), nullable=False
    )
    kb_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    heading_path: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_table: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_code: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ChunkImageORM(Base):
    """片段里的图片引用。图片本体落 data/images/{img_id}.png。"""

    __tablename__ = "chunk_image"
    __table_args__ = (Index("ix_chunk_image_chunk", "chunk_id"),)

    chunk_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
    )
    img_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)


class QuestionORM(Base):
    """题库中的一道题。题型：single | multiple | judge | short。"""

    __tablename__ = "question"
    __table_args__ = (
        Index("ix_question_kb", "kb_id"),
        Index("ix_question_duplicate", "duplicate_of"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    stem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    options: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_chunk_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    explanation_check: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # 批次间重复时指向首题
    duplicate_of: Mapped[str | None] = mapped_column(String(36), nullable=True)
    generated_by: Mapped[str] = mapped_column(String(16), nullable=False, default="llm")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)


class PracticeSessionORM(Base):
    """一次练习。mode：kb | manual | recent | wrong_review。"""

    __tablename__ = "practice_session"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="kb")
    # draft | in_progress | submitted
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    # 组卷参数快照（范围/题型配比/难度/告警）
    meta: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PracticeAnswerORM(Base):
    """逐题作答记录；question 被删时保留作答（SET NULL）。"""

    __tablename__ = "practice_answer"
    __table_args__ = (
        Index("ix_practice_answer_session", "session_id"),
        Index("ix_practice_answer_question", "question_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("practice_session.id", ondelete="CASCADE"), nullable=False
    )
    question_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("question.id", ondelete="SET NULL"), nullable=True
    )
    user_answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_correct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    self_grade: Mapped[str | None] = mapped_column(String(16), nullable=True)
    answered_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)


class WrongAnswerORM(Base):
    """错题：快照 + FSRS 调度合一。

    题目整份快照留在 snapshot_* 里——资料被删、题库不存在，历史错题仍然可读可重练。
    question_id 用部分唯一索引去重（见 __table_args__），题被删后置 NULL 但记录保留。
    """

    __tablename__ = "wrong_answer"
    __table_args__ = (
        Index(
            "ux_wrong_question",
            "question_id",
            unique=True,
            sqlite_where=text("question_id IS NOT NULL"),
        ),
        Index("ix_wrong_answer_due", "fsrs_due_at"),
        Index("ix_wrong_answer_kb", "kb_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    question_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("question.id", ondelete="SET NULL"), nullable=True
    )
    kb_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    snapshot_stem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_options: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    snapshot_answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_source_chunk_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    snapshot_user_answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_last_wrong_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    wrong_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_wrong_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    last_wrong_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    manual_mastered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mastered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # new | learning | review | relearning
    fsrs_state: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    fsrs_stability: Mapped[float | None] = mapped_column(Float, nullable=True)
    fsrs_difficulty: Mapped[float | None] = mapped_column(Float, nullable=True)
    fsrs_due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fsrs_last_review_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fsrs_reviews: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fsrs_lapses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WrongAnswerChunkORM(Base):
    """错题 ↔ 来源片段：错题提醒与薄弱点统计都靠它。"""

    __tablename__ = "wrong_answer_chunk"
    __table_args__ = (Index("ix_wrong_answer_chunk_chunk", "chunk_id"),)

    wrong_answer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("wrong_answer.id", ondelete="CASCADE"), primary_key=True
    )
    chunk_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
    )


class NoteORM(Base):
    """电子笔记。draft → confirmed 两阶段。"""

    __tablename__ = "note"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # draft | confirmed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    # manual | document | chat | wrong_answer
    source_type: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    template: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ai_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NoteSourceORM(Base):
    """笔记段落的来源溯源：正文里的 [[chunk:xxx]] 与这张表双向一致。"""

    __tablename__ = "note_source"

    note_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("note.id", ondelete="CASCADE"), primary_key=True
    )
    chunk_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    snippet: Mapped[str] = mapped_column(Text, nullable=False, default="")


class RetrievalLogORM(Base):
    """检索路由日志：每次 route 落一行，用于回看「为什么查了这些库」。

    kb_ids 存本次参与检索的 KB id 列表；source 是命中层级
    （explicit / rule / llm / current），confidence 是规则或模型给出的把握度。
    """

    __tablename__ = "retrieval_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    question: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kb_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)


class StudyPlanORM(Base):
    """学习计划。一行一次规划会话：markdown 是产物，meta 存单 Agent 的工具调用过程。"""

    __tablename__ = "study_plan"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kb_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # 用户这次补充的学习目标，可为空
    goal: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 过程快照：steps / stats / model / elapsed_seconds
    meta: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)


class ReviewReportORM(Base):
    """定时回顾报告。按 kb_id 聚合错题与笔记。"""

    __tablename__ = "review_report"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kb_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    period_start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metrics: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # manual | schedule
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    # pending | sent | failed | skipped
    push_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    push_detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)


class ChatConversationORM(Base):
    """一次问答会话：多轮消息挂在下面，供刷新页面后回看与继续追问。"""

    __tablename__ = "chat_conversation"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    kb_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)


class ChatMessageORM(Base):
    """会话中的一条消息：用户问题或助手回答，引用随回答一起存。"""

    __tablename__ = "chat_message"
    __table_args__ = (Index("ix_chat_message_conversation", "conversation_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("chat_conversation.id", ondelete="CASCADE"),
        nullable=False,
    )
    # user | assistant
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    citations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
