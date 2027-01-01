"""Convert Markdown files to PDF with Qt's text engine.

Qt reads GitHub-flavoured Markdown (tables, task lists, strikethrough,
autolinks) into a QTextDocument; this module styles it for print and writes
it page by page with QPdfWriter, so the text stays selectable and Japanese
needs no extra fonts. Nothing here needs a network connection.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt, QUrl
from PySide6.QtGui import (
    QAbstractTextDocumentLayout,
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPalette,
    QPdfWriter,
    QPen,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextFrameFormat,
    QTextLength,
    QTextOption,
    QTextTable,
)

MARKDOWN_SUFFIXES = (".md", ".markdown", ".mdown", ".mkd", ".txt")
PAGE_SIZES = {
    "A4": QPageSize.A4,
    "B5": QPageSize.JisB5,
    "A5": QPageSize.A5,
    "Letter": QPageSize.Letter,
}
FONT_SIZES = {"small": 9.5, "normal": 10.5, "large": 12.0}
# Chosen so that text copied from the PDF is right (both come with Windows 10/11):
# - Yu Gothic and Meiryo are avoided: kanji such as 用 and 文 copy as look-alike
#   Kangxi radicals (⽤ ⽂), which breaks search and copy and paste.
# - Body and code fonts come from different font files. Two faces of one .ttc
#   (BIZ UDPGothic with BIZ UDGothic, or MS PGothic with MS Gothic) get mixed-up
#   glyph numbers in the PDF and copy as control characters.
BODY_FONTS = ["BIZ UDPGothic", "Segoe UI"]
CODE_FONTS = ["Consolas", "MS Gothic", "Courier New"]

_PROPORTIONAL = QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
LAYOUT_DPI = 96  # the document is laid out at 96 dpi, then scaled to the PDF
PDF_DPI = 300
HEADING_SCALE = {1: 1.9, 2: 1.5, 3: 1.25, 4: 1.1, 5: 1.0, 6: 0.95}

INK = QColor("#1d2327")
MUTED = QColor("#5b6670")
ACCENT = QColor("#0f7f78")
RULE = QColor("#d5dadf")
CODE_BG = QColor("#f3f5f7")
QUOTE_BG = QColor("#f1f7f6")
TABLE_HEAD_BG = QColor("#eef1f4")

_FRONT_MATTER = re.compile(r"\A\ufeff?---[ \t]*\r?\n.*?\r?\n(---|\.\.\.)[ \t]*(\r?\n|\Z)", re.S)


@dataclass
class MarkdownPdfOptions:
    page_size: str = "A4"
    font_size: str = "normal"
    page_numbers: bool = True
    margin_mm: float = 18.0


@dataclass
class MarkdownPdfResult:
    source: Path
    output: Path
    pages: int
    missing_images: list[str] = field(default_factory=list)
    remote_images: list[str] = field(default_factory=list)


def is_markdown(path: Path) -> bool:
    return path.suffix.lower() in MARKDOWN_SUFFIXES


def read_markdown(path: Path) -> str:
    """The file's text: UTF-8 (with or without BOM), else Shift_JIS, else lenient UTF-8."""
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def strip_front_matter(text: str) -> str:
    """Drop a leading YAML block (``---`` … ``---``), as Markdown viewers hide it."""
    return _FRONT_MATTER.sub("", text, count=1)


def document_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        match = re.match(r"\s{0,3}#\s+(.+?)\s*#*\s*$", line)
        if match:
            return match.group(1)
    return fallback


def output_path_for(source: Path, folder: Path | None = None) -> Path:
    """``name.pdf`` next to the source (or in ``folder``), never overwriting another file."""
    folder = folder or source.parent
    target = folder / f"{source.stem}.pdf"
    number = 2
    while target.exists():
        target = folder / f"{source.stem} ({number}).pdf"
        number += 1
    return target


# Files of the fonts above in the Windows font folder, loaded only when Qt does not
# list the family itself (for example on the "offscreen" platform used by tests).
_FONT_FILES = {
    "BIZ UDPGothic": ("BIZ-UDGothicR.ttc", "BIZ-UDGothicB.ttc"),
    "MS Gothic": ("msgothic.ttc",),
    "Consolas": ("consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf"),
    "Segoe UI": ("segoeui.ttf", "segoeuib.ttf"),
}
_fonts_checked = False


def _ensure_fonts() -> None:
    global _fonts_checked
    if _fonts_checked:
        return
    _fonts_checked = True
    available = set(QFontDatabase.families())
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for family, files in _FONT_FILES.items():
        if family in available:
            continue
        for name in files:
            if (folder / name).is_file():
                QFontDatabase.addApplicationFont(str(folder / name))


def _mm_to_px(mm: float) -> float:
    return mm / 25.4 * LAYOUT_DPI


def _layout_device() -> QImage:
    # A fixed 96 dpi device, so layout does not depend on the screen's scaling.
    device = QImage(1, 1, QImage.Format_ARGB32)
    dots_per_meter = round(LAYOUT_DPI / 0.0254)
    device.setDotsPerMeterX(dots_per_meter)
    device.setDotsPerMeterY(dots_per_meter)
    return device


def _font(families: list[str], size: float) -> QFont:
    font = QFont()
    font.setFamilies(families)
    font.setPointSizeF(size)
    return font


class _Styler:
    """Applies print styles to a document read from Markdown."""

    def __init__(self, doc: QTextDocument, size: float, text_width: float):
        self.doc = doc
        self.size = size
        self.text_width = text_width
        self.missing_images: list[str] = []
        self.remote_images: list[str] = []

    def run(self) -> None:
        code_runs, quote_runs = self._style_blocks()
        self._style_fragments()
        # Frames move text, so wrap from the end of the document backwards.
        runs = [(start, end, "code") for start, end in code_runs]
        runs += [(start, end, "quote") for start, end in quote_runs]
        for start, end, kind in sorted(runs, reverse=True):
            self._wrap(start, end, kind)
        for table in self._tables(self.doc.rootFrame()):
            self._style_table(table)

    # blocks -------------------------------------------------------------------

    def _style_blocks(self) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
        code_runs: list[tuple[int, int]] = []
        quote_runs: list[tuple[int, int]] = []
        block = self.doc.begin()
        while block.isValid():
            fmt = block.blockFormat()
            level = fmt.headingLevel()
            in_table = QTextCursor(block).currentTable() is not None
            if self._is_code(block):
                self._style_code_block(block)
                self._extend(code_runs, block)
            elif level:
                self._style_heading(block, level)
            elif not in_table:
                self._style_paragraph(block)
            if fmt.intProperty(QTextFormat.BlockQuoteLevel) > 0 and not self._is_code(block):
                self._extend(quote_runs, block)
            block = block.next()
        return code_runs, quote_runs

    @staticmethod
    def _is_code(block) -> bool:
        fmt = block.blockFormat()
        if fmt.hasProperty(QTextFormat.BlockCodeFence):
            return True
        # Indented code blocks: lines kept whole, written in a fixed-pitch font.
        return fmt.nonBreakableLines() and block.charFormat().fontFixedPitch()

    @staticmethod
    def _extend(runs: list[tuple[int, int]], block) -> None:
        start = block.position()
        end = block.position() + max(0, block.length() - 1)
        previous = block.previous()
        if (
            runs
            and previous.isValid()
            and runs[-1][1] == previous.position() + max(0, previous.length() - 1)
        ):
            runs[-1] = (runs[-1][0], end)
        else:
            runs.append((start, end))

    def _set_block(self, block, fmt: QTextBlockFormat, char: QTextCharFormat | None = None) -> None:
        cursor = QTextCursor(block)
        cursor.setBlockFormat(fmt)
        if char is None:
            return
        # Markdown headings carry a relative size that would override the one set
        # here, so each fragment's format is rebuilt without it.
        spans = []
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and not fragment.charFormat().isImageFormat():
                spans.append((fragment.position(), fragment.length(), fragment.charFormat()))
            iterator += 1
        for position, length, current in spans:
            merged = QTextCharFormat(current)
            merged.merge(char)
            merged.clearProperty(QTextFormat.FontSizeAdjustment)
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.KeepAnchor)
            cursor.setCharFormat(merged)
        block_char = QTextCharFormat(block.charFormat())
        block_char.merge(char)
        block_char.clearProperty(QTextFormat.FontSizeAdjustment)
        cursor.setPosition(block.position())
        cursor.setBlockCharFormat(block_char)

    def _style_heading(self, block, level: int) -> None:
        fmt = block.blockFormat()
        size = self.size * HEADING_SCALE.get(level, 1.0)
        fmt.setTopMargin(size * (1.2 if level <= 2 else 0.9))
        fmt.setBottomMargin(size * 0.45)
        fmt.setLineHeight(125, _PROPORTIONAL)
        fmt.setPageBreakPolicy(QTextFormat.PageBreak_Auto)
        char = QTextCharFormat()
        char.setFontPointSize(size)
        char.setFontWeight(QFont.Bold)
        char.setForeground(INK if level <= 4 else MUTED)
        if level <= 2:
            # A thin rule under the two top levels, as on GitHub.
            fmt.setProperty(
                QTextFormat.BlockTrailingHorizontalRulerWidth,
                QTextLength(QTextLength.PercentageLength, 100),
            )
            fmt.setBottomMargin(size * 0.55)
        self._set_block(block, fmt, char)

    def _style_paragraph(self, block) -> None:
        fmt = block.blockFormat()
        is_rule = fmt.hasProperty(QTextFormat.BlockTrailingHorizontalRulerWidth)
        in_list = block.textList() is not None
        # Extra line height would add space under a picture, so image lines keep 100%.
        fmt.setLineHeight(100 if _has_image(block) else 150, _PROPORTIONAL)
        if not is_rule:
            fmt.setBottomMargin(self.size * (0.25 if in_list else 0.7))
            fmt.setTopMargin(0)
        self._set_block(block, fmt)

    def _style_code_block(self, block) -> None:
        fmt = block.blockFormat()
        fmt.setNonBreakableLines(False)  # wrap long lines instead of cutting them off
        fmt.setTopMargin(0)
        fmt.setBottomMargin(0)
        fmt.setLineHeight(130, _PROPORTIONAL)
        fmt.setLeftMargin(0)
        fmt.setIndent(0)
        char = QTextCharFormat()
        char.setFontFamilies(CODE_FONTS)
        char.setFontPointSize(self.size * 0.88)
        char.setFontFixedPitch(True)
        char.setForeground(INK)
        self._set_block(block, fmt, char)

    def _wrap(self, start: int, end: int, kind: str) -> None:
        cursor = QTextCursor(self.doc)
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        frame = QTextFrameFormat()
        frame.setPadding(self.size * (0.9 if kind == "code" else 0.7))
        frame.setTopMargin(self.size * 0.2)
        frame.setBottomMargin(self.size * 0.9)
        frame.setBorder(0.75 if kind == "code" else 0)
        frame.setBorderBrush(QBrush(RULE))
        frame.setBorderStyle(QTextFrameFormat.BorderStyle_Solid)
        frame.setBackground(CODE_BG if kind == "code" else QUOTE_BG)
        if kind == "quote":
            frame.setLeftMargin(self.size * 0.3)
        cursor.insertFrame(frame)
        if kind == "quote":
            block = self.doc.findBlock(start)
            while block.isValid() and block.position() <= end + 1:
                fmt = block.blockFormat()
                fmt.setLeftMargin(0)
                fmt.setIndent(0)
                fmt.setProperty(QTextFormat.BlockQuoteLevel, 0)
                QTextCursor(block).setBlockFormat(fmt)
                if not self._is_code(block):
                    char = QTextCharFormat()
                    char.setForeground(MUTED)
                    self._set_block(block, block.blockFormat(), char)
                block = block.next()

    # fragments ----------------------------------------------------------------

    def _style_fragments(self) -> None:
        edits: list[tuple[int, int, QTextCharFormat]] = []
        block = self.doc.begin()
        while block.isValid():
            code_block = self._is_code(block)
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.isValid():
                    fmt = fragment.charFormat()
                    if fmt.isImageFormat():
                        image = self._fit_image(fmt.toImageFormat(), fragment.position())
                        edits.append((fragment.position(), fragment.length(), image))
                    elif fmt.fontFixedPitch() and not code_block:
                        char = QTextCharFormat()
                        char.setFontFamilies(CODE_FONTS)
                        char.setFontPointSize(self.size * 0.9)
                        char.setBackground(CODE_BG)
                        char.setForeground(QColor("#8a2a2a"))
                        edits.append((fragment.position(), fragment.length(), char))
                    elif fmt.isAnchor():
                        char = QTextCharFormat()
                        char.setForeground(ACCENT)
                        char.setFontUnderline(True)
                        edits.append((fragment.position(), fragment.length(), char))
                iterator += 1
            block = block.next()
        for position, length, char in edits:
            cursor = QTextCursor(self.doc)
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.KeepAnchor)
            if char is None:
                continue
            if char.isImageFormat():
                cursor.setCharFormat(char)
            else:
                cursor.mergeCharFormat(char)
        # Pictures that could not be loaded would print as broken-image icons.
        for position, length, char in sorted(edits, key=lambda edit: edit[0], reverse=True):
            if char is None:
                cursor = QTextCursor(self.doc)
                cursor.setPosition(position)
                cursor.setPosition(position + length, QTextCursor.KeepAnchor)
                cursor.removeSelectedText()

    def _fit_image(self, fmt, position: int):
        """The image's format with a size that fits the page (or its table cell)."""
        name = fmt.name()
        url = QUrl(name)
        if url.scheme() in ("http", "https"):
            self.remote_images.append(name)  # never downloaded: conversion stays offline
            return None
        resolved = self.doc.baseUrl().resolved(url) if url.isRelative() else url
        image = None
        if resolved.isLocalFile() and Path(resolved.toLocalFile()).is_file():
            loaded = QImage(resolved.toLocalFile())
            if not loaded.isNull():
                image = loaded
        if image is None:
            self.missing_images.append(name)
            return None
        self.doc.addResource(QTextDocument.ImageResource, url, image)
        limit = self.text_width
        table = QTextCursor(self.doc.findBlock(position)).currentTable()
        if table is not None:
            limit = self.text_width / max(1, table.columns()) - self.size * 1.2
        natural_w, natural_h = image.width(), max(1, image.height())
        # Sizes given in HTML; a percentage (read as a negative number) fills the width.
        width = fmt.width()
        if width < 0:
            width = limit
        elif width == 0:
            width = natural_w
        width = min(width, limit)
        height = width * natural_h / max(1, natural_w)
        fmt.setWidth(width)
        fmt.setHeight(height)
        return fmt

    # tables -------------------------------------------------------------------

    def _tables(self, frame):
        for child in frame.childFrames():
            if isinstance(child, QTextTable):
                yield child
            yield from self._tables(child)

    def _style_table(self, table: QTextTable) -> None:
        fmt = table.format()
        fmt.setBorder(0.75)
        fmt.setBorderBrush(QBrush(RULE))
        fmt.setBorderStyle(QTextFrameFormat.BorderStyle_Solid)
        fmt.setBorderCollapse(False)
        fmt.setCellPadding(self.size * 0.5)
        fmt.setCellSpacing(0)
        fmt.setTopMargin(self.size * 0.3)
        fmt.setBottomMargin(self.size * 0.9)
        fmt.setHeaderRowCount(1)
        fmt.setWidth(QTextLength(QTextLength.PercentageLength, 100))
        table.setFormat(fmt)
        for column in range(table.columns()):
            cell = table.cellAt(0, column)
            cell_fmt = cell.format()
            cell_fmt.setBackground(TABLE_HEAD_BG)
            cell_fmt.setFontWeight(QFont.Bold)
            cell.setFormat(cell_fmt)
        for row in range(table.rows()):
            for column in range(table.columns()):
                cell = table.cellAt(row, column)
                block = cell.firstCursorPosition().block()
                end = cell.lastCursorPosition().position()
                while block.isValid() and block.position() <= end:
                    block_fmt = block.blockFormat()
                    block_fmt.setLineHeight(100 if _has_image(block) else 135, _PROPORTIONAL)
                    block_fmt.setBottomMargin(0)
                    QTextCursor(block).setBlockFormat(block_fmt)
                    block = block.next()


def _has_image(block) -> bool:
    iterator = block.begin()
    while not iterator.atEnd():
        fragment = iterator.fragment()
        if fragment.isValid() and fragment.charFormat().isImageFormat():
            return True
        iterator += 1
    return False


def build_document(
    text: str, base_dir: Path, options: MarkdownPdfOptions
) -> tuple[QTextDocument, _Styler]:
    """The styled document, and the styler that lists the images it left out."""
    size = FONT_SIZES.get(options.font_size, FONT_SIZES["normal"])
    page = QPageSize(PAGE_SIZES.get(options.page_size, QPageSize.A4)).size(QPageSize.Millimeter)
    text_width = _mm_to_px(page.width() - 2 * options.margin_mm)

    _ensure_fonts()
    doc = QTextDocument()
    doc.documentLayout().setPaintDevice(_layout_device())
    doc.setDocumentMargin(0)
    doc.setDefaultFont(_font(BODY_FONTS, size))
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    doc.setDefaultTextOption(option)
    doc.setBaseUrl(QUrl.fromLocalFile(str(base_dir.resolve()) + "/"))
    doc.setTextWidth(text_width)
    doc.setMarkdown(strip_front_matter(text), QTextDocument.MarkdownDialectGitHub)

    styler = _Styler(doc, size, text_width)
    styler.run()
    return doc, styler


def write_pdf(doc: QTextDocument, target: Path, options: MarkdownPdfOptions, title: str) -> int:
    """Lay ``doc`` out on pages and write them to ``target``; returns the page count."""
    page_size = QPageSize(PAGE_SIZES.get(options.page_size, QPageSize.A4))
    size_mm = page_size.size(QPageSize.Millimeter)
    margin = options.margin_mm
    content = QSizeF(
        _mm_to_px(size_mm.width() - 2 * margin), _mm_to_px(size_mm.height() - 2 * margin)
    )
    doc.setPageSize(content)

    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    writer = QPdfWriter(str(partial))
    writer.setResolution(PDF_DPI)
    writer.setPageLayout(QPageLayout(page_size, QPageLayout.Portrait, QMarginsF(0, 0, 0, 0)))
    writer.setTitle(title)
    writer.setCreator("Lectavo")

    scale = PDF_DPI / LAYOUT_DPI
    offset = _mm_to_px(margin) * scale
    pages = max(1, doc.pageCount())
    # Print colours, whatever the system theme (a dark theme would draw white text).
    palette = QPalette()
    for role in (QPalette.Text, QPalette.WindowText):
        palette.setColor(role, INK)
    palette.setColor(QPalette.Link, ACCENT)
    footer_font = QFont()
    footer_font.setFamilies(BODY_FONTS)
    footer_font.setPixelSize(round(8.5 / 72 * LAYOUT_DPI))
    painter = QPainter(writer)
    if not painter.isActive():
        raise OSError(f"PDFを書き込めません: {target}")
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        for index in range(pages):
            if index:
                writer.newPage()
            painter.save()
            painter.translate(offset, offset)
            painter.scale(scale, scale)
            top = index * content.height()
            clip = QRectF(0, top, content.width(), content.height())
            painter.setClipRect(QRectF(0, 0, content.width(), content.height()))
            painter.translate(0, -top)
            context = QAbstractTextDocumentLayout.PaintContext()
            context.clip = clip
            context.palette = palette
            doc.documentLayout().draw(painter, context)
            painter.restore()
            if options.page_numbers and pages > 1:
                painter.save()
                painter.scale(scale, scale)
                painter.setFont(footer_font)
                painter.setPen(QPen(MUTED))
                footer = QRectF(
                    0,
                    _mm_to_px(size_mm.height() - margin * 0.75),
                    _mm_to_px(size_mm.width()),
                    _mm_to_px(margin * 0.5),
                )
                painter.drawText(footer, Qt.AlignCenter, f"{index + 1} / {pages}")
                painter.restore()
    finally:
        painter.end()
    partial.replace(target)
    return pages


def convert_markdown(
    source: Path, target: Path, options: MarkdownPdfOptions | None = None
) -> MarkdownPdfResult:
    """Convert one Markdown file to a PDF at ``target``."""
    options = options or MarkdownPdfOptions()
    text = read_markdown(source)
    doc, styler = build_document(text, source.parent, options)
    title = document_title(strip_front_matter(text), source.stem)
    pages = write_pdf(doc, target, options, title)
    return MarkdownPdfResult(
        source=source,
        output=target,
        pages=pages,
        missing_images=styler.missing_images,
        remote_images=styler.remote_images,
    )
