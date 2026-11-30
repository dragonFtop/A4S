"""RAG 问答业务（PRD_v2 · 单 Agent · 按知识库）。

链路：路由选库 → 按库检索 → 先下发引用 → 流式生成 → 角标校验 → 结束。
一次 POST 完成，事件用 SSE 分发，前端不需要「先检索再提问」两个请求。

事件契约
--------
- `sources`：引用列表 + 分组命中 + 路由计划（有命中时，正文之前）；
- `reminder`：错题提醒（紧随 sources，不占 [n] 编号）；
- `delta`：增量正文（带本次回答的 answer id）；
- `no_context`：没有依据（`empty` 库为空 / `no_match` 有资料但不相关）；
- `notice`：回答里出现越界引用编号时的降级提示；
- `error`：模型侧或配置侧错误；
- `done`：结束，含 `citation_ok` 与引用条数。

三条硬规则
----------
1. `no_match` 只在「有片段但没有向量候选过阈值」时成立；库中一条片段都没有才是 `empty`。
2. 单库检索空手（no_match）时自动跨库重试一次，重试不调模型；仍无命中才 `no_context`。
3. 回答中的 `[n]` 必须落在 `1..len(citations)`；越界即降级为普通文本（`citation_ok=false`），
   不改写正文，只补一条 `notice`。
"""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace

from sqlalchemy import select

from shared.config import IMAGES_DIR, settings
from shared.infrastructure import model_registry
from shared.infrastructure.db.models import ChunkORM, DocumentORM
from shared.infrastructure.db.session import SessionLocal
from shared.infrastructure.llm.base import LLMProvider
from shared.infrastructure.llm.openai_compat import OpenAICompatibleLLM, build_llm
from shared.services import routing
from shared.services.retrieval import SNIPPET_CHARS, Citation, RetrievalService
from shared.repositories import chat_history
import shared.services.chat_prompts as chat_prompts

logger = logging.getLogger(__name__)

# 多轮对话保留最近 5 轮（10 条消息）。
MAX_HISTORY_ROUNDS = 5
# 检索不到时是否改用模型的通用知识作答；关闭后直接 done。
ANSWER_WITHOUT_CONTEXT = True
# 低于此值算"擦边命中"，提示词里要额外提醒模型先判断片段能否回答。
LOW_CONFIDENCE = 0.55
# 跨库分组配额：每库 Top-3，总引用 ≤12（不全局融合）。
PER_KB_TOP = 3
MAX_TOTAL = 12
# 错题提醒最多展示 8 条，不占 [n] 编号。
MAX_REMINDERS = 8
# 单次提问最多附带的图片数（与前端提示保持一致）。
MAX_CHAT_IMAGES = 4
_CHAT_IMAGE_EXTS = ("png", "jpg", "jpeg", "webp", "gif")

_CITATION_RE = re.compile(r"\[(\d+)\]")

# 「这个知识库里有什么」这类概览问题：问的是库本身，不是某个知识点。
# 向量相似度天然偏低（bge-small 上普遍只有 0.35~0.40），会被 KB 阈值挡掉；
# 与其回「没有相关资料」，不如退化为按资料目录汇总。
_OVERVIEW_META_RE = re.compile(
    r"(有什么|有哪些|讲了什么|讲什么|包含什么|内容|大概|总结|概括|概览|简介|介绍)"
)
_OVERVIEW_KB_RE = re.compile(r"(知识库|资料库|文档库|这个库|该库|库里)")


def _is_overview_question(question: str) -> bool:
    """是否是「看看这个库里都有什么」的概览型提问。"""
    text = (question or "").strip()
    if not text or len(text) > 40:
        return False
    if not _OVERVIEW_META_RE.search(text):
        return False
    return bool(_OVERVIEW_KB_RE.search(text)) or "资料" in text



def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _trim_history(history: list[dict]) -> list[dict]:
    """只留最近 N 轮，且第一条必须是 user。"""
    kept = history[-(MAX_HISTORY_ROUNDS * 2) :]
    while kept and kept[0].get("role") != "user":
        kept = kept[1:]
    return kept


def _load_chat_images(image_ids: list[str]) -> list[str]:
    """把上传的图片转成 data URL；文件缺失/格式不支持就跳过。"""
    urls: list[str] = []
    for img_id in image_ids[:MAX_CHAT_IMAGES]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", img_id):
            continue
        for ext in _CHAT_IMAGE_EXTS:
            path = IMAGES_DIR / f"{img_id}.{ext}"
            if not path.is_file():
                continue
            try:
                raw = path.read_bytes()
            except OSError as exc:
                logger.warning("读取问答图片失败：%s（%s）", path.name, exc)
                continue
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            urls.append(
                f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
            )
            break
    return urls


def _attach_images(messages: list[dict], image_urls: list[str]) -> list[dict]:
    """把图片挂到最后一条 user 消息上（OpenAI 兼容的 content 块数组）。"""
    if not image_urls or not messages:
        return messages
    last = dict(messages[-1])
    blocks: list[dict] = [{"type": "text", "text": str(last.get("content") or "")}]
    blocks.extend(
        {"type": "image_url", "image_url": {"url": url}} for url in image_urls
    )
    last["content"] = blocks
    return [*messages[:-1], last]


def _citation_ok(text: str, total: int) -> bool:
    """回答中的 [n] 是否全部落在 1..total。没有编号视为正常。"""
    for raw in _CITATION_RE.findall(text or ""):
        number = int(raw)
        if number < 1 or number > total:
            return False
    return True


async def _stream_answer(
    messages: list[dict],
    temperature: float,
    citation_total: int,
    llm: LLMProvider | None = None,
    sink: list[str] | None = None,
) -> AsyncIterator[str]:
    """把一次生成摊成 SSE 事件：delta... → [notice] → done（或 error）。

    citation_total 为本次可用引用条数；有依据与无依据共用同一条校验路径。
    llm 由调用方按所选模型解析好后传入；缺省仍走全局配置。
    sink 收集正文全文，调用方在流结束后写入会话历史。
    """
    llm = llm or build_llm()
    answer_id = uuid.uuid4().hex[:12]
    parts: list[str] = []
    try:
        async for delta in llm.stream(messages, temperature=temperature):
            if not delta:
                continue
            parts.append(delta)
            if sink is not None:
                sink.append(delta)
            yield _event("delta", {"text": delta, "id": answer_id})
    except Exception as exc:  # noqa: BLE001 - 供应商报错要原样转给人
        logger.exception("问答生成失败")
        yield _event("error", {"detail": _explain(str(exc) or exc.__class__.__name__)})
        return

    text = "".join(parts)
    ok = _citation_ok(text, citation_total)
    if not ok:
        yield _event(
            "notice",
            {"level": "warning", "detail": "回答中出现无效引用编号，已降级为普通文本"},
        )
    yield _event("done", {"id": answer_id, "citation_ok": ok, "citations": citation_total})


def _llm_from_profile(profile: dict) -> OpenAICompatibleLLM:
    """把注册表条目实例化成一次问答用的 LLM。"""
    return OpenAICompatibleLLM(
        base_url=profile.get("base_url") or None,
        api_key=profile.get("api_key") or "",
        model=profile.get("model") or settings.llm_model,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout,
        provider=profile.get("provider") or settings.llm_provider,
    )


async def sse_chat(payload: dict) -> AsyncIterator[str]:
    """问答 SSE 主循环。自己开 Session，响应期间保持可用。"""
    db = SessionLocal()
    try:
        # 空库也要能问：先声明"知识库没有资料"，再用通用知识作答。
        # 所以 Key 的检查必须放在空库分支之前——没有 Key 时连兜底答案都给不了。
        model_id = payload.get("model_id") or None
        profile = model_registry.resolve_llm(model_id)
        if model_id and profile is None:
            yield _event(
                "error", {"detail": "所选模型不可用，请先在设置中测试通过"}
            )
            return
        llm = _llm_from_profile(profile) if profile else None
        if llm is None and not settings.llm_configured:
            yield _event("error", {"detail": "尚未配置大模型 API Key，请先在设置页填写"})
            return

        question = str(payload.get("question") or "").strip()
        image_ids = [
            str(item).strip()
            for item in (payload.get("image_ids") or [])
            if str(item).strip()
        ][:MAX_CHAT_IMAGES]
        image_urls: list[str] = []
        if image_ids:
            # 只有勾选「视图解析」的模型能读图；否则明确提示，避免静默忽略图片。
            if profile is None or not profile.get("vision"):
                yield _event(
                    "error",
                    {
                        "detail": "上传图片需要选择「视图解析」模型，"
                        "请在上方模型列表切换后再提问"
                    },
                )
                return
            image_urls = _load_chat_images(image_ids)
            if not image_urls:
                yield _event("error", {"detail": "图片读取失败，请重新上传"})
                return
        if not question and image_urls:
            question = "请分析我上传的图片"
        if not question:
            yield _event("error", {"detail": "请输入问题或上传图片"})
            return
        history = _trim_history(payload.get("history") or [])

        # ---- 会话：续用已有的，没有就新建；新 id 通过事件回给前端 ----
        conversation = None
        conversation_id = payload.get("conversation_id")
        if conversation_id:
            conversation = chat_history.get_conversation(db, conversation_id)
        if conversation is None:
            conversation = chat_history.create_conversation(
                db,
                title=(question or "新会话")[:30],
                kb_id=payload.get("kb_id"),
            )
        yield _event(
            "conversation",
            {"id": conversation.id, "title": conversation.title or "新会话"},
        )
        # 图片只在本次请求里带给模型；消息正文里写入图片链接，
        # 刷新/重开会话时前端仍能还原缩略图。
        stored_question = question
        if image_urls:
            stored_question += "".join(
                f"\n\n![图片](/api/chat/images/{img_id})" for img_id in image_ids
            )
        chat_history.add_message(db, conversation.id, "user", stored_question)

        # 带图提问直接交给视图解析模型：这类问题问的是图片本身，
        # 套「只依据资料回答」的知识库提示词反而会让模型拒答。
        if image_urls:
            answer_sink: list[str] = []
            async for chunk in _stream_answer(
                _attach_images(
                    chat_prompts.build_ungrounded_messages(question, history),
                    image_urls,
                ),
                temperature=0.4,
                citation_total=0,
                llm=llm,
                sink=answer_sink,
            ):
                yield chunk
            answer = "".join(answer_sink).strip()
            if answer:
                chat_history.add_message(db, conversation.id, "assistant", answer)
            return

        try:
            plan = routing.route(
                db,
                question,
                kb_id=payload.get("kb_id"),
                kb_ids=payload.get("kb_ids") or [],
                search_all=bool(payload.get("search_all")),
                history=history,
            )
            collected = _collect(db, plan, question)
        except Exception as exc:  # noqa: BLE001 - 检索失败（如索引指纹不符）也要有事件
            logger.exception("问答检索失败")
            yield _event("error", {"detail": _explain(str(exc) or exc.__class__.__name__)})
            return

        # 概览型提问（「这个知识库里有什么」）检索空手时，用资料目录兜底，
        # 避免明明有资料却回「当前范围没有找到相关资料」。
        if (
            not collected.citations
            and collected.any_chunks
            and _is_overview_question(question)
        ):
            overview = _collect_overview(db, plan)
            if overview.citations:
                collected = overview

        citations = collected.citations
        # ---- 没有命中：区分 empty / no_match，按开关决定是否通用知识兜底 ----
        if not citations:
            reason = "empty" if not collected.any_chunks else "no_match"
            scope = (
                f"「{plan.groups[0].kb.name}」"
                if len(plan.groups) == 1
                else "当前范围"
            )
            if reason == "empty":
                detail = (
                    "当前知识库中还没有相关资料，下面直接用 AI 的通用知识回答。"
                    "以上内容为 AI 生成，请注意甄别。"
                    if ANSWER_WITHOUT_CONTEXT
                    else "先在知识库导入资料，等索引完成后再来提问。"
                )
            else:
                detail = (
                    f"{scope}中没有找到与这个问题相关的资料，下面改用 AI 的通用知识回答。"
                    "以上内容为 AI 生成，请注意甄别。"
                    if ANSWER_WITHOUT_CONTEXT
                    else "换个更具体的说法，或确认相关资料是否已经索引完成。"
                )
            yield _event(
                "no_context",
                {"reason": reason, "fallback": ANSWER_WITHOUT_CONTEXT, "detail": detail},
            )
            if not ANSWER_WITHOUT_CONTEXT:
                return
            answer_sink: list[str] = []
            async for chunk in _stream_answer(
                _attach_images(
                    chat_prompts.build_ungrounded_messages(question, history),
                    image_urls,
                ),
                temperature=0.4,
                citation_total=0,
                llm=llm,
                sink=answer_sink,
            ):
                yield chunk
            answer = "".join(answer_sink).strip()
            if answer:
                chat_history.add_message(db, conversation.id, "assistant", answer)
            return

        cross_kb = len(collected.groups) > 1 or collected.retried
        yield _event(
            "sources",
            {
                "items": [c.to_dict() for c in citations],
                "groups": collected.groups,
                "plan": {
                    "source": plan.source,
                    "reason": plan.reason,
                    "cross_kb": cross_kb,
                },
            },
        )

        if collected.reminders:
            yield _event("reminder", {"items": collected.reminders})

        materials = "\n\n---\n\n".join(collected.blocks)
        messages = _attach_images(
            chat_prompts.build_messages(
                question,
                materials,
                history=history,
                unsure=collected.best < LOW_CONFIDENCE,
                cross_kb=cross_kb,
            ),
            image_urls,
        )
        answer_sink: list[str] = []
        async for chunk in _stream_answer(
            messages,
            temperature=0.3,
            citation_total=len(citations),
            llm=llm,
            sink=answer_sink,
        ):
            yield chunk
        answer = "".join(answer_sink).strip()
        if answer:
            chat_history.add_message(
                db,
                conversation.id,
                "assistant",
                answer,
                citations=[item.to_dict() for item in citations],
            )
    finally:
        db.close()


# ---------- 检索聚合 ----------


@dataclass(slots=True)
class _Collected:
    """一次问答的检索汇总：全局编号的引用与上下文、分组命中、错题提醒。"""

    citations: list[Citation] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)
    reminders: list[dict] = field(default_factory=list)
    best: float = 0.0
    any_chunks: bool = False
    retried: bool = False


def _collect(db, plan: routing.RoutePlan, question: str) -> _Collected:
    """按路由分组逐库检索并合并。

    citations 全局连续编号，blocks 的 [n] 与之对应；任一参与库有片段则
    any_chunks=True（用于区分 empty 与 no_match）。
    """
    collected = _Collected()

    for group in plan.groups:
        remaining = MAX_TOTAL - len(collected.citations)
        if remaining <= 0:
            break
        result = RetrievalService(db, group.kb).retrieve(
            question, top_k=min(PER_KB_TOP, remaining)
        )
        if not result.empty:
            collected.any_chunks = True
        collected.best = max(collected.best, result.best_similarity)
        hits = _absorb(result, collected, group.kb.id)
        collected.groups.append(
            {
                "kb_id": group.kb.id,
                "kb_name": group.kb.name,
                "hits": hits,
                "source": "route",
            }
        )

    # 单库检索空手（有片段但不相关）→ 自动跨库重试一次，不调模型。
    if not collected.citations and len(plan.groups) == 1 and collected.any_chunks:
        exclude = plan.groups[0].kb.id
        for kb in routing.retry_candidates(db, exclude_kb_id=exclude):
            remaining = MAX_TOTAL - len(collected.citations)
            if remaining <= 0:
                break
            result = RetrievalService(db, kb).retrieve(
                question, top_k=min(PER_KB_TOP, remaining)
            )
            if not result.empty:
                collected.any_chunks = True
            collected.best = max(collected.best, result.best_similarity)
            hits = _absorb(result, collected, kb.id)
            if hits:
                collected.retried = True
                collected.groups.append(
                    {
                        "kb_id": kb.id,
                        "kb_name": kb.name,
                        "hits": hits,
                        "source": "retry",
                    }
                )

    # 兜底截断：配额已保证 ≤ MAX_TOTAL，这里防御异常结果。
    if len(collected.citations) > MAX_TOTAL:
        collected.citations = collected.citations[:MAX_TOTAL]
        collected.blocks = collected.blocks[:MAX_TOTAL]

    return collected


def _collect_overview(db, plan: routing.RoutePlan) -> _Collected:
    """按资料目录拼一份「库里有这些」的上下文。

    每个知识库取前几份资料的首个片段（通常是标题与引言），足够模型概括
    「这个库讲了什么」。`best` 直接给到低置信度线，避免触发 UNSURE_NOTE
    让模型反过来回答「资料里没讲」。
    """
    collected = _Collected(best=LOW_CONFIDENCE)

    for group in plan.groups:
        remaining = MAX_TOTAL - len(collected.citations)
        if remaining <= 0:
            break
        limit = min(PER_KB_TOP, remaining)
        docs = db.execute(
            select(DocumentORM.id, DocumentORM.source_name)
            .where(DocumentORM.kb_id == group.kb.id)
            .order_by(DocumentORM.created_at)
        ).all()

        hits = 0
        for doc_id, source_name in docs:
            if hits >= limit:
                break
            chunk = db.execute(
                select(ChunkORM)
                .where(ChunkORM.document_id == doc_id)
                .order_by(ChunkORM.chunk_index)
                .limit(1)
            ).scalar_one_or_none()
            if chunk is None or not (chunk.content or "").strip():
                continue

            name = source_name or "资料"
            body = chunk.content.strip()
            index = len(collected.citations) + 1
            collected.citations.append(
                Citation(
                    index=index,
                    chunk_id=chunk.id,
                    document_id=doc_id,
                    document_name=name,
                    snippet=body[:SNIPPET_CHARS],
                    page=chunk.page,
                    score=0.0,
                    vector_sim=None,
                    kb_id=group.kb.id,
                    kb_name=group.kb.name,
                )
            )
            page = f" 第 {chunk.page} 页" if chunk.page else ""
            collected.blocks.append(f"[{index}] 《{name}》{page}\n{body}")
            hits += 1

        if hits:
            collected.groups.append(
                {
                    "kb_id": group.kb.id,
                    "kb_name": group.kb.name,
                    "hits": hits,
                    "source": "overview",
                }
            )

    if collected.citations:
        collected.any_chunks = True
    return collected


def _absorb(result, collected: _Collected, kb_id: str) -> int:
    """把单库检索结果并入全局列表，顺延编号并补上 kb_id。返回本库命中数。"""
    hits = 0
    for citation, block in zip(result.citations, result.blocks):
        if len(collected.citations) >= MAX_TOTAL:
            break
        index = len(collected.citations) + 1
        body = block.split("\n", 1)[1] if "\n" in block else block
        page = f" 第 {citation.page} 页" if citation.page else ""
        collected.citations.append(replace(citation, index=index))
        collected.blocks.append(
            f"[{index}] 《{citation.document_name}》{page}\n{body}"
        )
        hits += 1

    # 错题提醒不占编号；检索结果不带 kb_id，这里按来源库补上。
    existing = {item["wrong_answer_id"] for item in collected.reminders}
    for reminder in result.reminders:
        if len(collected.reminders) >= MAX_REMINDERS:
            break
        wrong_id = str(reminder.get("wrong_answer_id") or "")
        if not wrong_id or wrong_id in existing:
            continue
        existing.add(wrong_id)
        collected.reminders.append(
            {
                "wrong_answer_id": wrong_id,
                "question_id": reminder.get("question_id"),
                "stem": reminder.get("stem"),
                "wrong_count": reminder.get("wrong_count", 0),
                "last_wrong_at": reminder.get("last_wrong_at"),
                "chunk_id": reminder.get("chunk_id"),
                "kb_id": kb_id,
            }
        )
    return hits


def _explain(message: str) -> str:
    lowered = message.lower()
    if "401" in message or "unauthorized" in lowered or "api key" in lowered:
        return "模型鉴权失败（401）：请检查设置页的 API Key"
    if "timeout" in lowered or "timed out" in lowered:
        return "模型响应超时：请稍后重试"
    if "429" in message:
        return "模型额度不足或请求过快（429）：请稍后重试"
    return message[:400]
