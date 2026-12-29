"""Very small companies print their notes on the balance sheet page itself. Used only if no notes were found elsewhere.

The notes start under a line "Notes" (or "Notes to the financial statements") anywhere on a page, or at a numbered heading
on a page titled "Balance sheet (continued)". They end where the directors' declarations begin.
"""
from __future__ import annotations

import re

from ...model import Document, Mark

_START = re.compile(r"^notes?(?:\s+to\s+the\s+(?:\w+\s+)?(?:accounts|statements))?\s*:?$", re.I)
_BALANCE = re.compile(r"balance sheet|statement of financial position", re.I)
_CONTINUED = re.compile(r"\(?continued\)?$", re.I)
_NUMBERED = re.compile(r"^(\d{1,2})[.)]?\s+([A-Z][A-Za-z].*)$")
_DECLARATION = re.compile(
    r"entitled to (?:the )?exemption|exempt(?:ion)? from (?:the )?(?:requirements|audit)|acknowledges? (?:their|his|her) responsibilit"
    r"|not required the company to obtain|approved (?:and authorised |by the )|prepared (?:and delivered )?in accordance with the (?:special )?provisions"
    r"|directors?['’]?s? (?:confirmations?|responsibilit|statement)|notes on pages? .*form", re.I)


def _title(text: str) -> bool:
    words = text.split()
    return (1 <= len(words) <= 10 and text[0].isupper() and not re.search(r"[.;,]$|[£$€]|\d", text)
            and sum(c.isalpha() for c in text) > 3 and not re.search(r"\b(?:limited|ltd|plc|llp)\b", text, re.I))


def _region(doc: Document) -> list[tuple[int, int]]:
    """(page number, line index) of the lines between the start of the notes and the declarations."""
    lines: list[tuple[int, int]] = []
    for page in doc.pages:
        top = [line.text.strip() for line in page.lines[:6]]
        if any(re.search(r"\bcontents\b", text, re.I) for text in top):
            continue
        header = next((i for i, text in enumerate(top) if _BALANCE.search(text)), None)
        continued = header is not None and bool(_CONTINUED.search(top[header]))
        started = bool(lines) and continued
        for index, line in enumerate(page.lines):
            text = line.text.strip()
            if not started:
                started = bool(_START.match(text)) or (
                    continued and index > header and line.x0 < .3 * page.width and bool(_NUMBERED.match(text)) and _title(text.lstrip("0123456789.) ")))
                if not started or _START.match(text):
                    continue
            if _DECLARATION.search(text):
                return lines
            if not (continued and index <= header):
                lines.append((page.number, index))
    return lines


def find_on_balance_sheet(doc: Document) -> list[Mark]:
    region = _region(doc)
    numbered, plain = [], []
    for position, (number, index) in enumerate(region):
        page = doc.pages[number - 1]
        text = page.lines[index].text.strip()
        if page.lines[index].x0 > .3 * page.width:
            continue
        match = _NUMBERED.match(text)
        if match and _title(match[2]):
            numbered.append(Mark("note", number, index, match[1], match[2]))
        following = region[position + 1] if position + 1 < len(region) else None
        if _title(text) and following and following[0] == number and len(page.lines[following[1]].text.split()) >= 5:
            if not plain or plain[-1].line != index - 1 or plain[-1].page != number:
                plain.append(Mark("note", number, index, "", text))
    notes = numbered or (plain if len(plain) > 1 else [])      # one line without a number may be anything
    if not notes:
        return []
    page, index = region[-1]
    if index + 1 < len(doc.pages[page - 1].lines):
        return [*notes, Mark("end", page, index + 1)]
    return [*notes, Mark("end", page + 1, 0)] if page < len(doc.pages) else notes
