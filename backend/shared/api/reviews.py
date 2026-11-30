"""回顾报告接口（PRD_v2 §4.7）。

- `GET    /reviews?kb_id=&limit=`  报告列表（按创建时间倒序）
- `POST   /reviews`                生成一份报告（body 可只给 `{}`）
- `DELETE /reviews/{id}`           删除报告
- `POST   /reviews/{id}/push`      推送报告到配置的邮箱

v1 只有单库单用户，所有接口只依赖 `get_db`，不需要空间/登录上下文。
生成是同步的：报告要立刻展示，模型未配置时走确定性模板，不会 500。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

import client.services.review_service as review_service
from shared.infrastructure.db.models import ReviewReportORM
from shared.infrastructure.db.session import get_db
from shared.repositories import review_repo
from shared.schemas.review import ReviewCreateIn, ReviewOut, ReviewPushOut

router = APIRouter(prefix="/reviews", tags=["reviews"])


def _out(row: ReviewReportORM) -> ReviewOut:
    return ReviewOut(
        id=row.id,
        kb_id=row.kb_id,
        window_days=row.window_days,
        period_start=row.period_start,
        period_end=row.period_end,
        markdown=row.markdown,
        metrics=row.metrics or {},
        trigger=row.trigger,
        push_status=row.push_status,
        created_at=row.created_at,
    )


@router.get("", response_model=list[ReviewOut])
def list_reviews(
    kb_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[ReviewOut]:
    return [
        _out(row)
        for row in review_repo.list_reports(db, kb_id=kb_id, limit=limit)
    ]


@router.post("", response_model=ReviewOut, status_code=201)
def create_review(
    payload: ReviewCreateIn,
    db: Session = Depends(get_db),
) -> ReviewOut:
    try:
        report = review_service.build_report(
            db,
            kb_id=payload.kb_id,
            window_days=payload.window_days,
            trigger=payload.trigger,
        )
    except review_service.ReviewError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _out(report)


@router.delete("/{report_id}")
def delete_review(
    report_id: str,
    db: Session = Depends(get_db),
) -> dict:
    if not review_repo.delete_report(db, report_id):
        raise HTTPException(status_code=404, detail=f"报告不存在：{report_id}")
    return {"deleted": report_id}


@router.post("/{report_id}/push", response_model=ReviewPushOut)
def push_review(
    report_id: str,
    db: Session = Depends(get_db),
) -> ReviewPushOut:
    report = review_repo.get_report(db, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"报告不存在：{report_id}")
    result = review_service.push_report(db, report)
    return ReviewPushOut(
        ok=result["ok"],
        message=result["message"],
        push_status=result["status"],
    )
