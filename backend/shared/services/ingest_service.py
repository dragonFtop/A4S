"""资料入库流水线（v1 · 按 KB）。

流程：创建 document(parsing) → 后台 run_ingest：解析 → 清洗 → 切分 → 嵌入 →
写 chunk/chunk_image → 向量 upsert → FTS upsert → document ready。

设计取舍
--------
- **内容哈希去重**：文件用原始字节 MD5，粘贴用正文 MD5；只和同 KB 的
  `doc_kind='original'` 比较——`ai_notes` 是衍生资料，不参与导入去重。
- **粘贴正文存 `document.generation_meta["paste"]`**，不落临时文件：
  解析、重试、跨 KB 移动都能拿到原文，也不给删除/清理增加一条「无文件」分支。
- **后台线程 + 独立 Session**：run_ingest 永远自己开 Session，不复用请求会话；
  单份失败只把该 document 标 failed，不影响同批其它资料。
- **删除顺序**：向量 → FTS → document（DB 级联 chunk/chunk_image/wrong_answer_chunk）
  → 原文件。错题快照保留，只断开与已删片段的关联。
"""

from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import bindparam, delete, select, text

from shared.config import DATA_DIR, UPLOADS_DIR
from shared.infrastructure import model_registry
from shared.infrastructure.db.models import (
    ChunkImageORM,
    ChunkORM,
    DocumentORM,
    KnowledgeBaseORM,
)
from shared.infrastructure.db.session import FTS_ENABLED, SessionLocal, get_vector_store
from shared.infrastructure.llm import bge_local
from shared.infrastructure.parsers import cleaning
from shared.infrastructure.parsers.base import ParsedDocument, parse_document
from shared.infrastructure.splitters.text_splitter import (
    ChunkSlice,
    embedding_text,
    split_document,
)
from shared.services import translation

logger = logging.getLogger(__name__)

ALLOWED_EXTS = {".pdf", ".md", ".markdown", ".docx", ".pptx", ".ppt"}
MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_PASTE_CHARS = 100_000
EMBED_BATCH = 32
ERROR_MAX_CHARS = 500

# 整理成常量，方便 API 层直接展示。
ALLOWED_EXT_HINT = "PDF / Markdown / DOCX / PPTX / PPT"


class IngestError(ValueError):
    """可展示给用户的入库错误（文案直接进 UI）。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def _get_kb(db, kb_id: str) -> KnowledgeBaseORM:
    kb = db.get(KnowledgeBaseORM, kb_id)
    if kb is None:
        raise IngestError("知识库不存在")
    if kb.archived_at is not None:
        raise IngestError("知识库已归档，不能导入资料")
    return kb


def _find_duplicate(db, kb_id: str, content_hash: str) -> DocumentORM | None:
    return db.scalar(
        select(DocumentORM)
        .where(
            DocumentORM.kb_id == kb_id,
            DocumentORM.doc_kind == "original",
            DocumentORM.content_hash == content_hash,
        )
        .limit(1)
    )


def _guess_title(text: str) -> str:
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip()
        if line:
            return line[:60]
    return "未命名资料"


# ---------- 创建 ----------


def create_document_from_upload(
    db, kb_id: str, filename: str, data: bytes
) -> tuple[KnowledgeBaseORM, dict]:
    """校验、去重、落盘并调度后台入库。"""
    kb = _get_kb(db, kb_id)

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise IngestError(f"暂不支持 {ext or '未知'} 格式（可导入 {ALLOWED_EXT_HINT}）")
    if not data:
        raise IngestError("文件为空")
    if len(data) > MAX_FILE_SIZE:
        raise IngestError(
            f"文件超过 20 MB 上限（当前 {len(data) / 1024 / 1024:.1f} MB）"
        )

    content_hash = _md5(data)
    existing = _find_duplicate(db, kb_id, content_hash)
    if existing is not None:
        return kb, {"skipped": True, "existing": existing}

    document_id = str(uuid.uuid4())
    rel_path = f"uploads/{document_id}{ext}"
    target = UPLOADS_DIR / f"{document_id}{ext}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)

    doc = DocumentORM(
        id=document_id,
        kb_id=kb_id,
        source_name=filename,
        source_type=ext.lstrip("."),
        doc_kind="original",
        derived_from_document_id=None,
        generation_meta={},
        content_hash=content_hash,
        char_count=0,
        page_count=0,
        size=len(data),
        storage_path=rel_path,
        status="parsing",
        chunk_count=0,
        error=None,
        created_at=_now(),
        ready_at=None,
    )
    db.add(doc)
    db.commit()

    schedule_ingest(document_id)
    return kb, {"skipped": False, "document": doc}


def create_document_from_paste(
    db, kb_id: str, title: str, text: str
) -> tuple[KnowledgeBaseORM, dict]:
    """粘贴正文入库。正文存 generation_meta，不落临时文件。"""
    kb = _get_kb(db, kb_id)

    body = (text or "").strip()
    if not body:
        raise IngestError("正文为空")
    if len(body) > MAX_PASTE_CHARS:
        raise IngestError(
            f"正文超过 {MAX_PASTE_CHARS:,} 字符上限（当前 {len(body):,}）"
        )

    content_hash = _md5(body.encode("utf-8"))
    existing = _find_duplicate(db, kb_id, content_hash)
    if existing is not None:
        return kb, {"skipped": True, "existing": existing}

    document_id = str(uuid.uuid4())
    doc = DocumentORM(
        id=document_id,
        kb_id=kb_id,
        source_name=(title or "").strip()[:255] or _guess_title(body),
        source_type="paste",
        doc_kind="original",
        derived_from_document_id=None,
        generation_meta={"paste": body},
        content_hash=content_hash,
        char_count=0,
        page_count=0,
        size=len(body.encode("utf-8")),
        storage_path=None,
        status="parsing",
        chunk_count=0,
        error=None,
        created_at=_now(),
        ready_at=None,
    )
    db.add(doc)
    db.commit()

    schedule_ingest(document_id)
    return kb, {"skipped": False, "document": doc}


# ---------- 后台处理 ----------


def schedule_ingest(document_id: str) -> threading.Thread:
    """启动后台入库线程（daemon，进程退出不阻塞）。返回线程便于测试等待。"""
    thread = threading.Thread(
        target=run_ingest,
        args=(document_id,),
        daemon=True,
        name=f"ingest-{document_id[:8]}",
    )
    thread.start()
    return thread


def run_ingest(document_id: str) -> None:
    """后台任务入口。自己开 Session，不跨线程复用请求的会话。"""
    db = SessionLocal()
    try:
        doc = db.get(DocumentORM, document_id)
        if doc is None:
            logger.warning("待处理资料不存在：%s", document_id)
            return

        kb = db.get(KnowledgeBaseORM, doc.kb_id)
        if kb is None:
            _mark_failed(db, document_id, "资料所属知识库不存在")
            return

        try:
            _process(db, doc, kb)
        except Exception as exc:  # noqa: BLE001 - 失败原因要原样给到界面
            message = str(exc) or exc.__class__.__name__
            logger.exception("资料处理失败：%s（%s）", doc.source_name, document_id)
            db.rollback()
            _mark_failed(db, document_id, message[:ERROR_MAX_CHARS])
    finally:
        db.close()


def _mark_failed(db, document_id: str, message: str) -> None:
    doc = db.get(DocumentORM, document_id)
    if doc is None:
        return
    doc.status = "failed"
    doc.error = message
    doc.chunk_count = 0
    db.commit()


def _paste_text(doc: DocumentORM) -> str | None:
    if doc.source_type != "paste":
        return None
    meta = doc.generation_meta or {}
    return meta.get("paste")


def _process(db, doc: DocumentORM, kb: KnowledgeBaseORM) -> None:
    paste_text = _paste_text(doc)
    path: Path | None = None
    if paste_text is None:
        if not doc.storage_path:
            raise IngestError("缺少原始文件路径，无法处理")
        path = DATA_DIR / doc.storage_path
        if not path.is_file():
            raise IngestError("原始文件已丢失，请重新上传")

    parsed = parse_document(
        path,
        doc.source_type,
        text=paste_text,
        source_name=doc.source_name,
    )
    cleaned_pages = cleaning.clean_pages(parsed.pages)
    # 英文课件自动译成中文（译文在前、原文在后）；中文资料不受影响。
    cleaned_pages, translated = translation.translate_pages(
        cleaned_pages, source_name=doc.source_name
    )
    meta = dict(parsed.meta or {})
    if translated:
        meta["translated_zh"] = True
    cleaned = ParsedDocument(
        text="\n\n".join(text for _, text in cleaned_pages),
        pages=cleaned_pages,
        images=parsed.images,
        meta=meta,
    )
    if not cleaned.text.strip():
        raise IngestError("清洗后没有有效正文")

    slices = split_document(cleaned)
    if not slices:
        raise IngestError("未能从资料中切分出有效内容")

    vectors = _embed_slices(kb, slices)

    chunk_ids = [str(uuid.uuid4()) for _ in slices]
    _clear_previous(db, doc)

    # 向量写入用独立连接：必须赶在任何未提交的 DML 之前，否则 SQLite 写锁
    # 会让另一条连接在 CREATE/INSERT 时报 "database is locked"。
    store = get_vector_store()
    store.ensure_dim_table(kb.dim)
    store.upsert(
        kb.dim,
        [(chunk_id, vector, doc.kb_id) for chunk_id, vector in zip(chunk_ids, vectors)],
    )

    chunks = [
        ChunkORM(
            id=chunk_id,
            document_id=doc.id,
            kb_id=doc.kb_id,
            chunk_index=item.order,
            content=item.text,
            page=item.page,
            char_start=item.char_start,
            char_end=item.char_end,
            heading_path=item.heading_path,
            is_table=item.is_table,
            is_code=item.is_code,
        )
        for chunk_id, item in zip(chunk_ids, slices)
    ]
    db.add_all(chunks)
    # chunk_image 只靠外键关联、没有 ORM relationship，先落库保证外键已存在。
    db.flush()

    if FTS_ENABLED:
        from shared.infrastructure.db import fts

        fts.upsert_chunks(
            db.connection(),
            [(c.id, c.kb_id, c.content) for c in chunks],
        )

    _write_chunk_images(db, chunks, cleaned)

    doc.char_count = len(cleaned.text)
    doc.page_count = len(cleaned.pages)
    doc.chunk_count = len(chunks)
    doc.status = "ready"
    doc.ready_at = _now()
    doc.error = None
    db.commit()
    logger.info("资料处理完成：%s，%s 个片段", doc.source_name, len(chunks))


def _embed_slices(kb: KnowledgeBaseORM, slices: list[ChunkSlice]) -> list[list[float]]:
    base_url, api_key = model_registry.embedding_credentials(
        kb.embedding_provider, kb.embedding_model
    )
    embedder = bge_local.build_embedding_for(
        kb.embedding_provider,
        kb.embedding_model,
        kb.dim,
        base_url,
        api_key,
    )
    texts = [embedding_text(item) for item in slices]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH):
        batch = texts[start : start + EMBED_BATCH]
        vectors.extend(embedder.embed(batch))
    if len(vectors) != len(texts):
        raise IngestError("向量化结果数量与片段数不一致，请重试")
    return vectors


def _clear_previous(db, doc: DocumentORM) -> None:
    """重新处理前清掉旧片段/向量/FTS，保证 ingest 幂等。

    先提交关系库的删除，再用独立连接删向量——否则两边同时持有写锁会互相阻塞。
    """
    old_ids = [
        row[0]
        for row in db.execute(select(ChunkORM.id).where(ChunkORM.document_id == doc.id))
    ]
    if not old_ids:
        return

    if FTS_ENABLED:
        from shared.infrastructure.db import fts

        fts.remove_chunks(db.connection(), old_ids)
    db.execute(delete(ChunkORM).where(ChunkORM.document_id == doc.id))
    db.commit()

    kb = db.get(KnowledgeBaseORM, doc.kb_id)
    if kb is not None:
        try:
            get_vector_store().delete_chunks(kb.dim, old_ids)
        except Exception as exc:  # noqa: BLE001 - 旧向量清理失败不阻塞重试
            logger.warning("清理旧向量失败（可由重建索引回收）：%s", exc)


def _write_chunk_images(
    db, chunks: list[ChunkORM], parsed: ParsedDocument
) -> None:
    """把解析出的图片关联到同页的第一个片段（无页码则挂首片）。"""
    if not parsed.images or not chunks:
        return
    by_page: dict[int | None, str] = {}
    for chunk in chunks:
        by_page.setdefault(chunk.page, chunk.id)
    fallback = chunks[0].id
    seen: set[tuple[str, str]] = set()
    for image in parsed.images:
        chunk_id = by_page.get(image.page, fallback)
        key = (chunk_id, image.img_id)
        if key in seen:
            continue
        seen.add(key)
        db.add(
            ChunkImageORM(
                chunk_id=chunk_id,
                img_id=image.img_id,
                page=image.page,
                bbox=image.bbox,
            )
        )


# ---------- 删除 / 重试 / 移动 ----------


def delete_document(db, document_id: str) -> dict:
    """删资料：向量 → FTS → document（级联 chunk/chunk_image/wrong_answer_chunk）→ 文件。"""
    doc = db.get(DocumentORM, document_id)
    if doc is None:
        raise IngestError("资料不存在")

    kb = db.get(KnowledgeBaseORM, doc.kb_id)
    chunk_ids = [
        row[0]
        for row in db.execute(select(ChunkORM.id).where(ChunkORM.document_id == document_id))
    ]
    storage_path = doc.storage_path

    affected = 0
    if chunk_ids:
        result = db.execute(
            text(
                "SELECT count(DISTINCT wrong_answer_id) FROM wrong_answer_chunk "
                "WHERE chunk_id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": chunk_ids},
        ).scalar()
        affected = int(result or 0)

        if kb is not None:
            try:
                get_vector_store().delete_chunks(kb.dim, chunk_ids)
            except Exception as exc:  # noqa: BLE001 - 向量清理失败不阻塞删资料
                logger.warning("删除向量失败（可由重建索引清理）：%s", exc)
        if FTS_ENABLED:
            try:
                from shared.infrastructure.db import fts

                fts.remove_chunks(db.connection(), chunk_ids)
            except Exception as exc:  # noqa: BLE001
                logger.warning("删除片段全文索引失败：%s", exc)

    db.delete(doc)
    db.commit()

    if storage_path:
        try:
            (DATA_DIR / storage_path).unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("删除原始文件失败（忽略）：%s", exc)

    return {"chunks": len(chunk_ids), "affected_wrong_answers": affected}


def list_chunks(db, document_id: str) -> list[dict]:
    rows = db.execute(
        select(ChunkORM)
        .where(ChunkORM.document_id == document_id)
        .order_by(ChunkORM.chunk_index)
    ).scalars()
    return [
        {
            "id": row.id,
            "document_id": row.document_id,
            "kb_id": row.kb_id,
            "chunk_index": row.chunk_index,
            "content": row.content,
            "page": row.page,
            "char_start": row.char_start,
            "char_end": row.char_end,
            "heading_path": row.heading_path,
            "is_table": bool(row.is_table),
            "is_code": bool(row.is_code),
        }
        for row in rows
    ]


def retry_document(db, document_id: str) -> dict:
    """失败资料重试：failed → parsing 并重新调度。"""
    doc = db.get(DocumentORM, document_id)
    if doc is None:
        raise IngestError("资料不存在")
    if doc.status != "failed":
        raise IngestError("只有失败的资料可以重试")

    doc.status = "parsing"
    doc.error = None
    doc.chunk_count = 0
    db.commit()
    schedule_ingest(document_id)
    return {"document_id": document_id, "status": doc.status}


def move_document(db, document_id: str, target_kb_id: str) -> dict:
    """跨 KB 移动 = 删旧索引后在新 KB 重新入库（同步执行）。"""
    doc = db.get(DocumentORM, document_id)
    if doc is None:
        raise IngestError("资料不存在")
    if doc.kb_id == target_kb_id:
        raise IngestError("资料已在目标知识库")
    _get_kb(db, target_kb_id)

    if not doc.storage_path:
        raise IngestError("粘贴资料不支持跨库移动，请重新粘贴或上传文件")
    source_path = DATA_DIR / doc.storage_path
    if not source_path.is_file():
        raise IngestError("原始文件已丢失，无法移动")

    data = source_path.read_bytes()
    filename = doc.source_name
    source_type = doc.source_type
    ext = f".{source_type}" if not source_type.startswith(".") else source_type

    deleted = delete_document(db, document_id)

    content_hash = _md5(data)
    existing = _find_duplicate(db, target_kb_id, content_hash)
    if existing is not None:
        return {"skipped": True, "existing": existing, "deleted": deleted}

    new_id = str(uuid.uuid4())
    rel_path = f"uploads/{new_id}{ext}"
    target = UPLOADS_DIR / f"{new_id}{ext}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)

    new_doc = DocumentORM(
        id=new_id,
        kb_id=target_kb_id,
        source_name=filename,
        source_type=source_type,
        doc_kind="original",
        derived_from_document_id=None,
        generation_meta={},
        content_hash=content_hash,
        char_count=0,
        page_count=0,
        size=len(data),
        storage_path=rel_path,
        status="parsing",
        chunk_count=0,
        error=None,
        created_at=_now(),
        ready_at=None,
    )
    db.add(new_doc)
    db.commit()

    # 同步执行：调用方（API）需要立刻拿到新资料的处理结果。
    run_ingest(new_id)
    db.expire_all()
    moved = db.get(DocumentORM, new_id)
    return {
        "skipped": False,
        "document": moved,
        "deleted": deleted,
    }
