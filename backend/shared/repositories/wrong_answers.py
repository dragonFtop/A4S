"""错题仓储（wrong_answer / wrong_answer_chunk）。

错题条目 = 题目快照 + FSRS 调度状态：

- `snapshot_*` 保留答错当时的题目内容，资料被删、题库清空后仍可重练；
- `fsrs_*` 是调度状态，新错题次日到期，复习按 Again/Hard/Good/Easy 推进；
- `wrong_answer_chunk` 记录来源片段，用于检索提醒与薄弱点统计。

**快照题型**：`wrong_answer` 没有单独的 type 列，为了重练时知道该按哪种题型
判分，`snapshot_options` 统一存为 `{"options": [...], "type": "single|multiple|judge|short"}`。
读取时兼容旧式的纯列表（视为无题型信息）。

提交约定：写函数默认 `commit=True`，调用方做多步事务时可传 `commit=False`；
`link_chunks` 必须先持久化父行再插关联（模型没有 relationship），因此它会先提交一次。
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.infrastructure.db.models import WrongAnswerChunkORM, WrongAnswerORM
from shared.services import fsrs


def _now(now: datetime | None = None) -> datetime:
    """统一用 naive UTC，与 SQLite DateTime 读出的值可直接比较。"""
    if now is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if now.tzinfo is not None:
        return now.astimezone(timezone.utc).replace(tzinfo=None)
    return now


def _field(question, names: tuple[str, ...], default=None):
    """从 QuestionORM 或 dict 里取字段，两种输入都要支持。"""
    if isinstance(question, dict):
        for name in names:
            if name in question:
                return question[name]
        return default
    for name in names:
        if hasattr(question, name):
            return getattr(question, name)
    return default


def _type_value(value) -> str:
    if value is None:
        return "single"
    return str(getattr(value, "value", value))


def upsert_wrong(
    db: Session,
    *,
    kb_id: str,
    question,
    user_answer: str,
    now: datetime | None = None,
    commit: bool = True,
) -> tuple[WrongAnswerORM, bool]:
    """按 question_id 记一条错题。

    返回 `(行, 是否新建)`。已存在时只更新快照与次数，**不改 FSRS 调度**
    （调度只由用户复习动作推进，重复答错不代表复习过）。
    """
    question_id = _field(question, ("id", "question_id"))
    if not question_id:
        raise ValueError("question 缺少 id，无法写入错题本")

    moment = _now(now)
    qtype = _type_value(_field(question, ("type", "qtype"), "single"))
    options = list(_field(question, ("options",), []) or [])
    stem = _field(question, ("stem",), "") or ""
    answer = _field(question, ("answer",), "") or ""
    explanation = _field(question, ("explanation",), "") or ""
    source_chunk_ids = list(_field(question, ("source_chunk_ids",), []) or [])

    row = db.execute(
        select(WrongAnswerORM).where(WrongAnswerORM.question_id == question_id)
    ).scalar_one_or_none()

    created = row is None
    if row is None:
        schedule = fsrs.schedule_new(moment)
        row = WrongAnswerORM(
            id=str(uuid4()),
            question_id=question_id,
            kb_id=kb_id,
            snapshot_stem=stem,
            snapshot_options={"options": options, "type": qtype},
            snapshot_answer=answer,
            snapshot_explanation=explanation,
            snapshot_source_chunk_ids=source_chunk_ids,
            snapshot_user_answer=user_answer or "",
            snapshot_last_wrong_at=moment,
            wrong_count=1,
            first_wrong_at=moment,
            last_wrong_at=moment,
            manual_mastered=0,
            mastered_at=None,
            fsrs_state=schedule["state"],
            fsrs_stability=schedule["stability"],
            fsrs_difficulty=schedule["difficulty"],
            fsrs_due_at=schedule["due_at"],
            fsrs_last_review_at=schedule["last_review_at"],
            fsrs_reviews=schedule["reviews"],
            fsrs_lapses=schedule["lapses"],
        )
        db.add(row)
    else:
        row.snapshot_stem = stem
        row.snapshot_options = {"options": options, "type": qtype}
        row.snapshot_answer = answer
        row.snapshot_explanation = explanation
        row.snapshot_source_chunk_ids = source_chunk_ids
        row.snapshot_user_answer = user_answer or ""
        row.snapshot_last_wrong_at = moment
        row.wrong_count = int(row.wrong_count or 0) + 1
        row.last_wrong_at = moment

    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row, created


def link_chunks(
    db: Session,
    wrong_id: str,
    chunk_ids: list[str],
    commit: bool = True,
) -> int:
    """写错题↔来源片段。父行先落库，再插关联；重复 chunk 去重，返回插入数。"""
    if db.get(WrongAnswerORM, wrong_id) is None:
        return 0

    # 模型没有 relationship，关联行依赖父行已存在；先确保父行持久化。
    db.commit()

    existing = set(
        db.execute(
            select(WrongAnswerChunkORM.chunk_id).where(
                WrongAnswerChunkORM.wrong_answer_id == wrong_id
            )
        )
        .scalars()
        .all()
    )
    inserted = 0
    for chunk_id in dict.fromkeys(chunk_ids or []):
        if not chunk_id or chunk_id in existing:
            continue
        db.add(WrongAnswerChunkORM(wrong_answer_id=wrong_id, chunk_id=chunk_id))
        existing.add(chunk_id)
        inserted += 1

    if commit:
        db.commit()
    else:
        db.flush()
    return inserted


def get_wrong(db: Session, wrong_id: str) -> WrongAnswerORM | None:
    return db.get(WrongAnswerORM, wrong_id)


def delete_wrong_answer(db: Session, wrong_id: str) -> bool:
    """删除一条错题（已会不再练）。

    关联的 `wrong_answer_chunk` 由外键 ON DELETE CASCADE 一并清理。
    不存在返回 False，存在则删除并提交。
    """
    row = db.get(WrongAnswerORM, wrong_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def mark_mastered(
    db: Session,
    wrong_id: str,
    now: datetime | None = None,
    commit: bool = True,
) -> bool:
    """手动标记已掌握：保留记录与 FSRS 状态，只让它移出到期队列与提醒。"""
    row = db.get(WrongAnswerORM, wrong_id)
    if row is None:
        return False
    row.manual_mastered = 1
    row.mastered_at = _now(now)
    if commit:
        db.commit()
    return True


def unmark_mastered(db: Session, wrong_id: str, commit: bool = True) -> bool:
    row = db.get(WrongAnswerORM, wrong_id)
    if row is None:
        return False
    row.manual_mastered = 0
    row.mastered_at = None
    if commit:
        db.commit()
    return True


def list_wrong(
    db: Session,
    kb_id: str | None = None,
    include_mastered: bool = False,
    limit: int = 50,
) -> list[WrongAnswerORM]:
    stmt = select(WrongAnswerORM)
    if kb_id:
        stmt = stmt.where(WrongAnswerORM.kb_id == kb_id)
    if not include_mastered:
        stmt = stmt.where(WrongAnswerORM.manual_mastered == 0)
    stmt = stmt.order_by(WrongAnswerORM.last_wrong_at.desc()).limit(limit)
    return list(db.execute(stmt).scalars().all())


def due_queue(
    db: Session,
    kb_id: str | None = None,
    now: datetime | None = None,
    limit: int = 50,
) -> list[WrongAnswerORM]:
    """到期队列：未手动掌握且 fsrs_due_at <= now，按到期时间升序。"""
    moment = _now(now)
    stmt = select(WrongAnswerORM).where(
        WrongAnswerORM.manual_mastered == 0,
        WrongAnswerORM.fsrs_due_at.is_not(None),
        WrongAnswerORM.fsrs_due_at <= moment,
    )
    if kb_id:
        stmt = stmt.where(WrongAnswerORM.kb_id == kb_id)
    stmt = stmt.order_by(WrongAnswerORM.fsrs_due_at.asc()).limit(limit)
    return list(db.execute(stmt).scalars().all())


def apply_review(
    db: Session,
    wrong_id: str,
    rating: str,
    now: datetime | None = None,
    commit: bool = True,
) -> WrongAnswerORM | None:
    """按评分推进 FSRS 调度并写回 fsrs_* 列。"""
    row = db.get(WrongAnswerORM, wrong_id)
    if row is None:
        return None

    state = fsrs.state_from_fields(
        state=row.fsrs_state,
        stability=row.fsrs_stability,
        difficulty=row.fsrs_difficulty,
        due_at=row.fsrs_due_at,
        last_review_at=row.fsrs_last_review_at,
        reviews=row.fsrs_reviews,
        lapses=row.fsrs_lapses,
    )
    result = fsrs.review(state, rating, _now(now))
    row.fsrs_state = result["state"]
    row.fsrs_stability = result["stability"]
    row.fsrs_difficulty = result["difficulty"]
    row.fsrs_due_at = result["due_at"]
    row.fsrs_last_review_at = result["last_review_at"]
    row.fsrs_reviews = result["reviews"]
    row.fsrs_lapses = result["lapses"]

    if commit:
        db.commit()
        db.refresh(row)
    return row


def snapshot_to_question_dict(wrong: WrongAnswerORM) -> dict:
    """从快照还原题目字典，供「重练这一题」复用，不重新生成。"""
    raw = wrong.snapshot_options or []
    if isinstance(raw, dict):
        options = list(raw.get("options") or [])
        qtype = _type_value(raw.get("type") or "single")
    else:  # 兼容旧式纯列表快照
        options = list(raw or [])
        qtype = "single"

    return {
        "type": qtype,
        "stem": wrong.snapshot_stem or "",
        "options": options,
        "answer": wrong.snapshot_answer or "",
        "explanation": wrong.snapshot_explanation or "",
        "source_chunk_ids": list(wrong.snapshot_source_chunk_ids or []),
    }


def count_by_kb(db: Session, kb_id: str | None = None) -> int:
    stmt = select(func.count()).select_from(WrongAnswerORM)
    if kb_id:
        stmt = stmt.where(WrongAnswerORM.kb_id == kb_id)
    return int(db.execute(stmt).scalar_one())


def count_due(
    db: Session,
    kb_id: str | None = None,
    now: datetime | None = None,
) -> int:
    stmt = (
        select(func.count())
        .select_from(WrongAnswerORM)
        .where(
            WrongAnswerORM.manual_mastered == 0,
            WrongAnswerORM.fsrs_due_at.is_not(None),
            WrongAnswerORM.fsrs_due_at <= _now(now),
        )
    )
    if kb_id:
        stmt = stmt.where(WrongAnswerORM.kb_id == kb_id)
    return int(db.execute(stmt).scalar_one())
