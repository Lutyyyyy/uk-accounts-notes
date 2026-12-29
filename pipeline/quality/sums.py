"""Does a table add up? Works on one table block and knows nothing about notes or pages.

check_sums(block) -> Sums
    proven   cells (row, column) that take part in a sum that is right
    wrong    sums that are printed as totals but do not add up

Three kinds of sums: a total under its items, opening + movements = closing (and cost - depreciation = net book value),
and a "Total" column beside its parts. A row only counts as a total if the print says so (no label, "Total", or a closing date).
Everything else is tried silently and never reported, because many tables are not meant to add up.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..model import Block

_TOTAL = re.compile(r"^(?:sub-?\s*)?totals?\b|\btotal$", re.I)
_DATED = re.compile(r"^(?:as )?at\b.*\d|^(?:balance )?(?:at|brought|carried)\b.*\b(?:forward|start|end|beginning)\b", re.I)
_NET = re.compile(r"net book value|carrying (?:amount|value)|^net book", re.I)
_NOT_ADDITIVE = re.compile(r"\brate\b|price|%|per cent|percentage|nominal|per share|proportion|holding|weighted", re.I)
_YEAR = re.compile(r"(?:19|20)\d\d")


@dataclass
class Wrong:
    row: int
    column: int
    printed: float
    expected: float


@dataclass
class Sums:
    proven: set[tuple[int, int]] = field(default_factory=set)
    wrong: list[Wrong] = field(default_factory=list)


def amount(cell: str) -> float | None:
    """The number in a cell, 0 for a nil dash, None if it is empty or no plain amount."""
    text = re.sub(r"[,£$€\s]", "", cell)
    if text in {"-", "–", "—", "nil", "Nil", "NIL"}:
        return 0.0
    match = re.fullmatch(r"(\(?)-?(\d+(?:\.\d+)?)(\)?)", text)
    if not match or bool(match[1]) != bool(match[3]):
        return None
    return -float(match[2]) if match[1] or text.startswith("-") else float(match[2])


def _close(a: float, b: float, items: int) -> bool:
    """Accounts drop the pence, so a sum of whole pounds may be one out, a long one two. Small numbers must be exact."""
    return abs(a - b) <= (.01 if abs(b) < 100 else 1.01 if items < 6 else 2.01)


def _fits(items: list[tuple[int, float]], printed: float) -> list[int] | None:
    """The last rows that add up to `printed`; an item may be printed without its minus sign."""
    for start in range(len(items) - 1, -1, -1):
        part = items[start:]
        if _close(sum(v for _, v in part), printed, len(part)):
            return [row for row, _ in part]
    if len(items) >= 2:
        for start in range(len(items) - 1):
            part = items[start:]
            whole = sum(v for _, v in part)
            if any(v > 0 and _close(whole - 2 * v, printed, 0) for _, v in part[1:]):
                return [row for row, _ in part]
    return None


def _down(block: Block, column: int, result: Sums) -> None:
    items: list[tuple[int, float]] = []       # open items; a total that fits replaces its items
    dated: list[tuple[int, float]] = []       # rows "At ..." above the net book value
    opening: int | None = None
    readable, net = True, False
    for index, row in enumerate(block.rows):
        label, cell = row[0].strip(), row[column].strip() if column < len(row) else ""
        if _NET.search(label):
            net = True
        if not cell:
            if not any(c.strip() for c in row[1:]):      # a heading such as "Cost" starts a new group
                opening = None
            continue
        value = amount(cell)
        if value is None:
            readable = False
            items.append((index, float("nan")))
            continue
        if net:
            pairs = [(a, b) for i, a in enumerate(dated) for b in dated[i + 1:]]
            hit = next(((a, b) for a, b in pairs if _close(a[1] - abs(b[1]), value, 0)), None)
            if hit:
                result.proven.update({(index, column), (hit[0][0], column), (hit[1][0], column)})
            elif len(dated) == 4 and readable:
                expected = [dated[1][1] - abs(dated[3][1]), dated[0][1] - abs(dated[2][1])]
                result.wrong.append(Wrong(index, column, value, min(expected, key=lambda e: abs(e - value))))
            continue
        closing = bool(_DATED.search(label)) and opening is not None
        said = not label or bool(_TOTAL.search(label)) or closing
        group = [i for i in items if i[0] >= opening] if closing else items
        fit = _fits(group, value) if group and (said or len(group) >= 2) else None
        if fit and (said or (len(fit) >= 2 and value)):
            if len(fit) >= 2:
                result.proven.update((r, column) for r in [*fit, index])
            items = [i for i in items if i[0] not in fit]
        elif said and len(group) >= 2 and all(v == v for _, v in group):
            result.wrong.append(Wrong(index, column, value, sum(v for _, v in group)))
            items = []
        if _DATED.search(label):
            dated.append((index, value))
            opening = index
        items.append((index, value))


def _across(block: Block, result: Sums) -> None:
    headers = block.headers
    total = len(headers) - 1
    parts = list(range(1, total))
    if len(parts) < 2 or not re.match(r"totals?\b", headers[total].strip(), re.I) or any(
        re.search(r"\btotal\b", headers[c], re.I) for c in parts
    ) or len({y for h in headers for y in _YEAR.findall(h)}) > 1:
        return
    right, wrong = [], []
    for index, row in enumerate(block.rows):
        if len(row) <= total or not row[total].strip() or not any(row[c].strip() for c in parts):
            continue
        values = [amount(row[c]) if row[c].strip() else 0.0 for c in parts]
        printed = amount(row[total])
        if printed is None or None in values:
            continue
        if _close(sum(values), printed, len(values)):
            right.append(index)
        else:
            wrong.append(Wrong(index, total, printed, sum(values)))
    if len(right) > len(wrong):      # otherwise the column is no sum of the others
        result.proven.update((r, c) for r in right for c in range(1, total + 1) if block.rows[r][c].strip())
        result.wrong.extend(wrong)


def check_sums(block: Block) -> Sums:
    result = Sums()
    if block.type != "table" or not block.rows:
        return result
    for column in range(1, max(len(row) for row in block.rows)):
        header = block.headers[column] if column < len(block.headers) else ""
        if not _NOT_ADDITIVE.search(header):
            _down(block, column, result)
    _across(block, result)
    return result
