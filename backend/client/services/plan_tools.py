"""计划助理的只读取数工具（单 Agent）。

设计边界
--------
- 只有读操作：不改笔记、错题本、题库，写库只发生在 `plan_agent` 汇总成文之后。
- 所有数字都直接来自仓储/统计，工具不做任何推算，也不改写口径。
- 每个函数都带 docstring：`plan_prompts` 会把它们拼进提示词，让模型知道
  有哪些工具、各自返回什么；新增工具时只改这里即可。

统一入口是 `run_tool(db, name, kb_id)`；`kb_id` 为空表示跨全部知识库。
返回的 datetime 一律转成 ISO 字符串，保证可以直接 json 序列化进 SSE。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.infrastructure.db.models import (
    ChunkORM,
    DocumentORM,
    PracticeSessionORM,
    WrongAnswerChunkORM,
    WrongAnswerORM,
)
from shared.repositories import stats_repo, wrong_answers

MAX_SNIPPET_CHARS = 160


def _clip(text: str, limit: int = MAX_SNIPPET_CHARS) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def _as_limit(value: int, default: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(1, min(number, maximum))


def tool_stats(db: Session, kb_id: str | None) -> dict:
    """学习概览：资料数、题目数、错题数、今日到期、片段数，以及各知识库的同一组计数。

    返回结构：
    {"documents": int, "questions": int, "wrongs": int, "due_today": int,
     "chunks": int, "kbs": [{"kb_id", "name", "documents", "questions", "wrongs", "due_today"}]}

    口径：资料只算 `ready`；错题只算未手动标记已掌握的。
    """
    return {
        "documents": stats_repo.count_documents(db, kb_id, status="ready"),
        "questions": stats_repo.count_questions(db, kb_id),
        "wrongs": stats_repo.count_wrongs(db, kb_id),
        "due_today": stats_repo.count_due(db, kb_id),
        "chunks": stats_repo.count_chunks(db, kb_id),
        "kbs": stats_repo.kb_breakdown(db),
    }


def tool_recent_documents(
    db: Session, kb_id: str | None, limit: int = 5
) -> dict:
    """最近导入的资料，按创建时间倒序。

    返回结构：
    {"items": [{"id", "source_name", "source_type", "status", "chunk_count",
                "created_at"}], "total": int}
    """
    rows = stats_repo.recent_documents(db, kb_id, limit=_as_limit(limit, 5, 20))
    return {
        "items": [
            {
                "id": row["id"],
                "source_name": row["source_name"],
                "source_type": row["source_type"],
                "status": row["status"],
                "chunk_count": row["chunk_count"],
                "created_at": _iso(row["created_at"]),
            }
            for row in rows
        ],
        "total": len(rows),
    }


def tool_weak_points(db: Session, kb_id: str | None, limit: int = 10) -> dict:
    """薄弱片段：按 `wrong_answer_chunk` 聚合，找出错得最多的来源片段。

    只统计未手动掌握的错误记录；同一片段下多个错题的 `wrong_count` 求和后排序。

    返回结构：
    {"items": [{"chunk_id", "document_id", "source_name", "snippet",
                "wrong_count", "wrong_answers"}], "total": int}
    """
    count = _as_limit(limit, 10, 50)
    total = func.sum(WrongAnswerORM.wrong_count).label("wrong_count")
    stmt = (
        select(
            WrongAnswerChunkORM.chunk_id,
            func.count(WrongAnswerChunkORM.wrong_answer_id).label("wrong_answers"),
            total,
        )
        .join(WrongAnswerORM, WrongAnswerORM.id == WrongAnswerChunkORM.wrong_answer_id)
        .join(ChunkORM, ChunkORM.id == WrongAnswerChunkORM.chunk_id)
        .where(WrongAnswerORM.manual_mastered == 0)
        .group_by(WrongAnswerChunkORM.chunk_id)
        .order_by(total.desc(), func.count(WrongAnswerChunkORM.wrong_answer_id).desc())
        .limit(count)
    )
    if kb_id:
        stmt = stmt.where(ChunkORM.kb_id == kb_id)

    rows = list(db.execute(stmt).all())
    if not rows:
        return {"items": [], "total": 0}

    chunk_ids = [row.chunk_id for row in rows]
    chunks = {
        chunk.id: chunk
        for chunk in db.execute(
            select(ChunkORM).where(ChunkORM.id.in_(chunk_ids))
        ).scalars()
    }
    document_ids = {chunk.document_id for chunk in chunks.values()}
    documents = {
        doc.id: doc
        for doc in db.execute(
            select(DocumentORM).where(DocumentORM.id.in_(document_ids))
        ).scalars()
    }

    items = []
    for row in rows:
        chunk = chunks.get(row.chunk_id)
        if chunk is None:  # 片段已随资料删除，关联行理论上也会消失
            continue
        document = documents.get(chunk.document_id)
        items.append(
            {
                "chunk_id": chunk.id,
                "document_id": chunk.document_id,
                "source_name": document.source_name if document else "",
                "snippet": _clip(chunk.content),
                "wrong_count": int(row.wrong_count or 0),
                "wrong_answers": int(row.wrong_answers or 0),
            }
        )
    return {"items": items, "total": len(items)}


def tool_due_wrongs(db: Session, kb_id: str | None, limit: int = 10) -> dict:
    """今日到期错题：未掌握且 FSRS 到期时间不晚于现在，按到期时间升序。

    返回结构：
    {"items": [{"stem", "wrong_count", "due"}], "total": int}
    """
    rows = wrong_answers.due_queue(
        db, kb_id=kb_id, limit=_as_limit(limit, 10, 50)
    )
    return {
        "items": [
            {
                "stem": _clip(row.snapshot_stem),
                "wrong_count": int(row.wrong_count or 0),
                "due": _iso(row.fsrs_due_at),
            }
            for row in rows
        ],
        "total": len(rows),
    }


def tool_recent_sessions(
    db: Session, kb_id: str | None, limit: int = 5
) -> dict:
    """最近练习会话，按开始时间倒序。

    返回结构：
    {"items": [{"date", "mode", "score"}], "total": int}
    score 是 0~100 的分值；尚未提交的会话为 0。
    """
    stmt = select(PracticeSessionORM)
    if kb_id:
        stmt = stmt.where(PracticeSessionORM.kb_id == kb_id)
    stmt = stmt.order_by(PracticeSessionORM.started_at.desc()).limit(
        _as_limit(limit, 5, 20)
    )
    rows = list(db.execute(stmt).scalars())
    return {
        "items": [
            {
                "date": _iso(row.started_at),
                "mode": row.mode,
                "score": round(float(row.score or 0.0), 1),
            }
            for row in rows
        ],
        "total": len(rows),
    }


TOOLS = {
    "stats": tool_stats,
    "recent_documents": tool_recent_documents,
    "weak_points": tool_weak_points,
    "due_wrongs": tool_due_wrongs,
    "recent_sessions": tool_recent_sessions,
}


def run_tool(db: Session, name: str, kb_id: str | None) -> dict:
    """按名称执行一个只读工具；未知工具抛 ValueError。"""
    tool = TOOLS.get(name)
    if tool is None:
        raise ValueError(f"未知工具：{name}")
    return tool(db, kb_id)
