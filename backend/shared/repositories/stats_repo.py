"""只读统计投影（read model）。

概览页需要跨多张表聚合，这属于「查询侧」职责，不适合塞进领域实体，
因此单独放在仓储层的只读实现里；接口层只消费返回值，不碰 ORM。

v1 的隔离单位是知识库：所有函数都接受 `kb_id`，传 `None` 表示跨全部 KB 汇总。
口径与 PRD_v2 §4.7 一致——资料只算 `ready`，错题只算未标记已掌握的。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.infrastructure.db.models import (
    ChunkORM,
    DocumentORM,
    KnowledgeBaseORM,
    QuestionORM,
    WrongAnswerORM,
)


def _now(now: datetime | None = None) -> datetime:
    """统一用 naive UTC，与 SQLite DateTime 读出的值可直接比较。"""
    if now is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if now.tzinfo is not None:
        return now.astimezone(timezone.utc).replace(tzinfo=None)
    return now


def _count(db: Session, model, kb_id: str | None, *clauses) -> int:
    stmt = select(func.count()).select_from(model)
    if kb_id:
        stmt = stmt.where(model.kb_id == kb_id)
    for clause in clauses:
        stmt = stmt.where(clause)
    return int(db.execute(stmt).scalar() or 0)


# ---------- 四卡计数 ----------


def count_documents(
    db: Session, kb_id: str | None = None, status: str | None = None
) -> int:
    """资料数。概览卡片只算可直接检索的 `status='ready'`。"""
    clauses = [DocumentORM.status == status] if status else []
    return _count(db, DocumentORM, kb_id, *clauses)


def count_kbs(db: Session, include_archived: bool = False) -> int:
    """知识库数量（默认不含已归档）。"""
    stmt = select(func.count()).select_from(KnowledgeBaseORM)
    if not include_archived:
        stmt = stmt.where(KnowledgeBaseORM.archived_at.is_(None))
    return int(db.execute(stmt).scalar() or 0)


def count_chunks(db: Session, kb_id: str | None = None) -> int:
    return _count(db, ChunkORM, kb_id)


def count_questions(db: Session, kb_id: str | None = None) -> int:
    return _count(db, QuestionORM, kb_id)


def count_wrongs(db: Session, kb_id: str | None = None) -> int:
    """错题数：手动标记已掌握的不再计入。"""
    return _count(db, WrongAnswerORM, kb_id, WrongAnswerORM.manual_mastered == 0)


def count_due(
    db: Session, kb_id: str | None = None, now: datetime | None = None
) -> int:
    """今日到期：未掌握且 `fsrs_due_at <= now`。"""
    return _count(
        db,
        WrongAnswerORM,
        kb_id,
        WrongAnswerORM.manual_mastered == 0,
        WrongAnswerORM.fsrs_due_at.is_not(None),
        WrongAnswerORM.fsrs_due_at <= _now(now),
    )


# ---------- 最近列表 ----------


def recent_documents(
    db: Session, kb_id: str | None = None, limit: int = 5
) -> list[dict]:
    stmt = select(DocumentORM)
    if kb_id:
        stmt = stmt.where(DocumentORM.kb_id == kb_id)
    stmt = stmt.order_by(DocumentORM.created_at.desc()).limit(limit)
    return [
        {
            "id": row.id,
            "kb_id": row.kb_id,
            "source_name": row.source_name,
            "source_type": row.source_type,
            "status": row.status,
            "chunk_count": row.chunk_count,
            "created_at": row.created_at,
            "ready_at": row.ready_at,
        }
        for row in db.execute(stmt).scalars()
    ]


def recent_due(
    db: Session,
    kb_id: str | None = None,
    now: datetime | None = None,
    limit: int = 5,
) -> list[dict]:
    """最近到期：与到期队列同口径，按到期时间升序。"""
    stmt = select(WrongAnswerORM).where(
        WrongAnswerORM.manual_mastered == 0,
        WrongAnswerORM.fsrs_due_at.is_not(None),
        WrongAnswerORM.fsrs_due_at <= _now(now),
    )
    if kb_id:
        stmt = stmt.where(WrongAnswerORM.kb_id == kb_id)
    stmt = stmt.order_by(WrongAnswerORM.fsrs_due_at.asc()).limit(limit)
    return [
        {
            "wrong_answer_id": row.id,
            "kb_id": row.kb_id,
            "stem": row.snapshot_stem,
            "wrong_count": row.wrong_count,
            "fsrs_due_at": row.fsrs_due_at,
        }
        for row in db.execute(stmt).scalars()
    ]


# ---------- 分组明细 ----------


def kb_breakdown(db: Session) -> list[dict]:
    """每个 KB 的四项计数，供前端展示（当前 KB 只有一座时可忽略）。"""
    moment = _now()

    def grouped(stmt) -> dict[str, int]:
        return {kb_id: int(value) for kb_id, value in db.execute(stmt)}

    documents = grouped(
        select(DocumentORM.kb_id, func.count())
        .where(DocumentORM.status == "ready")
        .group_by(DocumentORM.kb_id)
    )
    questions = grouped(
        select(QuestionORM.kb_id, func.count()).group_by(QuestionORM.kb_id)
    )
    wrongs = grouped(
        select(WrongAnswerORM.kb_id, func.count())
        .where(WrongAnswerORM.manual_mastered == 0)
        .group_by(WrongAnswerORM.kb_id)
    )
    due = grouped(
        select(WrongAnswerORM.kb_id, func.count())
        .where(
            WrongAnswerORM.manual_mastered == 0,
            WrongAnswerORM.fsrs_due_at.is_not(None),
            WrongAnswerORM.fsrs_due_at <= moment,
        )
        .group_by(WrongAnswerORM.kb_id)
    )

    kbs = db.execute(
        select(KnowledgeBaseORM).order_by(KnowledgeBaseORM.created_at.asc())
    ).scalars()
    return [
        {
            "kb_id": kb.id,
            "name": kb.name,
            "documents": documents.get(kb.id, 0),
            "questions": questions.get(kb.id, 0),
            "wrongs": wrongs.get(kb.id, 0),
            "due_today": due.get(kb.id, 0),
        }
        for kb in kbs
    ]
