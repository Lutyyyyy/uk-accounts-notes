"""Compare a filing with the same company's filing of the next year. Works on finished results only.

Accounts print each figure twice: in their own year and, a year later, as the comparative column.
Tables of movements have no year columns: there the closing balance ("At 31 December 2012") is the opening balance
of the next year ("At 1 January 2013").
    same          the figure is confirmed; a doubt about it is cleared
    one digit off one of the two was probably misread. If the other reading of a doubtful figure is the one
                  printed in the other filing, it is used and reported (`figure_settled`). Otherwise the note is
                  flagged (`year_differs`): on the side that its own sums do not prove, or on both.
    else          restated by the company, or not the same line: left alone
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from difflib import SequenceMatcher
from typing import Iterator

from ..model import Block, FilingResult, Issue
from .labels import label_notes
from .sums import amount, check_sums

_YEAR = re.compile(r"(?:19|20)\d\d")
_DATE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+((?:19|20)\d\d)", re.I)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


@dataclass
class Figure:
    note: int            # position in FilingResult.notes
    title: str
    item: str
    value: float
    block: Block
    row: int
    column: int

    @property
    def text(self) -> str:
        return self.block.rows[self.row][self.column]


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[a-z]+", text.lower()))


def _at_year_end(label: str, end: date) -> bool:
    """The row is dated at this year end or on the day after it."""
    days = {(end.day, end.month, end.year), ((end + timedelta(1)).day, (end + timedelta(1)).month, (end + timedelta(1)).year)}
    return any((int(d), _MONTHS.index(m.lower()) + 1, int(y)) in days for d, m, y in _DATE.findall(label))


def _balances(index: int, title: str, block: Block, end: date) -> list[Figure]:
    """Balances at this year end in a table of movements, named by their column."""
    out, width = [], max(map(len, block.rows), default=0)
    for r, row in enumerate(block.rows):
        if not _at_year_end(row[0], end):
            continue
        for c in range(1, len(row)):
            value = amount(row[c])
            if value is not None:
                name = _plain(block.headers[c]) if width > 2 and c < len(block.headers) else ""
                out.append(Figure(index, title, f"balance {name}", value, block, r, c))
    return out


def figures_of(result: FilingResult, end: date) -> list[Figure]:
    """Every figure that belongs to this year end, in printed order."""
    found, year = [], end.year
    for index, note in enumerate(result.notes):
        for block in [b for part in (note, *note.subsections) for b in part.blocks if b.type == "table"]:
            if not any(_YEAR.search(head) for head in block.headers[1:]):
                found += _balances(index, _plain(note.title), block, end)
                continue
            columns = [c for c, head in enumerate(block.headers) if c and set(_YEAR.findall(head)) == {str(year)}]
            if len(columns) != 1:      # "Cost 2012 | Value 2012": which one the other filing means is unclear
                continue
            for r, row in enumerate(block.rows):
                value = amount(row[columns[0]]) if columns[0] < len(row) else None
                if value is None:
                    continue
                found.append(Figure(index, _plain(note.title), _plain(row[0]), value, block, r, columns[0]))
    return found


def _pairs(older: FilingResult, newer: FilingResult, end: date) -> Iterator[tuple[Figure, Figure]]:
    """The same line of the same note in both filings. Lines that occur a different number of times are left out."""
    sides = []
    for result in (older, newer):
        notes: dict[int, dict[str, list[Figure]]] = defaultdict(lambda: defaultdict(list))
        for figure in figures_of(result, end):
            notes[figure.note][figure.item].append(figure)
        sides.append(notes)
    for items in sides[0].values():
        title = next(iter(items.values()))[0].title
        best = max(sides[1].values(), default=None,
                   key=lambda other: SequenceMatcher(None, title, next(iter(other.values()))[0].title).ratio())
        if best is None or SequenceMatcher(None, title, next(iter(best.values()))[0].title).ratio() < .85:
            continue
        for item, ours in items.items():
            theirs = best.get(item, [])
            if len(ours) == len(theirs):
                yield from zip(ours, theirs)


def one_digit_off(a: str, b: str) -> bool:
    """One digit replaced, lost or added: how a misread figure looks. Short figures prove nothing."""
    a, b = re.sub(r"\D", "", a), re.sub(r"\D", "", b)
    if min(len(a), len(b)) < 3 or a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _doubt(result: FilingResult, figure: Figure) -> Issue | None:
    return next((i for i in result.issues if i.code == "unsure_figure" and i.note == figure.note
                 and i.detail.split(" | ")[0] == figure.text), None)


def compare(older: FilingResult, newer: FilingResult) -> Counter:
    """Changes the issues and labels of both results; returns what was found."""
    done, end = Counter(), date.fromisoformat(older.meta.period_end)
    year = end.year
    proven: dict[int, set] = {}

    def sure(figure: Figure) -> bool:
        if id(figure.block) not in proven:
            proven[id(figure.block)] = check_sums(figure.block).proven
        return (figure.row, figure.column) in proven[id(figure.block)]

    for pair in _pairs(older, newer, end):
        sides = list(zip((older, newer), pair))
        doubts = [_doubt(result, figure) for result, figure in sides]
        if abs(pair[0].value) == abs(pair[1].value):      # brackets come and go between years
            done["same"] += 1
            for (result, _), doubt in zip(sides, doubts):
                if doubt:
                    result.issues.remove(doubt)
                    done["doubt cleared"] += 1
            continue
        if not one_digit_off(pair[0].text, pair[1].text):
            done["other"] += 1
            continue
        settled = False
        for (result, figure), doubt, other in zip(sides, doubts, reversed(pair)):
            second = doubt.detail.partition(" | ")[2] if doubt else ""
            if second and amount(second) is not None and abs(amount(second)) == abs(other.value) and not sure(figure):
                result.issues.remove(doubt)
                result.issues.append(Issue("figure_settled", f"{figure.text} -> {second}: printed so in the other year's accounts",
                                           "warn", figure.block.page, figure.note))
                figure.block.rows[figure.row][figure.column] = second
                settled = True
                break
        if settled:
            done["settled"] += 1
            continue
        if abs(abs(pair[0].value) - abs(pair[1].value)) <= 1.01:      # pence rounded differently by the company
            done["rounding"] += 1
            continue
        done["one digit off"] += 1
        known = [sure(figure) for figure in pair]
        for (result, figure), mine, theirs, other, source in zip(sides, known, reversed(known), reversed(pair), (newer, older)):
            if mine and not theirs:
                continue
            detail = f"{figure.block.rows[figure.row][0] or 'total'}, {year}: {figure.text} here, {other.text} in the {source.meta.year} accounts"
            result.issues.append(Issue("year_differs", detail, "warn", figure.block.page, figure.note))
    for result in (older, newer):
        result.missing_notes = label_notes(result.notes, result.issues)
    return done


def compare_company(results: list[FilingResult]) -> Counter:
    """All filings of one company. Can be repeated: flags of an earlier comparison are dropped first."""
    done, by_year = Counter(), {}
    for result in results:
        result.issues = [i for i in result.issues if i.code != "year_differs"]
        result.missing_notes = label_notes(result.notes, result.issues)
        if result.meta.preferred and result.meta.year and result.meta.period_end:
            by_year[result.meta.year] = result
    for year, older in sorted(by_year.items()):
        if year + 1 in by_year:
            done["pairs of years"] += 1
            done += compare(older, by_year[year + 1])
    return done
