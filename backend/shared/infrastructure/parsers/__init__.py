"""文档解析包。

对外只暴露统一入口与结果结构，调用方不关心具体解析器：

    from shared.infrastructure.parsers import parse_document, ParsedDocument

MinerU 不可用时会自动回退到内置解析器（见 base.parse_document）。
"""

from __future__ import annotations

from shared.infrastructure.parsers.base import (
    DocumentParser,
    ParsedDocument,
    ParsedImage,
    ParseError,
    ParserUnavailable,
    parse_document,
)

__all__ = [
    "DocumentParser",
    "ParsedDocument",
    "ParsedImage",
    "ParseError",
    "ParserUnavailable",
    "parse_document",
]
