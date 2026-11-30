"""电子笔记业务（kb 化）。

三条不能省的规则
----------------
1. **两阶段**：AI 生成的是 `draft`，人工点「确认定稿」才变 `confirmed`。
   定稿后任何内容改动都会退回 `draft`——否则"定稿"就成了没有意义的标签。
2. **可溯源**：正文里的 `[[chunk:id]]` 必须能在 `note_source` 找到对应片段。
   模型编出来的 id 一律剔除（宁可少一个角标，也不能给假出处）。
3. **AI 补写要留痕**：没有来源的段落打上 `<!--ai-->`，前端据此高亮并汇总条数，
   让人一眼看出哪几句是模型的推断而不是片段原文。

v1 的取材范围只有一种：指定知识库内的若干片段（chunk_ids）。
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared.domain.models.entities import (
    Note,
    NoteSource,
    NoteSourceType,
    NoteStatus,
    NoteTemplate,
)
from shared.infrastructure.db.models import ChunkORM, DocumentORM, KnowledgeBaseORM
from shared.infrastructure.db.session import SessionLocal
from shared.infrastructure.llm.openai_compat import build_llm
from shared.repositories.notes import SqlAlchemyNoteRepository
import shared.services.note_prompts as note_prompts

logger = logging.getLogger(__name__)

MAX_CONTEXT_CHARS = 14_000
MAX_MATERIAL_CHUNKS = 50
SNIPPET_CHARS = 240
MARKDOWN_LIMIT = 200_000
# 粘贴 / 上传资料的正文上限，与资料入库的粘贴上限一致。
SOURCE_MAX_CHARS = 100_000

_MARK = re.compile(r"\[\[chunk:([A-Za-z0-9\-]+)\]\]")


class NoteError(ValueError):
    """笔记操作的前置条件不满足（范围为空、片段不属该 KB 等）。"""


class NoteNotFound(NoteError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------- CRUD ----------


def create(
    db: Session,
    *,
    kb_id: str,
    title: str = "",
    markdown: str = "",
    template: NoteTemplate | None = None,
    source_type: NoteSourceType = NoteSourceType.MANUAL,
    ai_model: str | None = None,
    sources: list[NoteSource] | None = None,
    initial_status: NoteStatus = NoteStatus.DRAFT,
) -> Note:
    if not kb_id:
        raise NoteError("必须指定知识库")
    if len(markdown) > MARKDOWN_LIMIT:
        raise NoteError(f"正文超出 {MARKDOWN_LIMIT} 字符上限")

    resolved, derived = _resolve_cites(db, markdown, kb_id) if markdown else (markdown, [])
    now = _now()
    note = Note(
        id=str(uuid.uuid4()),
        kb_id=kb_id,
        title=(title or "未命名笔记").strip()[:200],
        markdown=resolved,
        status=initial_status,
        source_type=source_type,
        template=template,
        ai_model=ai_model,
        sources=sources if sources is not None else derived,
        created_at=now,
        updated_at=now,
    )
    return SqlAlchemyNoteRepository(db).create_note(note)


def get(db: Session, note_id: str, kb_id: str | None = None) -> Note:
    note = SqlAlchemyNoteRepository(db).get_note(note_id, kb_id)
    if note is None:
        raise NoteNotFound("笔记不存在或已删除")
    return note


def list_notes(
    db: Session,
    *,
    kb_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[Note]:
    return SqlAlchemyNoteRepository(db).list_notes(kb_id=kb_id, status=status, limit=limit)


def update(
    db: Session,
    note_id: str,
    *,
    kb_id: str | None = None,
    title: str | None = None,
    markdown: str | None = None,
    template: NoteTemplate | None = None,
) -> Note:
    repo = SqlAlchemyNoteRepository(db)
    note = repo.get_note(note_id, kb_id)
    if note is None:
        raise NoteNotFound("笔记不存在或已删除")

    content_changed = False
    if title is not None and title.strip() != note.title:
        note.title = title.strip()[:200] or note.title
        content_changed = True
    if markdown is not None and markdown != note.markdown:
        if len(markdown) > MARKDOWN_LIMIT:
            raise NoteError(f"正文超出 {MARKDOWN_LIMIT} 字符上限")
        # 正文一改，角标与来源表就可能对不上：以正文为准重算
        note.markdown, note.sources = _resolve_cites(db, markdown, note.kb_id)
        content_changed = True
    if template is not None:
        note.template = template

    if content_changed:
        note.updated_at = _now()
        # 定稿后一改就不再是"确认过的内容"，必须重新确认
        if note.status is NoteStatus.CONFIRMED:
            note.status = NoteStatus.DRAFT
            note.confirmed_at = None
    repo.update_note(note)
    return repo.get_note(note.id, note.kb_id) or note


def confirm(db: Session, note_id: str, kb_id: str | None = None) -> Note:
    repo = SqlAlchemyNoteRepository(db)
    note = repo.get_note(note_id, kb_id)
    if note is None:
        raise NoteNotFound("笔记不存在或已删除")
    if not note.markdown.strip():
        raise NoteError("空白笔记没有可确认的内容")
    confirmed = repo.confirm_note(note_id, note.kb_id)
    if confirmed is None:
        raise NoteNotFound("笔记不存在或已删除")
    return confirmed


def delete(db: Session, note_id: str, kb_id: str | None = None) -> None:
    """删笔记不动来源片段——来源是只读引用，不是子资源。"""
    if not SqlAlchemyNoteRepository(db).delete_note(note_id, kb_id):
        raise NoteNotFound("笔记不存在或已删除")


# ---------- 校验辅助 ----------


def _resolve_cites(db: Session, markdown: str, kb_id: str) -> tuple[str, list[NoteSource]]:
    """把正文里的 `[[chunk:id]]` 对齐到该 KB 内的真实片段。

    存在的补进来源表，不存在的从正文剔除——免得留下点了没反应的死角标，
    也保证 note_source 与正文双向一致。
    """
    ids: list[str] = []
    for match in _MARK.finditer(markdown):
        chunk_id = match.group(1)
        if chunk_id not in ids:
            ids.append(chunk_id)
    if not ids:
        return markdown, []

    rows = db.execute(
        select(ChunkORM).where(ChunkORM.id.in_(ids), ChunkORM.kb_id == kb_id)
    ).scalars()
    found = {row.id: row for row in rows}

    dropped = {chunk_id for chunk_id in ids if chunk_id not in found}
    if dropped:
        markdown = _MARK.sub(
            lambda m: "" if m.group(1) in dropped else m.group(0), markdown
        )

    sources = [
        NoteSource(
            chunk_id=chunk_id,
            document_id=found[chunk_id].document_id,
            snippet=(found[chunk_id].content or "").strip()[:SNIPPET_CHARS],
        )
        for chunk_id in ids
        if chunk_id in found
    ]
    return markdown, sources


# ---------- 起草任务 ----------

_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_JOB_KEEP = 20  # 只留最近的任务，避免进程内字典无限长


def start_draft(
    db: Session,
    *,
    kb_id: str,
    chunk_ids: list[str],
    template: NoteTemplate | None = None,
    instruction: str = "",
) -> dict[str, Any]:
    """校验片段归属并登记任务，返回公开快照。真正的生成在 `run_draft`。"""
    from shared.config import settings

    if not settings.llm_configured:
        raise NoteError("尚未配置大模型 API Key，请先在设置页填写")
    if not kb_id:
        raise NoteError("必须指定知识库")
    if not chunk_ids:
        raise NoteError("请先选择要整理的片段")

    unique_ids = list(dict.fromkeys(chunk_ids))[:MAX_MATERIAL_CHUNKS]
    materials, allowed = _collect_materials(db, kb_id=kb_id, chunk_ids=unique_ids)

    job_id = str(uuid.uuid4())
    job = {
        "id": job_id,
        "state": "running",
        "note_id": None,
        "message": "正在依据所选片段起草…",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
        # 以下为内部载荷，不进接口快照
        "_kb_id": kb_id,
        "_template": template,
        "_instruction": instruction,
        "_materials": materials,
        "_allowed": allowed,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _trim_jobs()
    return _public(job)


def job_snapshot(job_id: str) -> dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            raise NoteNotFound("起草任务不存在或已过期")
        return _public(job)


def _trim_jobs() -> None:
    if len(_JOBS) <= _JOB_KEEP:
        return
    for key in list(_JOBS)[: len(_JOBS) - _JOB_KEEP]:
        _JOBS.pop(key, None)


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in job.items() if not key.startswith("_")}


async def run_draft(job_id: str) -> None:
    """后台执行起草。自己开 Session；LLM 是异步的，所以整条链路 async。"""
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        payload = dict(job)

    db = SessionLocal()
    try:
        from shared.config import settings

        llm = build_llm()
        messages = note_prompts.build_messages(
            payload["_template"],
            payload["_materials"],
            instruction=payload["_instruction"],
        )
        raw = await llm.chat(messages, temperature=0.3)
        markdown = _assemble(raw, payload["_allowed"])

        note = create(
            db,
            kb_id=payload["_kb_id"],
            title=markdown_title(markdown) or "未命名笔记",
            markdown=markdown,
            template=payload["_template"],
            source_type=NoteSourceType.DOCUMENT,
            ai_model=settings.llm_model,
        )

        with _LOCK:
            job.update(
                state="done",
                note_id=note.id,
                message="草稿已生成，请核对后确认定稿",
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
        logger.info("笔记起草完成：%s", note.id)
    except Exception as exc:  # noqa: BLE001 - 失败原因要能显示给用户
        message = str(exc) or exc.__class__.__name__
        logger.exception("笔记起草失败")
        with _LOCK:
            job.update(
                state="failed",
                message=_explain(message),
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
    finally:
        db.close()


# ---------- 粘贴 / 上传资料起草 ----------


def start_source_draft(
    db: Session,
    *,
    kb_id: str,
    title: str,
    text: str,
    instruction: str = "",
    template: NoteTemplate | None = None,
    source_type: str = "paste",
    source_name: str = "",
) -> dict[str, Any]:
    """校验资料并登记任务，随后起 daemon 线程整理起草。

    与 `start_draft` 的区别：没有片段可选，素材就是用户粘贴/上传的原文；
    因此不产生来源角标，只要求模型忠实于资料。
    """
    from shared.config import settings

    if not settings.llm_configured:
        raise NoteError("尚未配置大模型 API Key，请先在设置页填写")
    if not kb_id:
        raise NoteError("必须指定知识库")
    if db.get(KnowledgeBaseORM, kb_id) is None:
        raise NoteError("知识库不存在")

    body = (text or "").strip()
    if not body:
        raise NoteError("资料正文为空")
    if len(body) > SOURCE_MAX_CHARS:
        raise NoteError(
            f"正文超过 {SOURCE_MAX_CHARS:,} 字符上限（当前 {len(body):,}）"
        )
    if source_type not in (NoteSourceType.PASTE.value, NoteSourceType.UPLOAD.value):
        raise NoteError("资料类型只允许 paste / upload")

    job_id = str(uuid.uuid4())
    job = {
        "id": job_id,
        "state": "running",
        "note_id": None,
        "message": "正在整理资料并起草笔记…",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
        # 以下为内部载荷，不进接口快照
        "_kb_id": kb_id,
        "_title": (title or "").strip()[:200],
        "_text": body,
        "_instruction": instruction,
        "_template": template,
        "_source_type": source_type,
        "_source_name": (source_name or "").strip()[:255],
    }
    with _LOCK:
        _JOBS[job_id] = job
        _trim_jobs()

    threading.Thread(
        target=_run_source_draft,
        args=(job_id,),
        daemon=True,
        name=f"note-source-{job_id[:8]}",
    ).start()
    return _public(job)


def _run_source_draft(job_id: str) -> None:
    """后台线程入口。LLM 是异步的，这里单独开一个事件循环。"""
    try:
        asyncio.run(_source_draft_async(job_id))
    except Exception as exc:  # noqa: BLE001 - 线程最外层兜底
        message = str(exc) or exc.__class__.__name__
        logger.exception("资料起草线程异常")
        _finish_job(job_id, state="failed", message=_explain(message))


async def _source_draft_async(job_id: str) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        payload = dict(job)

    db = SessionLocal()
    try:
        from shared.config import settings

        llm = build_llm()
        messages = note_prompts.build_source_draft_messages(
            payload["_title"], payload["_text"], instruction=payload["_instruction"]
        )
        raw = await llm.chat(messages, temperature=0.3)
        markdown = _strip_outer_fence(raw)
        if not markdown.strip():
            raise NoteError("模型没有返回有效内容")

        title = (
            payload["_title"]
            or markdown_title(markdown)
            or payload["_source_name"]
            or "未命名笔记"
        )
        note = create(
            db,
            kb_id=payload["_kb_id"],
            title=title,
            markdown=markdown,
            template=payload["_template"],
            source_type=NoteSourceType(payload["_source_type"]),
            ai_model=settings.llm_model,
            sources=[],
        )
        _finish_job(
            job_id,
            state="done",
            note_id=note.id,
            message="草稿已生成，请核对后确认定稿",
        )
        logger.info("资料笔记起草完成：%s", note.id)
    except Exception as exc:  # noqa: BLE001 - 失败原因要能显示给用户
        message = str(exc) or exc.__class__.__name__
        logger.exception("资料笔记起草失败")
        db.rollback()
        _finish_job(job_id, state="failed", message=_explain(message))
    finally:
        db.close()


def _finish_job(job_id: str, **changes: Any) -> None:
    with _LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job.update(**changes, finished_at=datetime.now(timezone.utc).isoformat())


def _strip_outer_fence(raw: str) -> str:
    """模型偶尔会把整篇包进代码围栏，落库前剥掉。"""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*\n", "", text)
    text = re.sub(r"\n```\s*$", "", text)
    text = text.strip()
    return f"{text}\n" if text else ""


def _explain(message: str) -> str:
    lowered = message.lower()
    if "401" in message or "unauthorized" in lowered or "api key" in lowered:
        return "模型鉴权失败（401）：请检查设置页的 API Key"
    if "timeout" in lowered or "timed out" in lowered:
        return "模型响应超时：可将片段拆小后重试"
    if "429" in message:
        return "模型额度不足或请求过快（429）：请稍后重试"
    return message[:400]


# ---------- 片段拼装 ----------


def _collect_materials(
    db: Session, *, kb_id: str, chunk_ids: list[str]
) -> tuple[str, dict[str, dict]]:
    """取指定 KB 内的片段，返回拼好的上下文与"允许出现的 chunk_id"白名单。

    任何一个片段不属于该 KB 或已删除，都直接报错——悄悄少给几段，
    模型会当成资料就这些，笔记缺内容比报错更难发现。
    """
    rows = db.execute(
        select(ChunkORM, DocumentORM.source_name)
        .join(DocumentORM, DocumentORM.id == ChunkORM.document_id)
        .where(ChunkORM.id.in_(chunk_ids), ChunkORM.kb_id == kb_id)
    ).all()
    found = {chunk.id: (chunk, name) for chunk, name in rows}

    missing = [chunk_id for chunk_id in chunk_ids if chunk_id not in found]
    if missing:
        raise NoteError(f"有 {len(missing)} 个片段不属于该知识库或已被删除")

    blocks: list[str] = []
    allowed: dict[str, dict] = {}
    used = 0
    for chunk_id in chunk_ids:
        chunk, document_name = found[chunk_id]
        block = (chunk.content or "").strip()
        if not block:
            continue
        if used + len(block) > MAX_CONTEXT_CHARS:
            break
        used += len(block)
        allowed[chunk_id] = {
            "document_id": chunk.document_id,
            "snippet": block[:SNIPPET_CHARS],
        }
        page = f" 第 {chunk.page} 页" if chunk.page else ""
        blocks.append(f"[chunk:{chunk.id}] 《{document_name or '资料'}》{page}\n{block}")

    if not allowed:
        raise NoteError("所选片段没有可用正文，请重新选择")

    return "\n\n---\n\n".join(blocks), allowed


# ---------- 输出清洗 ----------


def _assemble(raw: str, allowed: dict[str, dict]) -> str:
    """剔除编造的来源角标，并把没有来源的内容块标记为 AI 补写。"""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:markdown|md)?\s*\n", "", text)
    text = re.sub(r"\n```\s*$", "", text)

    def _drop(match: re.Match[str]) -> str:
        return match.group(0) if match.group(1) in allowed else ""

    text = _MARK.sub(_drop, text)
    return _mark_ai_blocks(text)


def _mark_ai_blocks(markdown: str) -> str:
    """按块扫描：没有来源且没被模型标过的内容块，补上 AI 补写标记。"""
    out: list[str] = []
    block: list[str] = []
    in_fence = False

    def flush() -> None:
        if not block:
            return
        chunk = "\n".join(block)
        stripped = chunk.strip()
        # 纯代码块不做标记：代码的出处由它上面的要点承担，否则代码笔记会满篇"AI 补写"
        if (
            stripped
            and not stripped.startswith("#")
            and not stripped.startswith("```")
            and "[[" not in chunk
            and note_prompts.AI_MARK not in chunk
            and not re.fullmatch(r"[-|:\s]+", stripped)
        ):
            chunk = chunk.rstrip() + " " + note_prompts.AI_MARK
        out.append(chunk)
        block.clear()

    for line in markdown.split("\n"):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            block.append(line)
            continue
        if not in_fence and not line.strip():
            flush()
            out.append(line)
            continue
        block.append(line)
    flush()

    return "\n".join(out).strip() + "\n"


def markdown_title(markdown: str) -> str:
    for line in markdown.split("\n"):
        if line.startswith("# "):
            return line[2:].strip()[:200]
    return ""
