"""向量索引维护（v1 · 按 KB 重建）。

职责边界
--------
只回答两个问题：**当前索引还能不能用**、**要重建该怎么重建**。
解析、切分、入库属于 ingest_service。

原子切换
--------
重建不碰活跃表：先把新向量写进 `vec_stage_{dim}`，全部成功后再用一个事务
「删该 KB 旧行 + 搬 staging 行」完成切换。中途失败只丢弃 staging，旧索引保持可查。

维度以实测为准
--------------
KB 上的 `dim` 是历史事实，但模型/配置可能被换过。重建前先算一条探针向量，
用真实维度建表并（成功后）回写 `kb.dim`——配置应当描述事实，而不是反过来。

阈值标定
--------
从该 KB 的向量中采样（最多 2000 条），随机配对算余弦，取 P95 并夹到 [0.35, 0.7]。
样本 <50 时用默认 0.42 并标记 `calibrated=false`，避免小样本标出离谱阈值。
"""

from __future__ import annotations

import logging
import random
import statistics
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from shared.infrastructure import model_registry
from shared.infrastructure.db.models import ChunkORM, KnowledgeBaseORM
from shared.infrastructure.db.session import (
    FTS_ENABLED,
    VEC_ENABLED,
    SessionLocal,
    get_vector_store,
)
from shared.infrastructure.llm import bge_local
from shared.infrastructure.vectorstore.sqlite_vec_store import ALLOWED_DIMS

logger = logging.getLogger(__name__)

EMBED_BATCH = 32
PAGE_SIZE = 200
PROBE_TEXT = "A4S 索引重建探针"

DEFAULT_THRESHOLD = 0.42
THRESHOLD_MIN = 0.35
THRESHOLD_MAX = 0.70
CALIBRATION_SAMPLE = 2000
CALIBRATION_MIN_SAMPLES = 50

INDEX_JOB: dict[str, dict[str, Any]] = {}
_JOB_LOCK = threading.RLock()


class RebuildError(RuntimeError):
    """重建前提不满足（向量扩展不可用、该 KB 正在重建等）。"""


class IndexFingerprintError(RuntimeError):
    """KB 的维度/索引表与检索前提不一致，检索必须拒绝执行。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _job_default() -> dict[str, Any]:
    return {
        "state": "idle",  # idle | running | done | failed
        "total": 0,
        "done": 0,
        "message": "",
        "started_at": None,
        "finished_at": None,
    }


def get_job(kb_id: str) -> dict[str, Any]:
    with _JOB_LOCK:
        return dict(INDEX_JOB.get(kb_id) or _job_default())


def _set_job(kb_id: str, **changes: Any) -> None:
    with _JOB_LOCK:
        job = INDEX_JOB.setdefault(kb_id, _job_default())
        job.update(changes)


# ---------- 状态 ----------


def index_status(db, kb_id: str) -> dict[str, Any]:
    """该 KB 的索引对照视图。`needs_rebuild` 为真时检索结果不可信。"""
    kb = db.get(KnowledgeBaseORM, kb_id)
    if kb is None:
        raise ValueError("知识库不存在")

    store = get_vector_store()
    chunk_count = int(
        db.execute(
            select(func.count()).select_from(ChunkORM).where(ChunkORM.kb_id == kb_id)
        ).scalar()
        or 0
    )
    dim_ok = kb.dim in ALLOWED_DIMS
    table_exists = store.exists(kb.dim) if dim_ok else False
    vector_count = store.count(kb.dim, kb_id) if dim_ok and VEC_ENABLED else 0

    # 空库没有表是正常的；已有片段却没有表 / 条数对不上才算需要重建。
    compatible = dim_ok and (table_exists or chunk_count == 0)
    needs_rebuild = VEC_ENABLED and (not compatible or vector_count != chunk_count)

    return {
        "enabled": VEC_ENABLED,
        "dim": kb.dim,
        "chunk_count": chunk_count,
        "vector_count": vector_count,
        "needs_rebuild": needs_rebuild,
        "compatible": compatible,
        "job": get_job(kb_id),
    }


def verify_fingerprint(store, kb) -> None:
    """检索前的索引指纹校验。

    限制：sqlite-vec 的 vec0 不保存 `model/metric/normalized` 元数据，无法逐项
    与表内容比对；这里以 `kb.dim` 合法性 + 表是否存在/维度是否一致为准。
    model/metric 的一致性由「重建时回写 KB 实测值」在流程上保证。
    """
    dim = getattr(kb, "dim", None)
    if dim not in ALLOWED_DIMS:
        raise IndexFingerprintError(
            f"知识库维度 {dim} 不在允许范围 {ALLOWED_DIMS}，请重建索引"
        )
    if store.exists(dim):
        return
    # 表不存在：只有空库可以继续；否则说明索引从未建成/已被删。
    count = store.count(dim, getattr(kb, "id", None))
    if count == 0:
        return
    raise IndexFingerprintError("向量索引表缺失但存在向量数据，请重建索引")


# ---------- 重建 ----------


def start_rebuild(kb_id: str) -> dict[str, Any]:
    """标记任务开始并起后台线程。返回任务快照。"""
    if not VEC_ENABLED:
        raise RebuildError("当前环境未启用 sqlite-vec，无法重建索引")

    with _JOB_LOCK:
        current = INDEX_JOB.get(kb_id) or _job_default()
        if current["state"] == "running":
            raise RebuildError("该知识库已有重建任务在进行中")
        INDEX_JOB[kb_id] = {
            "state": "running",
            "total": 0,
            "done": 0,
            "message": "正在准备…",
            "started_at": _now_iso(),
            "finished_at": None,
        }

    threading.Thread(
        target=run_rebuild,
        args=(kb_id,),
        daemon=True,
        name=f"rebuild-{kb_id[:8]}",
    ).start()
    return get_job(kb_id)


def run_rebuild(kb_id: str) -> None:
    """后台重建入口。自己开 Session，不跨线程复用请求的会话。"""
    db = SessionLocal()
    build_id = str(uuid.uuid4())
    dim: int | None = None
    store = get_vector_store()

    try:
        kb = db.get(KnowledgeBaseORM, kb_id)
        if kb is None:
            _set_job(
                kb_id,
                state="failed",
                message="知识库不存在",
                finished_at=_now_iso(),
            )
            return

        if get_job(kb_id)["state"] != "running":
            _set_job(
                kb_id,
                state="running",
                total=0,
                done=0,
                message="正在准备…",
                started_at=_now_iso(),
                finished_at=None,
            )

        kb.status = "rebuilding"
        db.commit()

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
        probe = embedder.embed_one(PROBE_TEXT)
        dim = len(probe)
        store.ensure_dim_table(dim)  # 维度非法时在这里抛 VecDimensionMismatch
        if dim != kb.dim:
            logger.info("Embedding 实际维度 %s 与 KB 记录 %s 不一致，重建后回写", dim, kb.dim)

        total = int(
            db.execute(
                select(func.count()).select_from(ChunkORM).where(ChunkORM.kb_id == kb_id)
            ).scalar()
            or 0
        )
        _set_job(kb_id, total=total, message=f"正在重新向量化 {total} 个片段…")

        # 同一 build_id 的 staging 只保留本次构建；分页/分批只是追加。
        store.discard_build(dim, build_id)

        done = 0
        offset = 0
        while True:
            page = list(
                db.execute(
                    select(ChunkORM)
                    .where(ChunkORM.kb_id == kb_id)
                    .order_by(ChunkORM.id)
                    .limit(PAGE_SIZE)
                    .offset(offset)
                ).scalars()
            )
            if not page:
                break
            for start in range(0, len(page), EMBED_BATCH):
                batch = page[start : start + EMBED_BATCH]
                texts = [_embedding_text(c) for c in batch]
                vectors = embedder.embed(texts)
                if len(vectors) != len(batch):
                    raise RuntimeError("向量化结果数量与片段数不一致")
                store.stage(
                    dim,
                    build_id,
                    [(c.id, vector, kb_id) for c, vector in zip(batch, vectors)],
                )
                done += len(batch)
                _set_job(kb_id, done=done)
            offset += len(page)

        # 全文索引与向量一起重建；FTS 只是排名来源，失败不应让整次重建回滚。
        if FTS_ENABLED:
            try:
                from shared.infrastructure.db import fts

                fts.rebuild_kb(db.connection(), kb_id)
                db.commit()
            except Exception as exc:  # noqa: BLE001
                logger.warning("片段全文索引重建失败（不影响向量切换）：%s", exc)

        committed = store.commit_build(dim, kb_id, build_id)

        kb.dim = dim
        kb.index_build_id = build_id
        kb.index_table = store.table_name(dim)
        kb.status = "ready"
        db.commit()

        calibrate(db, kb)

        _set_job(
            kb_id,
            state="done",
            done=committed,
            total=max(total, committed),
            message=f"共 {committed} 个片段，维度 {dim}，阈值 {kb.threshold:.2f}",
            finished_at=_now_iso(),
        )
        logger.info("知识库索引重建完成：%s，%s 个片段，维度 %s", kb_id, committed, dim)
    except Exception as exc:  # noqa: BLE001 - 失败原因要原样给到界面
        message = str(exc) or exc.__class__.__name__
        logger.exception("知识库索引重建失败：%s", kb_id)
        db.rollback()
        if dim is not None:
            try:
                store.discard_build(dim, build_id)
            except Exception as cleanup_exc:  # noqa: BLE001
                logger.warning("清理 staging 失败（可忽略）：%s", cleanup_exc)
        _restore_ready(db, kb_id)
        _set_job(
            kb_id,
            state="failed",
            message=message[:500],
            finished_at=_now_iso(),
        )
    finally:
        db.close()


def _embedding_text(chunk: ChunkORM) -> str:
    heading = (chunk.heading_path or "").strip()
    return f"{heading}\n{chunk.content}" if heading else chunk.content


def _restore_ready(db, kb_id: str) -> None:
    """失败时把 KB 拉回 ready：旧索引未被 commit_build 改动，仍可检索。"""
    try:
        kb = db.get(KnowledgeBaseORM, kb_id)
        if kb is None:
            return
        kb.status = "ready"
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("恢复 KB 状态失败：%s", exc)
        db.rollback()


# ---------- 阈值标定 ----------


def calibrate(db, kb) -> None:
    """按该 KB 的向量采样标定相似度阈值，并写回 threshold/threshold_meta。"""
    store = get_vector_store()
    try:
        vectors = store.read_vectors(kb.dim, kb.id, limit=CALIBRATION_SAMPLE)
    except Exception as exc:  # noqa: BLE001 - 标定失败退回默认阈值
        logger.warning("读取向量失败，阈值退回默认值：%s", exc)
        vectors = []

    samples = len(vectors)
    if samples < CALIBRATION_MIN_SAMPLES:
        kb.threshold = DEFAULT_THRESHOLD
        kb.threshold_meta = {
            "method": "default",
            "samples": samples,
            "calibrated": False,
            "calibrated_at": _now_iso(),
        }
        db.commit()
        return

    sims = _pairwise_cosines(vectors)
    p95 = _percentile(sims, 95)
    threshold = min(THRESHOLD_MAX, max(THRESHOLD_MIN, p95))
    kb.threshold = round(threshold, 4)
    kb.threshold_meta = {
        "method": "p95",
        "samples": samples,
        "p95": round(p95, 4),
        "mu": round(statistics.fmean(sims), 4),
        "sigma": round(statistics.pstdev(sims), 4),
        "calibrated_at": _now_iso(),
        "calibrated": True,
    }
    db.commit()


def _pairwise_cosines(vectors: list[list[float]]) -> list[float]:
    """随机打乱后相邻配对，避免按存储顺序配对引入偏差。"""
    order = list(range(len(vectors)))
    random.shuffle(order)
    sims: list[float] = []
    for index, current in enumerate(order):
        nxt = order[(index + 1) % len(order)]
        if nxt == current:
            continue
        sims.append(_cosine(vectors[current], vectors[nxt]))
    return sims


def _cosine(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(a * a for a in left) ** 0.5
    right_norm = sum(b * b for b in right) ** 0.5
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _percentile(values: list[float], percent: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percent / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight
