"""学习计划仓储（study_plan）。

单 Agent 的产物：一行一次规划，`markdown` 是给人看的计划，`meta` 记录本次
用了哪些工具、时间范围与知识库名。隔离单位是知识库：`kb_id` 为空表示
这一次规划跨全部知识库，不做额外投影——本地 SQLite 取 20 份正文没有成本。

写函数提交事务；读函数从不提交。
"""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.infrastructure.db.models import StudyPlanORM


def create_plan(
    db: Session,
    *,
    kb_id: str | None,
    goal: str,
    markdown: str,
    meta: dict | None = None,
) -> StudyPlanORM:
    """新建一份计划并提交，返回落库后的行。"""
    row = StudyPlanORM(
        id=str(uuid4()),
        kb_id=kb_id or None,
        goal=(goal or "")[:500],
        markdown=markdown or "",
        meta=dict(meta or {}),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_plan(db: Session, plan_id: str) -> StudyPlanORM | None:
    return db.get(StudyPlanORM, plan_id)


def list_plans(
    db: Session, kb_id: str | None = None, limit: int = 20
) -> list[StudyPlanORM]:
    """按创建时间倒序列出计划；`kb_id` 为空时跨全部知识库。"""
    stmt = select(StudyPlanORM)
    if kb_id:
        stmt = stmt.where(StudyPlanORM.kb_id == kb_id)
    stmt = stmt.order_by(StudyPlanORM.created_at.desc()).limit(
        max(1, min(limit, 100))
    )
    return list(db.execute(stmt).scalars().all())


def delete_plan(db: Session, plan_id: str) -> bool:
    row = db.get(StudyPlanORM, plan_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
