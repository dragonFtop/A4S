"""文档解析的公共结构、异常与统一入口。

解析结果统一为 ``ParsedDocument``：
- ``text`` 是全文，切分时以它为唯一依据，保证 ``char_start/char_end`` 可复原；
- ``pages`` 是逐页文本（1 基页码），用于给 chunk 标注来源页；
- ``images`` 记录解析出的图片，正文不内嵌图片，只保留关联。

入口 ``parse_document`` 的优先级：粘贴正文 → MinerU（启用且可用）→ 内置解析器。
MinerU 环境不可用时只记 warning 并回退，不阻断入库；内置解析器失败才抛
``ParseError``，由上层把文档标成 failed。
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from shared.config import settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ParsedImage:
    """解析出的图片。图片本体落 data/images/{img_id}.png。"""

    img_id: str
    page: int | None
    bbox: list[float] | None
    path: str


@dataclass(slots=True)
class ParsedDocument:
    text: str
    # (页码, 文本)，页码 1 基
    pages: list[tuple[int, str]] = field(default_factory=list)
    images: list[ParsedImage] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


class ParserUnavailable(RuntimeError):
    """解析器在当前环境不可用（未安装、命令失败、超时），可回退其他实现。"""


class ParseError(RuntimeError):
    """解析失败（文件损坏、无文本层等），直接把原因展示给用户。"""


class DocumentParser(ABC):
    """解析器端口：按扩展名声明能力，把文件解析成 ParsedDocument。"""

    name: str = "base"
    extensions: tuple[str, ...] = ()

    def supports(self, ext: str) -> bool:
        return ext.lower().lstrip(".") in self.extensions

    @abstractmethod
    def parse(self, path: Path) -> ParsedDocument:
        """把文件解析为 ParsedDocument。失败抛 ParseError。"""


def parse_document(
    path: Path | None,
    source_type: str,
    *,
    text: str | None = None,
    source_name: str = "",
) -> ParsedDocument:
    """按来源类型选择解析器。

    - ``source_type == "paste"``：直接用 ``text``，不落盘；
    - 其它：优先 MinerU，不可用/失败时记录 warning 并回退内置解析器。
    """
    stype = (source_type or "").lower().lstrip(".")

    if stype == "paste":
        body = (text or "").strip()
        if not body:
            raise ParseError("粘贴内容为空")
        return ParsedDocument(
            text=body,
            pages=[(1, body)],
            images=[],
            meta={"parser": "paste", "source_type": "paste"},
        )

    if path is None:
        raise ParseError("缺少文件路径，无法解析")
    file_path = Path(path)
    if not file_path.is_file():
        raise ParseError(f"文件不存在：{file_path}")

    if settings.mineru_enabled:
        # 延迟导入：mineru/builtin 都依赖本模块的 dataclass，放函数内避免循环。
        from shared.infrastructure.parsers.mineru import MinerUParser

        mineru = MinerUParser()
        if mineru.available():
            try:
                parsed = mineru.parse(file_path)
            except ParserUnavailable as exc:
                logger.warning("MinerU 不可用，回退内置解析器（%s）：%s", file_path.name, exc)
            else:
                _annotate(parsed, stype, source_name)
                return parsed

    from shared.infrastructure.parsers.builtin import parse_with_builtin

    parsed = parse_with_builtin(file_path, stype)
    _annotate(parsed, stype, source_name)
    return parsed


def _annotate(parsed: ParsedDocument, source_type: str, source_name: str) -> None:
    """补上来源信息，便于排查是哪个文件、哪种解析器处理的结果。"""
    meta = parsed.meta if isinstance(parsed.meta, dict) else {}
    meta.setdefault("source_type", source_type)
    if source_name:
        meta.setdefault("source_name", source_name)
    parsed.meta = meta
