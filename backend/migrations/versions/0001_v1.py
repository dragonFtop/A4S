"""v1 单一 baseline：PRD_v2 单 Agent 架构的全部表。

Revision ID: 0001_v1
Revises:
Create Date: 2026-11-30

v1 以知识库（knowledge_base）为索引隔离单位，不保留任何历史版本：
空库一次建全，旧库不做迁移（见规格 §1.1）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0001_v1"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledge_base",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("embedding_provider", sa.String(16), nullable=False),
        sa.Column("embedding_model", sa.String(128), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("metric", sa.String(16), nullable=False),
        sa.Column("normalized", sa.Integer(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("threshold_meta", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("index_build_id", sa.String(36), nullable=False),
        sa.Column("index_table", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "document",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "kb_id",
            sa.String(36),
            sa.ForeignKey("knowledge_base.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_name", sa.String(255), nullable=False),
        sa.Column("source_type", sa.String(16), nullable=False),
        sa.Column("doc_kind", sa.String(16), nullable=False),
        sa.Column("derived_from_document_id", sa.String(36), nullable=True),
        sa.Column("generation_meta", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("storage_path", sa.String(512), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("ready_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_document_kb_hash", "document", ["kb_id", "content_hash"])

    op.create_table(
        "chunk",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "document_id",
            sa.String(36),
            sa.ForeignKey("document.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kb_id", sa.String(36), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("heading_path", sa.Text(), nullable=False),
        sa.Column("is_table", sa.Integer(), nullable=False),
        sa.Column("is_code", sa.Integer(), nullable=False),
    )
    op.create_index("ix_chunk_document", "chunk", ["document_id"])
    op.create_index("ix_chunk_kb", "chunk", ["kb_id"])

    op.create_table(
        "chunk_image",
        sa.Column(
            "chunk_id",
            sa.String(36),
            sa.ForeignKey("chunk.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("img_id", sa.String(36), primary_key=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("bbox", sa.JSON(), nullable=True),
    )
    op.create_index("ix_chunk_image_chunk", "chunk_image", ["chunk_id"])

    op.create_table(
        "question",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kb_id", sa.String(36), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("stem", sa.Text(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("source_chunk_ids", sa.JSON(), nullable=False),
        sa.Column("explanation_check", sa.JSON(), nullable=False),
        sa.Column("duplicate_of", sa.String(36), nullable=True),
        sa.Column("generated_by", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_question_kb", "question", ["kb_id"])
    op.create_index("ix_question_duplicate", "question", ["duplicate_of"])

    op.create_table(
        "practice_session",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kb_id", sa.String(36), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "practice_answer",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("practice_session.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "question_id",
            sa.String(36),
            sa.ForeignKey("question.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("user_answer", sa.Text(), nullable=False),
        sa.Column("is_correct", sa.Integer(), nullable=False),
        sa.Column("self_grade", sa.String(16), nullable=True),
        sa.Column("answered_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_practice_answer_session", "practice_answer", ["session_id"])
    op.create_index("ix_practice_answer_question", "practice_answer", ["question_id"])

    op.create_table(
        "wrong_answer",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "question_id",
            sa.String(36),
            sa.ForeignKey("question.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kb_id", sa.String(36), nullable=False),
        sa.Column("snapshot_stem", sa.Text(), nullable=False),
        sa.Column("snapshot_options", sa.JSON(), nullable=False),
        sa.Column("snapshot_answer", sa.Text(), nullable=False),
        sa.Column("snapshot_explanation", sa.Text(), nullable=False),
        sa.Column("snapshot_source_chunk_ids", sa.JSON(), nullable=False),
        sa.Column("snapshot_user_answer", sa.Text(), nullable=False),
        sa.Column("snapshot_last_wrong_at", sa.DateTime(), nullable=True),
        sa.Column("wrong_count", sa.Integer(), nullable=False),
        sa.Column("first_wrong_at", sa.DateTime(), nullable=False),
        sa.Column("last_wrong_at", sa.DateTime(), nullable=False),
        sa.Column("manual_mastered", sa.Integer(), nullable=False),
        sa.Column("mastered_at", sa.DateTime(), nullable=True),
        sa.Column("fsrs_state", sa.String(16), nullable=False),
        sa.Column("fsrs_stability", sa.Float(), nullable=True),
        sa.Column("fsrs_difficulty", sa.Float(), nullable=True),
        sa.Column("fsrs_due_at", sa.DateTime(), nullable=True),
        sa.Column("fsrs_last_review_at", sa.DateTime(), nullable=True),
        sa.Column("fsrs_reviews", sa.Integer(), nullable=False),
        sa.Column("fsrs_lapses", sa.Integer(), nullable=False),
    )
    # 同一道题只留一条错题；题被删（question_id 置 NULL）的快照不参与去重。
    op.create_index(
        "ux_wrong_question",
        "wrong_answer",
        ["question_id"],
        unique=True,
        sqlite_where=sa.text("question_id IS NOT NULL"),
    )
    op.create_index("ix_wrong_answer_due", "wrong_answer", ["fsrs_due_at"])
    op.create_index("ix_wrong_answer_kb", "wrong_answer", ["kb_id"])

    op.create_table(
        "wrong_answer_chunk",
        sa.Column(
            "wrong_answer_id",
            sa.String(36),
            sa.ForeignKey("wrong_answer.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "chunk_id",
            sa.String(36),
            sa.ForeignKey("chunk.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_wrong_answer_chunk_chunk", "wrong_answer_chunk", ["chunk_id"])

    op.create_table(
        "note",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kb_id", sa.String(36), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source_type", sa.String(16), nullable=False),
        sa.Column("template", sa.String(32), nullable=True),
        sa.Column("ai_model", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "note_source",
        sa.Column(
            "note_id",
            sa.String(36),
            sa.ForeignKey("note.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("chunk_id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False),
    )

    op.create_table(
        "retrieval_log",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("kb_ids", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "study_plan",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kb_id", sa.String(36), nullable=True),
        sa.Column("goal", sa.String(200), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "review_report",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kb_id", sa.String(36), nullable=True),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.DateTime(), nullable=False),
        sa.Column("period_end", sa.DateTime(), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("push_status", sa.String(16), nullable=False),
        sa.Column("push_detail", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("review_report")
    op.drop_table("study_plan")
    op.drop_table("retrieval_log")
    op.drop_table("note_source")
    op.drop_table("note")
    op.drop_index("ix_wrong_answer_chunk_chunk", table_name="wrong_answer_chunk")
    op.drop_table("wrong_answer_chunk")
    op.drop_index("ix_wrong_answer_kb", table_name="wrong_answer")
    op.drop_index("ix_wrong_answer_due", table_name="wrong_answer")
    op.drop_index("ux_wrong_question", table_name="wrong_answer")
    op.drop_table("wrong_answer")
    op.drop_index("ix_practice_answer_question", table_name="practice_answer")
    op.drop_index("ix_practice_answer_session", table_name="practice_answer")
    op.drop_table("practice_answer")
    op.drop_table("practice_session")
    op.drop_index("ix_question_duplicate", table_name="question")
    op.drop_index("ix_question_kb", table_name="question")
    op.drop_table("question")
    op.drop_index("ix_chunk_image_chunk", table_name="chunk_image")
    op.drop_table("chunk_image")
    op.drop_index("ix_chunk_kb", table_name="chunk")
    op.drop_index("ix_chunk_document", table_name="chunk")
    op.drop_table("chunk")
    op.drop_index("ix_document_kb_hash", table_name="document")
    op.drop_table("document")
    op.drop_table("knowledge_base")
