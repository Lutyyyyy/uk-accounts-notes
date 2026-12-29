"""Which figures of a table can be trusted: readings of the OCRs, sums, rows whose amounts are missing.

Parsing only copies. This pass runs afterwards and changes two things: dirt beside an amount is removed, and where the
two OCRs read different digits and exactly one of the two readings makes the table add up, that reading is used.
Whatever stays doubtful is reported.
"""
from __future__ import annotations

import re

from ..model import Block, Document, Issue, Word
from .sums import Sums, amount, check_sums

_DATED = re.compile(r"(?:as )?at (?:\d|[a-z]+ \d|(?:the )?(?:beginning|start|end)\b)", re.I)
Weak = dict[tuple[int, str], Word]


def _digits(text: str) -> str:
    return re.sub(r"[^\d.]", "", text).strip(".")


def weak_figures(doc: Document, threshold: float) -> Weak:
    """Figures no two readings agree on, by page and digits: in doubt, or read by one OCR only and with low confidence."""
    return {
        (page.number, _digits(word.text)): word
        for page in doc.pages for line in page.lines for word in line.words
        if (word.doubt or word.conf < threshold) and re.search(r"\d", word.text)
    }


def _settle(block: Block, weak: Weak, sums: Sums) -> tuple[Sums, list[Issue]]:
    changed: list[Issue] = []
    for row_index, row in enumerate(block.rows):
        for column in range(1, len(row)):
            word = weak.get((block.page, _digits(row[column])))
            if not word or not word.doubt or (row_index, column) in sums.proven:
                continue
            before, row[column] = row[column], word.alt
            trial = check_sums(block)
            if (row_index, column) in trial.proven and len(trial.wrong) <= len(sums.wrong):
                changed.append(Issue("figure_settled", f"{before} -> {word.alt}: the table adds up with the second reading", "warn", block.page))
                sums = trial
            else:
                row[column] = before
    return sums, changed


def _unreadable(cell: str, header: str) -> bool:
    """Under a year or a unit, a cell of one short piece with signs no word or figure has ("{", "wow.")."""
    text = cell.strip()
    if not re.search(r"\b(?:19|20)\d{2}\b|[£$€]", header) or not text or re.search(r"\d", text) or len(text) > 8 or " " in text:
        return False
    return not re.fullmatch(r"[-–—]|\(?[-–—]\)?|n/?a|n\.a\.|[£$€%]|[£$€]?nil|no\.?|[A-Za-z]{3,}:?", text, re.I)


_STRAY = r"[£$€&=»«*'\"‘’“”~_|:;.,!<>°•©®\s]"
_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_NO_MONEY = re.compile(r"\b(?:rate|price|per share|share value|pence|percentage|nominal|weighted)\b|%", re.I)


def _plain(cell: str) -> bool:
    """An amount the export can turn into a number as it stands."""
    return bool(re.fullmatch(r"[-–—]|nil|[£$€]?-?\(?[£$€]?-?\d[\d,]*(?:\.\d+)?\)?", cell.strip(), re.I)) and cell.count("(") == cell.count(")")


def _clean_amount(cell: str) -> tuple[str, bool] | None:
    """The amount in a damaged cell and whether it is certain; None if the cell holds none or is fine as it is."""
    if _plain(cell) or not re.search(r"[1-9]", cell) or "%" in cell:
        return None
    text = re.sub(r"(\d);(?=\d{3}\b)", r"\1,", cell.strip().translate(str.maketrans("{}[", "()(")))
    found = re.fullmatch(rf"{_STRAY}*(\(?)\s*[£$€]?\s*({_AMOUNT})\s*(\)?){_STRAY}*(\(?)", text)
    if found and bool(found[1]) == bool(found[3]):
        return f"{found[1]}{found[2]}{found[3]}", not re.search(r"\d[!|]", text)      # "26!" can be 261
    if found:                                             # one bracket lost
        return f"({found[2]})", False
    for pattern, repair in (
        (rf"({_AMOUNT})\s*[-–—]", lambda m: m[1]),                                    # a rule or a dash behind it
        (r"§(,?\d[\d,]*)", lambda m: "5" + m[1] if re.fullmatch(r"\d{0,2}(?:,\d{3})*", m[1]) else m[0]),   # "§38,562" is 538,562
        (r"(\(?)([1-9]\d{0,2}(?:[ ,]\d{3})+)(\)?)", lambda m: m[0].replace(" ", ",")),    # "51 304"
        (r"\d[\d,]*\]|\d[\d,]*\][\d,]+", lambda m: m[0].replace("]", "1")),
        (rf"({_AMOUNT})(?: [A-Za-z]{{1,4}}){{1,3}}", lambda m: m[1]),                   # "198,123 ea Sele"
    ):
        if match := re.fullmatch(pattern, text):
            return repair(match), False
    return None


def _sign_readings(cell: str) -> tuple[str, str] | None:
    """The two readings of one amount beside a sign that may be scan dirt: positive or negative, or "]" for a last 1."""
    text = cell.strip()
    amount_match = rf"[£$€]?\s*({_AMOUNT})"
    if match := re.fullmatch(rf"\(\s*{amount_match}|{amount_match}\s*\)", text):
        value = next(group for group in match.groups() if group is not None)
        return value, f"({value})"
    if match := re.fullmatch(rf"{amount_match}\]", text):      # "531]" is 531, but "11]" can be 111
        return match[1], match[1] + "1"
    if match := re.fullmatch(rf"-\s*{amount_match}|[£$€]\s*-\s*({_AMOUNT})", text):
        value = next(group for group in match.groups() if group is not None)
        return value, f"({value})"
    return None


def _settle_sign(block: Block, row: int, column: int, readings: tuple[str, str]) -> str | None:
    """Choose a sign only when exactly one reading proves the cell without worsening the sums."""
    original = block.rows[row][column]
    trials = []
    for reading in readings:
        block.rows[row][column] = reading
        trials.append(check_sums(block))
    block.rows[row][column] = original
    winners = [
        reading for index, reading in enumerate(readings)
        if (row, column) in trials[index].proven
        and (row, column) not in trials[1 - index].proven
        and len(trials[index].wrong) <= len(trials[1 - index].wrong)
    ]
    return winners[0] if len(winners) == 1 else None


def damaged(cell: str) -> bool:
    """Holds an amount, but not only that: two amounts in one cell, or an amount with letters beside it."""
    return not _plain(cell) and "%" not in cell and bool(
        re.search(r"[1-9]\d{0,2}[, ]\d{3}\b", cell) or re.fullmatch(r"[-–—=]\s*\(?\d+\)?|\(\d+|\d+\)|\d+[-–—]", cell.strip())
    )


def _repair(block: Block) -> list[Issue]:
    """Clean amounts with dirt on them. A repair that could be wrong stays only if the table adds up with it."""
    changed: dict[tuple[int, int], tuple[str, bool]] = {}
    with_commas = any(re.search(r"\d,\d{3}", cell) for row in block.rows for cell in row[1:])
    money: list[int] = [
        c for c in range(1, len(block.headers))
        if re.search(r"\b(?:19|20)\d{2}\b|[£$€]|total", block.headers[c], re.I) and not _NO_MONEY.search(block.headers[c])
    ]
    for index, row in enumerate(block.rows):
        for column in money:
            if column >= len(row) or _NO_MONEY.search(row[0]):
                continue
            cell = row[column]
            if readings := _sign_readings(cell):
                if settled := _settle_sign(block, index, column, readings):
                    changed[index, column] = cell, True
                    row[column] = settled
                continue
            repaired = _clean_amount(cell)
            if not repaired and with_commas and re.fullmatch(r"\(?[1-9]\d{0,2}\.\d{3}\)?", cell.strip()):
                repaired = cell.strip().replace(".", ","), False
            if repaired:
                changed[index, column] = cell, repaired[1]
                row[column] = repaired[0]
    proven = check_sums(block).proven if changed else set()
    issues = []
    for (index, column), (before, certain) in changed.items():
        if not certain and (index, column) not in proven:
            block.rows[index][column] = before
            issues.append(Issue("unreadable_figure", f"{block.rows[index][0]}: {before}", "warn", block.page))
    for index, row in enumerate(block.rows):
        for column in money:
            if column < len(row) and (index, column) not in changed and not _NO_MONEY.search(row[0]) and damaged(row[column]):
                issues.append(Issue("unreadable_figure", f"{row[0]}: {row[column]}", "warn", block.page))
    return issues


def _blank_totals(block: Block) -> list[Issue]:
    """A total line without a name that has an amount for one year and none for the other, which has items too;
    or "Total share capital" without any amount below shares that have one."""
    issues = []
    for index, row in enumerate(block.rows):
        if re.fullmatch(r"total share capital:?", row[0].strip(), re.I) and len(row) > 1 and not any(
            cell.strip() for cell in row[1:]
        ) and any(above[-1].strip() for above in block.rows[:index]):
            issues.append(Issue("blank_total", row[0].strip(" :"), "warn", block.page))    # it is always printed
            continue
        if row[0].strip() or not any(amount(cell) for cell in row[1:]):
            continue
        for column in range(1, min(len(row), len(block.headers))):
            if not row[column].strip() and re.search(r"\b(?:19|20)\d{2}\b", block.headers[column]) and not re.search(
                r"\b(?:no|number|shares)\b", block.headers[column], re.I
            ) and any(
                column < len(above) and amount(above[column]) for above in block.rows[:index]
            ):
                issues.append(Issue("blank_total", block.headers[column], "warn", block.page))
    return issues


def _shifted_column_names(block: Block) -> bool:
    """A named empty amount column beside an unnamed populated one suggests displaced headers."""
    figures = [any(column < len(row) and re.search(r"\d", row[column]) for row in block.rows)
               for column in range(1, max((len(row) for row in block.rows), default=1))]
    headers = [block.headers[column].strip() if column < len(block.headers) else ""
               for column in range(1, len(figures) + 1)]
    return any(not name and has_figures for name, has_figures in zip(headers, figures)) and \
        any(name and not has_figures for name, has_figures in zip(headers, figures))


def _column_names_missing(block: Block) -> bool:
    """Two or more columns of amounts and not one name: nobody can tell which year or item they belong to."""
    if any(re.search(r"[A-Za-z0-9]", header) for header in block.headers[1:]):
        return False
    figure = re.compile(r"[£$€*(\[ -]*\d[\d,]*(?:\.\d+)?[)\] ]*")
    columns = range(1, max((len(row) for row in block.rows), default=1))
    return sum(any(column < len(row) and figure.fullmatch(row[column].strip(' "“”‘’*')) and re.search(r"\d[\d,]{2}", row[column])
                   for row in block.rows) for column in columns) >= 2


_SHARES = re.compile(r"\b(?:shares?|ordinary|preference)\b", re.I)
_COUNT_NAME = re.compile(r"\b(?:number|no)\b", re.I)
_PRICE = r"(?:£\s?(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s?p)\b"


def _price(text: str) -> float | None:
    """"£1", "1.00", "£0.01 each", "10p": the nominal value of one share in pounds."""
    found = re.fullmatch(rf"(?:{_PRICE}|(\d+(?:\.\d+)?))(?:\s+each)?", text.strip(), re.I)
    if not found:
        return None
    return float(found[2]) / 100 if found[2] else float(found[1] or found[3])


def _count(text: str) -> float | None:
    return float(text.replace(",", "")) if re.fullmatch(r"\d{1,3}(?:,\d{3})+|\d+", text := text.strip()) else None


def _share_products(block: Block, weak: Weak) -> set[tuple[int, int]]:
    """Cells of share capital rows that number of shares x nominal value = amount proves.

    Three figures printed in different places would all have to be misread to fit by accident. Where the two OCRs read
    different digits, 1 x £1 = 1 is no proof, nor is a product the other reading fits too.
    """
    headers = block.headers
    year = lambda c: (re.findall(r"\b(?:19|20)\d{2}\b|\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b", headers[c]) or [""])[-1]
    nominal = [c for c, h in enumerate(headers) if re.search(r"\bnominal\s+value\b", h, re.I)]
    counts = [c for c, h in enumerate(headers) if c not in nominal and _COUNT_NAME.search(h)]
    amounts = [c for c, h in enumerate(headers) if c and c not in nominal + counts and "%" not in h
               and re.search(r"£|\b(?:19|20)\d{2}\b", h) and "000" not in re.sub(r"\b(?:19|20)\d{2}\b", "", h)]
    proven: set[tuple[int, int]] = set()
    for index, row in enumerate(block.rows):
        if len(row) != len(headers):
            continue
        name = row[0]
        shares = bool(_SHARES.search(" ".join(row)))
        numbers = [(c, _count(row[c])) for c in counts]
        prices = [(c, _price(row[c])) for c in nominal]
        if shares and (found := re.search(rf"{_PRICE}(?:\s+each)?\s*$", name, re.I)):
            prices.append((None, _price(found[0])))
            if own := re.match(r"(\d[\d,]*)\s+(?=[A-Za-z'\"])", name):
                numbers.append((None, _count(own[1])))
        for column, number in numbers:
            for at, price in prices:
                if not number or not price or column is None and at is not None:
                    continue
                for target in amounts:
                    value = _count(row[target].replace("£", ""))
                    if value is None or abs(number * price - value) > 1e-6:
                        continue
                    if column is not None and year(column) and year(target) and year(column) != year(target):
                        continue
                    values = [_count(row[c].replace("£", "")) for c in amounts]
                    for cell, reading, factor in ((column, _count, price), (at, _price, number), (target, None, 0)):
                        if cell is None:
                            continue
                        word = weak.get((block.page, _digits(row[cell])))
                        if word and word.doubt:
                            alt = reading(word.alt) if reading else None
                            if number == price == 1 or alt is not None and any(v is not None and abs(alt * factor - v) < 1e-6 for v in values):
                                continue
                        proven.add((index, cell))
    return proven


def check_table(block: Block, weak: Weak) -> list[Issue]:
    """Everything suspicious about the figures of one table."""
    sums, issues = _settle(block, weak, check_sums(block))
    issues += _repair(block)
    sums, settled = _settle(block, weak, check_sums(block))      # once more: clean neighbours can prove a figure
    issues += settled + _blank_totals(block)
    in_wrong_sum = set()
    for wrong in sums.wrong:
        label = block.rows[wrong.row][0].strip() or "total"
        header = block.headers[wrong.column] if wrong.column < len(block.headers) else ""
        in_wrong_sum.add((wrong.row, wrong.column))
        issues.append(Issue("wrong_sum", f"{label}, {header or f'column {wrong.column}'}: printed {block.rows[wrong.row][wrong.column]}, "
                                         f"the items give {wrong.expected:,.10g}", "warn", block.page))
    with_commas = any(re.search(r"\d,\d{3}", cell) for row in block.rows for cell in row[1:])
    products = _share_products(block, weak)
    for row_index, row in enumerate(block.rows):
        for column, cell in enumerate(row[1:], 1):
            if _unreadable(cell, block.headers[column] if column < len(block.headers) else ""):
                issues.append(Issue("unreadable_figure", f"{row[0]}: {cell}", "warn", block.page))
            if not re.search(r"\d", cell) or (row_index, column) in sums.proven:
                continue
            word = weak.get((block.page, _digits(cell)))
            if word and (row_index, column) not in products:
                issues.append(Issue("unsure_figure", f"{cell} | {word.alt}" if word.doubt else cell, "warn", block.page))
            elif not word and with_commas and re.fullmatch(r"\(?\d{5,}\)?", cell.strip()):      # a comma or a digit was lost
                issues.append(Issue("unsure_figure", cell, "warn", block.page))
        if with_commas or any(re.search(r"\d", c) for r in block.rows for c in r[1:]):
            if _DATED.match(row[0]) and len(row) > 1 and not any(c.strip() for c in row[1:]):
                issues.append(Issue("blank_row", row[0], "fail", block.page))
    if _shifted_column_names(block):
        issues.append(Issue("shifted_column_names", "", "warn", block.page))
    if _column_names_missing(block):
        issues.append(Issue("column_names_missing", "", "warn", block.page))
    return issues
