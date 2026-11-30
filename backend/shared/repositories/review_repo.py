"""回顾报告的数据来源与持久化（PRD_v2 §2.9 / §4.7）。

本模块承担两件事：

1. `collect_metrics`：把时间窗内的学习行为聚合成回顾报告的指标；
2. 报告本体的 CRUD：`create_report / get_report / list_reports / delete_report /
   update_push_status`。

隔离单位是知识库（kb_id）。`kb_id=None` 表示跨库汇总；指定时所有查询都先按
kb_id 过滤，避免把别的库的数字混进本库回顾。

口径：
- 「完成练习」只算 `status=submitted` 且 `finished_at` 落在窗口内的会话；
- 「实际作答」是 `practice_answer` 行数，正确率 = 正确 /（正确 + 错误），
  没有任何作答时为 0，而不是 100 或 null；
- 「新增错题」按 `first_wrong_at` 落在窗口内；
- 「待复习错题」看的是**当前**到期且未手动掌握的错题，不受窗口限制；
- 「薄弱知识点」= 窗口内新增或当前未手动掌握的错题，按错误次数取前 5 条；
- 「本期资料主题」= 窗口内新增资料的 `source_name` 去重后前 8 个。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from shared.infrastructure.db.models import (
    ChunkORM,
    DocumentORM,
    KnowledgeBaseORM,
    PracticeAnswerORM,
    PracticeSessionORM,
    QuestionORM,
    ReviewReportORM,
    WrongAnswerORM,
)


def utcnow_naive() -> datetime:
    """SQLite 的 DateTime 列不带时区，统一用「朴素 UTC」比较。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_iso(value: datetime | None) -> str | None:
    """输出带时区的 ISO 字符串，避免浏览器把它当本地时间。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _count(db: Session, stmt) -> int:
    return int(db.execute(stmt).scalar_one())


def _accuracy(correct: int, wrong: int) -> float:
    total = correct + wrong
    return round(correct / total * 100, 1) if total else 0.0


# ---------- 时间窗聚合 ----------


def collect_metrics(
    db: Session,
    *,
    kb_id: str | None,
    window_days: int = 7,
    now: datetime | None = None,
) -> tuple[datetime, datetime, dict]:
    """聚合一整段时间窗，返回 (period_start, period_end, metrics)。

    metrics 是**快照**：报告存下来之后就与库解耦，之后删资料不会让历史报告变空。
    """
    end = utcnow_naive() if now is None else now
    start = end - timedelta(days=max(1, int(window_days)))

    # ---- 资料与片段 ----
    doc_where = [
        DocumentORM.created_at >= start,
        DocumentORM.created_at <= end,
    ]
    if kb_id:
        doc_where.append(DocumentORM.kb_id == kb_id)
    documents_added = _count(
        db,
        select(func.count()).select_from(DocumentORM).where(*doc_where),
    )

    # chunk 没有 created_at，用所属 document 的入窗时间代表「本期新增」。
    chunk_where = [
        DocumentORM.created_at >= start,
        DocumentORM.created_at <= end,
    ]
    if kb_id:
        chunk_where.append(DocumentORM.kb_id == kb_id)
    chunks_added = _count(
        db,
        select(func.count())
        .select_from(ChunkORM)
        .join(DocumentORM, DocumentORM.id == ChunkORM.document_id)
        .where(*chunk_where),
    )

    # ---- 出题 ----
    question_where = [QuestionORM.created_at >= start, QuestionORM.created_at <= end]
    if kb_id:
        question_where.append(QuestionORM.kb_id == kb_id)
    questions_generated = _count(
        db,
        select(func.count()).select_from(QuestionORM).where(*question_where),
    )

    # ---- 练习与作答 ----
    session_where = [
        PracticeSessionORM.status == "submitted",
        PracticeSessionORM.finished_at.is_not(None),
        PracticeSessionORM.finished_at >= start,
        PracticeSessionORM.finished_at <= end,
    ]
    if kb_id:
        session_where.append(PracticeSessionORM.kb_id == kb_id)
    practice_sessions = _count(
        db,
        select(func.count()).select_from(PracticeSessionORM).where(*session_where),
    )

    answer_rows = db.execute(
        select(PracticeAnswerORM.is_correct).where(
            PracticeAnswerORM.session_id.in_(
                select(PracticeSessionORM.id).where(*session_where)
            )
        )
    ).scalars().all()
    correct = sum(1 for value in answer_rows if value)
    wrong = sum(1 for value in answer_rows if not value)
    answers = len(answer_rows)

    # ---- 错题 ----
    wrong_new_where = [WrongAnswerORM.first_wrong_at >= start, WrongAnswerORM.first_wrong_at <= end]
    if kb_id:
        wrong_new_where.append(WrongAnswerORM.kb_id == kb_id)
    wrong_new = _count(
        db,
        select(func.count()).select_from(WrongAnswerORM).where(*wrong_new_where),
    )

    due_where = [
        WrongAnswerORM.manual_mastered == 0,
        WrongAnswerORM.fsrs_due_at.is_not(None),
        WrongAnswerORM.fsrs_due_at <= end,
    ]
    if kb_id:
        due_where.append(WrongAnswerORM.kb_id == kb_id)
    wrong_due = _count(
        db,
        select(func.count()).select_from(WrongAnswerORM).where(*due_where),
    )

    # ---- 薄弱知识点：窗口内新增、或当前仍未掌握的错题，按错误次数倒序 ----
    weak_where = [
        or_(
            and_(
                WrongAnswerORM.first_wrong_at >= start,
                WrongAnswerORM.first_wrong_at <= end,
            ),
            WrongAnswerORM.manual_mastered == 0,
        )
    ]
    if kb_id:
        weak_where.append(WrongAnswerORM.kb_id == kb_id)
    weak_rows = list(
        db.execute(
            select(WrongAnswerORM)
            .where(*weak_where)
            .order_by(
                WrongAnswerORM.wrong_count.desc(),
                WrongAnswerORM.last_wrong_at.desc(),
            )
            .limit(5)
        )
        .scalars()
        .all()
    )

    kb_names: dict[str, str] = {}
    weak_kb_ids = {row.kb_id for row in weak_rows if row.kb_id}
    if weak_kb_ids:
        kb_names = dict(
            db.execute(
                select(KnowledgeBaseORM.id, KnowledgeBaseORM.name).where(
                    KnowledgeBaseORM.id.in_(weak_kb_ids)
                )
            ).all()
        )
    weak_points = [
        {
            "kb_id": row.kb_id or "",
            "kb_name": kb_names.get(row.kb_id) or "未知知识库",
            "stem": (row.snapshot_stem or "")[:60],
            "wrong_count": int(row.wrong_count or 0),
        }
        for row in weak_rows
    ]

    # ---- 本期资料主题：窗口内新增资料的来源名，去重后最多 8 个 ----
    topic_names = db.execute(
        select(DocumentORM.source_name)
        .where(*doc_where)
        .order_by(DocumentORM.created_at)
    ).scalars().all()
    topics = list(
        dict.fromkeys(name for name in topic_names if (name or "").strip())
    )[:8]

    metrics = {
        "documents_added": documents_added,
        "chunks_added": chunks_added,
        "questions_generated": questions_generated,
        "practice_sessions": practice_sessions,
        "answers": answers,
        "accuracy": _accuracy(correct, wrong),
        "wrong_new": wrong_new,
        "wrong_due": wrong_due,
        "weak_points": weak_points,
        "topics": topics,
    }
    return start, end, metrics


# ---------- 报告持久化 ----------


def create_report(
    db: Session,
    *,
    kb_id: str | None,
    window_days: int,
    period_start: datetime,
    period_end: datetime,
    markdown: str,
    metrics: dict,
    trigger: str = "manual",
    push_status: str = "pending",
    push_detail: str = "",
) -> ReviewReportORM:
    row = ReviewReportORM(
        id=uuid4().hex,
        kb_id=kb_id,
        window_days=window_days,
        period_start=period_start,
        period_end=period_end,
        markdown=markdown or "",
        metrics=metrics or {},
        trigger=trigger,
        push_status=push_status,
        push_detail=push_detail or "",
        created_at=utcnow_naive(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_report(db: Session, report_id: str) -> ReviewReportORM | None:
    return db.get(ReviewReportORM, report_id)


def list_reports(
    db: Session,
    kb_id: str | None = None,
    limit: int = 20,
) -> list[ReviewReportORM]:
    stmt = select(ReviewReportORM)
    if kb_id:
        stmt = stmt.where(ReviewReportORM.kb_id == kb_id)
    stmt = stmt.order_by(ReviewReportORM.created_at.desc()).limit(max(1, int(limit)))
    return list(db.execute(stmt).scalars().all())


def delete_report(db: Session, report_id: str) -> bool:
    row = db.get(ReviewReportORM, report_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def update_push_status(
    db: Session,
    report_id: str,
    status: str,
    detail: str = "",
) -> ReviewReportORM | None:
    """记录推送结果；失败也落库，界面才能显示「上次推送失败 + 原因」。"""
    row = db.get(ReviewReportORM, report_id)
    if row is None:
        return None
    row.push_status = status
    row.push_detail = detail or ""
    db.commit()
    db.refresh(row)
    return row
