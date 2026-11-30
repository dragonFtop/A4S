"""题库仓储（question 表）。

题目是出题流程的产物，由 `client/services/practice_service` 写入，
判分、错题快照、重练都从这里取。

批次间去重：同 KB、同题型、`source_chunk_ids` 有交集即视为重复。
SQLite 的 JSON 查询能力有限，候选集本来就不大（同 KB 同题型），
直接取出来在 Python 里做集合比较更直观。
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.domain.models.entities import QuestionType
from shared.infrastructure.db.models import QuestionORM


def _qtype_value(qtype: QuestionType | str) -> str:
    if isinstance(qtype, QuestionType):
        return qtype.value
    return str(qtype)


def create_question(
    db: Session,
    *,
    kb_id: str,
    qtype: QuestionType | str,
    stem: str,
    options: list[str],
    answer: str,
    explanation: str,
    source_chunk_ids: list[str],
    explanation_check: dict | None = None,
    duplicate_of: str | None = None,
    generated_by: str = "llm",
    commit: bool = True,
) -> QuestionORM:
    """新建一道题。`commit=False` 时只 flush，供批量出题统一提交。"""
    row = QuestionORM(
        id=str(uuid4()),
        kb_id=kb_id,
        type=_qtype_value(qtype),
        stem=stem or "",
        options=list(options or []),
        answer=answer or "",
        explanation=explanation or "",
        source_chunk_ids=list(source_chunk_ids or []),
        explanation_check=dict(explanation_check or {}),
        duplicate_of=duplicate_of,
        generated_by=generated_by,
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def get_question(db: Session, question_id: str) -> QuestionORM | None:
    return db.get(QuestionORM, question_id)


def list_by_ids(db: Session, ids: list[str]) -> list[QuestionORM]:
    """按传入顺序返回，调用方（练习卷）依赖这个顺序。"""
    if not ids:
        return []
    rows = db.execute(select(QuestionORM).where(QuestionORM.id.in_(ids))).scalars().all()
    by_id = {row.id: row for row in rows}
    return [by_id[item] for item in ids if item in by_id]


def list_by_kb(db: Session, kb_id: str, limit: int = 100) -> list[QuestionORM]:
    return list(
        db.execute(
            select(QuestionORM)
            .where(QuestionORM.kb_id == kb_id)
            .order_by(QuestionORM.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def find_duplicate(
    db: Session,
    kb_id: str,
    qtype: QuestionType | str,
    source_chunk_ids: list[str],
) -> QuestionORM | None:
    """同 KB、同题型且来源 chunk 有交集的已有题目；没有交集返回 None。"""
    target = set(source_chunk_ids or [])
    if not target:
        return None
    rows = db.execute(
        select(QuestionORM).where(
            QuestionORM.kb_id == kb_id,
            QuestionORM.type == _qtype_value(qtype),
        )
    ).scalars()
    for row in rows:
        if target & set(row.source_chunk_ids or []):
            return row
    return None


def delete_questions(db: Session, ids: list[str], commit: bool = True) -> int:
    """删除题目，返回实际删除条数。practice_answer 的 question_id 由外键置 NULL。"""
    if not ids:
        return 0
    rows = db.execute(select(QuestionORM).where(QuestionORM.id.in_(ids))).scalars().all()
    for row in rows:
        db.delete(row)
    if commit:
        db.commit()
    return len(rows)
