import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from movie_slide_notes.markdown_pdf import (
    MarkdownPdfOptions,
    build_document,
    convert_markdown,
    document_title,
    output_path_for,
    read_markdown,
    strip_front_matter,
)

SAMPLE = """---
title: hidden
---
# 講義ノート

これは**太字**と`code`を含む段落です。

| 名前 | 値 |
|---|---:|
| 帯域幅 | 10 MHz |

```python
print("こんにちは")
```

> 引用文です。

- [x] 完了したタスク

![図](figure.png)
![ない](missing.png)
![web](https://example.com/a.png)
"""


def pdf_text(path: Path) -> str:
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(path))
    try:
        return "".join(page.get_textpage().get_text_range() for page in document)
    finally:
        document.close()


class MarkdownPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        image = QImage(2000, 500, QImage.Format_RGB32)
        image.fill(QColor("#14a39b"))
        image.save(str(self.folder / "figure.png"))
        self.source = self.folder / "notes.md"
        self.source.write_text(SAMPLE, encoding="utf-8")

    def test_converts_tables_code_and_japanese_text_into_selectable_pdf(self) -> None:
        target = self.folder / "notes.pdf"
        with patch("urllib.request.urlopen") as urlopen:
            result = convert_markdown(self.source, target, MarkdownPdfOptions())
        urlopen.assert_not_called()  # web images are never fetched
        self.assertTrue(target.read_bytes().startswith(b"%PDF"))
        self.assertGreaterEqual(result.pages, 1)
        self.assertEqual(result.missing_images, ["missing.png"])
        self.assertEqual(result.remote_images, ["https://example.com/a.png"])
        text = pdf_text(target)
        for expected in ("講義ノート", "帯域幅", "10 MHz", "こんにちは", "引用文です"):
            self.assertIn(expected, text)
        # Kanji must copy as kanji, not as look-alike Kangxi radicals.
        self.assertFalse([c for c in text if 0x2E80 <= ord(c) <= 0x2FDF])
        self.assertNotIn("hidden", text)  # front matter is not printed
        self.assertFalse(target.with_name("notes.pdf.part").exists())

    def test_images_are_scaled_to_the_text_width(self) -> None:
        doc, styler = build_document(SAMPLE, self.folder, MarkdownPdfOptions())
        widths = []
        block = doc.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fmt = iterator.fragment().charFormat()
                if fmt.isImageFormat():
                    widths.append(fmt.toImageFormat().width())
                iterator += 1
            block = block.next()
        # Only the local figure is left, shrunk from 2000 px to the text width.
        self.assertEqual(len(widths), 1)
        self.assertAlmostEqual(widths[0], styler.text_width, places=3)

    def test_page_numbers_and_paper_size(self) -> None:
        long_text = "\n\n".join(f"段落 {index} " + "あ" * 200 for index in range(60))
        self.source.write_text(long_text, encoding="utf-8")
        a4 = convert_markdown(self.source, self.folder / "a4.pdf", MarkdownPdfOptions())
        a5 = convert_markdown(
            self.source, self.folder / "a5.pdf", MarkdownPdfOptions(page_size="A5")
        )
        self.assertGreater(a5.pages, a4.pages)
        self.assertIn(f"1 / {a4.pages}", pdf_text(a4.output))
        plain = convert_markdown(
            self.source, self.folder / "plain.pdf", MarkdownPdfOptions(page_numbers=False)
        )
        self.assertNotIn(f"1 / {plain.pages}", pdf_text(plain.output))

    def test_helpers(self) -> None:
        shift_jis = self.folder / "sjis.md"
        shift_jis.write_bytes("# 見出し\n本文".encode("cp932"))
        self.assertEqual(read_markdown(shift_jis), "# 見出し\n本文")
        self.assertEqual(strip_front_matter("---\na: 1\n---\n# x"), "# x")
        self.assertEqual(strip_front_matter("# x\n---\n"), "# x\n---\n")
        self.assertEqual(document_title("text\n# 題名 #\n", "fallback"), "題名")
        self.assertEqual(document_title("no heading", "fallback"), "fallback")
        first = output_path_for(self.source)
        self.assertEqual(first.name, "notes.pdf")
        first.write_bytes(b"x")
        self.assertEqual(output_path_for(self.source).name, "notes (2).pdf")


class MarkdownPdfPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_defaults_survive_building_the_page_and_files_are_converted(self) -> None:
        from movie_slide_notes.gui.markdown_pdf_page import MarkdownPdfPage

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            settings = QSettings(str(folder / "s.ini"), QSettings.IniFormat)
            page = MarkdownPdfPage(settings)
            # Filling the lists must not store empty values over the defaults.
            self.assertTrue(page.page_numbers_check.isChecked())
            self.assertTrue(page.next_to_source_check.isChecked())
            self.assertTrue(page.output_folder.text())

            source = folder / "memo.md"
            source.write_text("# メモ\n\n本文", encoding="utf-8")
            (folder / "other.txt").write_text("x", encoding="utf-8")
            self.assertTrue(page.set_sources([source, folder / "missing.md"]))
            self.assertEqual(page.sources, [source])
            entries = []
            page.history_entry.connect(entries.append)
            page.convert()
            self.assertTrue((folder / "memo.pdf").is_file())
            self.assertEqual(page.stack.currentWidget(), page.done_page)
            self.assertEqual(entries[0]["output"], str(folder))

            # An empty output folder is refused instead of writing to the working folder.
            page.next_to_source_check.setChecked(False)
            page.output_folder.setText("")
            with patch("movie_slide_notes.gui.markdown_pdf_page.QMessageBox.warning") as warn:
                page.convert()
            warn.assert_called_once()
            page.shutdown()
            del page, settings


if __name__ == "__main__":
    unittest.main()
