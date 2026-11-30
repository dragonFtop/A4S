"""概览接口（PRD_v2 §4.7）：一次性返回首页所需的聚合数据。

`kb_id` 为空表示跨全部知识库汇总。零数据时 `empty=true`，由前端展示引导。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from shared.api.deps import get_db
from shared.repositories import stats_repo
from shared.schemas.overview import (
    OverviewCards,
    OverviewOut,
    RecentDocumentOut,
    RecentDueOut,
)

router = APIRouter(tags=["overview"])


@router.get("/overview", response_model=OverviewOut)
def overview(kb_id: str | None = None, db: Session = Depends(get_db)) -> OverviewOut:
    documents = stats_repo.count_documents(db, kb_id=kb_id, status="ready")
    questions = stats_repo.count_questions(db, kb_id=kb_id)
    wrongs = stats_repo.count_wrongs(db, kb_id=kb_id)
    due_today = stats_repo.count_due(db, kb_id=kb_id)
    knowledge_bases = stats_repo.count_kbs(db)

    return OverviewOut(
        cards=OverviewCards(
            knowledge_bases=knowledge_bases,
            documents=documents,
            questions=questions,
            wrongs=wrongs,
            due_today=due_today,
        ),
        recent_documents=[
            RecentDocumentOut(**row)
            for row in stats_repo.recent_documents(db, kb_id=kb_id)
        ],
        recent_due=[
            RecentDueOut(**row) for row in stats_repo.recent_due(db, kb_id=kb_id)
        ],
        empty=(documents + questions + wrongs) == 0,
    )
