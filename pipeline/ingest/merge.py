"""Join two readings of the same pages. The first stays the text; the second only fills gaps and marks doubt.

Added:   a lone note number in the left margin, or an amount, where the first OCR read nothing at all.
Joined:  a figure the first OCR split into pieces ("9, 036") when the second read it whole.
Form:    same digits, but only the second has them as an amount ("2.076" / "2,076", "{3,186}" / "(3,186)"), or "|" / "1".
         The better form is used, the other reading is kept in `Word.alt`.
Slip:    other digits, but the second reading cannot be a figure ("86,38" for "386,382"): ignored.
Agreed:  both read the same digits: the confidence of the word is raised to AGREED, whatever the first OCR thought of it.
Doubt:   other digits. The first reading stays, the other goes to `Word.alt`; `tiebreak` and the figure pass decide.
"""
from __future__ import annotations

import re
from collections import Counter

from ..model import Document, Line, Page, Word

NOTE_NUMBER = re.compile(r"\d{1,2}(?:\.\d{1,2})?[.)]?")
AMOUNT = re.compile(r"\(?[£$€]?\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\)?|\(?[£$€]?\d{2,}\)?")
SINGLE_DIGIT = re.compile(r"£?\d")
UNSURE = 40.0      # below this a lone sign of the first OCR ("|", "OO") is a guess; a digit of the second OCR is better


WELL_FORMED = re.compile(r"\(?[£$€]?-?\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\)?")   # an amount with its thousands separators
SMALL_DECIMAL = re.compile(r"\d{1,2}\.\d{1,2}")
AGREED = 95.0      # confidence of a figure that two OCRs read alike
ONE_LOOKALIKES = {"|", "I", "l", "i", "]", "["}


def _same_place(a: Word, b: Word, share: float) -> bool:
    x = min(a.x1, b.x1) - max(a.x0, b.x0)
    y = min(a.y1, b.y1) - max(a.y0, b.y0)
    return x > share * min(a.x1 - a.x0, b.x1 - b.x0) and y > share * min(a.y1 - a.y0, b.y1 - b.y0)


def _touches(a: Word, b: Word) -> bool:
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


def _line_at(page: Page, word: Word) -> Line | None:
    middle = (word.y0 + word.y1) / 2
    lines = [l for l in page.lines if l.y0 <= middle <= l.y1]
    return min(lines, key=lambda l: abs((l.y0 + l.y1) / 2 - middle), default=None)


def _single_digit_column(page: Page, other: Page, line: Line, word: Word) -> bool:
    """A lone digit is safe only when a nearby row identifies its numeric column."""
    if word.x0 <= page.width / 2 or re.match(r"\s*(?:page|note)\b", line.text, re.I):
        return False
    names = [w for w in line.words if w.x1 <= word.x0 and re.search(r"[A-Za-z]{2}", w.text)]
    if not names or word.x0 - max(w.x1 for w in names) < .05 * page.width:
        return False
    other_line = _line_at(other, word)
    if other_line and any(w.x0 >= word.x1 and re.search(r"[A-Za-z]{2}", w.text) for w in other_line.words):
        return False

    for source in (page, other):
        lines = sorted(source.lines, key=lambda l: (l.y0 + l.y1) / 2)
        current = min(range(len(lines)), key=lambda i: abs((lines[i].y0 + lines[i].y1) / 2 - (word.y0 + word.y1) / 2))
        for i in range(max(0, current - 3), min(len(lines), current + 4)):
            if i == current:
                continue
            if abs((lines[i].y0 + lines[i].y1 - word.y0 - word.y1) / 2) > .08 * page.height:
                continue
            for anchor in lines[i].words:
                is_column_mark = AMOUNT.fullmatch(anchor.text) or re.fullmatch(r"[£$€]", anchor.text)
                if is_column_mark and abs(anchor.x1 - word.x1) <= .025 * page.width:
                    return True
    return False


def _add(page: Page, other: Page, word: Word, cfg: dict) -> str:
    """Insert a word the first OCR missed, if it is clearly a note number or an amount beside other text."""
    line = _line_at(page, word)
    if line is None:
        return ""
    height = word.y1 - word.y0
    if NOTE_NUMBER.fullmatch(word.text) and word.x1 <= cfg["margin_width_share"] * page.width:
        if not (line.x0 > word.x1 and re.match(r"[A-Za-z(]", line.text)):
            return ""
        kind = "note number"
    elif AMOUNT.fullmatch(word.text) and word.x0 > line.x0 and height < .03 * page.height:
        kind = "amount"
    elif SINGLE_DIGIT.fullmatch(word.text) and height < .03 * page.height and _single_digit_column(page, other, line, word):
        kind = "single digit"
    else:
        return ""
    line.words = sorted([*line.words, word], key=lambda w: w.x0)
    return kind


def _join(page: Page, hits: list[Word]) -> Word:
    """Replace the pieces of one printed figure by a single word."""
    if len(hits) == 1:
        return hits[0]
    line = next((l for l in page.lines if all(any(w is h for w in l.words) for h in hits)), None)
    if line is None:
        return hits[0]
    whole = Word("".join(w.text for w in hits), hits[0].x0, min(w.y0 for w in hits), hits[-1].x1,
                 max(w.y1 for w in hits), min(w.conf for w in hits))
    line.words = sorted([w for w in line.words if not any(w is h for h in hits)] + [whole], key=lambda w: w.x0)
    return whole


def _slip(ours: str, theirs: str, conf: float) -> bool:
    """The second OCR clearly lost or garbled characters: ours is a proper amount or year, theirs cannot be one."""
    if conf < 70:
        return False
    core = theirs.strip("()£$€.-;:")
    possible = re.fullmatch(r"\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d{4,}", core)
    if WELL_FORMED.fullmatch(ours):
        return not possible
    return bool(re.fullmatch(r"(?:19|20)\d\d", ours)) and len(core) < 4 and ours.startswith(core)


def _compare(page: Page, hits: list[Word], word: Word) -> str:
    """Both read something here. Same digits: keep the better-written form. Other digits: note the doubt."""
    if any(re.search(r"\d", w.text) for w in hits):      # a dash beside a figure is the next column's nil, not part of it
        hits = [w for w in hits if not re.fullmatch(r"[-–—_.:]+", w.text)]
    ours, theirs = "".join(w.text for w in hits), word.text
    if not re.search(r"\d", theirs):
        return ""
    if ours == theirs:
        target = _join(page, hits)
        target.conf = max(target.conf, AGREED)
        return "joined" if len(hits) > 1 else ""
    if len(hits) == 1 and ours in ONE_LOOKALIKES and theirs.strip(".)") == "1":
        hits[0].text, hits[0].alt = theirs, ours
        return "form"
    if len(hits) == 1 and hits[0].conf < UNSURE and SINGLE_DIGIT.fullmatch(theirs) and hits[0].x0 > page.width / 2 \
            and re.fullmatch(r"[|\]\[lI—–_-]|[O0o]{2}", ours):
        hits[0].text, hits[0].alt = theirs, ours
        return "single digit"
    if not re.search(r"\d", ours) or re.search(r"[A-Za-z]{2}|\d[a-z]", ours):
        return ""
    digits = re.sub(r"\D", "", ours), re.sub(r"\D", "", theirs)
    if digits[0] == digits[1]:
        target = _join(page, hits)
        target.conf = max(target.conf, AGREED)
        if WELL_FORMED.fullmatch(theirs) and not WELL_FORMED.fullmatch(ours):
            target.text, target.alt = theirs, ours
            return "form"
        if target.text != theirs and SMALL_DECIMAL.fullmatch(theirs.strip(".")) and "." not in ours.strip("."):
            target.alt = theirs      # "13" or "1.3": only the numbering of the notes can tell
        return "joined" if len(hits) > 1 else ""
    if len(hits) > 1:      # one word over several: unclear which one differs
        return ""
    if _slip(ours, theirs, hits[0].conf):
        return "slip ignored"
    hits[0].alt, hits[0].doubt = theirs, True
    return "doubt"


def merge(first: Document, second: Document, cfg: dict) -> tuple[Document, Counter]:
    """Changes and returns `first`, with a count of what was done."""
    o, done = cfg["second_ocr"], Counter()
    for page, other in zip(first.pages, second.pages, strict=True):
        for word in [w for l in other.lines for w in l.words]:
            here = [w for l in page.lines for w in l.words]
            hits = sorted((w for w in here if _same_place(w, word, o["min_overlap"])), key=lambda w: w.x0)
            if hits:
                done[_compare(page, hits, word)] += 1
            elif not any(_touches(w, word) for w in here):
                done[_add(page, other, word, o)] += 1
    first.engine += " + " + second.engine
    del done[""]
    return first, done
