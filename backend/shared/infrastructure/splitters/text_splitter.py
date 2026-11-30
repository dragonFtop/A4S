"""结构优先的中文文本切分。

策略（PRD_v2 §3.4）：

1. 结构优先：markdown 标题切 section 并维护 ``heading_path``；``` 代码块、
   连续 ``|`` 表格行各自独立成块，不参与正文贪心；
2. 正文贪心：350~450 字符为目标，硬上限 500；累积到 350 后遇句末即断；
   相邻块优先取前块末尾完整句 80~120 字符作为重叠，窗口内无句末时退化为
   100 字符重叠；<100 的碎片向前合并；
3. 表格原子上限 800、代码块 600，超长按行分片；
4. 每个块记录 ``char_start/char_end`` 绝对偏移，``full_text[start:end]`` 必须
   等于块文本（只允许两端 strip），保证全文可复原。

嵌入文本 = ``heading_path + "\\n" + content``，由 ``embedding_text`` 生成，
不写回 content，避免污染偏移与去重。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from shared.infrastructure.parsers.base import ParsedDocument

# 正文字符数约束
TARGET_MIN = 350
TARGET_MAX = 450
HARD_MAX = 500
MIN_CHUNK = 100
# 重叠取前块末尾完整句
OVERLAP_MIN = 80
OVERLAP_MAX = 120
# 句长跨度过大、窗口内没有句末时的字符重叠量
OVERLAP_FALLBACK = 100
# 特殊块原子上限
TABLE_MAX = 800
CODE_MAX = 600

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_SENTENCE_END = re.compile(r"[。！？；\n]")
# 超长句在硬切前尝试回退到这些标点
_SOFT_BREAKS = "。！？；，、：,.;:"


@dataclass(slots=True)
class ChunkSlice:
    text: str
    page: int | None = None
    order: int = 0
    char_start: int = 0
    char_end: int = 0
    heading_path: str = ""
    is_table: int = 0
    is_code: int = 0


def embedding_text(slice: ChunkSlice) -> str:
    """嵌入用文本：标题路径 + 正文；标题为空时只返回正文。"""
    if slice.heading_path:
        return f"{slice.heading_path}\n{slice.text}"
    return slice.text


# ---------- 结构与偏移 ----------


def _range_lines(full: str, start: int, end: int) -> list[tuple[int, int, str]]:
    """把 [start, end) 切成 (行起点, 行终点, 行文本)。"""
    lines: list[tuple[int, int, str]] = []
    pos = start
    for line in full[start:end].splitlines(keepends=True):
        lines.append((pos, pos + len(line), line))
        pos += len(line)
    if pos < end:
        lines.append((pos, end, full[pos:end]))
    return lines


def _structural_units(full: str) -> list[tuple[int, int, str, str]]:
    """扫描全文，得到 (start, end, kind, heading_path) 列表。

    kind ∈ {"text", "table", "code"}。标题行本身不进块（标题已进 heading_path）。
    """
    units: list[tuple[int, int, str, str]] = []
    lines = _range_lines(full, 0, len(full))
    heading_stack: list[tuple[int, str]] = []

    buf_start: int | None = None
    buf_heading = ""

    def path() -> str:
        return " / ".join(title for _, title in heading_stack)

    def flush(limit: int) -> None:
        nonlocal buf_start, buf_heading
        if buf_start is not None and limit > buf_start:
            units.append((buf_start, limit, "text", buf_heading))
        buf_start = None
        buf_heading = ""

    index = 0
    total = len(lines)
    while index < total:
        line_start, line_end, line = lines[index]
        stripped = line.strip()

        if stripped.startswith("```"):
            flush(line_start)
            cursor = index + 1
            while cursor < total:
                if lines[cursor][2].strip().startswith("```"):
                    cursor += 1
                    break
                cursor += 1
            block_end = lines[cursor - 1][1]
            units.append((line_start, block_end, "code", path()))
            index = cursor
            continue

        heading = _HEADING.match(stripped)
        if heading:
            flush(line_start)
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if title:
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))
            index += 1
            continue

        if stripped.startswith("|"):
            cursor = index
            while cursor < total and lines[cursor][2].strip().startswith("|"):
                cursor += 1
            if cursor - index >= 2:
                flush(line_start)
                units.append((line_start, lines[cursor - 1][1], "table", path()))
                index = cursor
                continue

        if buf_start is None:
            buf_start = line_start
            buf_heading = path()
        index += 1

    flush(len(full))
    return units


def _trim(full: str, start: int, end: int) -> tuple[int, int]:
    while start < end and full[start].isspace():
        start += 1
    while end > start and full[end - 1].isspace():
        end -= 1
    return start, end


def _page_offsets(pages: list[tuple[int, str]], full: str) -> list[tuple[int, int, int]]:
    """计算每页在全文中的 (页码, start, end)。

    pages 通常就是全文按 "\\n\\n" 拼接；MinerU 的 md 与 content_list 页码文本
    可能不完全一致，此时按页文本顺序在全文里定位；仍失败则退回累计长度。
    """
    if not pages:
        return []

    texts = [text for _, text in pages]
    if "\n\n".join(texts) == full:
        result: list[tuple[int, int, int]] = []
        pos = 0
        for page_no, text in pages:
            result.append((page_no, pos, pos + len(text)))
            pos += len(text) + 2
        return result

    located: list[tuple[int, int]] = []
    cursor = 0
    for page_no, text in pages:
        if not text:
            located.append((page_no, cursor))
            continue
        found = full.find(text, cursor)
        if found < 0:
            break
        located.append((page_no, found))
        cursor = found + len(text)
    else:
        return [
            (page_no, start, start + len(text))
            for (page_no, start), text in zip(located, texts)
        ]

    result = []
    pos = 0
    for page_no, text in pages:
        result.append((page_no, pos, pos + len(text)))
        pos += len(text) + 2
    return result


def _page_at(offset: int, offsets: list[tuple[int, int, int]]) -> int | None:
    page: int | None = None
    for page_no, start, _end in offsets:
        if offset >= start:
            page = page_no
        else:
            break
    return page


def _make_slice(
    full: str,
    start: int,
    end: int,
    heading: str,
    page_offsets: list[tuple[int, int, int]],
    *,
    is_table: int = 0,
    is_code: int = 0,
) -> ChunkSlice | None:
    start, end = _trim(full, start, end)
    if end <= start:
        return None
    return ChunkSlice(
        text=full[start:end],
        page=_page_at(start, page_offsets),
        char_start=start,
        char_end=end,
        heading_path=heading,
        is_table=is_table,
        is_code=is_code,
    )


# ---------- 正文贪心 ----------


def _sentence_spans(full: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = start
    for match in _SENTENCE_END.finditer(full, start, end):
        stop = match.end()
        if full[cursor:stop].strip():
            spans.append((cursor, stop))
            cursor = stop
    if cursor < end and full[cursor:end].strip():
        spans.append((cursor, end))
    return spans


def _split_long_spans(full: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """把超过硬上限的句子再切成不超过 HARD_MAX 的片段，优先在标点后断开。"""
    result: list[tuple[int, int]] = []
    for start, end in spans:
        while end - start > HARD_MAX:
            cut = start + HARD_MAX
            floor = start + int(HARD_MAX * 0.6)
            best = -1
            for mark in _SOFT_BREAKS:
                found = full.rfind(mark, floor, cut)
                if found > best:
                    best = found
            if best > start:
                cut = best + 1
            result.append((start, cut))
            start = cut
        if end > start:
            result.append((start, end))
    return result


def _overlap_index(spans: list[tuple[int, int]], first: int, last: int) -> int | None:
    """在前块 [first..last] 中找末尾完整句起点，使尾长落在 80~120。"""
    chunk_end = spans[last][1]
    for index in range(first, last + 1):
        tail = chunk_end - spans[index][0]
        if tail > OVERLAP_MAX:
            continue
        if tail < OVERLAP_MIN:
            break
        # spans 从左到右，第一个满足条件的起点对应最长的合法尾
        return index
    return None


def _extend(prev: ChunkSlice, full: str, end: int) -> None:
    start, end = _trim(full, prev.char_start, end)
    if end > start:
        prev.text = full[start:end]
        prev.char_start = start
        prev.char_end = end


def _emit_text(
    full: str,
    start: int,
    end: int,
    heading: str,
    page_offsets: list[tuple[int, int, int]],
    out: list[ChunkSlice],
) -> None:
    spans = _split_long_spans(full, _sentence_spans(full, start, end))
    if not spans:
        return

    run: list[ChunkSlice] = []
    total = len(spans)
    index = 0
    next_start: int | None = None
    while index < total:
        chunk_start = spans[index][0] if next_start is None else next_start
        last = index
        # 先累积到目标下限（TARGET_MIN），遇到完整句末即收口（spans 均止于句末）；
        # 超长句无法在 450 内收口时，继续到最近句末，但不超过 HARD_MAX。
        while last + 1 < total:
            if spans[last + 1][1] - chunk_start > HARD_MAX:
                break
            if spans[last][1] - chunk_start >= TARGET_MIN:
                break
            last += 1
        chunk_end = spans[last][1]

        # 尾巴不足下限时一次吃掉，避免产生碎块
        if (
            last + 1 < total
            and spans[last + 1][0] < end
            and end - spans[last + 1][0] < MIN_CHUNK
            and end - chunk_start <= HARD_MAX
        ):
            last = total - 1
            chunk_end = end

        item = _make_slice(full, chunk_start, chunk_end, heading, page_offsets)
        if item is not None:
            if len(item.text) < MIN_CHUNK and run:
                # 正文碎片向前合并（不跨 section、不跨特殊块）
                if item.char_end > run[-1].char_end:
                    _extend(run[-1], full, item.char_end)
            else:
                run.append(item)

        if last + 1 >= total:
            break

        overlap = _overlap_index(spans, index, last)
        if overlap is not None and overlap > index:
            index = overlap
            next_start = None
        else:
            index = last + 1
            # 窗口内没有句末时退化为固定字符重叠，保证相邻正文块仍有 80~120 重叠
            next_start = max(chunk_start + 1, chunk_end - OVERLAP_FALLBACK)

    out.extend(run)


# ---------- 表格 / 代码 ----------


def _emit_code(
    full: str,
    start: int,
    end: int,
    heading: str,
    page_offsets: list[tuple[int, int, int]],
    out: list[ChunkSlice],
) -> None:
    pieces: list[tuple[int, int]] = []
    buf_start: int | None = None
    buf_end = start
    for line_start, line_end, _line in _range_lines(full, start, end):
        if line_end - line_start > CODE_MAX:
            if buf_start is not None:
                pieces.append((buf_start, buf_end))
                buf_start = None
            for offset in range(line_start, line_end, CODE_MAX):
                pieces.append((offset, min(offset + CODE_MAX, line_end)))
            continue
        if buf_start is None:
            buf_start, buf_end = line_start, line_end
        elif line_end - buf_start > CODE_MAX:
            pieces.append((buf_start, buf_end))
            buf_start, buf_end = line_start, line_end
        else:
            buf_end = line_end
    if buf_start is not None:
        pieces.append((buf_start, buf_end))

    for piece_start, piece_end in pieces:
        item = _make_slice(
            full, piece_start, piece_end, heading, page_offsets, is_code=1
        )
        if item is not None:
            out.append(item)


def _emit_table(
    full: str,
    start: int,
    end: int,
    heading: str,
    page_offsets: list[tuple[int, int, int]],
    out: list[ChunkSlice],
) -> None:
    """表格按行分片。

    注：超长表格的续片不再重复表头——重复表头会让块文本不再是原文子串，
    破坏 ``char_start/char_end`` 可复原全文的硬不变量；表头保留在首片。
    """
    pieces: list[tuple[int, int]] = []
    buf_start: int | None = None
    buf_end = start
    for line_start, line_end, _line in _range_lines(full, start, end):
        if line_end - line_start > TABLE_MAX:
            if buf_start is not None:
                pieces.append((buf_start, buf_end))
                buf_start = None
            for offset in range(line_start, line_end, TABLE_MAX):
                pieces.append((offset, min(offset + TABLE_MAX, line_end)))
            continue
        if buf_start is None:
            buf_start, buf_end = line_start, line_end
        elif line_end - buf_start > TABLE_MAX:
            pieces.append((buf_start, buf_end))
            buf_start, buf_end = line_start, line_end
        else:
            buf_end = line_end
    if buf_start is not None:
        pieces.append((buf_start, buf_end))

    for piece_start, piece_end in pieces:
        item = _make_slice(
            full, piece_start, piece_end, heading, page_offsets, is_table=1
        )
        if item is not None:
            out.append(item)


# ---------- 入口 ----------


def split_document(parsed: ParsedDocument) -> list[ChunkSlice]:
    """把解析结果切成带偏移、页码、标题路径的 chunk 列表。"""
    full = parsed.text or ""
    if not full.strip():
        return []

    page_offsets = _page_offsets(parsed.pages, full)
    slices: list[ChunkSlice] = []
    for start, end, kind, heading in _structural_units(full):
        if kind == "code":
            _emit_code(full, start, end, heading, page_offsets, slices)
        elif kind == "table":
            _emit_table(full, start, end, heading, page_offsets, slices)
        else:
            _emit_text(full, start, end, heading, page_offsets, slices)

    for order, item in enumerate(slices):
        item.order = order
    return slices
