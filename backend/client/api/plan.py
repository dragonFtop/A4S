"""学习计划接口（单 Agent）。

- `POST /api/plan`：SSE，规划 → 取数 → 成文；事件见 `client/services/plan_agent`。
  生成要调用模型，不适合普通请求，因此单独开流式会话（不经请求级依赖）。
- `GET /api/plan`：历史计划，可按 kb_id 过滤。
- `GET /api/plan/meta`：可选知识库、只读工具清单、模型是否已配置。
- `GET /api/plan/{id}`：详情（正文 + 本次工具过程）。
- `DELETE /api/plan/{id}`：删除一份计划。

不再有空间/用户上下文，读写只按 kb_id 过滤。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.config import settings
from shared.infrastructure.db.models import KnowledgeBaseORM, StudyPlanORM
from shared.infrastructure.db.session import get_db
from shared.repositories import plans as plan_repo
from shared.schemas.plan import PlanCreateIn, PlanKbOut, PlanMetaOut, PlanOut
import client.services.plan_agent as plan_agent
import client.services.plan_tools as plan_tools

router = APIRouter(prefix="/plan", tags=["plan"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    # 关掉代理/网关的缓冲，否则 delta 会攒成一坨才到前端
    "X-Accel-Buffering": "no",
}


def _out(plan: StudyPlanORM) -> PlanOut:
    return PlanOut(
        id=plan.id,
        kb_id=plan.kb_id,
        goal=plan.goal or "",
        markdown=plan.markdown or "",
        meta=plan.meta or {},
        created_at=plan.created_at,
    )


@router.post("")
async def create_plan(payload: PlanCreateIn) -> StreamingResponse:
    # db 传 None：由 plan_agent 自建独立会话，并在生成结束时关闭
    return StreamingResponse(
        plan_agent.stream_plan(None, payload.model_dump()),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.get("/meta", response_model=PlanMetaOut)
def plan_meta(db: Session = Depends(get_db)) -> PlanMetaOut:
    kbs = db.execute(
        select(KnowledgeBaseORM).order_by(KnowledgeBaseORM.created_at.asc())
    ).scalars()
    return PlanMetaOut(
        kbs=[PlanKbOut(id=kb.id, name=kb.name) for kb in kbs],
        tools=list(plan_tools.TOOLS),
        llm_configured=settings.llm_configured,
    )


@router.get("", response_model=list[PlanOut])
def list_plans(
    kb_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[PlanOut]:
    return [
        _out(plan)
        for plan in plan_repo.list_plans(db, kb_id=kb_id or None, limit=limit)
    ]


@router.get("/{plan_id}", response_model=PlanOut)
def get_plan(plan_id: str, db: Session = Depends(get_db)) -> PlanOut:
    plan = plan_repo.get_plan(db, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在或已删除")
    return _out(plan)


@router.delete("/{plan_id}")
def delete_plan(plan_id: str, db: Session = Depends(get_db)) -> dict:
    if not plan_repo.delete_plan(db, plan_id):
        raise HTTPException(status_code=404, detail="计划不存在或已删除")
    return {"deleted": plan_id}
