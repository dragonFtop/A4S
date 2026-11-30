"""检索（RAG 的召回阶段）· v1 按知识库。

链路
----
指纹校验 → 查询向量 → 向量候选（`sim = 1 - distance`，只保留 `sim >= kb.threshold`）
→ FTS 排名（仅作排名来源）→ RRF(k=60) 融合 → Top-K → 拼引用/上下文 → 批量错题提醒。

两条硬规则
----------
- `no_match` **只在没有向量候选过阈值时成立**：FTS 命中不能单独构成命中，
  最终 citations 必须全部来自「过阈值向量候选」。
- `empty` 只看该 KB 有没有片段（chunk 表 COUNT），与本次召回无关。

相似度阈值
----------
阈值由 `index_service.calibrate` 按每座 KB 的向量分布标定（P95），存在
`kb.threshold`；检索只消费它，不再用全局魔数。

错题提醒
--------
对最终命中的 chunk_id 一次性做 `wrong_answer_chunk join wrong_answer`
（`manual_mastered=0`），按 `wrong_count` 倒序，每条 wrong_answer 最多一条提醒。
提醒不占 `[n]` 编号；查不到表/数据时返回空列表，不影响问答。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select

from shared.config import settings
from shared.infrastructure import model_registry
from shared.infrastructure.db.models import (
    ChunkORM,
    DocumentORM,
    WrongAnswerChunkORM,
    WrongAnswerORM,
)
from shared.infrastructure.db.session import FTS_ENABLED, get_vector_store
from shared.infrastructure.llm import bge_local
from shared.services.index_service import verify_fingerprint

logger = logging.getLogger(__name__)

TOP_K = 5
# RRF 的平滑常数。60 是原论文取值：让排名 1 与 2 的分差不过分悬殊，
# 避免某一路的头名直接吃掉全部权重。
RRF_K = 60
SNIPPET_CHARS = 240
# 每路各取多少候选再融合：3 倍 Top-K，给「只在另一路排得靠前」的片段留机会。
CANDIDATES_FACTOR = 3
MAX_CONTEXT_CHARS = 12_000


@dataclass(slots=True)
class Citation:
    """一条对外引用。`index` 就是回答里 [n] 的编号。"""

    index: int
    chunk_id: str
    document_id: str
    document_name: str
    snippet: str
    page: int | None
    score: float
    vector_sim: float | None
    kb_id: str
    kb_name: str

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "document_name": self.document_name,
            "snippet": self.snippet,
            "page": self.page,
            "score": self.score,
            "vector_sim": self.vector_sim,
            "kb_id": self.kb_id,
            "kb_name": self.kb_name,
        }


@dataclass(slots=True)
class RetrievalResult:
    """一次检索的完整结果。

    `empty`：该 KB 根本没有片段；`no_match`：有片段但没有向量候选过阈值。
    `blocks` 是拼进提示词的上下文，`[n]` 与 `citations[n-1]` 一一对应。
    """

    citations: list[Citation] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)
    best_similarity: float = 0.0
    no_match: bool = False
    empty: bool = False
    reminders: list[dict] = field(default_factory=list)
    vector_hits: int = 0

    def to_dict(self) -> dict:
        return {
            "citations": [c.to_dict() for c in self.citations],
            "blocks": list(self.blocks),
            "best_similarity": self.best_similarity,
            "no_match": self.no_match,
            "empty": self.empty,
            "reminders": list(self.reminders),
            "vector_hits": self.vector_hits,
        }


def _rrf(*rankings: list[str]) -> dict[str, float]:
    """Reciprocal Rank Fusion：只看名次，不看原始分数。

    向量给的是余弦距离、全文给的是 bm25，量纲不同；压成「第几名」再按
    1/(k+rank) 求和，跨尺度可比且不需要调权重。
    """
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, chunk_id in enumerate(ranking):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank + 1)
    return scores


class RetrievalService:
    """单 KB 检索。构造时绑定会话与知识库，检索一次一个结果。"""

    def __init__(self, db, kb) -> None:
        self.db = db
        self.kb = kb

    # ---------- 对外 ----------

    def retrieve(self, question: str, top_k: int = TOP_K) -> RetrievalResult:
        """检索一个问题。索引指纹不通过时抛异常，由上层转成错误事件。"""
        store = get_vector_store()
        verify_fingerprint(store, self.kb)

        if self._chunk_count() == 0:
            return RetrievalResult(no_match=True, empty=True)

        text = (question or "").strip()
        if not text:
            return RetrievalResult(no_match=True)

        top_k = max(1, int(top_k))
        candidates = top_k * CANDIDATES_FACTOR
        threshold = float(getattr(self.kb, "threshold", 0.42))

        provider = getattr(self.kb, "embedding_provider", settings.embedding_provider)
        model = getattr(self.kb, "embedding_model", settings.embedding_model)
        base_url, api_key = model_registry.embedding_credentials(provider, model)
        embedder = bge_local.build_embedding_for(
            provider,
            model,
            self.kb.dim,
            base_url,
            api_key,
        )
        query_vector = embedder.embed_one(text)

        hits = store.search(self.kb.dim, query_vector, self.kb.id, candidates)
        sims = {chunk_id: 1.0 - distance for chunk_id, distance in hits}
        # 过阈值才算候选；这是 no_match 的唯一依据。
        vector_rank = [
            chunk_id for chunk_id, _distance in hits if sims[chunk_id] >= threshold
        ]
        passed = set(vector_rank)
        if not passed:
            return RetrievalResult(no_match=True)

        best = max(sims[chunk_id] for chunk_id in vector_rank)
        keyword_rank = self._fts_rank(text, candidates)
        # FTS 只影响排名：两路都参与 RRF，但最终只能从过阈值候选里取。
        fused = _rrf(vector_rank, keyword_rank)
        ordered = sorted(passed, key=lambda cid: -fused.get(cid, 0.0))[:top_k]

        citations, blocks = self._build_context(ordered, sims, fused)
        reminders = self._reminders([c.chunk_id for c in citations])
        return RetrievalResult(
            citations=citations,
            blocks=blocks,
            best_similarity=round(best, 4),
            no_match=False,
            empty=False,
            reminders=reminders,
            vector_hits=len(passed),
        )

    # ---------- 内部 ----------

    def _chunk_count(self) -> int:
        return int(
            self.db.execute(
                select(func.count())
                .select_from(ChunkORM)
                .where(ChunkORM.kb_id == self.kb.id)
            ).scalar()
            or 0
        )

    def _fts_rank(self, question: str, limit: int) -> list[str]:
        if not FTS_ENABLED:
            return []
        try:
            from shared.infrastructure.db import fts

            rows = fts.search_chunks(
                self.db.connection(), self.kb.id, question, limit=limit
            )
            return [chunk_id for chunk_id, _bm25 in rows]
        except Exception as exc:  # noqa: BLE001 - 全文路挂了不该让问答整体失败
            logger.warning("全文召回失败，本次只用向量结果：%s", exc)
            return []

    def _build_context(
        self,
        ordered: list[str],
        sims: dict[str, float],
        fused: dict[str, float],
    ) -> tuple[list[Citation], list[str]]:
        if not ordered:
            return [], []

        chunk_rows = list(
            self.db.execute(
                select(ChunkORM).where(ChunkORM.id.in_(ordered))
            ).scalars()
        )
        chunks = {chunk.id: chunk for chunk in chunk_rows}
        doc_ids = {chunk.document_id for chunk in chunk_rows}
        doc_rows = (
            list(
                self.db.execute(
                    select(DocumentORM).where(DocumentORM.id.in_(doc_ids))
                ).scalars()
            )
            if doc_ids
            else []
        )
        docs = {doc.id: doc for doc in doc_rows}

        citations: list[Citation] = []
        blocks: list[str] = []
        used = 0
        for chunk_id in ordered:
            chunk = chunks.get(chunk_id)
            if chunk is None:
                continue
            doc = docs.get(chunk.document_id)
            if doc is None:
                continue
            body = (chunk.content or "").strip()
            if not body:
                continue
            if used + len(body) > MAX_CONTEXT_CHARS:
                break
            used += len(body)

            index = len(citations) + 1
            name = doc.source_name or "资料"
            citations.append(
                Citation(
                    index=index,
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_name=name,
                    snippet=body[:SNIPPET_CHARS],
                    page=chunk.page,
                    score=round(fused.get(chunk_id, 0.0), 5),
                    vector_sim=round(sims[chunk_id], 3),
                    kb_id=self.kb.id,
                    kb_name=getattr(self.kb, "name", ""),
                )
            )
            page = f" 第 {chunk.page} 页" if chunk.page else ""
            blocks.append(f"[{index}] 《{name}》{page}\n{body}")

        return citations, blocks

    def _reminders(self, chunk_ids: list[str]) -> list[dict]:
        """批量查错题提醒：同一条 wrong_answer 只出现一次，按错次倒序。"""
        if not chunk_ids:
            return []
        try:
            rows = self.db.execute(
                select(WrongAnswerORM, WrongAnswerChunkORM.chunk_id)
                .join(
                    WrongAnswerChunkORM,
                    WrongAnswerChunkORM.wrong_answer_id == WrongAnswerORM.id,
                )
                .where(
                    WrongAnswerChunkORM.chunk_id.in_(chunk_ids),
                    WrongAnswerORM.manual_mastered == 0,
                )
                .order_by(
                    WrongAnswerORM.wrong_count.desc(),
                    WrongAnswerORM.last_wrong_at.desc(),
                )
            ).all()
        except Exception as exc:  # noqa: BLE001 - 表缺失/查询失败不影响问答
            logger.warning("错题提醒查询失败（忽略）：%s", exc)
            try:
                self.db.rollback()
            except Exception:  # noqa: BLE001
                pass
            return []

        reminders: list[dict] = []
        seen: set[str] = set()
        for wrong, chunk_id in rows:
            if wrong.id in seen:
                continue
            seen.add(wrong.id)
            last_wrong_at: datetime | None = wrong.last_wrong_at
            reminders.append(
                {
                    "wrong_answer_id": wrong.id,
                    "question_id": wrong.question_id,
                    "stem": wrong.snapshot_stem,
                    "wrong_count": int(wrong.wrong_count or 0),
                    "last_wrong_at": last_wrong_at.isoformat()
                    if last_wrong_at is not None
                    else None,
                    "chunk_id": chunk_id,
                }
            )
        return reminders
