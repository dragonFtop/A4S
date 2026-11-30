"""解析后的轻量清洗：页眉、页脚、孤立页码、目录页。

只做「有明确统计依据」的删除，宁可少删也不误伤正文：

- 页眉页脚：同一行文本出现在 ≥30% 的页，且位于该页上下 10% 的行区域；
- 孤立页码：整行只有阿拉伯数字/罗马数字（可带短横线），且很短；
- 目录页：非空行 ≥5 且含点线（``……`` / ``...``）的行占比 ≥20%，整页丢弃；
- 多栏读序：没有 MinerU 的 block 顺序信息时不做任何重排（no-op）。

全部是纯函数，不读写数据库，便于单测。
"""

from __future__ import annotations

import math
import re

# 页眉页脚命中的最低出现页数：至少两页才算「重复」，单页文档不会被误删。
_MIN_REPEAT_PAGES = 2
# 页眉页脚通常很短；限制长度，避免把重复的正文首行当成页眉。
_MAX_HEADER_CHARS = 100
# 页码行允许的最大长度（含短横线与空白）。
_MAX_PAGE_NUMBER_CHARS = 12

_ARABIC_PAGE = re.compile(r"^[\s\-—–]*\d{1,4}[\s\-—–]*$")
_ROMAN_PAGE = re.compile(r"^[\s\-—–]*[ivxlcdm]{1,7}[\s\-—–]*$", re.IGNORECASE)
_DOT_LEADER = re.compile(r"(?:\.{3,}|…{2,}|·{3,}|．{3,})")
_WHITESPACE = re.compile(r"\s+")


def _normalize(line: str) -> str:
    return _WHITESPACE.sub(" ", line.strip())


def _is_page_number(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > _MAX_PAGE_NUMBER_CHARS:
        return False
    return bool(_ARABIC_PAGE.match(stripped) or _ROMAN_PAGE.match(stripped))


def _is_toc_page(lines: list[str]) -> bool:
    content = [line for line in lines if line.strip()]
    if len(content) < 5:
        return False
    dotted = sum(1 for line in content if _DOT_LEADER.search(line))
    return dotted / len(content) >= 0.2


def _zone_lines(lines: list[str]) -> set[int]:
    """返回位于页面上下 10% 区域的行下标。单行页面不参与页眉统计。"""
    if len(lines) <= 1:
        return set()
    size = max(1, int(len(lines) * 0.1))
    return set(range(size)) | set(range(len(lines) - size, len(lines)))


def _repeated_edge_lines(pages: list[list[str]]) -> set[str]:
    """统计在 ≥30% 页面的上下 10% 区域重复出现的行（返回归一化文本）。"""
    if len(pages) < 2:
        return set()

    threshold = max(_MIN_REPEAT_PAGES, math.ceil(len(pages) * 0.3))
    counts: dict[str, int] = {}
    for lines in pages:
        seen: set[str] = set()
        for index in _zone_lines(lines):
            normalized = _normalize(lines[index])
            if not normalized or len(normalized) > _MAX_HEADER_CHARS:
                continue
            seen.add(normalized)
        for normalized in seen:
            counts[normalized] = counts.get(normalized, 0) + 1

    return {text for text, count in counts.items() if count >= threshold}


def clean_pages(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """清洗逐页文本，返回仍非空的页。页码保持不变。"""
    if not pages:
        return []

    raw_pages = [text.splitlines() for _, text in pages]
    repeated = _repeated_edge_lines(raw_pages)

    cleaned: list[tuple[int, str]] = []
    for (page_no, _), lines in zip(pages, raw_pages):
        if _is_toc_page(lines):
            continue  # 目录页整页丢弃

        kept: list[str] = []
        for index, line in enumerate(lines):
            if _is_page_number(line):
                continue
            if index in _zone_lines(lines) and _normalize(line) in repeated:
                continue
            kept.append(line.rstrip())

        text = "\n".join(kept).strip()
        if text:
            cleaned.append((page_no, text))
    return cleaned


def clean_text(text: str) -> str:
    """清洗单段文本（粘贴内容等没有分页信息时使用）。

    删除孤立页码行、压缩连续空行；不做页眉页脚统计（单页无从比较）。
    """
    if not text:
        return ""

    kept: list[str] = []
    for line in text.splitlines():
        if _is_page_number(line):
            continue
        stripped = line.rstrip()
        if not stripped and kept and not kept[-1]:
            continue
        kept.append(stripped)
    return "\n".join(kept).strip()
