"""检索路由（question → 查哪些知识库）· v1 单 Agent。

四级路由，逐级下降，命中即返回
------------------------------
1. **显式**：请求带 `kb_ids` 或 `search_all=True`——用户已经说清楚范围，不再猜；
   `kb_id` 表示「当前选中的库」，先让规则判断能否扩展，否则单库检索；
2. **规则**：问题里出现其他 READY 知识库的**名称**（不区分大小写、长度 ≥2），
   直接把这些库加入范围。没有别名表，规则只认 `knowledge_base.name`；
3. **LLM**：READY KB ≥2 且前两级没有扩大范围时，让模型从库名列表里选 0~3 个；
   超时/异常/解析失败/未配置都退化为当前 KB（`source` 仍记为 `llm`，便于回看）；
4. **当前 KB**：单库或无可选时的兜底。

约束
----
- 只使用 `status == 'ready'` 且 `archived_at IS NULL` 的 KB；
- 每个分组的配额固定为 Top-3（跨库不全局融合，由调用方汇总，总数 ≤12）；
- 每次路由写一行 `retrieval_log`，失败只 warning，不影响问答。

跨库重试
--------
单 KB 检索 `no_match` 时，`retry_candidates` 给出其他 READY KB（最近创建的优先），
由调用方再查一次——这一步不调模型。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select

from shared.config import settings
from shared.infrastructure.db.models import KnowledgeBaseORM, RetrievalLogORM
from shared.infrastructure.llm.openai_compat import build_llm

logger = logging.getLogger(__name__)

# 每个知识库的召回配额（分组内 Top-3，跨库不做全局融合）。
GROUP_LIMIT = 3
# 「搜索全部」最多纳入几个库，避免一次问答把库全扫一遍。
MAX_SEARCH_ALL = 4
# LLM 一次最多选几个库。
MAX_LLM_KBS = 3
# LLM 路由的超时（秒）——路由只是锦上添花，宁可退化也不能拖慢问答。
LLM_TIMEOUT = 8
# 规则匹配要求 KB 名至少 2 个字，避免单字名在问题里误命中。
MIN_NAME_LEN = 2


@dataclass(slots=True)
class RouteGroup:
    """一个检索分组：在 kb 内按 limit 取 Top-K。"""

    kb: KnowledgeBaseORM
    limit: int = GROUP_LIMIT
    reason: str = ""


@dataclass(slots=True)
class RoutePlan:
    """一次路由的结论。`cross_kb` 表示本次要不要跨库作答。"""

    groups: list[RouteGroup] = field(default_factory=list)
    source: str = "current"
    reason: str = ""
    cross_kb: bool = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------- 查询 ----------


def _ready_kbs(db) -> list[KnowledgeBaseORM]:
    """可按要求参与路由的 KB：ready 且未归档。"""
    return list(
        db.execute(
            select(KnowledgeBaseORM)
            .where(
                KnowledgeBaseORM.status == "ready",
                KnowledgeBaseORM.archived_at.is_(None),
            )
            .order_by(KnowledgeBaseORM.created_at)
        ).scalars()
    )


def _current_kb(
    db, kb_id: str | None, ready: dict[str, KnowledgeBaseORM]
) -> KnowledgeBaseORM | None:
    if kb_id and kb_id in ready:
        return ready[kb_id]
    return next(iter(ready.values()), None)


# ---------- 对外入口 ----------


def route(
    db,
    question: str,
    *,
    kb_id: str | None = None,
    kb_ids: list[str] | None = None,
    search_all: bool = False,
    history: list[dict] | None = None,
) -> RoutePlan:
    """决定这次问答查哪些 KB。返回分组计划并落 `retrieval_log`。"""
    ready_list = _ready_kbs(db)
    ready = {kb.id: kb for kb in ready_list}
    current = _current_kb(db, kb_id, ready)

    # 1) 显式范围 -------------------------------------------------------
    if kb_ids:
        chosen = [ready[i] for i in dict.fromkeys(kb_ids) if i in ready]
        if chosen:
            groups = [
                RouteGroup(kb=kb, limit=GROUP_LIMIT, reason="显式指定") for kb in chosen
            ]
            return _finish(
                db,
                question,
                groups,
                "explicit",
                f"已指定 {len(groups)} 个知识库：{_names(groups)}",
                1.0,
            )

    if search_all:
        chosen = ready_list[:MAX_SEARCH_ALL]
        if chosen:
            groups = [
                RouteGroup(kb=kb, limit=GROUP_LIMIT, reason="搜索全部") for kb in chosen
            ]
            return _finish(
                db,
                question,
                groups,
                "explicit",
                f"搜索全部知识库（共 {len(groups)} 个）：{_names(groups)}",
                1.0,
            )

    # 2) 规则：问题里出现其他 KB 名称 --------------------------------
    # 放在 kb_id 之前：用户当前选了 A，但问题明确提到 B 时，应把 B 加入范围，
    # 而不是被「当前库」锁死（这是跨库提问的主要入口）。
    matched = _match_by_name(question, ready_list, current)
    if matched:
        chosen = matched
        if kb_id and current is not None:
            chosen = [current] + [kb for kb in matched if kb.id != current.id]
        groups = [
            RouteGroup(kb=kb, limit=GROUP_LIMIT, reason="问题提到该库名称")
            for kb in chosen
        ]
        mentioned = "、".join(kb.name for kb in matched)
        return _finish(
            db,
            question,
            groups,
            "rule",
            f"问题提到知识库「{mentioned}」，自动加入检索",
            0.8,
        )

    # 显式 kb_id：用户当前选中的库，单库检索。
    if kb_id and kb_id in ready:
        kb = ready[kb_id]
        return _finish(
            db,
            question,
            [RouteGroup(kb=kb, limit=GROUP_LIMIT, reason="显式指定")],
            "explicit",
            f"已指定知识库「{kb.name}」",
            1.0,
        )

    # 3) LLM：READY KB ≥2 时才值得多花一次调用 -----------------------
    if len(ready_list) >= 2:
        return _llm_route(db, question, ready_list, current, history or [])

    # 4) 当前 KB -------------------------------------------------------
    if current is None:
        return _finish(db, question, [], "current", "暂无可用知识库", 0.0)
    return _finish(
        db,
        question,
        [RouteGroup(kb=current, limit=GROUP_LIMIT, reason="当前知识库")],
        "current",
        f"使用当前知识库「{current.name}」",
        1.0,
    )


def retry_candidates(
    db, exclude_kb_id: str, limit: int = 2
) -> list[KnowledgeBaseORM]:
    """单 KB no_match 后的跨库重试候选：其他 ready 且未归档的 KB，最近创建优先。"""
    return list(
        db.execute(
            select(KnowledgeBaseORM)
            .where(
                KnowledgeBaseORM.id != exclude_kb_id,
                KnowledgeBaseORM.status == "ready",
                KnowledgeBaseORM.archived_at.is_(None),
            )
            .order_by(KnowledgeBaseORM.created_at.desc())
            .limit(max(int(limit), 0))
        ).scalars()
    )


def log_retrieval(
    db,
    question: str,
    kb_ids: list[str],
    reason: str,
    source: str,
    confidence: float,
) -> None:
    """写一行检索路由日志。日志失败不影响问答，只 warning。"""
    try:
        db.add(
            RetrievalLogORM(
                id=str(uuid.uuid4()),
                question=question or "",
                kb_ids=list(kb_ids or []),
                reason=reason or "",
                source=source or "",
                confidence=float(confidence or 0.0),
                created_at=_now(),
            )
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("检索路由日志写入失败（忽略）：%s", exc)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


# ---------- 内部 ----------


def _finish(
    db,
    question: str,
    groups: list[RouteGroup],
    source: str,
    reason: str,
    confidence: float,
) -> RoutePlan:
    plan = RoutePlan(
        groups=groups,
        source=source,
        reason=reason,
        cross_kb=len(groups) > 1,
    )
    log_retrieval(db, question, [g.kb.id for g in groups], reason, source, confidence)
    return plan


def _names(groups: list[RouteGroup]) -> str:
    return "、".join(g.kb.name for g in groups)


def _match_by_name(
    question: str,
    ready_list: list[KnowledgeBaseORM],
    current: KnowledgeBaseORM | None,
) -> list[KnowledgeBaseORM]:
    """问题里提到的其他 KB 名称。只认 name，不认别名/资料标题。"""
    text = (question or "").lower()
    if not text:
        return []
    matched: list[KnowledgeBaseORM] = []
    for kb in ready_list:
        name = (kb.name or "").strip()
        if len(name) < MIN_NAME_LEN:
            continue
        if current is not None and kb.id == current.id:
            continue
        if name.lower() in text:
            matched.append(kb)
    return matched


def _llm_route(
    db,
    question: str,
    ready_list: list[KnowledgeBaseORM],
    current: KnowledgeBaseORM | None,
    history: list[dict],
) -> RoutePlan:
    """LLM 选库；任何失败都退化为当前 KB，但 source 记为 llm 便于回看。"""
    fallback = current or ready_list[0]
    fallback_groups = [
        RouteGroup(kb=fallback, limit=GROUP_LIMIT, reason="LLM 退化到当前知识库")
    ]

    if not settings.llm_configured:
        return _finish(
            db,
            question,
            fallback_groups,
            "llm",
            f"未配置 LLM，使用当前知识库「{fallback.name}」",
            0.0,
        )

    try:
        raw = _chat_sync(_router_messages(question, ready_list, history))
        names, confidence = _parse_router_json(raw)
        chosen = _resolve_names(names, ready_list)[:MAX_LLM_KBS]
    except Exception as exc:  # noqa: BLE001 - 路由失败必须能退化
        logger.warning("LLM 路由失败，退回当前知识库：%s", exc)
        return _finish(
            db,
            question,
            fallback_groups,
            "llm",
            f"LLM 路由失败，使用当前知识库「{fallback.name}」",
            0.0,
        )

    if not chosen:
        return _finish(
            db,
            question,
            fallback_groups,
            "llm",
            f"LLM 判断无需跨库，使用当前知识库「{fallback.name}」",
            confidence,
        )

    groups = [
        RouteGroup(kb=kb, limit=GROUP_LIMIT, reason="LLM 选择") for kb in chosen
    ]
    return _finish(
        db,
        question,
        groups,
        "llm",
        f"LLM 判断问题与「{_names(groups)}」相关（置信度 {confidence:.2f}）",
        confidence,
    )


def _router_messages(
    question: str,
    ready_list: list[KnowledgeBaseORM],
    history: list[dict],
) -> list[dict]:
    catalog = "\n".join(
        f"- {kb.name}：{(kb.description or '（无描述）').strip()}" for kb in ready_list
    )
    recent = ""
    if history:
        lines = [
            f"{m.get('role', 'user')}: {str(m.get('content', ''))[:200]}"
            for m in history[-4:]
            if isinstance(m, dict)
        ]
        if lines:
            recent = "\n最近对话：\n" + "\n".join(lines) + "\n"
    return [
        {
            "role": "system",
            "content": (
                "你是知识库检索路由器。根据用户问题，从给定知识库中选出最相关的 "
                "0~3 个；宁缺毋滥。只输出 JSON，格式为 "
                '{"kbs":["知识库名称"],"confidence":0.0~1.0}，不要输出其他文字。'
            ),
        },
        {
            "role": "user",
            "content": (
                f"可选知识库：\n{catalog}\n{recent}\n用户问题：{question}\n"
                "请输出 JSON。"
            ),
        },
    ]


def _parse_router_json(text: str) -> tuple[list[str], float]:
    """从模型输出里取 JSON；容忍 ``` 包裹与前后废话。"""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        raise ValueError("模型输出中没有 JSON 对象")
    data = json.loads(match.group(0))
    names = data.get("kbs") or []
    if not isinstance(names, list):
        raise ValueError("kbs 字段不是数组")
    confidence = float(data.get("confidence", 0.5))
    confidence = min(1.0, max(0.0, confidence))
    return [str(name) for name in names if str(name).strip()], confidence


def _resolve_names(
    names: list[str], ready_list: list[KnowledgeBaseORM]
) -> list[KnowledgeBaseORM]:
    """模型给的是名称，按「精确 → 忽略大小写 → 包含」依次落到 KB 上。"""
    chosen: list[KnowledgeBaseORM] = []
    seen: set[str] = set()
    for name in names:
        target = name.strip()
        if not target:
            continue
        candidates = [kb for kb in ready_list if kb.name == target]
        if not candidates:
            candidates = [
                kb for kb in ready_list if kb.name.lower() == target.lower()
            ]
        if not candidates:
            candidates = [
                kb
                for kb in ready_list
                if target in kb.name or kb.name in target
            ]
        for kb in candidates:
            if kb.id not in seen:
                seen.add(kb.id)
                chosen.append(kb)
    return chosen


def _chat_sync(messages: list[dict]) -> str:
    """在同步路由里调用异步 LLM；当前线程已有事件循环时放到子线程执行。"""
    llm = build_llm()

    async def _run() -> str:
        return await asyncio.wait_for(llm.chat(messages), timeout=LLM_TIMEOUT)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_run())

    box: dict[str, object] = {}

    def _worker() -> None:
        try:
            box["result"] = asyncio.run(_run())
        except BaseException as exc:  # noqa: BLE001 - 原样抛回调用线程
            box["error"] = exc

    thread = threading.Thread(target=_worker, daemon=True, name="route-llm")
    thread.start()
    thread.join(LLM_TIMEOUT + 5)
    if thread.is_alive():
        raise TimeoutError("LLM 路由超时")
    error = box.get("error")
    if isinstance(error, BaseException):
        raise error
    return str(box.get("result") or "")
