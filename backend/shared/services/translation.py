"""英文资料入库前的中文翻译。

只对「英文占比明显更高」的页面调用模型翻译；译文在前、英文原文在后，
检索能命中中文，回看时仍可对照原句。翻译失败只记 warning，退回原文，
不影响资料正常入库。
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading

from shared.config import settings
from shared.infrastructure.llm.openai_compat import build_llm

logger = logging.getLogger(__name__)

# 单次翻译请求的字符上限：太大容易超时、也更容易漏译。
_MAX_CHARS_PER_CALL = 2400
_TRANSLATE_TIMEOUT = 180
# 英文占比判断：字母足够多，且中文字数明显少于字母数。
_MIN_LETTERS = 200
_CJK_RATIO = 0.6

_LETTER_RE = re.compile(r"[A-Za-z]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_PROMPT = (
    "你是专业学术翻译。请把下面这段英文课件或教材内容译成简体中文。\n"
    "要求：\n"
    "1. 保留原有的 Markdown 结构（标题、列表、表格、代码块）；\n"
    "2. 公式、变量名、代码、专有名词保留原样，LaTeX 不要改动；\n"
    "3. 只输出译文，不要解释，不要补充原文没有的内容；\n"
    "4. 若内容本身已是中文，原样输出。"
)


def looks_english(text: str) -> bool:
    """字母占绝对多数才当作英文；中文页面和公式为主的内容不动。"""
    sample = text[:20000]
    letters = len(_LETTER_RE.findall(sample))
    if letters < _MIN_LETTERS:
        return False
    cjk = len(_CJK_RE.findall(sample))
    return cjk < letters * _CJK_RATIO


def _split_batches(text: str) -> list[str]:
    """按空行聚合成不超过上限的批次，避免把一句话截断。"""
    paragraphs = [part for part in re.split(r"\n{2,}", text) if part.strip()]
    batches: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > _MAX_CHARS_PER_CALL:
            if current:
                batches.append(current)
                current = ""
            for start in range(0, len(paragraph), _MAX_CHARS_PER_CALL):
                batches.append(paragraph[start : start + _MAX_CHARS_PER_CALL])
            continue
        if current and len(current) + len(paragraph) + 2 > _MAX_CHARS_PER_CALL:
            batches.append(current)
            current = paragraph
        else:
            current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        batches.append(current)
    return batches


def _chat_sync(messages: list[dict]) -> str:
    """同步线程里调用异步 LLM；已有事件循环时放到子线程。"""
    llm = build_llm()

    async def _run() -> str:
        return await asyncio.wait_for(llm.chat(messages), timeout=_TRANSLATE_TIMEOUT)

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

    thread = threading.Thread(target=_worker, daemon=True, name="translate-llm")
    thread.start()
    thread.join(_TRANSLATE_TIMEOUT + 5)
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return str(box.get("result") or "")


def _translate_batch(text: str) -> str:
    reply = _chat_sync(
        [
            {"role": "system", "content": _PROMPT},
            {"role": "user", "content": text},
        ]
    ).strip()
    if not reply or not _CJK_RE.search(reply):
        return ""
    if reply == text.strip():
        return ""
    return reply


def _translate_page(page_text: str) -> str:
    """整页翻译；某批失败时保留该批英文，其余仍用译文。"""
    translated: list[str] = []
    for batch in _split_batches(page_text):
        try:
            result = _translate_batch(batch)
        except Exception as exc:  # noqa: BLE001 - 翻译失败不阻断入库
            logger.warning("英文翻译失败，保留原文：%s", exc)
            result = ""
        translated.append(result or batch)
    return "\n\n".join(translated)


def translate_pages(
    pages: list[tuple[int, str]], *, source_name: str = ""
) -> tuple[list[tuple[int, str]], bool]:
    """逐页翻译英文内容，返回（新页列表, 是否有页面被翻译）。"""
    if not pages:
        return pages, False
    if not settings.llm_configured:
        logger.info("未配置对话模型，跳过英文翻译：%s", source_name)
        return pages, False

    output: list[tuple[int, str]] = []
    translated_any = False
    for page_no, text in pages:
        if not looks_english(text):
            output.append((page_no, text))
            continue
        zh = _translate_page(text)
        if not zh.strip():
            output.append((page_no, text))
            continue
        # 译文与原句一一对照，避免读者失去原始表述。
        output.append((page_no, f"{zh.strip()}\n\n【英文原文】\n{text.strip()}"))
        translated_any = True

    if translated_any:
        logger.info("已完成英文翻译：%s（%s 页）", source_name, len(pages))
    return output, translated_any


def is_available() -> bool:
    """翻译依赖对话模型；没有配置时调用方可以提前提示。"""
    return bool(settings.llm_configured)
