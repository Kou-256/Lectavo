"""The check after translating: untranslated text, cut-short answers, layout problems."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_pdf_translate import make_paper

from movie_slide_notes.pdf_translate.engines import Engine, EngineConfig
from movie_slide_notes.pdf_translate.models import (
    KeptText,
    PageInfo,
    PdfTranslationOptions,
    TextBlock,
)
from movie_slide_notes.pdf_translate.pipeline import translate_pdf
from movie_slide_notes.pdf_translate.quality import answer_problem, looks_like_prose, review

SOURCE = (
    "Rare-earth doped phosphors are widely used in lighting and display applications "
    "because of their sharp emission lines and high quantum efficiency."
)
GOOD = "希土類を添加した蛍光体は、鋭い発光線と高い量子効率のため、照明や表示に広く使われている。"


def block(x0, y0, x1, y1, translated=GOOD, size=10.0):
    item = TextBlock(0, x0, y0, x1, y1, SOURCE, size)
    item.translated = translated
    return item


class AnswerTests(unittest.TestCase):
    def test_answers_are_judged(self) -> None:
        self.assertEqual(answer_problem(SOURCE, GOOD, "ja"), "")
        self.assertEqual(answer_problem(SOURCE, SOURCE, "ja"), "untranslated")
        self.assertEqual(answer_problem(SOURCE, "", "ja"), "untranslated")
        self.assertEqual(answer_problem(SOURCE, "希土類の蛍光体。", "ja"), "incomplete")
        self.assertEqual(answer_problem(SOURCE, GOOD + " ¼ ð", "ja"), "garbled")
        # Latin-script targets cannot be told apart by script; only a copy counts.
        french = "Les luminophores dopés aux terres rares sont largement utilisés."
        self.assertEqual(answer_problem(SOURCE, french + " " + french, "fr"), "")
        self.assertEqual(answer_problem(SOURCE, SOURCE, "fr"), "untranslated")

    def test_prose_and_reference_lists_are_told_apart(self) -> None:
        self.assertTrue(looks_like_prose(SOURCE + " This was supported by a grant."))
        reference = (
            "14 Y. W. Zhao, F. Q. Zhang and X. M. Zhang, ACS Appl. Mater. Interfaces, "
            "2016, 8, 24123-24130."
        )
        self.assertFalse(looks_like_prose(reference))


class LayoutReviewTests(unittest.TestCase):
    def test_layout_problems_are_reported_with_their_page(self) -> None:
        page = PageInfo(index=0, width=595, height=842)
        fine = block(60, 700, 290, 760)
        overflowing = block(60, 600, 120, 612, GOOD * 6)
        first, second = block(300, 600, 520, 680), block(310, 610, 530, 690)
        hidden = KeptText(0, 320, 620, 400, 640, "x = y + 1", "formula")
        skipped = KeptText(0, 60, 100, 290, 200, SOURCE + " It worked.", "reference")
        warned = block(60, 300, 290, 360)
        warned.warning = "terms_moved"
        page.blocks = [fine, overflowing, first, second, warned]
        page.kept = [hidden, skipped]
        other = PageInfo(index=1, width=595, height=842)
        other.blocks = [block(60, 700, 290, 760)]
        issues = review([page, other], "ja")
        kinds = sorted(issue.kind for issue in issues)
        self.assertEqual(
            kinds, ["covers_formula", "overflow", "overlap", "prose_skipped", "terms_moved"]
        )
        self.assertTrue(all(issue.page == 0 for issue in issues))
        self.assertTrue(all(issue.message for issue in issues))


class RetryTests(unittest.TestCase):
    def test_an_untranslated_answer_is_asked_again(self) -> None:
        class EchoOnceEngine(Engine):
            """Hands back the English the first time, Japanese when asked again."""

            def __init__(self):
                super().__init__(EngineConfig("local"))
                self.asked: dict[str, int] = {}

            def translate(self, texts, style, context="", source="auto", target="ja"):
                answers = []
                for text in texts:
                    count = self.asked.get(text, 0)
                    self.asked[text] = count + 1
                    if count == 0 and len(text) > 60:
                        answers.append(text)
                    else:
                        answers.append(
                            "希土類添加蛍光体の発光特性を調べた。" * max(1, len(text) // 40)
                        )
                return answers

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "paper.pdf"
            make_paper(source, pages=1)
            engine = EchoOnceEngine()
            result = translate_pdf(source, Path(folder), PdfTranslationOptions(), engine, "echo")
        self.assertTrue(any(count >= 2 for count in engine.asked.values()))
        self.assertFalse([i for i in result.issues if i.kind == "untranslated"], result.issues)

    def test_an_answer_that_stays_untranslated_is_reported(self) -> None:
        class EchoEngine(Engine):
            def __init__(self):
                super().__init__(EngineConfig("local"))

            def translate(self, texts, style, context="", source="auto", target="ja"):
                return list(texts)

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "paper.pdf"
            make_paper(source, pages=1)
            result = translate_pdf(source, Path(folder), PdfTranslationOptions(), EchoEngine(), "x")
        self.assertTrue([i for i in result.issues if i.kind == "untranslated"], result.issues)


if __name__ == "__main__":
    unittest.main()


class NotProseTests(unittest.TestCase):
    def test_names_titles_links_and_references_may_come_back_unchanged(self) -> None:
        for text in (
            "Yu Kitamura, Hiroki Toshima, Akihiro Inokuchi and Daisuke Tanaka",
            "Japanese Journal of Applied Physics 62, 117001 (2023) https://doi.org/10.35848/1347-4065/ad0206",
            "E-mail: takahashi.ryota@nihon-u.ac.jp",
            "Critical Review—Data-Driven Discovery of Novel Phosphors Shuxing Li and Rong-Jun Xie",
            "38 Y. Naito, M. Kondo, Y. Nakamura, N. Shida and M. Atobe, Chem. Commun., 2019",
        ):
            self.assertEqual(answer_problem(text, text, "ja"), "", text)
        mixed = "本研究は、JSPS KAKENHI（Grant No. 20H02577）、JST PRESTOの支援を受けた。"
        self.assertEqual(
            answer_problem(
                "This work was supported by JSPS KAKENHI and JST PRESTO grants.", mixed, "ja"
            ),
            "",
        )
