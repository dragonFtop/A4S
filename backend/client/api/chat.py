"""问答接口（PRD_v2 · 按知识库）。

POST /api/chat 返回 SSE 流：
- `conversation`：本次会话 id 与标题（新会话时首次下发）
- `sources`：引用列表 + 分组命中 + 路由计划（有命中时，正文之前）
- `reminder`：错题提醒（紧随 sources，不占 [n] 编号）
- `delta`：增量正文
- `no_context`：没检索到依据（`empty` 库为空 / `no_match` 有资料但不相关），
  随后仍可能用通用知识作答（`fallback`）
- `notice`：回答里出现越界引用编号，已降级为普通文本
- `error`：模型侧或配置侧错误
- `done`：结束，含 `citation_ok` 与引用条数

会话与消息落库，刷新页面后可从「历史会话」继续追问。

v1 不再有账号/空间：本接口不依赖任何登录或空间上下文。
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session

from shared.api.deps import get_db
from shared.config import IMAGES_DIR
from shared.repositories import chat_history
from shared.schemas.chat import (
    ChatIn,
    ConversationBrief,
    ConversationOut,
    StoredMessageOut,
)
import client.services.chat_service as chat_service

router = APIRouter(prefix="/chat", tags=["chat"])

_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    # 关掉代理/网关的缓冲，否则 delta 会攒成一坨才到前端
    "X-Accel-Buffering": "no",
}

# 问答附图只接受常见位图；上限与「视图解析」模型单图限制留出余量。
_CHAT_IMAGE_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}
_MAX_CHAT_IMAGE_BYTES = 8 * 1024 * 1024
_IMAGE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


@router.post("")
async def ask(payload: ChatIn) -> StreamingResponse:
    return StreamingResponse(
        chat_service.sse_chat(payload.model_dump()),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


# ---------- 问答附图 ----------


@router.post("/images")
async def upload_chat_image(file: UploadFile = File(...)) -> dict:
    """先把图片落盘，问答时按 img_id 引用，避免 SSE 请求体过大。"""
    ext = Path(file.filename or "").suffix.lower().lstrip(".")
    if ext not in _CHAT_IMAGE_TYPES:
        raise HTTPException(
            status_code=400, detail="仅支持 PNG / JPG / WEBP / GIF 图片"
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="图片为空")
    if len(data) > _MAX_CHAT_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="图片超过 8 MB，请压缩后再试")

    img_id = f"chat-{uuid.uuid4().hex}"
    (IMAGES_DIR / f"{img_id}.{ext}").write_bytes(data)
    return {"img_id": img_id, "url": f"/api/chat/images/{img_id}"}


@router.get("/images/{img_id}")
def get_chat_image(img_id: str) -> FileResponse:
    if not _IMAGE_ID_RE.match(img_id):
        raise HTTPException(status_code=404, detail="图片不存在")
    for ext, mime in _CHAT_IMAGE_TYPES.items():
        path = IMAGES_DIR / f"{img_id}.{ext}"
        if path.is_file():
            return FileResponse(path, media_type=mime)
    raise HTTPException(status_code=404, detail="图片不存在")


# ---------- 历史会话 ----------


@router.get("/conversations", response_model=list[ConversationBrief])
def conversations(db: Session = Depends(get_db)) -> list[ConversationBrief]:
    return [
        ConversationBrief(
            id=row.id,
            title=row.title or "新会话",
            kb_id=row.kb_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            message_count=count,
        )
        for row, count in chat_history.list_conversations(db)
    ]


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def conversation_detail(
    conversation_id: str,
    db: Session = Depends(get_db),
) -> ConversationOut:
    row = chat_history.get_conversation(db, conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    messages = chat_history.list_messages(db, conversation_id)
    return ConversationOut(
        id=row.id,
        title=row.title or "新会话",
        kb_id=row.kb_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        message_count=len(messages),
        messages=[
            StoredMessageOut(
                id=item.id,
                role=item.role,  # type: ignore[arg-type]
                content=item.content or "",
                citations=list(item.citations or []),
                created_at=item.created_at,
            )
            for item in messages
        ],
    )


@router.delete("/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
) -> dict:
    deleted = chat_history.delete_conversation(db, conversation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"deleted": True}
