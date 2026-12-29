"""What keeps a note without any found fault from the label "good": the reasons for "likely".

A note is confirmed when the second reading of the pages, used alone, gives the same note, and nothing in it looks misread.
`words.txt` holds words that both a dictionary and our own notes contain; a word outside it may be right, so it is only a doubt.
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from ..model import Block, Issue, Note

_WORDS = frozenset(Path(__file__).with_name("words.txt").read_text(encoding="utf-8").split())
_NUMBER = re.compile(r"\d[\d,.]*")
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_MISREAD_DATE = re.compile(rf"(?:\b\d[a-z|!\]]|\b[lI|\]]{{1,2}}|\b\d?[a-z]\d)\s*{_MONTH}\b(?!-)|\b(?:19|20)\d[a-z|!\]]|\b20[lI|!\]]\d", re.I)
_ORDINAL = re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)\s", re.I)
_ODD_FIGURE = re.compile(r"^\(?[£$€]?[\d,.]*\d[}\]|{;:_~*'’‘\"]$|^[\d,.]*[A-Za-z|\]\[!][\d,.]*\d[\d,.]*$")
_STRAY_END = re.compile(r"\w\s+[)(\]\[}{|.,;:_~*'\"-]{1,2}$")
# the usual look-alikes; only used to tell a misread capitalised word from a name
_LOOK = (("l", "i"), ("t", "i"), ("e", "i"), ("i", "l"), ("i", "t"), ("t", "f"), ("c", "e"), ("e", "c"), ("g", "c"), ("s", "b"),
         ("h", "li"), ("n", "ri"), ("m", "in"), ("m", "rn"), ("rn", "m"), ("o", "c"), ("u", "ti"), ("sil", "sh"))


def _blocks(note: Note) -> list[Block]:
    return [block for part in (note, *note.subsections) for block in part.blocks]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _numbers(texts) -> Counter:
    return Counter(found.strip(".,").replace(",", "") for text in texts for found in _NUMBER.findall(text))


def _misread_word(text: str) -> str:
    """The first word that is probably misread, "" if none. A capitalised word counts only if one look-alike explains it."""
    for word in re.findall(r"(?<![\w'’@./-])[A-Za-z|]{4,}(?![\w@/])", text):
        low = word.lower()
        if low in _WORDS or (low.endswith("s") and low[:-1] in _WORDS):
            continue
        if word[0].islower():
            return word
        for wrong, right in _LOOK:
            at = low.find(wrong)
            while at >= 0:
                if low[:at] + right + low[at + len(wrong):] in _WORDS:
                    return word
                at = low.find(wrong, at + 1)
    return ""


def _looks_misread(note: Note) -> list[str]:
    blocks = _blocks(note)
    tables = [block for block in blocks if block.type == "table"]
    texts = [block.text for block in blocks if block.type == "text"]
    names = [note.title, *(part.heading for part in note.subsections), *(table.label for table in tables),
             *(header for table in tables for header in table.headers), *(row[0] for table in tables for row in table.rows)]
    found = []
    word = next(filter(None, map(_misread_word, names + texts)), "")
    if word:
        found.append(f"unusual word: {word}")
    dated = next((name for name in names if _MISREAD_DATE.search(_ORDINAL.sub("1 ", name))), "")
    if dated:
        found.append(f"unusual date: {dated}")
    if any(_ODD_FIGURE.search(cell.strip()) for table in tables for row in table.rows for cell in row[1:]):
        found.append("unusual sign in a figure")
    if any(_STRAY_END.search(row[0]) and not any(cell.strip() for cell in row[1:]) for table in tables for row in table.rows):
        found.append("a figure may be lost")
    if any(len(text.split()) <= 2 and not text.endswith(":") for text in texts):
        found.append("very short text")
    if len(note.subsections) >= 8:
        found.append("many subheadings")
    return found


def _same_text(first: Note, second: Note) -> bool:
    a, b = (_plain(" ".join(block.text for block in _blocks(note) if block.type == "text")) for note in (first, second))
    if a == b:
        return True
    if len(a) > 6000:       # word by word is fast enough for long notes
        a, b = (" ".join(block.text for block in _blocks(note) if block.type == "text").lower().split() for note in (first, second))
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.97


def _differences(note: Note, other: Note | None) -> list[str]:
    if other is None:
        return ["the second reading alone does not find this note"]
    def tables(n: Note) -> list[Block]:
        return [block for block in _blocks(n) if block.type == "table"]
    def figures(n: Note) -> Counter:
        return _numbers(cell for table in tables(n) for row in table.rows for cell in row[1:])
    def written(n: Note) -> Counter:
        return _numbers(block.text for block in _blocks(n) if block.type == "text")
    parts = []
    if figures(note) != figures(other):
        parts.append("figures")
    if [len(table.rows) for table in tables(note)] != [len(table.rows) for table in tables(other)]:
        parts.append("rows")
    if [_plain(part.heading)[:10] for part in note.subsections] != [_plain(part.heading)[:10] for part in other.subsections]:
        parts.append("subheadings")
    if written(note) != written(other) or not _same_text(note, other):
        parts.append("text")
    return [f"the two readings differ: {', '.join(parts)}"] if parts else []


def _partner(note: Note, others: list[Note]) -> Note | None:
    same = [other for other in others if other.number == note.number] or [
        other for other in others if _plain(other.title) == _plain(note.title)]
    return min(same, key=lambda other: abs(other.page - note.page)) if same else None


def doubts(notes: list[Note], second: list[Note] | None) -> list[Issue]:
    """One "not_confirmed" issue per doubt. `second`: the notes built from the second reading alone; None if there is none."""
    issues = []
    for index, note in enumerate(notes):
        found = _looks_misread(note)
        found += ["read only once"] if second is None else _differences(note, _partner(note, second))
        issues += [Issue("not_confirmed", detail, "warn", note.page, index) for detail in found]
    return issues
