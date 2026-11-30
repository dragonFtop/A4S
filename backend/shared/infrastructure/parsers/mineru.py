"""MinerU 解析器：PDF/图片型文档的高质量解析（表格、公式、OCR、读序）。

调用约定：``mineru -p <file> -o <out> --backend pipeline``，输出目录下包含
``*_content_list.json``（结构化块）与 ``*.md``（正文）。本模块只做两件事：

1. 把 md 作为正文；没有 md 时用 content_list 的 text 块拼接；
2. 从 content_list 取 page_idx、表格/代码/图片信息，图片复制到 data/images。

环境不可用（命令缺失、非 0 退出、超时）统一抛 ``ParserUnavailable``，
由 ``parse_document`` 回退到内置解析器。
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from shared.config import IMAGES_DIR, settings
from shared.infrastructure.parsers.base import (
    ParsedDocument,
    ParsedImage,
    ParseError,
    ParserUnavailable,
)

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 600
_CONTENT_LIST_SUFFIX = "_content_list.json"


class MinerUParser:
    name = "mineru"
    extensions = ("pdf", "png", "jpg", "jpeg")

    def available(self) -> bool:
        return shutil.which(settings.mineru_command) is not None

    def parse(self, path: Path) -> ParsedDocument:
        path = Path(path)
        if not self.available():
            raise ParserUnavailable(f"未找到 MinerU 命令：{settings.mineru_command}")

        with tempfile.TemporaryDirectory(prefix="mineru_") as tmp:
            out_dir = Path(tmp)
            command = [
                settings.mineru_command,
                "-p",
                str(path.resolve()),
                "-o",
                str(out_dir),
                "--backend",
                "pipeline",
            ]
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=_TIMEOUT_SECONDS,
                    check=False,
                )
            except FileNotFoundError as exc:
                raise ParserUnavailable(f"MinerU 命令不存在：{settings.mineru_command}") from exc
            except subprocess.TimeoutExpired as exc:
                raise ParserUnavailable(f"MinerU 解析超时（>{_TIMEOUT_SECONDS}s）") from exc

            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "").strip()
                raise ParserUnavailable(
                    f"MinerU 退出码 {completed.returncode}：{detail[-500:] or '无输出'}"
                )

            content_list_path = self._find_content_list(out_dir)
            if content_list_path is None:
                raise ParseError("MinerU 未生成 *_content_list.json，无法确定分页信息")

            items = self._load_items(content_list_path)
            pages, images = self._collect(items, path, content_list_path)

            md_path = self._find_markdown(out_dir, content_list_path)
            body = ""
            if md_path is not None:
                body = md_path.read_text(encoding="utf-8", errors="replace").strip()
            if not body:
                body = "\n\n".join(text for _, text in pages).strip()
            if not body:
                raise ParseError("MinerU 未解析出文本内容")

            if not pages:
                pages = [(1, body)]

            return ParsedDocument(
                text=body,
                pages=pages,
                images=images,
                meta={"parser": "mineru", "page_count": len(pages)},
            )

    # ---------- 输出查找 ----------

    @staticmethod
    def _find_content_list(out_dir: Path) -> Path | None:
        matches = sorted(out_dir.rglob(f"*{_CONTENT_LIST_SUFFIX}"))
        return matches[0] if matches else None

    @staticmethod
    def _find_markdown(out_dir: Path, content_list_path: Path) -> Path | None:
        markdowns = sorted(out_dir.rglob("*.md"))
        if not markdowns:
            return None
        # content_list.json 的同名 md：xxx_content_list.json -> xxx.md
        stem = content_list_path.name[: -len(_CONTENT_LIST_SUFFIX)]
        for candidate in markdowns:
            if candidate.parent == content_list_path.parent and candidate.stem == stem:
                return candidate
        return markdowns[0]

    @staticmethod
    def _load_items(content_list_path: Path) -> list[dict]:
        try:
            data = json.loads(content_list_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ParseError(f"MinerU content_list.json 读取失败：{exc}") from exc
        if not isinstance(data, list):
            raise ParseError("MinerU content_list.json 结构不是数组")
        return [item for item in data if isinstance(item, dict)]

    # ---------- 内容聚合 ----------

    def _collect(
        self, items: list[dict], source_path: Path, content_list_path: Path
    ) -> tuple[list[tuple[int, str]], list[ParsedImage]]:
        page_blocks: dict[int, list[str]] = {}
        images: list[ParsedImage] = []

        for index, item in enumerate(items):
            try:
                page_idx = int(item.get("page_idx") or 0)
            except (TypeError, ValueError):
                page_idx = 0

            kind = str(item.get("type") or "")
            text = self._item_text(item, kind)
            if text:
                page_blocks.setdefault(page_idx, []).append(text)

            if kind == "image":
                image = self._save_image(item, source_path, content_list_path, page_idx, index)
                if image is not None:
                    images.append(image)

        pages = [
            (page_idx + 1, "\n\n".join(blocks))
            for page_idx, blocks in sorted(page_blocks.items())
        ]
        return pages, images

    @staticmethod
    def _item_text(item: dict, kind: str) -> str:
        if kind == "table":
            text = item.get("table_body") or item.get("text") or ""
        elif kind == "code":
            text = item.get("code_body") or item.get("text") or ""
        elif kind == "image":
            captions = item.get("image_caption") or item.get("img_caption") or []
            text = " ".join(str(c) for c in captions if c) if isinstance(captions, list) else ""
        else:
            text = item.get("text") or ""
        return str(text).strip()

    def _save_image(
        self,
        item: dict,
        source_path: Path,
        content_list_path: Path,
        page_idx: int,
        index: int,
    ) -> ParsedImage | None:
        raw = item.get("img_path") or item.get("image_path") or item.get("path")
        if not raw:
            return None

        source = Path(str(raw))
        if not source.is_absolute():
            source = content_list_path.parent / source
        if not source.is_file():
            logger.warning("MinerU 图片文件缺失，跳过：%s", source)
            return None

        digest = hashlib.md5(
            f"{source_path.resolve()}|{page_idx}|{index}".encode("utf-8")
        ).hexdigest()[:16]
        img_id = digest
        target = IMAGES_DIR / f"{img_id}.png"
        try:
            shutil.copyfile(source, target)
        except OSError as exc:
            logger.warning("MinerU 图片复制失败，跳过：%s（%s）", source, exc)
            return None

        bbox = item.get("bbox")
        if not isinstance(bbox, list):
            bbox = None
        return ParsedImage(
            img_id=img_id,
            page=page_idx + 1,
            bbox=bbox,
            path=str(target),
        )
