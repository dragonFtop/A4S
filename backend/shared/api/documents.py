"""资料接口（PRD_v2 §4.1 / §5）。

上传 / 粘贴只负责创建 document(parsing) 并调度后台入库；前端轮询列表观察
parsing → ready / failed。同一 KB 内内容哈希重复时返回 skipped 与冲突资料。
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.api.deps import get_db
from shared.config import IMAGES_DIR
from shared.infrastructure.db.models import ChunkImageORM, DocumentORM, KnowledgeBaseORM
from shared.schemas.documents import (
    ChunkImageOut,
    ChunkOut,
    DocumentOut,
    PasteIn,
    UploadResult,
    UploadResultItem,
)
from shared.services import ingest_service
from shared.services.ingest_service import IngestError

router = APIRouter(prefix="/documents", tags=["documents"])

MAX_FILES_PER_UPLOAD = 20
_IMG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _doc_out(doc: DocumentORM) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        kb_id=doc.kb_id,
        source_name=doc.source_name,
        source_type=doc.source_type,
        doc_kind=doc.doc_kind,
        status=doc.status,
        char_count=doc.char_count,
        page_count=doc.page_count,
        size=doc.size,
        chunk_count=doc.chunk_count,
        error=doc.error,
        created_at=doc.created_at,
        ready_at=doc.ready_at,
        generation_meta=doc.generation_meta or {},
    )


def _require_kb(db: Session, kb_id: str) -> KnowledgeBaseORM:
    kb = db.get(KnowledgeBaseORM, kb_id)
    if kb is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return kb


def _require_doc(db: Session, document_id: str) -> DocumentORM:
    doc = db.get(DocumentORM, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="资料不存在")
    return doc


@router.get("", response_model=list[DocumentOut])
def list_documents(
    kb_id: str,
    status: str | None = None,
    db: Session = Depends(get_db),
) -> list[DocumentOut]:
    _require_kb(db, kb_id)
    stmt = select(DocumentORM).where(DocumentORM.kb_id == kb_id)
    if status:
        stmt = stmt.where(DocumentORM.status == status)
    stmt = stmt.order_by(DocumentORM.created_at.desc())
    return [_doc_out(doc) for doc in db.scalars(stmt)]


@router.post("/upload", response_model=UploadResult)
async def upload_documents(
    kb_id: str = Form(...),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> UploadResult:
    _require_kb(db, kb_id)
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"单次最多上传 {MAX_FILES_PER_UPLOAD} 个文件",
        )

    items: list[UploadResultItem] = []
    for upload in files:
        name = upload.filename or "未命名文件"
        try:
            content = await upload.read()
            _, result = ingest_service.create_document_from_upload(
                db, kb_id=kb_id, filename=name, data=content
            )
        except IngestError as exc:
            db.rollback()
            items.append(
                UploadResultItem(source_name=name, status="failed", reason=str(exc))
            )
            continue
        except Exception as exc:  # noqa: BLE001 - 单份失败不中断整批
            db.rollback()
            items.append(
                UploadResultItem(
                    source_name=name, status="failed", reason=f"导入失败：{exc}"
                )
            )
            continue

        if result.get("skipped"):
            existing = result["existing"]
            items.append(
                UploadResultItem(
                    source_name=name,
                    status="skipped",
                    document_id=existing.id,
                    reason="同一知识库已存在相同内容的资料",
                    existing=_doc_out(existing),
                )
            )
        else:
            document = result["document"]
            items.append(
                UploadResultItem(
                    source_name=name,
                    status="ingested",
                    document_id=document.id,
                )
            )

    return UploadResult(items=items)


@router.post("/paste", response_model=UploadResultItem)
def paste_document(payload: PasteIn, db: Session = Depends(get_db)) -> UploadResultItem:
    _require_kb(db, payload.kb_id)
    try:
        _, result = ingest_service.create_document_from_paste(
            db, kb_id=payload.kb_id, title=payload.title, text=payload.text
        )
    except IngestError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if result.get("skipped"):
        existing = result["existing"]
        return UploadResultItem(
            source_name=payload.title,
            status="skipped",
            document_id=existing.id,
            reason="同一知识库已存在相同内容的资料",
            existing=_doc_out(existing),
        )

    document = result["document"]
    return UploadResultItem(
        source_name=document.source_name,
        status="ingested",
        document_id=document.id,
    )


@router.delete("/{document_id}")
def delete_document(document_id: str, db: Session = Depends(get_db)) -> dict:
    _require_doc(db, document_id)
    try:
        result = ingest_service.delete_document(db, document_id)
    except IngestError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {**result, "deleted": True}


@router.get("/images/{img_id}")
def get_chunk_image(img_id: str) -> FileResponse:
    """取课件里导出的图示；img_id 已在入库时清洗为 hex/短横线。"""
    if not _IMG_ID_RE.fullmatch(img_id):
        raise HTTPException(status_code=404, detail="图片不存在")
    for ext in ("png", "jpg", "jpeg", "webp", "gif"):
        candidate: Path = IMAGES_DIR / f"{img_id}.{ext}"
        if candidate.is_file():
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="图片不存在")


@router.get("/{document_id}/chunks", response_model=list[ChunkOut])
def list_chunks(document_id: str, db: Session = Depends(get_db)) -> list[ChunkOut]:
    _require_doc(db, document_id)
    rows = ingest_service.list_chunks(db, document_id)

    images_by_chunk: dict[str, list[ChunkImageOut]] = {}
    chunk_ids = [str(row["id"]) for row in rows]
    if chunk_ids:
        image_rows = db.execute(
            select(ChunkImageORM.chunk_id, ChunkImageORM.img_id, ChunkImageORM.page).where(
                ChunkImageORM.chunk_id.in_(chunk_ids)
            )
        ).all()
        for chunk_id, img_id, page in image_rows:
            images_by_chunk.setdefault(str(chunk_id), []).append(
                ChunkImageOut(img_id=str(img_id), page=page)
            )

    return [
        ChunkOut(
            id=row["id"],
            chunk_index=row["chunk_index"],
            content=row["content"],
            page=row["page"],
            char_start=row["char_start"],
            char_end=row["char_end"],
            heading_path=row["heading_path"],
            is_table=row["is_table"],
            is_code=row["is_code"],
            images=images_by_chunk.get(str(row["id"]), []),
        )
        for row in rows
    ]


@router.post("/{document_id}/retry", response_model=DocumentOut)
def retry_document(document_id: str, db: Session = Depends(get_db)) -> DocumentOut:
    doc = _require_doc(db, document_id)
    if doc.status != "failed":
        raise HTTPException(status_code=400, detail="只有失败的资料可以重试")
    try:
        ingest_service.retry_document(db, document_id)
    except IngestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.refresh(doc)
    return _doc_out(doc)
