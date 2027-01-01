"""Markdown to PDF page: choose files, set the paper, convert, open the PDFs."""

from __future__ import annotations

import logging
import tempfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from movie_slide_notes.gui.controls import NoWheelComboBox as QComboBox
from movie_slide_notes.gui.design_tokens import SPACING
from movie_slide_notes.gui.i18n import tr
from movie_slide_notes.gui.icons import icon_pixmap
from movie_slide_notes.gui.pdf_translate_page import (
    FILE_ROW_HEIGHT,
    PreviewPane,
    _file_list_row,
    _label,
    _scroll_page,
    render_pdf_page,
)
from movie_slide_notes.gui.settings_widget import form_layout
from movie_slide_notes.markdown_pdf import (
    FONT_SIZES,
    MARKDOWN_SUFFIXES,
    PAGE_SIZES,
    MarkdownPdfOptions,
    MarkdownPdfResult,
    convert_markdown,
    is_markdown,
    output_path_for,
)

PREVIEW_HEIGHT = 420
FONT_SIZE_LABELS = {"small": "小", "normal": "標準", "large": "大"}
FILE_FILTER = "Markdown (" + " ".join(f"*{suffix}" for suffix in MARKDOWN_SUFFIXES) + ")"


class MarkdownPdfPage(QWidget):
    """Turns Markdown files into PDFs next to them (or in a chosen folder)."""

    history_entry = Signal(dict)
    translate_requested = Signal(list)

    def __init__(self, settings: QSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
        self.sources: list[Path] = []
        self.results: list[MarkdownPdfResult] = []
        self.failures: list[tuple[Path, str]] = []
        self._preview_dir = tempfile.TemporaryDirectory(prefix="lectavo-md-")
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(250)
        self._preview_timer.timeout.connect(self._update_preview)
        self.setAcceptDrops(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self._build_empty()
        self._build_ready()
        self._build_done()
        self._load_options()
        # Connected only now: filling the lists above must not save empty settings.
        self.next_to_source_check.toggled.connect(self._options_changed)
        for combo in (self.page_size_combo, self.font_size_combo):
            combo.currentIndexChanged.connect(self._options_changed)
        self.page_numbers_check.toggled.connect(self._options_changed)
        self.output_folder.editingFinished.connect(self._save_options)
        self.stack.setCurrentWidget(self.empty_page)

    # building -----------------------------------------------------------------

    def _header(self, layout: QVBoxLayout, title: str, text: str) -> None:
        layout.addWidget(_label(title, "PageTitle", wrap=True))
        layout.addWidget(_label(text, "SecondaryText", wrap=True))

    def _build_empty(self) -> None:
        page, layout = _scroll_page()
        layout.setSpacing(24)
        self._header(
            layout,
            "Markdown→PDF",
            "Markdownファイルを、見出し・表・コード・画像を整えたPDFにします。",
        )
        drop = QFrame()
        drop.setObjectName("DropZone")
        drop.setMinimumHeight(300)
        drop_layout = QVBoxLayout(drop)
        drop_layout.setContentsMargins(32, 30, 32, 30)
        drop_layout.setSpacing(14)
        drop_layout.setAlignment(Qt.AlignCenter)
        hero = QLabel()
        hero.setPixmap(icon_pixmap("markdown", 64, "#14a39b"))
        hero.setAlignment(Qt.AlignCenter)
        title = _label("Markdownをここにドロップ（複数可）", "SectionTitle")
        title.setAlignment(Qt.AlignCenter)
        self.choose_button = QPushButton("Markdownを選択")
        self.choose_button.setObjectName("PrimaryButton")
        hint = _label(
            "表・チェックリスト・コード・画像に対応。このPCの中だけで変換します。",
            "SecondaryText",
        )
        hint.setAlignment(Qt.AlignCenter)
        drop_layout.addWidget(hero)
        drop_layout.addWidget(title)
        drop_layout.addWidget(self.choose_button, alignment=Qt.AlignCenter)
        drop_layout.addWidget(hint)
        layout.addWidget(drop, 1)
        layout.addStretch(1)
        self.stack.addWidget(page)
        self.empty_page = page
        self.choose_button.clicked.connect(self.choose_files)

    def _build_ready(self) -> None:
        page, layout = _scroll_page()
        self._header(layout, "Markdown→PDF", "用紙と文字の大きさを選んで、PDFに変換します。")

        body = QHBoxLayout()
        body.setSpacing(SPACING.lg)
        left = QVBoxLayout()
        left.setSpacing(SPACING.sm)
        left.addWidget(_label("ファイル", "SectionTitle"))
        self.file_list = QListWidget()
        self.file_list.setObjectName("PdfList")
        self.file_list.setAccessibleName(tr("Markdownファイル"))
        self.file_list.setMinimumHeight(FILE_ROW_HEIGHT * 3 + 8)
        self.file_list.currentRowChanged.connect(lambda _row: self._preview_timer.start())
        left.addWidget(self.file_list, 1)
        buttons = QHBoxLayout()
        self.add_button = QPushButton("ファイルを追加")
        self.remove_button = QPushButton("選択を削除")
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        left.addLayout(buttons)

        left.addSpacing(SPACING.md)
        left.addWidget(_label("出力", "SectionTitle"))
        form = form_layout()
        self.page_size_combo = QComboBox()
        for key in PAGE_SIZES:
            self.page_size_combo.addItem(key, key)
        form.addRow("用紙", self.page_size_combo)
        self.font_size_combo = QComboBox()
        for key in FONT_SIZES:
            self.font_size_combo.addItem(FONT_SIZE_LABELS[key], key)
        form.addRow("文字の大きさ", self.font_size_combo)
        self.page_numbers_check = QCheckBox("ページ番号を入れる")
        form.addRow("", self.page_numbers_check)
        self.next_to_source_check = QCheckBox("元のファイルと同じフォルダに保存")
        form.addRow("保存先", self.next_to_source_check)
        self.output_folder_row = QWidget()
        folder_layout = QHBoxLayout(self.output_folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        self.output_folder = QLineEdit()
        self.output_folder.setAccessibleName(tr("保存先フォルダ"))
        self.browse_button = QPushButton("参照")
        folder_layout.addWidget(self.output_folder, 1)
        folder_layout.addWidget(self.browse_button)
        form.addRow("", self.output_folder_row)
        left.addLayout(form)
        body.addLayout(left, 1)

        self.preview = PreviewPane(tr("プレビュー（1ページ目）"))
        self.preview.setMinimumWidth(320)
        self.preview.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        body.addWidget(self.preview, 1)
        layout.addLayout(body, 1)

        actions = QHBoxLayout()
        self.status = _label("", "Hint", wrap=True)
        self.convert_button = QPushButton("PDFに変換")
        self.convert_button.setObjectName("PrimaryButton")
        actions.addWidget(self.status, 1)
        actions.addWidget(self.convert_button)
        layout.addLayout(actions)
        self.stack.addWidget(page)
        self.ready_page = page

        self.add_button.clicked.connect(self.add_files)
        self.remove_button.clicked.connect(self.remove_selected)
        self.browse_button.clicked.connect(self._browse_output)
        self.convert_button.clicked.connect(self.convert)

    def _build_done(self) -> None:
        page, layout = _scroll_page()
        self.done_title = _label("", "PageTitle", wrap=True)
        self.done_text = _label("", "SecondaryText", wrap=True)
        layout.addWidget(self.done_title)
        layout.addWidget(self.done_text)

        body = QHBoxLayout()
        body.setSpacing(SPACING.lg)
        left = QVBoxLayout()
        left.setSpacing(SPACING.sm)
        left.addWidget(_label("作成したPDF", "SectionTitle"))
        self.result_rows = QVBoxLayout()
        self.result_rows.setSpacing(SPACING.sm)
        left.addLayout(self.result_rows)
        left.addStretch(1)
        body.addLayout(left, 1)
        self.done_preview = PreviewPane(tr("プレビュー（1ページ目）"))
        self.done_preview.setMinimumWidth(320)
        body.addWidget(self.done_preview, 1)
        layout.addLayout(body, 1)

        actions = QHBoxLayout()
        self.again_button = QPushButton("別のファイルを変換")
        self.change_button = QPushButton("設定を変えて変換し直す")
        self.translate_button = QPushButton("PDF翻訳で開く")
        self.folder_button = QPushButton("フォルダを開く")
        self.folder_button.setObjectName("PrimaryButton")
        actions.addWidget(self.again_button)
        actions.addWidget(self.change_button)
        actions.addStretch(1)
        actions.addWidget(self.translate_button)
        actions.addWidget(self.folder_button)
        layout.addLayout(actions)
        self.stack.addWidget(page)
        self.done_page = page

        self.again_button.clicked.connect(self.reset)
        self.change_button.clicked.connect(lambda: self.stack.setCurrentWidget(self.ready_page))
        self.translate_button.clicked.connect(
            lambda: self.translate_requested.emit([r.output for r in self.results])
        )
        self.folder_button.clicked.connect(self._open_folder)

    # options ------------------------------------------------------------------

    def _load_options(self) -> None:
        s = self.settings
        self._set_combo(self.page_size_combo, s.value("markdown/page_size", "A4"))
        self._set_combo(self.font_size_combo, s.value("markdown/font_size", "normal"))
        self.page_numbers_check.setChecked(s.value("markdown/page_numbers", True, type=bool))
        self.next_to_source_check.setChecked(s.value("markdown/next_to_source", True, type=bool))
        self.output_folder.setText(
            str(s.value("markdown/output_dir", "") or Path.home() / "Documents")
        )
        self.output_folder_row.setVisible(not self.next_to_source_check.isChecked())

    def _save_options(self) -> None:
        s = self.settings
        s.setValue("markdown/page_size", self.page_size_combo.currentData())
        s.setValue("markdown/font_size", self.font_size_combo.currentData())
        s.setValue("markdown/page_numbers", self.page_numbers_check.isChecked())
        s.setValue("markdown/next_to_source", self.next_to_source_check.isChecked())
        s.setValue("markdown/output_dir", self.output_folder.text())

    @staticmethod
    def _set_combo(combo, value) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))

    def _options_changed(self, *_args) -> None:
        self.output_folder_row.setVisible(not self.next_to_source_check.isChecked())
        self._save_options()
        self._preview_timer.start()

    def options(self) -> MarkdownPdfOptions:
        return MarkdownPdfOptions(
            page_size=str(self.page_size_combo.currentData()),
            font_size=str(self.font_size_combo.currentData()),
            page_numbers=self.page_numbers_check.isChecked(),
        )

    def output_dir(self, source: Path) -> Path:
        if self.next_to_source_check.isChecked():
            return source.parent
        return Path(self.output_folder.text())

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, tr("保存先を選択"), self.output_folder.text()
        )
        if folder:
            self.output_folder.setText(folder)
            self._save_options()

    # files --------------------------------------------------------------------

    def choose_files(self) -> None:
        paths = self._ask_files()
        if paths:
            self.set_sources(paths)

    def add_files(self) -> None:
        paths = self._ask_files()
        if paths:
            self.add_sources(paths)

    def _ask_files(self) -> list[Path]:
        start = str(self.settings.value("markdown/last_dir", ""))
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Markdownを選択"), start, f"{FILE_FILTER};;{tr('すべてのファイル')} (*)"
        )
        return [Path(path) for path in paths]

    def set_sources(self, paths: list[Path]) -> bool:
        self.sources = []
        return self.add_sources(paths)

    def add_sources(self, paths: list[Path]) -> bool:
        added = False
        for path in paths:
            if path.is_file() and is_markdown(path) and path not in self.sources:
                self.sources.append(path)
                added = True
        if self.sources:
            self.settings.setValue("markdown/last_dir", str(self.sources[-1].parent))
        self._refresh_sources()
        return added

    def remove_selected(self) -> None:
        row = self.file_list.currentRow()
        if 0 <= row < len(self.sources):
            del self.sources[row]
        self._refresh_sources()

    def reset(self) -> None:
        self.sources = []
        self.results = []
        self._refresh_sources()

    def _refresh_sources(self) -> None:
        current = self.file_list.currentRow()
        self.file_list.blockSignals(True)
        self.file_list.clear()
        for path in self.sources:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, str(path))
            item.setData(Qt.AccessibleTextRole, path.name)
            item.setToolTip(str(path))
            item.setSizeHint(QSize(0, FILE_ROW_HEIGHT))
            self.file_list.addItem(item)
            self.file_list.setItemWidget(item, _file_list_row(path.name, str(path.parent)))
        if self.sources:
            self.file_list.setCurrentRow(min(max(0, current), len(self.sources) - 1))
        self.file_list.blockSignals(False)
        count = len(self.sources)
        self.remove_button.setEnabled(count > 0)
        self.convert_button.setEnabled(count > 0)
        self.convert_button.setText(
            tr("PDFに変換") if count <= 1 else tr("{count}件をPDFに変換").format(count=count)
        )
        self.status.setText("")
        if not count:
            self.stack.setCurrentWidget(self.empty_page)
            return
        self.stack.setCurrentWidget(self.ready_page)
        self._preview_timer.start()

    def _update_preview(self) -> None:
        row = self.file_list.currentRow()
        if not 0 <= row < len(self.sources):
            self.preview.image.clear()
            return
        source = self.sources[row]
        target = Path(self._preview_dir.name) / "preview.pdf"
        try:
            convert_markdown(source, target, self.options())
        except Exception:
            logging.getLogger("lectavo").exception("Markdown preview failed")
            self.preview.set_pixmap(None)
            return
        self.preview.set_pixmap(
            render_pdf_page(target, 0, PREVIEW_HEIGHT, self.devicePixelRatioF())
        )

    # converting ---------------------------------------------------------------

    def convert(self) -> None:
        if not self.sources:
            return
        if not self.next_to_source_check.isChecked() and not self.output_folder.text().strip():
            QMessageBox.warning(self, tr("保存先を選択"), tr("保存先のフォルダを選んでください。"))
            return
        options = self.options()
        self.results = []
        self.failures = []
        self.convert_button.setEnabled(False)
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for index, source in enumerate(self.sources, start=1):
                self.status.setText(
                    tr("変換中 {index} / {count}: {name}").format(
                        index=index, count=len(self.sources), name=source.name
                    )
                )
                QApplication.processEvents()
                folder = self.output_dir(source)
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    result = convert_markdown(source, output_path_for(source, folder), options)
                except Exception as exc:
                    logging.getLogger("lectavo").exception("Markdown conversion failed")
                    self.failures.append((source, str(exc) or exc.__class__.__name__))
                    continue
                self.results.append(result)
                self.history_entry.emit(
                    {
                        "name": source.name,
                        "path": str(source),
                        "output": str(result.output.parent),
                        "status": "PDFに変換済み",
                        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    }
                )
        finally:
            QGuiApplication.restoreOverrideCursor()
            self.convert_button.setEnabled(True)
        if not self.results:
            message = "\n".join(f"{path.name}: {error}" for path, error in self.failures)
            QMessageBox.warning(self, tr("変換できませんでした"), message)
            self.status.setText("")
            return
        self._show_done()

    def _show_done(self) -> None:
        count = len(self.results)
        self.done_title.setText(
            tr("PDFを作成しました")
            if count == 1
            else tr("{count}件のPDFを作成しました").format(count=count)
        )
        notes = []
        if self.failures:
            notes.append(
                tr("変換できなかったファイル: {names}").format(
                    names="、".join(path.name for path, _error in self.failures)
                )
            )
        self.done_text.setText(" ".join(notes) or tr("保存先に書き出しました。"))
        while self.result_rows.count():
            item = self.result_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for result in self.results:
            self.result_rows.addWidget(self._result_row(result))
        first = self.results[0]
        self.done_preview.set_pixmap(
            render_pdf_page(first.output, 0, PREVIEW_HEIGHT, self.devicePixelRatioF())
        )
        self.stack.setCurrentWidget(self.done_page)

    def _result_row(self, result: MarkdownPdfResult) -> QWidget:
        row = QFrame()
        row.setObjectName("SoftPanel")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(_label(result.output.name, "FileName"))
        detail = tr("{pages}ページ · {folder}").format(
            pages=result.pages, folder=result.output.parent
        )
        text.addWidget(_label(detail, "SecondaryText", wrap=True))
        warnings = []
        if result.missing_images:
            warnings.append(
                tr("見つからない画像 {count}件").format(count=len(result.missing_images))
            )
        if result.remote_images:
            warnings.append(
                tr("インターネット上の画像 {count}件は入れていません").format(
                    count=len(result.remote_images)
                )
            )
        if warnings:
            note = _label(" · ".join(warnings), "Hint", wrap=True)
            note.setToolTip("\n".join(result.missing_images + result.remote_images))
            text.addWidget(note)
        layout.addLayout(text, 1)
        open_button = QPushButton("開く")
        open_button.clicked.connect(
            lambda _=False, path=result.output: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(path))
            )
        )
        layout.addWidget(open_button, 0, Qt.AlignVCenter)
        return row

    def _open_folder(self) -> None:
        if self.results:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.results[0].output.parent)))

    # drag and drop ------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        if any(is_markdown(Path(url.toLocalFile())) for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
        files = [path for path in paths if is_markdown(path)]
        if files:
            if self.stack.currentWidget() is self.ready_page and self.sources:
                self.add_sources(files)
            else:
                self.set_sources(files)
            event.acceptProposedAction()

    def shutdown(self) -> None:
        self._preview_dir.cleanup()
