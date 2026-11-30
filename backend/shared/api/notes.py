"""笔记接口（kb 化）。

起草是异步的：POST /notes/draft 立刻返回 job，前端轮询 /notes/drafts/{id}。
这样 LLM 慢的时候界面不会卡在一个转圈请求上，中途切页也不影响生成。

所有读写只按 kb_id 过滤，不再需要空间/用户/主题上下文。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from sqlalchemy.orm import Session

from shared.domain.models.entities import Note, NoteSourceType, NoteTemplate
from shared.infrastructure.db.session import get_db
from shared.infrastructure.parsers import parse_document
from shared.infrastructure.parsers.cleaning import clean_text
from shared.schemas.notes import (
    DraftIn,
    DraftJobOut,
    NoteCreate,
    NoteOut,
    NotePatch,
    NoteSourceOut,
    SourceDraftIn,
)
import shared.services.note_service as note_service
from shared.services.note_service import NoteError, NoteNotFound

router = APIRouter(prefix="/notes", tags=["notes"])

_STATUSES = ("draft", "confirmed")

# 上传资料限制：与资料入库保持一致（20 MB / 100k 字正文）。
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
_DRAFT_UPLOAD_TYPES = {
    ".pdf": "pdf",
    ".md": "md",
    ".markdown": "markdown",
    ".txt": "md",
    ".docx": "docx",
    ".pptx": "pptx",
}
_DRAFT_UPLOAD_HINT = "PDF / Markdown / TXT / DOCX / PPTX"


def _out(note: Note) -> NoteOut:
    return NoteOut(
        id=note.id,
        kb_id=note.kb_id,
        title=note.title,
        markdown=note.markdown,
        status=note.status.value,
        source_type=note.source_type.value,
        template=note.template.value if note.template else None,
        ai_model=note.ai_model,
        created_at=note.created_at,
        updated_at=note.updated_at,
        confirmed_at=note.confirmed_at,
        sources=[
            NoteSourceOut(
                chunk_id=source.chunk_id,
                document_id=source.document_id,
                snippet=source.snippet,
            )
            for source in note.sources
        ],
    )


@router.get("", response_model=list[NoteOut])
def list_notes(
    kb_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[NoteOut]:
    notes = note_service.list_notes(
        db,
        kb_id=kb_id or None,
        status=status if status in _STATUSES else None,
        limit=limit,
    )
    return [_out(note) for note in notes]


@router.post("", response_model=NoteOut, status_code=201)
def create_note(payload: NoteCreate, db: Session = Depends(get_db)) -> NoteOut:
    try:
        note = note_service.create(
            db,
            kb_id=payload.kb_id,
            title=payload.title,
            markdown=payload.markdown,
            template=NoteTemplate(payload.template) if payload.template else None,
            source_type=NoteSourceType(payload.source_type),
        )
    except NoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _out(note)


@router.post("/draft", response_model=DraftJobOut, status_code=202)
def draft(
    payload: DraftIn,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
) -> DraftJobOut:
    try:
        job = note_service.start_draft(
            db,
            kb_id=payload.kb_id,
            chunk_ids=payload.chunk_ids,
            template=NoteTemplate(payload.template) if payload.template else None,
            instruction=payload.instruction,
        )
    except NoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    background.add_task(note_service.run_draft, job["id"])
    return DraftJobOut(**job)


@router.post("/draft-text", response_model=DraftJobOut, status_code=202)
def draft_text(payload: SourceDraftIn, db: Session = Depends(get_db)) -> DraftJobOut:
    """粘贴文本 → AI 整理起草（异步任务，前端轮询 /drafts/{id}）。"""
    try:
        job = note_service.start_source_draft(
            db,
            kb_id=payload.kb_id,
            title=payload.title,
            text=payload.text,
            instruction=payload.instruction,
            template=NoteTemplate(payload.template) if payload.template else None,
            source_type=NoteSourceType.PASTE.value,
        )
    except NoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DraftJobOut(**job)


@router.post("/draft-upload", response_model=DraftJobOut, status_code=202)
async def draft_upload(
    kb_id: str = Form(...),
    title: str = Form(default=""),
    instruction: str = Form(default=""),
    template: str = Form(default=""),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> DraftJobOut:
    """上传资料 → 解析并清洗正文 → AI 整理起草。"""
    name = file.filename or "未命名文件"
    ext = Path(name).suffix.lower()
    parse_type = _DRAFT_UPLOAD_TYPES.get(ext)
    if parse_type is None:
        raise HTTPException(
            status_code=400,
            detail=f"暂不支持 {ext or '未知'} 格式（可上传 {_DRAFT_UPLOAD_HINT}）",
        )
    try:
        note_template = NoteTemplate(template) if template else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="未知的笔记模板") from exc

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"文件超过 20 MB 上限（当前 {len(data) / 1024 / 1024:.1f} MB）",
        )

    tmp_path: Path | None = None
    try:
        # .txt 按 Markdown 解析：纯文本本身也是合法的 Markdown。
        suffix = ".md" if ext == ".txt" else ext
        with tempfile.NamedTemporaryFile(
            prefix="a4s_note_", suffix=suffix, delete=False
        ) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)

        try:
            parsed = parse_document(tmp_path, parse_type, source_name=name)
        except Exception as exc:  # noqa: BLE001 - 解析失败原因要展示给用户
            raise HTTPException(status_code=400, detail=f"解析失败：{exc}") from exc

        body = clean_text(parsed.text)
        if not body:
            raise HTTPException(status_code=400, detail="解析后没有有效正文")
        if len(body) > note_service.SOURCE_MAX_CHARS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"正文超过 {note_service.SOURCE_MAX_CHARS:,} 字符上限"
                    f"（当前 {len(body):,}）"
                ),
            )

        try:
            job = note_service.start_source_draft(
                db,
                kb_id=kb_id,
                title=title,
                text=body,
                instruction=instruction,
                template=note_template,
                source_type=NoteSourceType.UPLOAD.value,
                source_name=name,
            )
        except NoteError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

    return DraftJobOut(**job)


@router.get("/drafts/{job_id}", response_model=DraftJobOut)
def draft_status(job_id: str) -> DraftJobOut:
    try:
        return DraftJobOut(**note_service.job_snapshot(job_id))
    except NoteNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{note_id}", response_model=NoteOut)
def get_note(
    note_id: str,
    kb_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> NoteOut:
    try:
        note = note_service.get(db, note_id, kb_id or None)
    except NoteNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _out(note)


@router.patch("/{note_id}", response_model=NoteOut)
def update_note(
    note_id: str,
    payload: NotePatch,
    kb_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> NoteOut:
    try:
        note = note_service.update(
            db,
            note_id,
            kb_id=kb_id or None,
            title=payload.title,
            markdown=payload.markdown,
            template=NoteTemplate(payload.template) if payload.template else None,
        )
    except NoteNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _out(note)


@router.post("/{note_id}/confirm", response_model=NoteOut)
def confirm_note(
    note_id: str,
    kb_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> NoteOut:
    try:
        note = note_service.confirm(db, note_id, kb_id or None)
    except NoteNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except NoteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _out(note)


@router.delete("/{note_id}")
def delete_note(
    note_id: str,
    kb_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict:
    try:
        note_service.delete(db, note_id, kb_id or None)
    except NoteNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": note_id}


__all__ = ["router"]
