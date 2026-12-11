"""The check after translating: is everything translated, and does it still fit?

Problems in an answer (left untranslated, cut short, garbled symbols) are found
while translating, so the engine can be asked again. What is left, and layout
problems (text that does not fit, boxes that overlap, a translation hiding a
formula, prose that was skipped), is reported page by page.
"""

from __future__ import annotations

import re

from movie_slide_notes.pdf_translate.markup import strip_tags
from movie_slide_notes.pdf_translate.models import KeptText, PageInfo, QualityIssue, TextBlock

MESSAGES = {
    "untranslated": "翻訳されていない段落があります",
    "incomplete": "訳文が原文より大幅に短く、一部が抜けている可能性があります",
    "garbled": "訳文に文字化けした記号が含まれています",
    "terms_moved": "化学式などが訳文の中に入らず、段落の最後にまとめて置かれています",
    "overflow": "訳文が枠に収まりきらず、はみ出しています",
    "shrunk": "訳文を枠に収めるため、文字がかなり小さくなっています",
    "overlap": "訳文の枠が重なっています",
    "covers_formula": "訳文の下に、原文のまま残す数式や記号が隠れています",
    "prose_skipped": "参考文献と判断して訳さなかった文章があります（本文の可能性があります）",
}
# Kinds found in an answer, which asking again can fix.
ANSWER_KINDS = ("untranslated", "incomplete", "garbled")

_GARBLED = re.compile(r"[¼ðÞþÀ]|\(cid:\d+\)|([ﬀﬁﬂﬃﬄ])\1\1")
_WORD = re.compile(r"[^\W\d_]{2,}")
_INITIAL = re.compile(r"(?<![A-Za-z])[A-Z]\.(?=[\s,])")
_SENTENCE_END = re.compile(r"[.!?。](?:\s|$)")
# A translation shrunk below this share of the original size is reported.
SHRUNK = 0.6
OVERLAP = 0.15
HIDDEN = 0.3


_KANA = re.compile(r"[\u3040-\u30ff]")
_HAN = re.compile(r"[\u3400-\u9fff]")
_HANGUL = re.compile(r"[\uac00-\ud7af]")
# Links and addresses are not words of a sentence.
_LINK = re.compile(r"(?:https?://|www\.|doi\.org)\S*|\S+@\S+")
_TARGET_SCRIPT = {"ja": _KANA, "zh-Hans": _HAN, "zh-Hant": _HAN, "ko": _HANGUL}


def reads_as_sentences(text: str) -> bool:
    """Running prose: mostly lowercase words, unlike names, titles or reference entries."""
    text = _LINK.sub(" ", text)
    words = re.findall(r"[^\W\d_][^\W\d_'’-]*", text)
    if len(words) < 6:
        return False
    lowercase = sum(1 for word in words if word[0].islower())
    initials = len(_INITIAL.findall(text))
    return lowercase / len(words) >= 0.5 and initials / len(words) < 0.06


def answer_problem(source: str, answer: str, target: str) -> str:
    """The kind of problem with one translated block, or "" when it looks fine.

    Names, titles, addresses and reference entries legitimately come back as
    they are, so only running sentences count as untranslated.
    """
    from movie_slide_notes.pdf_translate.pipeline import misaligned

    plain_source = strip_tags(source).strip()
    plain = strip_tags(answer).strip()
    if not plain:
        return "untranslated" if plain_source else ""
    if _GARBLED.search(plain) and not _GARBLED.search(plain_source):
        return "garbled"
    if reads_as_sentences(plain_source):
        same = re.sub(r"\s+", " ", plain) == re.sub(r"\s+", " ", plain_source)
        # A target with its own script must show at least some of it (kana for Japanese).
        script = _TARGET_SCRIPT.get(target)
        no_target_script = script is not None and not script.search(plain)
        if same or no_target_script:
            return "untranslated"
    if misaligned([source], [answer]):
        return "incomplete"
    return ""


def _area(rect) -> float:
    x0, y0, x1, y1 = rect
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def _overlap(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _rect(item) -> tuple[float, float, float, float]:
    return (item.x0, item.y0, item.x1, item.y1)


def looks_like_prose(text: str) -> bool:
    """Running sentences rather than a list of authors, journals and years."""
    words = text.split()
    if len(words) < 12:
        return False
    initials = len(_INITIAL.findall(text))
    sentences = len(_SENTENCE_END.findall(text))
    return initials / len(words) < 0.06 and sentences >= 1


def _fit_issue(block: TextBlock, script: str) -> str:
    from movie_slide_notes.pdf_translate import writer

    font = writer.block_font(block, script)
    text, spans = writer.encode_scripts(block.translated)
    fitted = writer.fit_text(text, font, block, spans)
    needed = fitted.size + (len(fitted.lines) - 1) * fitted.size * fitted.leading
    room = max(block.height, block.font_size) + 0.5
    if fitted.size <= writer.MIN_FONT_SIZE + 0.01 and needed > room + 0.5 * fitted.size:
        return "overflow"
    if fitted.size < SHRUNK * block.font_size:
        return "shrunk"
    return ""


def review(pages: list[PageInfo], script: str = "ja") -> list[QualityIssue]:
    """Issues per page of the translated PDF, in page order."""
    issues: list[QualityIssue] = []

    def add(position: int, kind: str, rect) -> None:
        issues.append(QualityIssue(position, kind, MESSAGES[kind], tuple(rect)))

    for position, page in enumerate(pages):
        blocks = [block for block in page.blocks if block.translated.strip()]
        for block in blocks:
            if block.warning:
                add(position, block.warning, _rect(block))
            kind = _fit_issue(block, script)
            if kind:
                add(position, kind, _rect(block))
        for i, first in enumerate(blocks):
            for second in blocks[i + 1 :]:
                shared = _overlap(_rect(first), _rect(second))
                smaller = min(_area(_rect(first)), _area(_rect(second)))
                if smaller and shared > OVERLAP * smaller:
                    add(position, "overlap", _union(_rect(first), _rect(second)))
        for kept in page.kept:
            issue = _kept_issue(kept, blocks)
            if issue:
                add(position, issue, _rect(kept))
    return issues


def _kept_issue(kept: KeptText, blocks: list[TextBlock]) -> str:
    area = _area(_rect(kept))
    if area and kept.reason in ("formula", "label"):
        hidden = max((_overlap(_rect(kept), _rect(block)) for block in blocks), default=0.0)
        if hidden > HIDDEN * area:
            return "covers_formula"
    if kept.reason == "reference" and looks_like_prose(kept.text):
        return "prose_skipped"
    return ""


def _union(a, b) -> tuple[float, float, float, float]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def summary(issues: list[QualityIssue]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.kind] = counts.get(issue.kind, 0) + 1
    return counts
