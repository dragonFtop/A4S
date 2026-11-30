"""知识库管理接口（PRD_v2 §4.1 / §5）。

KB 是 v1 的索引隔离单位：嵌入参数、维度、阈值都记在 KB 上。
本模块只做管理动作（增删改查 / 归档 / 重建 / 索引状态 / 测试连接），
解析入库在 ingest_service，索引重建在 index_service。
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, literal, select, union_all
from sqlalchemy.orm import Session

from shared.api.deps import get_db
from shared.config import settings
from shared.infrastructure import model_registry
from shared.infrastructure.db.models import ChunkORM, DocumentORM, KnowledgeBaseORM
from shared.infrastructure.llm import bge_local
from shared.schemas.knowledge_bases import (
    ALLOWED_DIMS,
    ALLOWED_PROVIDERS,
    IndexStatusOut,
    KbCreate,
    KbOut,
    KbUpdate,
    TestConnectionIn,
    TestConnectionOut,
)
from shared.services import index_service, ingest_service

router = APIRouter(prefix="/kbs", tags=["knowledge-bases"])

TEST_TEXT = "A4S 连接测试"
DEFAULT_THRESHOLD = 0.42
DEFAULT_THRESHOLD_META = {"method": "default", "samples": 0, "calibrated": False}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _counts(db: Session, kb_ids: list[str]) -> dict[str, tuple[int, int]]:
    """一次查询批量统计各 KB 的资料数与片段数，避免逐行查询（N+1）。"""
    if not kb_ids:
        return {}
    docs = (
        select(
            DocumentORM.kb_id.label("kb_id"),
            func.count().label("document_count"),
            literal(0).label("chunk_count"),
        )
        .where(DocumentORM.kb_id.in_(kb_ids))
        .group_by(DocumentORM.kb_id)
    )
    chunks = (
        select(
            ChunkORM.kb_id.label("kb_id"),
            literal(0).label("document_count"),
            func.count().label("chunk_count"),
        )
        .where(ChunkORM.kb_id.in_(kb_ids))
        .group_by(ChunkORM.kb_id)
    )
    combined = union_all(docs, chunks).subquery()
    rows = db.execute(
        select(
            combined.c.kb_id,
            func.sum(combined.c.document_count),
            func.sum(combined.c.chunk_count),
        ).group_by(combined.c.kb_id)
    ).all()

    counts: dict[str, tuple[int, int]] = {kb_id: (0, 0) for kb_id in kb_ids}
    for kb_id, document_count, chunk_count in rows:
        counts[kb_id] = (int(document_count or 0), int(chunk_count or 0))
    return counts


def _kb_out(kb: KnowledgeBaseORM, counts: tuple[int, int] = (0, 0)) -> KbOut:
    return KbOut(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        embedding_provider=kb.embedding_provider,
        embedding_model=kb.embedding_model,
        dim=kb.dim,
        metric=kb.metric,
        normalized=bool(kb.normalized),
        threshold=kb.threshold,
        threshold_meta=kb.threshold_meta or {},
        status=kb.status,
        index_build_id=kb.index_build_id,
        index_table=kb.index_table,
        created_at=kb.created_at,
        archived_at=kb.archived_at,
        document_count=counts[0],
        chunk_count=counts[1],
    )


def _get_kb(db: Session, kb_id: str) -> KnowledgeBaseORM:
    kb = db.get(KnowledgeBaseORM, kb_id)
    if kb is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return kb


@router.get("", response_model=list[KbOut])
def list_kbs(
    include_archived: bool = False,
    db: Session = Depends(get_db),
) -> list[KbOut]:
    stmt = select(KnowledgeBaseORM).order_by(KnowledgeBaseORM.created_at)
    if not include_archived:
        stmt = stmt.where(KnowledgeBaseORM.archived_at.is_(None))
    kbs = list(db.scalars(stmt))
    counts = _counts(db, [kb.id for kb in kbs])
    return [_kb_out(kb, counts.get(kb.id, (0, 0))) for kb in kbs]


@router.post("", response_model=KbOut)
def create_kb(payload: KbCreate, db: Session = Depends(get_db)) -> KbOut:
    if payload.dim not in ALLOWED_DIMS:
        raise HTTPException(
            status_code=400,
            detail=f"向量维度只允许 {', '.join(map(str, ALLOWED_DIMS))}",
        )
    if payload.embedding_provider not in ALLOWED_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Embedding 来源只允许 {', '.join(ALLOWED_PROVIDERS)}",
        )

    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="知识库名称不能为空")

    kb = KnowledgeBaseORM(
        id=str(uuid4()),
        name=name,
        description=payload.description,
        embedding_provider=payload.embedding_provider,
        embedding_model=payload.embedding_model.strip(),
        dim=payload.dim,
        metric=payload.metric,
        normalized=1 if payload.normalized else 0,
        threshold=DEFAULT_THRESHOLD,
        threshold_meta=dict(DEFAULT_THRESHOLD_META),
        status="ready",
        index_build_id="",
        index_table="",
        created_at=_now(),
        archived_at=None,
    )
    db.add(kb)
    db.commit()
    return _kb_out(kb)


@router.get("/{kb_id}", response_model=KbOut)
def get_kb(kb_id: str, db: Session = Depends(get_db)) -> KbOut:
    kb = _get_kb(db, kb_id)
    return _kb_out(kb, _counts(db, [kb.id]).get(kb.id, (0, 0)))


@router.patch("/{kb_id}", response_model=KbOut)
def update_kb(
    kb_id: str, payload: KbUpdate, db: Session = Depends(get_db)
) -> KbOut:
    kb = _get_kb(db, kb_id)
    if payload.name is not None:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="知识库名称不能为空")
        kb.name = name
    if payload.description is not None:
        kb.description = payload.description
    db.commit()
    return _kb_out(kb, _counts(db, [kb.id]).get(kb.id, (0, 0)))


@router.delete("/{kb_id}")
def delete_kb(kb_id: str, db: Session = Depends(get_db)) -> dict:
    """先逐份删资料（复用入库服务清理向量 / FTS / 文件），再删 KB 行。

    外键 CASCADE 只是兜底；正常路径下资料已在上一步删干净，错题快照保留。
    """
    kb = _get_kb(db, kb_id)
    docs = list(db.scalars(select(DocumentORM).where(DocumentORM.kb_id == kb_id)))

    documents = 0
    chunks = 0
    try:
        for doc in docs:
            result = ingest_service.delete_document(db, doc.id)
            documents += 1
            chunks += int(result.get("chunks", 0))
        db.delete(kb)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - 删除失败必须整体报错
        db.rollback()
        raise HTTPException(status_code=500, detail=f"删除知识库失败：{exc}") from exc

    return {"deleted": True, "documents": documents, "chunks": chunks}


@router.post("/{kb_id}/archive", response_model=KbOut)
def archive_kb(kb_id: str, db: Session = Depends(get_db)) -> KbOut:
    kb = _get_kb(db, kb_id)
    if kb.archived_at is None:
        kb.archived_at = _now()
        db.commit()
    return _kb_out(kb, _counts(db, [kb.id]).get(kb.id, (0, 0)))


@router.post("/{kb_id}/rebuild", status_code=202)
def rebuild_kb(kb_id: str, db: Session = Depends(get_db)) -> dict:
    _get_kb(db, kb_id)
    try:
        return index_service.start_rebuild(kb_id)
    except index_service.RebuildError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{kb_id}/index", response_model=IndexStatusOut)
def get_index_status(kb_id: str, db: Session = Depends(get_db)) -> IndexStatusOut:
    _get_kb(db, kb_id)
    try:
        return index_service.index_status(db, kb_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{kb_id}/test-connection", response_model=TestConnectionOut)
def test_connection(
    kb_id: str, payload: TestConnectionIn, db: Session = Depends(get_db)
) -> TestConnectionOut:
    """用当前（或调用方覆盖的）参数真实跑一次 embed，返回实测维度。"""
    kb = _get_kb(db, kb_id)

    provider = (payload.embedding_provider or kb.embedding_provider or "").strip()
    model = (payload.embedding_model or kb.embedding_model or "").strip()

    # 调用方没显式给凭据时：优先已测试通过的注册表条目，其次全局设置。
    entry = model_registry.find_embedding(provider, model)
    dim = (
        payload.dim
        if payload.dim is not None
        else (entry or {}).get("dim") or settings.embedding_dimension
    )
    if payload.base_url is None:
        base_url = entry["base_url"] if entry else settings.embedding_base_url
    else:
        base_url = payload.base_url
    if payload.api_key is None:
        api_key = entry["api_key"] if entry else settings.embedding_api_key
    else:
        api_key = payload.api_key

    if provider not in bge_local.EMBEDDING_PROVIDERS:
        return TestConnectionOut(ok=False, message=f"未注册的 Embedding 来源：{provider}")
    if dim not in ALLOWED_DIMS:
        return TestConnectionOut(
            ok=False,
            message=f"向量维度只允许 {', '.join(map(str, ALLOWED_DIMS))}",
        )

    try:
        embedder = bge_local.build_embedding_for(provider, model, dim, base_url, api_key)
        vector = embedder.embed_one(TEST_TEXT)
    except Exception as exc:  # noqa: BLE001 - 真实报错要透出给用户
        return TestConnectionOut(ok=False, message=f"{type(exc).__name__}: {str(exc)[:200]}")

    if not vector:
        return TestConnectionOut(ok=False, message="向量化返回空结果")
    return TestConnectionOut(ok=True, dim=len(vector), message=f"连接成功，实测维度 {len(vector)}")
