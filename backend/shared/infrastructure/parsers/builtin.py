"""内置文档解析器：PDF / DOCX / Markdown / PPTX。

MinerU 不可用时的降级路径，特点是不依赖外部服务：
- PDF：pypdf 逐页抽文本；整篇无文本层时按扫描件处理，
  用 pymupdf 渲染页面并交给支持读图的模型逐页转写；
- DOCX：python-docx 段落 + 表格（转 markdown 管道表格）；
- MD：原样读取（标题与表格本身就是切分结构，不做转换）；
- PPTX：python-pptx 按页抽标题/要点/表格/备注，并导出图示；
  老式 .ppt 或原生解析失败时，再尝试 LibreOffice 转 PDF。

所有失败统一抛 ``ParseError``，由上层落成文档的 failed 状态。
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from shared.config import IMAGES_DIR, settings
from shared.infrastructure.parsers.base import (
    DocumentParser,
    ParsedDocument,
    ParsedImage,
    ParseError,
)

logger = logging.getLogger(__name__)

_PDF_SOFFICE_TIMEOUT = 300

# 扫描版 PDF 逐页转写：页数上限防止一次导入耗时失控。
_PDF_OCR_MAX_PAGES = 40
# 渲染倍率：2 倍约 144dpi，兼顾识别率与请求体积。
_PDF_OCR_ZOOM = 2.0

# 课件里的小图标、装饰条不值得单独存图；按显示尺寸过滤。
_PPTX_MIN_IMAGE_PX = 140
# 一份课件最多保留 / 描述多少张图，避免一次导入耗时过长。
_PPTX_MAX_IMAGES = 12
_PPTX_IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}


def _read_markdown(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _pdf_ocr_via_vision(path: Path, page_count: int) -> ParsedDocument:
    """把扫描版 PDF 逐页渲染成图片，交给支持读图的模型转写成 Markdown。

    页面图片同时保存为图示，便于在内容预览里核对识别结果。
    """
    from shared.services.image_caption import transcribe_image, vision_ready

    if not vision_ready():
        raise ParseError(
            "这份 PDF 是扫描件（没有可提取的文字）。"
            "请先在「设置 → 模型管理」添加并启用支持视图解析的模型，然后重试。"
        )
    if page_count > _PDF_OCR_MAX_PAGES:
        raise ParseError(
            f"扫描件共 {page_count} 页，超过 {_PDF_OCR_MAX_PAGES} 页上限，请拆分后再导入"
        )

    try:
        import pymupdf
    except ImportError as exc:
        raise ParseError(
            "识别扫描件需要 pymupdf，请执行：pip install pymupdf"
        ) from exc

    try:
        document = pymupdf.open(str(path))
    except Exception as exc:  # noqa: BLE001 - 文件损坏要直接告诉用户
        raise ParseError(f"无法打开这份 PDF：{exc}") from exc

    pages: list[tuple[int, str]] = []
    images: list[ParsedImage] = []
    matrix = pymupdf.Matrix(_PDF_OCR_ZOOM, _PDF_OCR_ZOOM)
    try:
        for index, page in enumerate(document, start=1):
            digest = hashlib.md5(
                f"{path.resolve()}|{index}".encode("utf-8")
            ).hexdigest()[:16]
            img_id = f"pdf-{digest}"
            target = IMAGES_DIR / f"{img_id}.png"
            try:
                page.get_pixmap(matrix=matrix).save(str(target))
            except Exception as exc:  # noqa: BLE001 - 单页渲染失败不毁整份文档
                logger.warning("扫描件第 %s 页渲染失败：%s", index, exc)
                continue

            images.append(
                ParsedImage(img_id=img_id, page=index, bbox=None, path=str(target))
            )
            text = transcribe_image(target).strip()
            if text:
                pages.append((index, text))
            else:
                logger.warning("扫描件第 %s 页识别为空", index)
    finally:
        document.close()

    if not pages:
        raise ParseError("扫描件逐页识别失败，请检查视觉模型配置后重试")

    full = "\n\n".join(text for _, text in pages)
    return ParsedDocument(
        text=full,
        pages=pages,
        images=images,
        meta={
            "parser": "pdf-vision-ocr",
            "page_count": page_count,
            "ocr_pages": len(pages),
        },
    )


def _markdown_cell(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", " ").replace("|", "\\|").strip()


def _table_to_markdown(table) -> str:
    """把 python-docx 表格转成 markdown 管道表格，保留全部行。"""
    rows: list[list[str]] = []
    for row in table.rows:
        cells = [_markdown_cell(cell.text) for cell in row.cells]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""

    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = [
        "| " + " | ".join(rows[0]) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows[1:])
    return "\n".join(lines)


class PdfParser(DocumentParser):
    name = "pdf"
    extensions = ("pdf",)

    def parse(self, path: Path) -> ParsedDocument:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # noqa: BLE001 - 加密原因要展示给用户
                raise ParseError("PDF 已加密，无法解析") from exc

        pages: list[tuple[int, str]] = []
        for index, page in enumerate(reader.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception as exc:  # noqa: BLE001 - 单页损坏不毁整份文档
                logger.warning("PDF 第 %s 页解析失败：%s", index, exc)
                text = ""
            pages.append((index, text.strip()))

        full = "\n\n".join(text for _, text in pages)
        if not full.strip():
            # 扫描件没有文字层：交给支持读图的模型逐页转写。
            return _pdf_ocr_via_vision(path, len(reader.pages))

        return ParsedDocument(
            text=full,
            pages=pages,
            meta={"parser": self.name, "page_count": len(reader.pages)},
        )


class DocxParser(DocumentParser):
    name = "docx"
    extensions = ("docx",)

    def parse(self, path: Path) -> ParsedDocument:
        from docx import Document as DocxDocument
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        doc = DocxDocument(str(path))
        blocks: list[str] = []
        # 按正文顺序遍历段落与表格，避免「先全部段落、再全部表格」打乱语义。
        for child in doc.element.body.iterchildren():
            if child.tag.endswith("}p"):
                text = Paragraph(child, doc).text.strip()
                if text:
                    blocks.append(text)
            elif child.tag.endswith("}tbl"):
                table = _table_to_markdown(Table(child, doc))
                if table:
                    blocks.append(table)

        full = "\n\n".join(blocks)
        if not full.strip():
            raise ParseError("DOCX 中没有可提取的文本")

        return ParsedDocument(
            text=full,
            pages=[(1, full)],
            meta={"parser": self.name, "blocks": len(blocks)},
        )


class MarkdownParser(DocumentParser):
    name = "markdown"
    extensions = ("md", "markdown")

    def parse(self, path: Path) -> ParsedDocument:
        text = _read_markdown(path)
        if not text.strip():
            raise ParseError("文件内容为空")
        return ParsedDocument(text=text, pages=[(1, text)], meta={"parser": self.name})


def _find_soffice() -> str | None:
    """按配置或 PATH 找 LibreOffice 可执行文件。"""
    configured = (settings.libreoffice_path or "").strip()
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(configured)
        if found:
            return found

    for name in ("soffice", "soffice.exe"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _pptx_via_libreoffice(path: Path) -> ParsedDocument | None:
    soffice = _find_soffice()
    if not soffice:
        return None

    with tempfile.TemporaryDirectory(prefix="pptx_") as tmp:
        out_dir = Path(tmp)
        command = [
            soffice,
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(path),
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_PDF_SOFFICE_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("LibreOffice 转换 PPTX 失败：%s", exc)
            return None

        pdf_path = out_dir / f"{path.stem}.pdf"
        if completed.returncode != 0 or not pdf_path.is_file():
            detail = (completed.stderr or completed.stdout or "").strip()
            logger.warning("LibreOffice 转换 PPTX 失败：%s", detail[-300:] or "未生成 PDF")
            return None

        parsed = PdfParser().parse(pdf_path)
        parsed.meta["parser"] = "pptx->pdf"
        return parsed


def _is_title_shape(shape) -> bool:
    try:
        from pptx.enum.shapes import PP_PLACEHOLDER

        if not getattr(shape, "is_placeholder", False):
            return False
        kinds = {PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE}
        return shape.placeholder_format.type in kinds
    except Exception:  # noqa: BLE001 - 版式千奇百怪，判断失败按普通文本处理
        return False


def _pptx_text_lines(text_frame) -> list[str]:
    """把文本框转成 markdown 列表，保留项目符号层级。"""
    lines: list[str] = []
    for paragraph in text_frame.paragraphs:
        text = "".join(run.text for run in paragraph.runs).strip()
        if not text:
            text = (paragraph.text or "").strip()
        if not text:
            continue
        level = max(0, min(int(paragraph.level or 0), 4))
        lines.append(f"{'  ' * level}- {text}")
    return lines


def _pptx_table_markdown(table) -> str:
    rows: list[str] = []
    for row in table.rows:
        cells = [_markdown_cell(cell.text) for cell in row.cells]
        rows.append("| " + " | ".join(cells) + " |")
    if not rows:
        return ""
    header = rows[0]
    sep = "| " + " | ".join("---" for _ in table.columns) + " |"
    return "\n".join([header, sep, *rows[1:]])


def _pptx_notes(slide) -> str:
    try:
        if not getattr(slide, "has_notes_slide", False):
            return ""
        frame = slide.notes_slide.notes_text_frame
        return (frame.text or "").strip() if frame is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def _save_pptx_picture(shape, page: int, *, seen: set[str]) -> ParsedImage | None:
    """导出有意义的图片到 data/images；小图标、重复图、特殊格式跳过。"""
    try:
        image = shape.image
        ext = (image.ext or "png").lower().lstrip(".")
        if ext not in _PPTX_IMAGE_EXTS:
            return None
        blob = image.blob
    except Exception:  # noqa: BLE001 - 图片缺失/损坏不影响整页
        return None

    width_px = (shape.width or 0) / 914400 * 96
    height_px = (shape.height or 0) / 914400 * 96
    if width_px < _PPTX_MIN_IMAGE_PX and height_px < _PPTX_MIN_IMAGE_PX:
        return None

    digest = hashlib.sha1(blob).hexdigest()
    if digest in seen:
        return None
    seen.add(digest)

    img_id = f"ppt-{digest[:16]}"
    target = IMAGES_DIR / f"{img_id}.{ext}"
    if not target.is_file():
        target.write_bytes(blob)
    return ParsedImage(img_id=img_id, page=page, bbox=None, path=str(target))


def _pptx_via_python_pptx(path: Path) -> ParsedDocument:
    """结构化解析课件：标题、要点、表格、备注与图示一起转成 Markdown。

    图片说明依赖「支持读图」的模型；没有配置时只保存图片并留一句占位，
    保证资料仍能入库。
    """
    try:
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE
    except ImportError as exc:
        raise ParseError(
            "解析 PPTX 需要 python-pptx，请执行：pip install python-pptx"
        ) from exc

    try:
        presentation = Presentation(str(path))
    except Exception as exc:  # noqa: BLE001 - 老式 .ppt / 文件损坏
        raise ParseError(f"无法读取这份 PPT：{exc}") from exc

    from shared.services.image_caption import describe_image, vision_ready

    pages: list[tuple[int, str]] = []
    images: list[ParsedImage] = []
    seen: set[str] = set()
    can_caption = vision_ready()

    for index, slide in enumerate(presentation.slides, start=1):
        blocks: list[str] = []
        title = ""
        for shape in slide.shapes:
            if _is_title_shape(shape) and getattr(shape, "has_text_frame", False):
                title = (shape.text_frame.text or "").strip()
                break
        if title:
            blocks.append(f"## {title}")

        slide_images: list[ParsedImage] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                if _is_title_shape(shape):
                    continue
                lines = _pptx_text_lines(shape.text_frame)
                if lines:
                    # 同一文本框内的要点保持连续，避免每个项目符号之间多出空行
                    blocks.append("\n".join(lines))
            elif getattr(shape, "has_table", False):
                table_md = _pptx_table_markdown(shape.table)
                if table_md:
                    blocks.append(table_md)
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE or hasattr(shape, "image"):
                if len(images) >= _PPTX_MAX_IMAGES:
                    continue
                picture = _save_pptx_picture(shape, index, seen=seen)
                if picture is not None:
                    images.append(picture)
                    slide_images.append(picture)

        notes = _pptx_notes(slide)
        if notes:
            blocks.append(notes if notes.startswith("备注") else f"> 备注：{notes}")

        # 图片说明放在本页文字之后，便于切分时和图注落在同一段上下文里
        for picture in slide_images:
            caption = (
                describe_image(picture.path, context="\n".join(blocks))
                if can_caption
                else ""
            )
            if caption:
                blocks.append(f"【图片说明】{caption}")
            else:
                blocks.append("【图片】本页含一张图示")

        pages.append((index, "\n\n".join(blocks).strip()))

    full = "\n\n".join(text for _, text in pages if text).strip()
    if not full:
        raise ParseError("PPTX 中没有可提取的文字或图片，无法入库")
    return ParsedDocument(
        text=full,
        pages=pages,
        images=images,
        meta={
            "parser": "pptx-native",
            "images": len(images),
            "image_caption": can_caption,
        },
    )


class PptxParser(DocumentParser):
    name = "pptx"
    extensions = ("pptx", "ppt")

    def parse(self, path: Path) -> ParsedDocument:
        # 优先原生解析：能保留标题层级、表格与图片；老式 .ppt 再走 LibreOffice。
        try:
            return _pptx_via_python_pptx(path)
        except ParseError as exc:
            if path.suffix.lower() == ".pptx":
                raise
            logger.warning("原生解析 PPT 失败，尝试 LibreOffice：%s", exc)

        converted = _pptx_via_libreoffice(path)
        if converted is not None:
            return converted
        raise ParseError("无法解析这份 PPT：请另存为 .pptx，或安装 LibreOffice 处理老式 .ppt")


# 所有可用解析器。顺序决定同扩展名时的优先级。
PARSERS: tuple[DocumentParser, ...] = (
    PdfParser(),
    DocxParser(),
    MarkdownParser(),
    PptxParser(),
)


def parse_with_builtin(path: Path, source_type: str) -> ParsedDocument:
    """按来源类型选择内置解析器；未知类型抛 ParseError。"""
    normalized = (source_type or "").lower().lstrip(".")
    for parser in PARSERS:
        if parser.supports(normalized):
            return parser.parse(path)
    raise ParseError(f"暂不支持 .{normalized or '未知'} 格式")
