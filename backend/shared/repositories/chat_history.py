"""问答会话与消息的持久化。

会话只是「一串消息」的容器：标题取首个问题的前若干字，知识库记下当时的
范围，便于回看。消息的引用存 JSON，刷新后仍能展示来源角标。

删除会话时显式删消息，不依赖 SQLite 的外键级联（默认未必开启）。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from shared.config import IMAGES_DIR
from shared.infrastructure.db.models import ChatConversationORM, ChatMessageORM

_CHAT_IMAGE_RE = re.compile(r"/api/chat/images/([A-Za-z0-9_-]{1,80})")
_CHAT_IMAGE_EXTS = ("png", "jpg", "jpeg", "webp", "gif")


def _cleanup_chat_images(contents: list[str]) -> None:
    """会话删除后顺带清掉它上传过的图片，避免文件越积越多。"""
    img_ids = {
        match for text in contents for match in _CHAT_IMAGE_RE.findall(text or "")
    }
    for img_id in img_ids:
        for ext in _CHAT_IMAGE_EXTS:
            path = IMAGES_DIR / f"{img_id}.{ext}"
            if not path.is_file():
                continue
            try:
                path.unlink()
            except OSError:
                pass
            break


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_conversation(db: Session, *, title: str = "", kb_id: str | None = None) -> ChatConversationORM:
    now = _now()
    row = ChatConversationORM(
        id=uuid4().hex,
        title=(title or "新会话")[:120],
        kb_id=kb_id,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_conversation(db: Session, conversation_id: str) -> ChatConversationORM | None:
    return db.get(ChatConversationORM, conversation_id)


def list_conversations(db: Session, limit: int = 50) -> list[tuple[ChatConversationORM, int]]:
    """按最近活跃倒序，附带消息条数。"""
    stmt = (
        select(ChatConversationORM, func.count(ChatMessageORM.id))
        .outerjoin(ChatMessageORM, ChatMessageORM.conversation_id == ChatConversationORM.id)
        .group_by(ChatConversationORM.id)
        .order_by(ChatConversationORM.updated_at.desc())
        .limit(max(1, int(limit)))
    )
    return [(row, int(count or 0)) for row, count in db.execute(stmt).all()]


def list_messages(db: Session, conversation_id: str) -> list[ChatMessageORM]:
    stmt = (
        select(ChatMessageORM)
        .where(ChatMessageORM.conversation_id == conversation_id)
        .order_by(ChatMessageORM.created_at, ChatMessageORM.id)
    )
    return list(db.execute(stmt).scalars().all())


def add_message(
    db: Session,
    conversation_id: str,
    role: str,
    content: str,
    citations: list[dict] | None = None,
) -> ChatMessageORM:
    now = _now()
    row = ChatMessageORM(
        id=uuid4().hex,
        conversation_id=conversation_id,
        role=role,
        content=content or "",
        citations=citations or [],
        created_at=now,
    )
    db.add(row)
    conversation = db.get(ChatConversationORM, conversation_id)
    if conversation is not None:
        conversation.updated_at = now
    db.commit()
    db.refresh(row)
    return row


def delete_conversation(db: Session, conversation_id: str) -> bool:
    row = db.get(ChatConversationORM, conversation_id)
    if row is None:
        return False
    contents = list(
        db.scalars(
            select(ChatMessageORM.content).where(
                ChatMessageORM.conversation_id == conversation_id
            )
        )
    )
    db.execute(delete(ChatMessageORM).where(ChatMessageORM.conversation_id == conversation_id))
    db.delete(row)
    db.commit()
    _cleanup_chat_images(contents)
    return True
