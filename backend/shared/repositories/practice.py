"""练习会话与逐题作答仓储（practice_session / practice_answer）。

v1 把作答拆成两张表：会话只记组卷参数与总分，每道题的作答单独一行。
这样断点续答、逐题覆盖保存、提交时合并都不需要重写整份 JSON。

提交约定：写函数默认 `commit=True`，调用方要做多步事务时可传 `commit=False`，
由自己统一提交；读函数从不提交。
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.domain.models.entities import PracticeMode
from shared.infrastructure.db.models import PracticeAnswerORM, PracticeSessionORM


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _mode_value(mode: PracticeMode | str) -> str:
    if isinstance(mode, PracticeMode):
        return mode.value
    return str(mode)


def create_session(
    db: Session,
    *,
    kb_id: str,
    mode: PracticeMode | str,
    question_ids: list[str],
    meta: dict | None = None,
    commit: bool = True,
) -> PracticeSessionORM:
    """建一次练习会话；题目 id 列表存进 meta，列表页与续答都靠它还原现场。"""
    merged = dict(meta or {})
    merged["question_ids"] = list(question_ids or [])
    row = PracticeSessionORM(
        id=str(uuid4()),
        kb_id=kb_id,
        mode=_mode_value(mode),
        status="draft",
        score=0.0,
        meta=merged,
        started_at=_now(),
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def get_session(db: Session, session_id: str) -> PracticeSessionORM | None:
    return db.get(PracticeSessionORM, session_id)


def list_sessions(
    db: Session,
    kb_id: str | None = None,
    limit: int = 20,
) -> list[PracticeSessionORM]:
    stmt = select(PracticeSessionORM)
    if kb_id:
        stmt = stmt.where(PracticeSessionORM.kb_id == kb_id)
    stmt = stmt.order_by(PracticeSessionORM.started_at.desc()).limit(limit)
    return list(db.execute(stmt).scalars().all())


def delete_session(db: Session, session_id: str, commit: bool = True) -> bool:
    row = db.get(PracticeSessionORM, session_id)
    if row is None:
        return False
    db.delete(row)  # practice_answer 由外键 CASCADE 一并删除
    if commit:
        db.commit()
    return True


def upsert_answer(
    db: Session,
    session_id: str,
    question_id: str,
    user_answer: str,
    is_correct: bool,
    self_grade: str | None = None,
    commit: bool = True,
) -> PracticeAnswerORM:
    """同会话同题重复作答时覆盖上一次记录（断点续答、提交前合并都靠这个）。"""
    row = db.execute(
        select(PracticeAnswerORM).where(
            PracticeAnswerORM.session_id == session_id,
            PracticeAnswerORM.question_id == question_id,
        )
    ).scalar_one_or_none()

    if row is None:
        row = PracticeAnswerORM(
            id=str(uuid4()),
            session_id=session_id,
            question_id=question_id,
            user_answer=user_answer or "",
            is_correct=1 if is_correct else 0,
            self_grade=self_grade,
            answered_at=_now(),
        )
        db.add(row)
    else:
        row.user_answer = user_answer or ""
        row.is_correct = 1 if is_correct else 0
        row.self_grade = self_grade
        row.answered_at = _now()

    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def list_answers(db: Session, session_id: str) -> list[PracticeAnswerORM]:
    return list(
        db.execute(
            select(PracticeAnswerORM)
            .where(PracticeAnswerORM.session_id == session_id)
            .order_by(PracticeAnswerORM.answered_at.asc(), PracticeAnswerORM.id)
        )
        .scalars()
        .all()
    )


def finish_session(
    db: Session,
    session_id: str,
    score: float,
    status: str = "submitted",
    commit: bool = True,
) -> PracticeSessionORM | None:
    row = db.get(PracticeSessionORM, session_id)
    if row is None:
        return None
    row.score = float(score or 0.0)
    row.status = status
    row.finished_at = _now()
    if commit:
        db.commit()
        db.refresh(row)
    return row


def session_question_ids(session: PracticeSessionORM | dict) -> list[str]:
    """从会话 meta 里取题目 id 列表；兼容 ORM 行与普通 dict。"""
    if isinstance(session, dict):
        meta = session.get("meta") or {}
    else:
        meta = session.meta or {}
    return [str(item) for item in (meta.get("question_ids") or []) if item]
