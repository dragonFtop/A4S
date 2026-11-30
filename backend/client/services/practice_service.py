"""出题服务（spec §4.5 / T23）。

链路：定范围 → 取候选片段 → 薄弱点优先排序 → 分批请模型出题 → 三层校验
→ 去重 → 落库。LLM 慢且可能失败，所以 `start_generation` 只登记任务并起
后台线程，前端轮询 `get_job`；测试与计划工具用 `generate_now` 同步等待。

三条范围入口可叠加（取交集）：
- KB：必填，只从该库 `doc_kind='original'` 且 `status='ready'` 的资料取材；
- 资料：手动勾选的 document_ids；
- 近期：最近 N 天导入的资料。

资料不足（候选 chunk < MIN_CHUNKS）直接判失败，不编题；LLM 未配置也明确报错。
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import math
import random
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select

from shared.infrastructure.db.models import (
    ChunkORM,
    DocumentORM,
    KnowledgeBaseORM,
    QuestionORM,
    WrongAnswerChunkORM,
    WrongAnswerORM,
)
from shared.infrastructure.db.session import SessionLocal
from shared.infrastructure.llm.openai_compat import build_llm
from shared.repositories import questions as questions_repo
from shared.repositories import wrong_answers as wrong_answers_repo
import shared.services.practice_prompts as practice_prompts

logger = logging.getLogger(__name__)

MIN_COUNT = 1
MAX_COUNT = 30
DEFAULT_COUNT = 10
# 每次 LLM 生成 5 题，循环直到达到目标或资料耗尽。
BATCH_SIZE = 5
MIN_CHUNKS = 3

# 单批交给模型的片段数；候选池按 count*4 截断，最多 200 条。
CHUNKS_PER_BATCH = 8
CANDIDATE_FACTOR = 4
MAX_CANDIDATES = 200
# 薄弱点优先池占候选片段的比例。
PRIORITY_RATIO = 0.3
# 写入提示词的片段正文上限。
CHUNK_CONTENT_LIMIT = 1200

COVERAGE_THRESHOLD = 0.5
FAIL_RATIO_LIMIT = 0.3
LLM_TEMPERATURE = 0.4
LLM_TIMEOUT = 120
GENERATE_NOW_TIMEOUT = 300

VALID_TYPES = frozenset(practice_prompts.TYPE_ORDER)
MAX_JOBS = 100


class PracticeError(ValueError):
    """出题前置条件不满足（参数越界、资料不足、LLM 未配置）。"""


class PracticeNotFound(PracticeError):
    pass


# ---------- 任务表 ----------

_LOCK = threading.Lock()
# {job_id: {state, total, done, message, started_at, finished_at, kb_id, question_ids, error}}
GENERATION_JOB: dict[str, dict[str, Any]] = {}


def start_generation(payload: dict) -> dict:
    """校验参数与 KB，登记后台任务并立即返回 `{job_id, state}`。"""
    data = _normalize_payload(payload)

    job_id = str(uuid.uuid4())
    job: dict[str, Any] = {
        "state": "pending",
        "total": data["count"],
        "done": 0,
        "message": "排队中…",
        "started_at": _iso_now(),
        "finished_at": None,
        "kb_id": data["kb_id"],
        "question_ids": [],
        "error": None,
    }
    with _LOCK:
        GENERATION_JOB[job_id] = job
        _trim_jobs()
        state = job["state"]

    thread = threading.Thread(
        target=run_generation,
        args=(job_id, data),
        daemon=True,
        name=f"practice-gen-{job_id[:8]}",
    )
    thread.start()
    return {"job_id": job_id, "state": state}


def get_job(job_id: str) -> dict | None:
    with _LOCK:
        job = GENERATION_JOB.get(job_id)
        return dict(job) if job is not None else None


def generate_now(payload: dict) -> list[QuestionORM]:
    """同步出题：内部建 job 后等待线程完成（最多 300 秒），返回题目 ORM 列表。

    供测试与 T27 的重练/拆题复用；失败时抛 `PracticeError`，消息即给用户看的原因。
    """
    started = start_generation(payload)
    job_id = started["job_id"]
    deadline = time.monotonic() + GENERATE_NOW_TIMEOUT

    while True:
        job = get_job(job_id)
        if job is None:
            raise PracticeError("出题任务不存在或已过期")
        if job["state"] in ("done", "failed"):
            break
        if time.monotonic() >= deadline:
            raise PracticeError("出题超时，请稍后重试")
        time.sleep(0.1)

    if job["state"] == "failed":
        raise PracticeError(job.get("message") or job.get("error") or "出题失败")

    db = SessionLocal()
    try:
        rows = questions_repo.list_by_ids(db, list(job.get("question_ids") or []))
        db.expunge_all()
        return rows
    finally:
        db.close()


# ---------- 后台执行 ----------


def run_generation(job_id: str, payload: dict) -> None:
    """后台出题。独立 Session，不跨线程复用请求会话。"""
    if get_job(job_id) is None:
        return
    _update_job(job_id, state="running", message="正在出题…")

    db = SessionLocal()
    try:
        kb_id = payload["kb_id"]
        target = payload["count"]
        types = payload["types"]

        candidates = _candidate_chunks(db, payload)
        if len(candidates) < MIN_CHUNKS:
            _fail(job_id, "资料不足，无法出题")
            return

        weak = _weak_chunk_counts(db, kb_id)
        selected = _select_candidates(candidates, weak, target)
        llm = build_llm()

        produced = 0
        seen: set[str] = set()
        rows: list[QuestionORM] = []

        for group in _chunk_groups(selected, CHUNKS_PER_BATCH):
            if produced >= target:
                break
            batch_target = min(BATCH_SIZE, target - produced)
            items = _generate_batch(
                llm,
                group,
                types=types,
                count=batch_target,
                weak_hint=_weak_hint(group, weak),
            )
            for item in items:
                if produced >= target:
                    break
                key = _stem_key(item["stem"])
                if key in seen:
                    continue
                seen.add(key)

                chunk_ids = _source_chunk_ids(item["source_indexes"], group)
                duplicate = questions_repo.find_duplicate(db, kb_id, item["type"], chunk_ids)
                row = questions_repo.create_question(
                    db,
                    kb_id=kb_id,
                    qtype=item["type"],
                    stem=item["stem"],
                    options=item["options"],
                    answer=item["answer"],
                    explanation=item["explanation"],
                    source_chunk_ids=chunk_ids,
                    explanation_check=item["explanation_check"],
                    duplicate_of=duplicate.id if duplicate is not None else None,
                    generated_by="llm",
                    commit=False,
                )
                rows.append(row)
                produced += 1
                _update_job(
                    job_id,
                    done=produced,
                    message=f"已生成 {produced}/{target} 道…",
                )
            # 每批提交一次：后续批次的 find_duplicate 也能看到本批新题。
            db.commit()

        if produced == 0:
            _fail(job_id, "未能从资料中生成有效题目，请更换资料或稍后重试")
            return

        message = f"已生成 {produced} 道题"
        if produced < target:
            message = f"资料有限，已生成 {produced} 道（目标 {target} 道）"
        _update_job(
            job_id,
            state="done",
            total=target,
            done=produced,
            message=message,
            question_ids=[row.id for row in rows],
            error=None,
            finished_at=_iso_now(),
        )
        logger.info("出题完成：kb=%s，%s 道", kb_id, produced)
    except Exception as exc:  # noqa: BLE001 - 失败原因要能显示给用户
        db.rollback()
        message = _explain_error(str(exc) or exc.__class__.__name__)
        logger.exception("出题失败：%s", message)
        _fail(job_id, message)
    finally:
        db.close()


# ---------- 参数与候选资料 ----------


def _normalize_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise PracticeError("出题参数必须是对象")

    kb_id = str(payload.get("kb_id") or "").strip()
    if not kb_id:
        raise PracticeError("缺少知识库 ID")

    try:
        count = int(payload.get("count", DEFAULT_COUNT))
    except (TypeError, ValueError) as exc:
        raise PracticeError("题量必须是整数") from exc
    if not MIN_COUNT <= count <= MAX_COUNT:
        raise PracticeError(f"题量需在 {MIN_COUNT}~{MAX_COUNT} 道之间，当前为 {count}")

    types = _normalize_types_input(payload.get("types"))

    raw_docs = payload.get("document_ids") or []
    if not isinstance(raw_docs, (list, tuple)):
        raise PracticeError("document_ids 必须是数组")
    document_ids = [str(item).strip() for item in raw_docs if str(item).strip()]

    recent_days: int | None = None
    if payload.get("recent_days") is not None:
        try:
            value = int(payload.get("recent_days"))
        except (TypeError, ValueError) as exc:
            raise PracticeError("recent_days 必须是整数") from exc
        recent_days = value if value >= 1 else None

    db = SessionLocal()
    try:
        if db.get(KnowledgeBaseORM, kb_id) is None:
            raise PracticeError("知识库不存在或已删除")
    finally:
        db.close()

    return {
        "kb_id": kb_id,
        "count": count,
        "types": types,
        "document_ids": document_ids,
        "recent_days": recent_days,
    }


def _normalize_types_input(raw) -> list[str]:
    if raw is None or raw == []:
        return list(practice_prompts.TYPE_ORDER)
    if isinstance(raw, str):
        raw = [item for item in re.split(r"[,，\s]+", raw) if item]
    if not isinstance(raw, (list, tuple)):
        raise PracticeError("types 必须是数组")

    result: list[str] = []
    for item in raw:
        value = practice_prompts.canonical_type(item)
        if value not in VALID_TYPES:
            raise PracticeError(f"不支持的题型：{item}")
        if value not in result:
            result.append(value)
    return result or list(practice_prompts.TYPE_ORDER)


def _candidate_chunks(db, payload: dict) -> list[dict]:
    """只取 ready 且 original 的资料片段，按资料创建时间/片段顺序稳定排列。"""
    stmt = (
        select(ChunkORM, DocumentORM.source_name)
        .join(DocumentORM, ChunkORM.document_id == DocumentORM.id)
        .where(
            DocumentORM.kb_id == payload["kb_id"],
            DocumentORM.doc_kind == "original",
            DocumentORM.status == "ready",
            ChunkORM.content.is_not(None),
            ChunkORM.content != "",
        )
    )
    if payload["document_ids"]:
        stmt = stmt.where(DocumentORM.id.in_(payload["document_ids"]))
    if payload["recent_days"]:
        cutoff = _now_naive() - timedelta(days=int(payload["recent_days"]))
        stmt = stmt.where(DocumentORM.created_at >= cutoff)
    stmt = stmt.order_by(
        DocumentORM.created_at.asc(),
        DocumentORM.id.asc(),
        ChunkORM.chunk_index.asc(),
    )

    return [
        {
            "id": chunk.id,
            "content": chunk.content or "",
            "page": chunk.page,
            "chunk_index": chunk.chunk_index,
            "document_name": name or "",
        }
        for chunk, name in db.execute(stmt).all()
    ]


def _weak_chunk_counts(db, kb_id: str) -> dict[str, int]:
    """按错题的 wrong_count 聚合每个 chunk 的错误次数（只看未手动掌握的错题）。"""
    rows = db.execute(
        select(WrongAnswerChunkORM.chunk_id, func.sum(WrongAnswerORM.wrong_count))
        .join(
            WrongAnswerORM,
            WrongAnswerChunkORM.wrong_answer_id == WrongAnswerORM.id,
        )
        .where(
            WrongAnswerORM.kb_id == kb_id,
            WrongAnswerORM.manual_mastered == 0,
        )
        .group_by(WrongAnswerChunkORM.chunk_id)
    ).all()
    return {chunk_id: int(total or 0) for chunk_id, total in rows}


def _select_candidates(candidates: list[dict], weak: dict[str, int], count: int) -> list[dict]:
    """薄弱点优先：错误次数最高的前 30% 先入池，其余随机补齐后截断。"""
    limit = min(max(count * CANDIDATE_FACTOR, MIN_CHUNKS), MAX_CANDIDATES)
    candidate_ids = {chunk["id"] for chunk in candidates}
    relevant = {cid: value for cid, value in weak.items() if cid in candidate_ids}
    if not relevant:
        shuffled = list(candidates)
        random.shuffle(shuffled)
        return shuffled[:limit]

    ranked = sorted(
        candidates,
        key=lambda chunk: (
            -relevant.get(chunk["id"], 0),
            chunk["document_name"],
            chunk["id"],
            chunk["chunk_index"],
        ),
    )
    priority_size = max(1, math.ceil(len(ranked) * PRIORITY_RATIO))
    priority = ranked[:priority_size]
    rest = ranked[priority_size:]
    random.shuffle(rest)
    return (priority + rest)[:limit]


def _chunk_groups(chunks: list[dict], size: int) -> list[list[dict]]:
    return [chunks[index : index + size] for index in range(0, len(chunks), size)]


def _prompt_chunks(group: list[dict]) -> list[dict]:
    """提示词里的编号从 1 开始，正文截断到 CHUNK_CONTENT_LIMIT。"""
    return [
        {
            "index": index,
            "document_name": chunk["document_name"],
            "page": chunk["page"],
            "content": (chunk["content"] or "")[:CHUNK_CONTENT_LIMIT],
        }
        for index, chunk in enumerate(group, start=1)
    ]


def _weak_hint(group: list[dict], weak: dict[str, int]) -> str:
    hits = sum(1 for chunk in group if weak.get(chunk["id"], 0) > 0)
    if not hits:
        return ""
    return f"本次片段中有 {hits} 段对应你之前的错题，请优先围绕这些内容出题。"


def _source_chunk_ids(source_indexes: list[int], group: list[dict]) -> list[str]:
    ids: list[str] = []
    for index in source_indexes:
        chunk_id = group[index - 1]["id"]
        if chunk_id not in ids:
            ids.append(chunk_id)
    return ids


# ---------- 生成与三层校验 ----------


def _generate_batch(
    llm,
    group: list[dict],
    *,
    types: list[str],
    count: int,
    weak_hint: str,
) -> list[dict]:
    """生成一批题并做三层校验；不通过比例 >30% 时重生成一次。"""
    prompt_chunks = _prompt_chunks(group)
    messages = practice_prompts.build_generation_messages(
        prompt_chunks,
        types=types,
        count=count,
        weak_hint=weak_hint,
    )

    try:
        first = _attempt_batch(llm, messages, group)
    except ValueError:
        # 解析失败等同整批不通过，进入重生成。
        first = []

    results = first
    regenerated = False
    if _fail_ratio(first) > FAIL_RATIO_LIMIT:
        regenerated = True
        try:
            retry = _attempt_batch(llm, _retry_messages(messages), group)
        except ValueError:
            retry = []
        if retry:
            results = retry
        elif not first:
            return []

    usable: list[dict] = []
    for result in results:
        if not result["structural_ok"]:
            continue
        item = dict(result["item"])
        item["explanation_check"] = {
            "content_ok": bool(result["content_ok"]),
            "coverage": round(float(result["coverage"]), 3),
            "structural_ok": True,
            "source_indexes": list(item["source_indexes"]),
            "regenerated": regenerated,
        }
        usable.append(item)
    return usable


def _attempt_batch(
    llm,
    messages: list[dict],
    group: list[dict],
) -> list[dict]:
    raw = _chat_sync(llm, messages)
    items = practice_prompts.parse_generation_output(raw)

    results: list[dict] = []
    for item in items:
        normalized = _validate_structure(item, len(group))
        if normalized is None:
            results.append(
                {
                    "structural_ok": False,
                    "content_ok": False,
                    "coverage": 0.0,
                    "item": item,
                }
            )
            continue
        coverage = _content_coverage(normalized, group)
        results.append(
            {
                "structural_ok": True,
                "content_ok": coverage >= COVERAGE_THRESHOLD,
                "coverage": coverage,
                "item": normalized,
            }
        )
    return results


def _fail_ratio(results: list[dict]) -> float:
    if not results:
        return 1.0
    failed = sum(1 for result in results if not (result["structural_ok"] and result["content_ok"]))
    return failed / len(results)


def _validate_structure(item: dict, chunk_total: int) -> dict | None:
    """第一层：题型、选项数、答案格式、来源编号范围。不通过返回 None。"""
    qtype = item.get("type")
    if qtype not in VALID_TYPES:
        return None
    stem = str(item.get("stem") or "").strip()
    explanation = str(item.get("explanation") or "").strip()
    if not stem or not explanation:
        return None

    raw_options = list(item.get("options") or [])
    if qtype in ("single", "multiple"):
        if len(raw_options) != 4:
            return None
        if len({option.casefold() for option in raw_options}) != 4:
            return None
        options = raw_options
    else:
        # judge / short 不提供选项；模型多给了选项视为结构不合法。
        if raw_options:
            return None
        options = []

    answer = _normalize_answer(qtype, item.get("answer"))
    if not answer:
        return None

    indexes = list(item.get("source_indexes") or [])
    if not indexes:
        return None
    if any(index < 1 or index > chunk_total for index in indexes):
        return None

    return {
        "type": qtype,
        "stem": stem,
        "options": options,
        "answer": answer,
        "explanation": explanation,
        "source_indexes": indexes,
    }


_TRUE_TOKENS = {"对", "正确", "是", "真", "true", "t", "yes", "y", "√", "✓", "1"}
_FALSE_TOKENS = {"错", "错误", "否", "假", "false", "f", "no", "n", "×", "✕", "x", "0"}
_LETTERS = re.compile(r"[A-D]")


def _normalize_answer(qtype: str, raw) -> str:
    text = str(raw or "").strip()
    if qtype == "single":
        letters = sorted(set(_LETTERS.findall(text.upper())))
        return letters[0] if len(letters) == 1 else ""
    if qtype == "multiple":
        letters = sorted(set(_LETTERS.findall(text.upper())))
        return "".join(letters) if 2 <= len(letters) <= 4 else ""
    if qtype == "judge":
        token = re.sub(r"\s+", "", text).casefold()
        if token in _TRUE_TOKENS:
            return "对"
        if token in _FALSE_TOKENS:
            return "错"
        return ""
    if qtype == "short":
        return text if len(text) >= 1 else ""
    return ""


_ZH_RUN = re.compile(r"[\u4e00-\u9fff]+")
_EN_WORD = re.compile(r"[a-z]{2,}")

_ZH_STOPWORDS = {
    "我们", "你们", "他们", "它们", "这个", "那个", "这些", "那些", "这种", "那种",
    "一个", "一种", "一些", "自己", "可以", "可能", "能够", "应该", "必须", "需要",
    "因为", "所以", "因此", "但是", "然而", "而且", "并且", "以及", "或者", "如果",
    "那么", "虽然", "通过", "对于", "关于", "由于", "根据", "按照", "上述", "以下",
    "如下", "例如", "比如", "其中", "之间", "之后", "之前", "同时", "另外", "主要",
    "一般", "通常", "进行", "具有", "没有", "不是", "就是", "还是", "只是", "也是",
    "资料", "材料", "片段", "题干", "选项", "解析", "答案",
}
_EN_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "of", "to",
    "in", "on", "at", "by", "for", "with", "and", "or", "but", "if", "then", "that",
    "this", "these", "those", "it", "its", "as", "from", "into", "than", "so", "such",
    "can", "could", "should", "would", "may", "might", "must", "will", "not", "no",
    "we", "you", "they", "he", "she", "i", "do", "does", "did", "has", "have", "had",
}


def _keyword_grams(text: str) -> set[str]:
    """中文按 2 字滑窗、英文按词，去掉停用词后返回关键词集合。"""
    grams: set[str] = set()
    lowered = (text or "").casefold()
    for run in _ZH_RUN.findall(lowered):
        for index in range(len(run) - 1):
            gram = run[index : index + 2]
            if gram not in _ZH_STOPWORDS:
                grams.add(gram)
    for word in _EN_WORD.findall(lowered):
        if word not in _EN_STOPWORDS:
            grams.add(word)
    return grams


def _content_coverage(item: dict, group: list[dict]) -> float:
    """第二层：被引片段对 题干+解析 的关键词覆盖率。"""
    target = _keyword_grams(f"{item['stem']}\n{item['explanation']}")
    if not target:
        return 1.0
    source = _keyword_grams(
        "\n".join(group[index - 1]["content"] for index in item["source_indexes"])
    )
    return len(target & source) / len(target)


def _stem_key(stem: str) -> str:
    """题干归一（去空白/标点、小写）后哈希，用于批次内去重。"""
    normalized = re.sub(r"[\W_]+", "", (stem or "").casefold())
    return hashlib.md5(normalized.encode("utf-8")).hexdigest()


def _retry_messages(messages: list[dict]) -> list[dict]:
    retry = [dict(message) for message in messages]
    retry.append(
        {
            "role": "user",
            "content": (
                "上一次输出没有通过校验。请重新输出严格 JSON 数组："
                "不要代码块标记、不要解释性文字；每题 source_indexes 必须是真实片段编号，"
                "解析必须引用片段里的原文事实。"
            ),
        }
    )
    return retry


def _chat_sync(llm, messages: list[dict]) -> str:
    """同步调用异步 chat；当前线程已有事件循环时放到子线程执行。"""

    async def _run() -> str:
        result = llm.chat(messages, temperature=LLM_TEMPERATURE)
        if inspect.isawaitable(result):
            result = await asyncio.wait_for(result, timeout=LLM_TIMEOUT)
        return str(result or "")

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

    thread = threading.Thread(target=_worker, daemon=True, name="practice-gen-llm")
    thread.start()
    thread.join(LLM_TIMEOUT + 5)
    if thread.is_alive():
        raise TimeoutError("模型响应超时")
    error = box.get("error")
    if isinstance(error, BaseException):
        raise error
    return str(box.get("result") or "")


# ---------- 重练 ----------


def session_questions_for_retry(db, wrong_ids: list[str]) -> list[dict]:
    """按错题 id 还原题目字典；原题仍在时优先用原题，否则用快照。"""
    result: list[dict] = []
    for wrong_id in wrong_ids or []:
        wrong = wrong_answers_repo.get_wrong(db, wrong_id)
        if wrong is None:
            continue
        original = (
            questions_repo.get_question(db, wrong.question_id)
            if wrong.question_id
            else None
        )
        if original is not None:
            result.append(
                {
                    "id": original.id,
                    "type": original.type,
                    "stem": original.stem,
                    "options": list(original.options or []),
                    "answer": original.answer,
                    "explanation": original.explanation,
                    "source_chunk_ids": list(original.source_chunk_ids or []),
                }
            )
        else:
            result.append(wrong_answers_repo.snapshot_to_question_dict(wrong))
    return result


# ---------- 内部工具 ----------


def _now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _update_job(job_id: str, **fields: Any) -> None:
    with _LOCK:
        job = GENERATION_JOB.get(job_id)
        if job is not None:
            job.update(fields)


def _fail(job_id: str, message: str) -> None:
    detail = message[:500]
    _update_job(
        job_id,
        state="failed",
        message=message,
        error=detail,
        finished_at=_iso_now(),
    )


def _trim_jobs() -> None:
    if len(GENERATION_JOB) <= MAX_JOBS:
        return
    for key in list(GENERATION_JOB)[: len(GENERATION_JOB) - MAX_JOBS]:
        GENERATION_JOB.pop(key, None)


def _explain_error(message: str) -> str:
    text = message or "出题失败"
    lowered = text.lower()
    if "llm_api_key" in lowered or "尚未配置" in text or "api key" in lowered or "apikey" in lowered:
        return "尚未配置大模型 API Key，请先在设置页填写"
    if "401" in text or "unauthorized" in lowered:
        return "模型鉴权失败（401）：请检查设置页的 API Key"
    if "timeout" in lowered or "timed out" in lowered:
        return "模型响应超时：可减少题量后重试"
    if "429" in text:
        return "模型额度不足或请求过快（429）：请稍后重试"
    return text[:500]
