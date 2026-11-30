"""练习接口（PRD_v2 §4.5 / §4.6 / §5）。

出题与笔记起草同构：`POST /practice/generate` 立刻返回 job，前端轮询
`/practice/jobs/{id}`；一次性长请求在模型慢的时候只会让界面卡死，还会被浏览器
或代理掐断。

作答拆成两步：先建会话拿题（不含答案），逐题自动保存，最后提交统一判分。
判分口径全部交给 `shared.services.grading`，错题与 FSRS 交给仓储层——
本文件只负责参数校验、事务边界和 DTO 转换。

v1 不再有账号/空间：全部端点只依赖 `get_db`。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from shared.api.deps import get_db
from shared.infrastructure.db.models import (
    ChunkORM,
    DocumentORM,
    KnowledgeBaseORM,
    QuestionORM,
    WrongAnswerORM,
)
from shared.repositories import practice as practice_repo
from shared.repositories import questions as questions_repo
from shared.repositories import wrong_answers as wrong_answers_repo
from shared.schemas.practice import (
    AnswerIn,
    AnswerOut,
    DueOut,
    GenerateIn,
    GenerateOut,
    JobOut,
    KbBrief,
    PracticeMetaOut,
    PracticeStatsOut,
    QuestionOut,
    QuestionPreviewOut,
    QuestionResultOut,
    RetryIn,
    SessionBriefOut,
    SessionCreateIn,
    SessionOut,
    SubmitIn,
    SubmitOut,
    WrongAnswerOut,
)
from shared.services import grading
import shared.services.practice_prompts as practice_prompts
import client.services.practice_service as practice_service


class _Validation400Route(APIRoute):
    """把请求体校验失败转成 400。

    练习接口的调用方是自家前端，参数错误（题量越界、缺字段）属于用户输入问题，
    统一按 400 返回比 FastAPI 默认的 422 更好对接。
    """

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def _handler(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = exc.errors()
                first = errors[0] if errors else {}
                loc = ".".join(str(part) for part in first.get("loc", ()))
                message = first.get("msg", "参数不合法")
                raise HTTPException(
                    status_code=400,
                    detail=f"{loc}: {message}" if loc else message,
                ) from exc

        return _handler


router = APIRouter(prefix="/practice", tags=["practice"], route_class=_Validation400Route)


# ---------- DTO 转换 ----------


def _question_out(question: QuestionORM) -> QuestionOut:
    return QuestionOut(
        id=question.id,
        kb_id=question.kb_id,
        type=question.type,
        stem=question.stem or "",
        options=list(question.options or []),
        source_chunk_ids=list(question.source_chunk_ids or []),
    )


def _question_preview(question: QuestionORM) -> QuestionPreviewOut:
    return QuestionPreviewOut(
        id=question.id,
        kb_id=question.kb_id,
        type=question.type,
        stem=question.stem or "",
        options=list(question.options or []),
        source_chunk_ids=list(question.source_chunk_ids or []),
        answer=question.answer or "",
        explanation=question.explanation or "",
    )


def _question_result(
    question: QuestionORM,
    *,
    user_answer: str,
    status: str,
    is_correct: bool | None,
) -> QuestionResultOut:
    return QuestionResultOut(
        id=question.id,
        kb_id=question.kb_id,
        type=question.type,
        stem=question.stem or "",
        options=list(question.options or []),
        source_chunk_ids=list(question.source_chunk_ids or []),
        answer=question.answer or "",
        explanation=question.explanation or "",
        user_answer=user_answer or "",
        status=status,  # type: ignore[arg-type]
        is_correct=is_correct,
    )


def _snapshot_options(wrong: WrongAnswerORM) -> list[str]:
    raw = wrong.snapshot_options or []
    if isinstance(raw, dict):
        return list(raw.get("options") or [])
    return list(raw or [])


def _wrong_out(wrong: WrongAnswerORM) -> WrongAnswerOut:
    return WrongAnswerOut(
        id=wrong.id,
        kb_id=wrong.kb_id,
        question_id=wrong.question_id,
        stem=wrong.snapshot_stem or "",
        options=_snapshot_options(wrong),
        answer=wrong.snapshot_answer or "",
        explanation=wrong.snapshot_explanation or "",
        source_chunk_ids=list(wrong.snapshot_source_chunk_ids or []),
        user_answer=wrong.snapshot_user_answer or "",
        wrong_count=int(wrong.wrong_count or 0),
        last_wrong_at=wrong.last_wrong_at,
        first_wrong_at=wrong.first_wrong_at,
        manual_mastered=bool(wrong.manual_mastered),
        fsrs_due_at=wrong.fsrs_due_at,
        fsrs_state=wrong.fsrs_state or "new",
    )


def _saved_answer_status(
    question_type: str,
    user_answer: str,
    self_grade: str | None,
    is_correct: bool,
) -> str:
    """把已落库的作答还原成统一 status（续答与提交后回顾用）。"""
    if not (user_answer or "").strip():
        return grading.STATUS_UNANSWERED
    if question_type == "short":
        if self_grade:
            try:
                return grading.apply_self_grade(self_grade)["status"]
            except ValueError:
                return grading.STATUS_PENDING
        return grading.STATUS_PENDING
    return grading.STATUS_CORRECT if is_correct else grading.STATUS_WRONG


def _session_out(
    db: Session,
    session,
    *,
    include_answers: bool,
) -> SessionOut:
    question_ids = practice_repo.session_question_ids(session)
    questions = questions_repo.list_by_ids(db, question_ids)
    by_id = {question.id: question for question in questions}

    answers: list[AnswerOut] = []
    if include_answers:
        for row in practice_repo.list_answers(db, session.id):
            question = by_id.get(row.question_id or "")
            if question is None:
                continue
            status = _saved_answer_status(
                question.type,
                row.user_answer or "",
                row.self_grade,
                bool(row.is_correct),
            )
            answers.append(
                AnswerOut(
                    question_id=question.id,
                    user_answer=row.user_answer or "",
                    is_correct=(
                        None
                        if status in (grading.STATUS_UNANSWERED, grading.STATUS_PENDING)
                        else status == grading.STATUS_CORRECT
                    ),
                    self_grade=row.self_grade,  # type: ignore[arg-type]
                    status=status,  # type: ignore[arg-type]
                )
            )

    return SessionOut(
        id=session.id,
        kb_id=session.kb_id,
        mode=session.mode,  # type: ignore[arg-type]
        status=session.status,  # type: ignore[arg-type]
        score=float(session.score or 0.0),
        started_at=session.started_at,
        finished_at=session.finished_at,
        questions=[_question_out(question) for question in questions],
        answers=answers,
    )


def _require_session(db: Session, session_id: str):
    session = practice_repo.get_session(db, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="练习会话不存在")
    return session


def _require_kb(db: Session, kb_id: str) -> KnowledgeBaseORM:
    kb = db.get(KnowledgeBaseORM, kb_id)
    if kb is None:
        raise HTTPException(status_code=400, detail="知识库不存在或已删除")
    return kb


def _kb_counts(db: Session, kb_ids: list[str]) -> dict[str, tuple[int, int]]:
    """批量统计各 KB 的资料数与片段数。"""
    if not kb_ids:
        return {}
    counts: dict[str, tuple[int, int]] = {kb_id: (0, 0) for kb_id in kb_ids}

    document_rows = db.execute(
        select(DocumentORM.kb_id, func.count())
        .where(DocumentORM.kb_id.in_(kb_ids))
        .group_by(DocumentORM.kb_id)
    ).all()
    chunk_rows = db.execute(
        select(ChunkORM.kb_id, func.count())
        .where(ChunkORM.kb_id.in_(kb_ids))
        .group_by(ChunkORM.kb_id)
    ).all()

    documents = {kb_id: int(total or 0) for kb_id, total in document_rows}
    chunks = {kb_id: int(total or 0) for kb_id, total in chunk_rows}
    for kb_id in kb_ids:
        counts[kb_id] = (documents.get(kb_id, 0), chunks.get(kb_id, 0))
    return counts


# ---------- 出题 ----------


@router.get("/meta", response_model=PracticeMetaOut)
def practice_meta(
    kb_id: str | None = None,
    db: Session = Depends(get_db),
) -> PracticeMetaOut:
    """题型、题量上下限、KB 列表与该库的题目/错题/到期统计。"""
    kbs = list(
        db.scalars(
            select(KnowledgeBaseORM)
            .where(KnowledgeBaseORM.archived_at.is_(None))
            .order_by(KnowledgeBaseORM.created_at)
        )
    )
    counts = _kb_counts(db, [kb.id for kb in kbs])

    question_stmt = select(func.count()).select_from(QuestionORM)
    if kb_id:
        question_stmt = question_stmt.where(QuestionORM.kb_id == kb_id)
    question_count = int(db.execute(question_stmt).scalar_one() or 0)

    return PracticeMetaOut(
        types=list(practice_prompts.TYPE_ORDER),
        count={
            "min": practice_service.MIN_COUNT,
            "max": practice_service.MAX_COUNT,
            "default": practice_service.DEFAULT_COUNT,
        },
        kbs=[
            KbBrief(
                id=kb.id,
                name=kb.name,
                document_count=counts.get(kb.id, (0, 0))[0],
                chunk_count=counts.get(kb.id, (0, 0))[1],
            )
            for kb in kbs
        ],
        stats=PracticeStatsOut(
            questions=question_count,
            wrongs=wrong_answers_repo.count_by_kb(db, kb_id),
            due=wrong_answers_repo.count_due(db, kb_id),
        ),
    )


@router.post("/generate", response_model=GenerateOut)
def generate(payload: GenerateIn) -> GenerateOut:
    try:
        job = practice_service.start_generation(payload.model_dump())
    except practice_service.PracticeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return GenerateOut(job_id=job["job_id"], state=job["state"])


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db)) -> JobOut:
    snapshot = practice_service.get_job(job_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="出题任务不存在或已过期")

    question_ids = [str(item) for item in (snapshot.get("question_ids") or [])]
    questions: list[QuestionPreviewOut] = []
    if snapshot.get("state") == "done" and question_ids:
        questions = [
            _question_preview(row)
            for row in questions_repo.list_by_ids(db, question_ids)
        ]

    return JobOut(
        job_id=job_id,
        state=snapshot.get("state", "pending"),
        total=int(snapshot.get("total") or 0),
        done=int(snapshot.get("done") or 0),
        message=snapshot.get("message") or "",
        question_ids=question_ids,
        questions=questions,
        started_at=snapshot.get("started_at"),
        finished_at=snapshot.get("finished_at"),
    )


# ---------- 会话 ----------


@router.post("/sessions", response_model=SessionOut)
def create_session(payload: SessionCreateIn, db: Session = Depends(get_db)) -> SessionOut:
    question_ids = list(dict.fromkeys(item for item in payload.question_ids if item))
    if not question_ids:
        raise HTTPException(status_code=400, detail="题目列表不能为空")

    _require_kb(db, payload.kb_id)
    questions = questions_repo.list_by_ids(db, question_ids)
    if len(questions) != len(question_ids):
        raise HTTPException(status_code=400, detail="部分题目不存在或已删除")
    if any(question.kb_id != payload.kb_id for question in questions):
        raise HTTPException(status_code=400, detail="题目不属于该知识库")

    session = practice_repo.create_session(
        db,
        kb_id=payload.kb_id,
        mode=payload.mode,
        question_ids=question_ids,
        commit=False,
    )
    session.status = "in_progress"
    db.commit()
    db.refresh(session)
    return _session_out(db, session, include_answers=False)


@router.get("/sessions", response_model=list[SessionBriefOut])
def list_sessions(
    kb_id: str | None = None,
    limit: int = 20,
    db: Session = Depends(get_db),
) -> list[SessionBriefOut]:
    rows = practice_repo.list_sessions(db, kb_id, limit=max(1, min(limit, 100)))
    return [
        SessionBriefOut(
            id=session.id,
            kb_id=session.kb_id,
            mode=session.mode,  # type: ignore[arg-type]
            status=session.status,  # type: ignore[arg-type]
            score=float(session.score or 0.0),
            started_at=session.started_at,
            finished_at=session.finished_at,
            question_count=len(practice_repo.session_question_ids(session)),
        )
        for session in rows
    ]


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session(session_id: str, db: Session = Depends(get_db)) -> SessionOut:
    session = _require_session(db, session_id)
    return _session_out(db, session, include_answers=True)


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str, db: Session = Depends(get_db)) -> dict:
    _require_session(db, session_id)
    practice_repo.delete_session(db, session_id)
    return {"deleted": True, "session_id": session_id}


# ---------- 作答与提交 ----------


@router.post("/sessions/{session_id}/answers", response_model=AnswerOut)
def save_answer(
    session_id: str,
    payload: AnswerIn,
    db: Session = Depends(get_db),
) -> AnswerOut:
    """逐题自动保存：断点续答靠它，不靠浏览器本地缓存。"""
    session = _require_session(db, session_id)
    if payload.question_id not in practice_repo.session_question_ids(session):
        raise HTTPException(status_code=400, detail="题目不属于该练习会话")

    question = questions_repo.get_question(db, payload.question_id)
    if question is None:
        raise HTTPException(status_code=400, detail="题目不存在或已删除")

    self_grade = payload.self_grade if question.type == "short" else None
    if question.type == "short" and self_grade:
        grade = grading.apply_self_grade(self_grade)
    else:
        grade = grading.grade_answer(question.type, question.answer, payload.user_answer)

    practice_repo.upsert_answer(
        db,
        session_id,
        question.id,
        payload.user_answer,
        bool(grade["is_correct"]),
        self_grade,
    )
    return AnswerOut(
        question_id=question.id,
        user_answer=payload.user_answer or "",
        is_correct=grade["is_correct"],
        self_grade=self_grade,
        status=grade["status"],  # type: ignore[arg-type]
    )


@router.post("/sessions/{session_id}/submit", response_model=SubmitOut)
def submit_session(
    session_id: str,
    payload: SubmitIn,
    db: Session = Depends(get_db),
) -> SubmitOut:
    """整卷提交：合并请求与已保存作答，统一判分、写错题、算总分。"""
    session = _require_session(db, session_id)
    question_ids = practice_repo.session_question_ids(session)
    questions = {row.id: row for row in questions_repo.list_by_ids(db, question_ids)}
    saved = {
        row.question_id: row
        for row in practice_repo.list_answers(db, session_id)
        if row.question_id
    }
    incoming = {item.question_id: item for item in payload.answers}

    correct = wrong = unanswered = pending = 0
    results: list[QuestionResultOut] = []

    for question_id in question_ids:
        question = questions.get(question_id)
        if question is None:  # 题被删了，跳过但保留会话
            continue

        submitted = incoming.get(question_id)
        stored = saved.get(question_id)

        user_answer = (
            submitted.user_answer
            if submitted is not None
            else (stored.user_answer if stored is not None else "")
        )
        self_grade = (
            submitted.self_grade
            if submitted is not None
            else (stored.self_grade if stored is not None else None)
        )
        if question.type != "short":
            self_grade = None

        if not (user_answer or "").strip():
            status = grading.STATUS_UNANSWERED
            is_correct: bool | None = None
            count_as_wrong = False
        elif question.type == "short" and not self_grade:
            status = grading.STATUS_PENDING
            is_correct = None
            count_as_wrong = False
        elif question.type == "short":
            grade = grading.apply_self_grade(self_grade)
            status = grade["status"]
            is_correct = grade["is_correct"]
            count_as_wrong = grade["count_as_wrong"]
        else:
            grade = grading.grade_answer(question.type, question.answer, user_answer)
            status = grade["status"]
            is_correct = grade["is_correct"]
            count_as_wrong = status == grading.STATUS_WRONG

        if submitted is not None or stored is not None:
            practice_repo.upsert_answer(
                db,
                session_id,
                question.id,
                user_answer,
                bool(is_correct),
                self_grade,
                commit=False,
            )

        if status == grading.STATUS_CORRECT:
            correct += 1
        elif status == grading.STATUS_WRONG:
            wrong += 1
            if count_as_wrong:
                wrong_row, _created = wrong_answers_repo.upsert_wrong(
                    db,
                    kb_id=session.kb_id,
                    question=question,
                    user_answer=user_answer,
                    commit=False,
                )
                wrong_answers_repo.link_chunks(
                    db, wrong_row.id, list(question.source_chunk_ids or [])
                )
        elif status == grading.STATUS_UNANSWERED:
            unanswered += 1
        else:
            pending += 1

        results.append(
            _question_result(
                question,
                user_answer=user_answer,
                status=status,
                is_correct=is_correct,
            )
        )

    graded = correct + wrong
    score = round(correct / graded * 100, 1) if graded else 0.0
    practice_repo.finish_session(db, session_id, score, status="submitted")

    return SubmitOut(
        session_id=session_id,
        score=score,
        correct=correct,
        wrong=wrong,
        unanswered=unanswered,
        pending=pending,
        results=results,
    )


# ---------- 错题本 / 到期队列 / 重练 ----------


@router.get("/wrong-answers", response_model=list[WrongAnswerOut])
def list_wrong_answers(
    kb_id: str | None = None,
    include_mastered: bool = False,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> list[WrongAnswerOut]:
    rows = wrong_answers_repo.list_wrong(
        db,
        kb_id=kb_id,
        include_mastered=include_mastered,
        limit=max(1, min(limit, 200)),
    )
    return [_wrong_out(row) for row in rows]


@router.post("/wrong-answers/{wrong_id}/master")
def master_wrong_answer(wrong_id: str, db: Session = Depends(get_db)) -> dict:
    if not wrong_answers_repo.mark_mastered(db, wrong_id):
        raise HTTPException(status_code=404, detail="错题不存在")
    return {"id": wrong_id, "manual_mastered": True}


@router.post("/wrong-answers/{wrong_id}/unmaster")
def unmaster_wrong_answer(wrong_id: str, db: Session = Depends(get_db)) -> dict:
    if not wrong_answers_repo.unmark_mastered(db, wrong_id):
        raise HTTPException(status_code=404, detail="错题不存在")
    return {"id": wrong_id, "manual_mastered": False}


@router.delete("/wrong-answers/{wrong_id}")
def delete_wrong_answer(wrong_id: str, db: Session = Depends(get_db)) -> dict:
    """「已会不再练」：直接删除该错题，不再参与复习与统计。"""
    if not wrong_answers_repo.delete_wrong_answer(db, wrong_id):
        raise HTTPException(status_code=404, detail="错题不存在")
    return {"deleted": True}


@router.post("/retry", response_model=SessionOut)
def retry(payload: RetryIn, db: Session = Depends(get_db)) -> SessionOut:
    """从错题组卷：复用快照，不重新生成；原题已被删时按快照补一道新题。"""
    question_ids: list[str] = []
    kb_id: str | None = None

    for wrong_id in dict.fromkeys(payload.wrong_answer_ids):
        wrong = wrong_answers_repo.get_wrong(db, wrong_id)
        if wrong is None:
            continue
        items = practice_service.session_questions_for_retry(db, [wrong_id])
        if not items:
            continue
        item = items[0]
        kb_id = kb_id or wrong.kb_id

        question_id = item.get("id")
        if not question_id:
            created = questions_repo.create_question(
                db,
                kb_id=wrong.kb_id,
                qtype=item["type"],
                stem=item["stem"],
                options=item["options"],
                answer=item["answer"],
                explanation=item["explanation"],
                source_chunk_ids=item["source_chunk_ids"],
                generated_by="snapshot",
                duplicate_of=wrong.question_id,
            )
            question_id = created.id

        if question_id not in question_ids:
            question_ids.append(question_id)

    if not question_ids or kb_id is None:
        raise HTTPException(status_code=400, detail="所选错题不存在或已删除")

    session = practice_repo.create_session(
        db,
        kb_id=kb_id,
        mode="wrong_review",
        question_ids=question_ids,
        commit=False,
    )
    session.status = "in_progress"
    db.commit()
    db.refresh(session)
    return _session_out(db, session, include_answers=False)


@router.get("/due", response_model=DueOut)
def due_queue(
    kb_id: str | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
) -> DueOut:
    rows = wrong_answers_repo.due_queue(
        db, kb_id=kb_id, limit=max(1, min(limit, 200))
    )
    return DueOut(
        items=[_wrong_out(row) for row in rows],
        today_count=wrong_answers_repo.count_due(db, kb_id),
    )
