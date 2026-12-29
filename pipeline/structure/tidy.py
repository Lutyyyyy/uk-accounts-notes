"""Cleans finished blocks: stray marks of a dirty scan, columns that are one column, headings caught in a table.

Works on text only and moves or drops marks. It changes a figure only when a lone OCR sign in a figures column
unambiguously represents a printed 1. Switch: structure.tidy
tidy_blocks(blocks)   the same blocks, cleaned, in printed order
"""
from __future__ import annotations

import re
from collections import Counter

from ..model import Block
from .lines import UNIT, join_words

_MONTH = r"(?=(?:January|February|March|April|May|June|July|August|September|October|November|December)\b)"
_STRAY = r"[;:~°©_|‘'`.,]"
_FIGURE = r"\(?-?[£$€]?\s?\d[\d,]*(?:\.\d+)?\)?%?"
_DATED = re.compile(r"(?:as )?at (?:\d|the |beginning|start|end)", re.I)
_HEADING_WORD = re.compile(
    r"(?:19|20)\d{2}|[£$€](?:[’'°7]?000)?|group|company|nominal|value|number|amount",
    re.I,
)
_SHORT_WORDS = {
    "a", "amount", "an", "and", "are", "as", "at", "by", "company", "emi", "eu", "for", "from", "group", "in", "is",
    "ltd", "n/a", "nil", "no", "none", "not", "of", "on", "or", "pence", "plc", "the",
    "to", "uk", "value", "vat", "was", "were", "with", "year", "years", "yes",
}


_HEADING_ROW = re.compile(
    r"(?:(?:accumulated )?(?:cost|valuation|depreciation|amortisation|impairment)(?: (?:or|and) \w+)?|net book (?:values?|amounts?)"
    r"|carrying (?:values?|amounts?))\W*", re.I)


def fix_dates(text: str) -> str:
    """"At | December" and "At OL January": before a month only the first of the month can be meant."""
    text = re.sub(rf"\b(at|from|to|on|and) [|lI] {_MONTH}", r"\1 1 ", text, flags=re.I)
    return re.sub(rf"\b(at|from|to|on|and) (?:OL|Ol|0l|0I|O1|OI) {_MONTH}", r"\1 01 ", text, flags=re.I)


def clean_cell(text: str) -> str:
    """A figure or a dash without the specks read beside it. Cells with other words stay as they are."""
    text = text.strip()
    if re.fullmatch(r"[—–_-]{2,}", text) and re.search("[—–]", text):
        return "—"
    if re.fullmatch(rf"(?:{_STRAY}\s*)+", text):
        return ""
    if re.fullmatch(r"[£$€]?0\)", text):
        return text[:-1]
    if found := re.fullmatch(r"(\(?[£$€]?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?),", text):
        return found.group(1)
    if found := re.fullmatch(rf"(?:{_STRAY}\s*)*({_FIGURE}|[-–—])(?:\s*{_STRAY})*(?:\s[-–—])?", text):
        return found.group(1)
    return text


def clean_label(text: str) -> str:
    if re.fullmatch(rf"(?:{_STRAY}\s*)+", text.strip()):
        return ""
    text = re.sub(r"(?:\s+(?:[;:~°©_|]|[.,](?=\s|$)|[—–_-]*_[—–_-]*))+$", "", text.strip())
    text = re.sub(r"^(?:(?:[;:~°©_|]|‘(?![^‘’]*’))\s*)+(?=\w)", "", text)
    text = re.sub(r"\{(?=[^{}()]*\))", "(", text)
    return fix_dates(text)


def _repair_printed_ones(block: Block) -> None:
    """A lone vertical OCR sign in a figures column is a printed 1."""
    figure_name = re.compile(r"(?:19|20)\d{2}|[£$€]|\b(?:no|number)\b|nominal\s+valu[ec]", re.I)

    def figure(text: str) -> bool:
        return bool(re.fullmatch(_FIGURE, clean_cell(text)))

    def split_rule(row: list[str], column: int) -> bool:
        """A pipe beside an occupied half of a split column is a printed rule."""
        for neighbour in (column - 1, column + 1):
            if 0 < neighbour < len(block.headers) and neighbour < len(row) \
                    and bool(block.headers[column].strip()) != bool(block.headers[neighbour].strip()) \
                    and figure(row[neighbour]):
                return True
        return False

    width = len(block.headers)
    if any(len(row) != width for row in block.rows):
        return
    for column in range(width):
        named = bool(figure_name.search(block.headers[column]))
        has_figures = column > 0 and any(figure(row[column]) for row in block.rows)
        if not (named or has_figures):
            continue
        for row in block.rows:
            if not re.fullmatch(r"(?:£\s*)?[lIL\]\[|}]", row[column].strip()):
                continue
            if row[column].strip() == "|" and split_rule(row, column):
                continue
            if column and _HEADING_ROW.fullmatch(clean_label(row[0])):      # "NET BOOK VALUE |": a speck beside a heading
                continue
            row[column] = "£1" if row[column].lstrip().startswith("£") else "1"


def _drop_columns(block: Block) -> None:
    """Columns without any content, and neighbours that share one column: policies ("25% on cost") and lone dashes."""
    def values(c): return [row[c].strip() for row in block.rows]
    width = len(block.headers)
    if any(len(row) != width for row in block.rows):
        return
    for c in range(width - 1, 0, -1):
        if len(block.headers) > 2 and not block.headers[c].strip() and not any(values(c)):
            for row in (block.headers, *block.rows): del row[c]
    c = 1
    while c + 1 < len(block.headers):
        left, right = values(c), values(c + 1)
        apart = not any(a and b for a, b in zip(left, right)) and any(left) and any(right)
        left_name_shifted = (
            bool(block.headers[c].strip()) and not block.headers[c + 1].strip()
            and not any(left) and any(right)
        )
        right_name_shifted = (
            not block.headers[c].strip() and bool(block.headers[c + 1].strip())
            and any(left) and not any(right)
        )
        if left_name_shifted or right_name_shifted:
            for row in (block.headers, *block.rows):
                if right_name_shifted:
                    row[c] = row[c + 1] if row is block.headers else row[c]
                else:
                    row[c] = row[c] or row[c + 1]
                del row[c + 1]
            continue
        nameless = not block.headers[c].strip() or not block.headers[c + 1].strip()
        words = all(re.search(r"[A-Za-z]{3}", v) for v in left + right if v)
        dashes = any(all(v in {"", "-", "–", "—"} for v in side) for side in (left, right))
        full = all(a or b for a, b in zip(left, right))
        if apart and nameless and (words or dashes and full):
            for row in (block.headers, *block.rows):
                row[c] = row[c] or row[c + 1]
                del row[c + 1]
        else:
            c += 1


def _name_groups(headers: list[str]) -> None:
    """"Group 2020 | 2019 | Company 2020 | 2019": the name printed over two columns belongs to both."""
    name = re.compile(r"^(?:the )?(group|company)\b", re.I)
    named = [i for i, h in enumerate(headers) if i and name.match(h)]
    columns = len(headers) - 1
    if len(named) != 2 or columns % 2 or named[1] - named[0] != columns // 2:
        return
    size = columns // 2
    for start in (1, 1 + size):
        group = next((name.match(headers[i]).group(1) for i in range(start, start + size) if name.match(headers[i])), "")
        if not group:
            return
        for i in range(start, start + size):
            if re.search(r"\d{4}", headers[i]) and not name.match(headers[i]):
                headers[i] = f"{group} {headers[i]}"


def _repair_nominal_headers(headers: list[str]) -> None:
    """"Nominal | 2014" over "value | Number" belongs to two separate columns."""
    if len(headers) < 3 or headers[0].strip():
        return
    tokens = _HEADING_WORD.findall(headers[1])
    year = next((token for token in tokens if re.fullmatch(r"(?:19|20)\d{2}", token)), "")
    if year and Counter(token.casefold() for token in tokens) == Counter(
        {"nominal": 1, "value": 1, "number": 1, year: 1}
    ):
        headers[0] = "Nominal value"
        headers[1] = f"{year} Number"


def _repair_pound_headers(block: Block) -> None:
    """A pound sign at the end of a figures-column name is sometimes read as E, F or &."""
    if block.unit.strip().startswith(("€", "$")) or any(re.search(r"[€$]", header) for header in block.headers):
        return
    width = len(block.headers)
    if any(len(row) != width for row in block.rows):
        return

    figure = re.compile(rf"(?:{_FIGURE}|[-–—])")
    true_pound = any(re.search(r"£\s*$", header) for header in block.headers)
    date = re.compile(
        rf"(?:19|20)\d{{2}}|\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{2,4}}|"
        rf"\d{{1,2}}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)"
        rf"\s+\d{{2,4}}",
        re.I,
    )
    money_name = re.compile(
        r"(?:total|(?:in)?tangible assets?|fixed assets?|current assets?|investments?|liabilities?|"
        r"net book (?:value|amount)s?|nominal value|cost|valuation|depreciation|amortisation|balance|amount|charge)s?\W*",
        re.I,
    )

    for column, header in enumerate(block.headers):
        stripped = header.strip()
        if re.search(r"£E$", stripped):
            prefix, marker = stripped[:-2].rstrip(), "E"
            replacement = stripped[:-1]
        elif re.search(r"(?:^|\s)[EF&]$", stripped):
            prefix, marker = stripped[:-1].rstrip(), stripped[-1]
            replacement = f"{prefix} £" if prefix else "£"
        else:
            continue

        values = [row[column].strip() for row in block.rows]
        if not any(re.fullmatch(_FIGURE, value) and "%" not in value for value in values) \
                or any("%" in value or value and not figure.fullmatch(value) for value in values):
            continue
        if re.search(r"\b(?:class|ordinary|preference|shares?)\b", prefix, re.I):
            continue

        dated = bool(date.fullmatch(prefix))
        named_amount = bool(money_name.fullmatch(prefix))
        left_share_value = any(
            re.search(r"\bnominal\s+value\b|\bnumber(?:\s+of\s+shares?)?\b", left, re.I)
            for left in block.headers[:column]
        )
        if marker == "&" and not (dated or named_amount):
            continue
        if not (true_pound or dated or named_amount or not prefix and left_share_value):
            continue
        block.headers[column] = replacement


def _split_nominal_value(block: Block) -> None:
    """"Nominal value" over "Ordinary shares £1 each": the value printed under that name gets its own column."""
    if not block.headers or block.headers[0] != "Nominal value":
        return
    parts = [re.fullmatch(r"(.*\S)\s+(\S*[\dp]\S*\s+each)", row[0]) if row[0].strip() else None for row in block.rows]
    if not any(parts) or any(row[0].strip() and any(row[1:]) and not part for row, part in zip(block.rows, parts)):
        return
    block.headers = ["", *block.headers]
    block.rows = [[part.group(1), part.group(2), *row[1:]] if part else [row[0], "", *row[1:]] for row, part in zip(block.rows, parts)]


def _heading_tokens(text: str) -> list[str]:
    tokens = _HEADING_WORD.findall(text)
    residue = _HEADING_WORD.sub(" ", text)
    return tokens if tokens and not residue.strip(" \t|,;:") else []


def _token_counts(parts: list[str]) -> Counter[str]:
    return Counter(token.casefold() for part in parts for token in _HEADING_WORD.findall(part))


def _headers_from_text(text: str, table: Block) -> list[str] | None:
    """Rebuild columns from the few heading vocabularies that survive as plain text."""
    source = _heading_tokens(text)
    if len(source) < 2 or any(value.strip() and not UNIT.fullmatch(value.strip()) for value in table.headers[1:]):
        return None
    units = [token for token in source if UNIT.fullmatch(token)]
    years = [token for token in source if re.fullmatch(r"(?:19|20)\d{2}", token)]
    groups = [token.title() for token in source if token.casefold() in {"group", "company"}]
    words = [token.casefold() for token in source if token not in units and token not in years and token.title() not in groups]
    columns = len(table.headers) - 1

    built: list[str]
    if years and len(years) == columns and not words and (not groups or columns % len(groups) == 0):
        built = list(years)
        if groups:
            span = columns // len(groups)
            built = [f"{groups[index // span]} {year}" for index, year in enumerate(years)]
        built = [""] + built
    elif groups and not years and not words and len(groups) == columns:
        built = ["", *groups]
    else:
        names: list[str] = []
        if "nominal" in words and "value" in words:
            names.append("Nominal value")
            words = [word for word in words if word not in {"nominal", "value"}]
        names.extend(word.title() for word in ("number", "amount") if word in words)
        if len(names) == len(table.headers):
            built = names
        elif len(names) == columns:
            built = ["", *names]
        else:
            return None

    if units:
        if len(units) == columns:
            for index, unit in enumerate(units, 1):
                built[index] = join_words([built[index], unit])
        elif len(units) == 1 and any(value.casefold() == "amount" for value in built):
            index = next(index for index, value in enumerate(built) if value.casefold() == "amount")
            built[index] = join_words([built[index], units[0]])
        else:
            return None
    for index in range(1, len(built)):
        if table.headers[index].strip():
            built[index] = join_words([built[index], table.headers[index]])
    return built


def _apply_heading_text(block: Block, table: Block) -> bool:
    text = block.text.strip()
    if re.fullmatch(r"(?:the )?(?:group|company)", text, re.I):
        if table.label:
            return False
        table.label = text
        return True
    source = _heading_tokens(text)
    if len(source) < 2:
        return False
    if _token_counts([text]) <= _token_counts(table.headers):
        return True
    headers = _headers_from_text(text, table)
    if headers is None:
        return False
    before = _token_counts([text, *table.headers])
    after = _token_counts(headers)
    if not (before <= after and set(after) <= set(before)):
        return False
    table.headers = headers
    return True


_YEAR_CELL = re.compile(
    r"(?:\d{1,2}(?:st|nd|rd|th)?[ .]?(?:[A-Za-z]{3,9}|\d{1,2})[ .]?)?(?:(?:19|20)\d{2}|(?<=\.)\d{2})(?: ?[£$€](?:[’'°7]?000)?)?", re.I)
_UNIT_CELL = re.compile(r"[-.€ ]*[£$€](?:[’'°7]?000|0)?[ .]*", re.I)


def _year_row(row: list[str]) -> list[str]:
    """The cells of a row that holds only years or dates ("“2023", "(2015", "30.9.17 £"), cleaned; [] for any other row."""
    lead = row[0].strip()
    if lead and not re.fullmatch(r"[A-Z]{2,12}|year|\w{1,2}", lead):      # "Number of shares | 2000 | 1999" is a row
        return []
    cells = [cell.strip(" “”\"'‘’*,;:|~_") for cell in row[1:]]
    cells = [cell.strip("()") if cell.count("(") != cell.count(")") else cell for cell in cells]
    cells = ["" if re.fullmatch(r"[-–—]", cell) else cell for cell in cells]
    years = [cell for cell in cells if cell]
    if len(years) < 2 or not all(_YEAR_CELL.fullmatch(cell) for cell in years) or any(a == b for a, b in zip(years, years[1:])):
        return []
    plain = [int(cell[:4]) for cell in years if re.match(r"(?:19|20)\d{2}\b", cell)]
    if any(abs(a - b) > 2 for a, b in zip(plain, plain[1:])):      # "2000 | 1950" are amounts
        return []
    return [lead, *cells]


def _nameless(headers: list[str]) -> bool:
    return not any(h.strip() and not _UNIT_CELL.fullmatch(h.strip()) for h in headers[1:])


def _names_in_rows(block: Block) -> tuple[list[str], int]:
    """Column names that stand in the first rows of a table (years, then perhaps units), and how many rows they take."""
    if not block.headers or not _nameless(block.headers) or block.headers[0].strip():
        return [], 0
    if any(len(row) != len(block.headers) for row in block.rows[:2]):
        return [], 0
    names = _year_row(block.rows[0]) if block.rows else []
    if not names:
        return [], 0
    used = 1
    if len(block.rows) > 1 and not block.rows[1][0].strip():
        units = [cell.strip() for cell in block.rows[1][1:]]
        if any(units) and all(re.fullmatch(r"[-–—]?", u) or _UNIT_CELL.fullmatch(u) for u in units) and any(re.search(r"[£$€]", u) for u in units):
            names = [names[0], *(join_words([n, u]) if n else "" for n, u in zip(names[1:], units))]
            used = 2
    return [names[0], *(join_words([n, h]) if n else h for n, h in zip(names[1:], block.headers[1:]))], used


def _names_from_rows(ordered: list[Block]) -> set[int]:
    """First rows with years become the column names, of this table or of the one right below; ids of tables used up."""
    used_up: set[int] = set()
    for position, block in enumerate(ordered):
        if block.type != "table":
            continue
        names, used = _names_in_rows(block)
        if not names:
            continue
        if used < len(block.rows):
            block.headers, block.rows = names, block.rows[used:]
            continue
        below = ordered[position + 1] if position + 1 < len(ordered) else None
        if below and below.type == "table" and len(below.headers) == len(names) and _nameless(below.headers) \
                and not below.headers[0].strip() and not _names_in_rows(below)[0] and not (block.label and below.label):
            below.headers = [names[0], *(join_words([n, h]) for n, h in zip(names[1:], below.headers[1:]))]
            below.label = below.label or block.label
            used_up.add(id(block))
    return used_up


def tidy_headings(bodies: list[list[Block]]) -> None:
    """Move a heading-only text block to the next table, including across subheadings."""
    ordered = [(body_index, block) for body_index, body in enumerate(bodies) for block in body]
    removed = _names_from_rows([block for _, block in ordered])
    for position, (body_index, block) in enumerate(ordered):
        if block.type != "text":
            continue
        table = next((candidate for _, candidate in ordered[position + 1:] if candidate.type == "table"), None)
        if table is not None and table.page - block.page <= 1 and _apply_heading_text(block, table):
            removed.add(id(block))
    for body_index, body in enumerate(bodies):
        bodies[body_index][:] = [block for block in body if id(block) not in removed]
        for block in bodies[body_index]:
            if block.type == "table":
                _split_nominal_value(block)


def _scrap(block: Block) -> bool:
    text = block.text.strip()
    compact = re.sub(r"\s+", "", text)
    if block.min_conf >= 70 or not compact or len(compact) > 5 or len(text.split()) > 2:
        return False
    if re.fullmatch(r"(?:no|nil|none|emi|n/a|[-–—]+|[£$€%]?\(?\d[\d,.%£$€() -]*\)?)", text, re.I):
        return False
    if re.search(r"[£$€]|[A-Za-z]{4}|\([a-z\d]+\)", text):      # "Cost", "£1m", "(a)"
        return False
    if any(word.casefold().strip(".,:;()") in _SHORT_WORDS for word in text.split()):
        return False
    return True


def _header_only(block: Block) -> bool:
    cells = [c for row in block.rows for c in row[1:] if c.strip()]
    return bool(cells) and not any(row[0].strip() for row in block.rows) and not any(re.search(r"\d", c) for c in cells) \
        and all(re.search(r"[A-Za-z]{2}", c) for c in cells)


def _split_headings(block: Block, following: Block | None) -> list[Block]:
    """Rows without amounts at the end are the heading of what comes next; a sentence at the start is text."""
    before: list[Block] = []
    empty = lambda row: not any(cell.strip() for cell in row[1:])
    lead = next((i for i, row in enumerate(block.rows) if not empty(row)), 0)
    sentence = join_words([row[0] for row in block.rows[:lead]])
    if lead and len(sentence.split()) >= 8 and sentence.endswith(":"):
        before.append(Block("text", block.page, text=sentence, min_conf=block.min_conf))
        block.rows = block.rows[lead:]
    end = len(block.rows)
    while end > 1 and empty(block.rows[end - 1]) and block.rows[end - 1][0].strip() and not _DATED.match(block.rows[end - 1][0]):
        end -= 1
    if following is None or end == len(block.rows) or len(block.rows) - end > 3 or len(block.headers) < 2:
        return [*before, block]
    heading, block.rows = join_words([row[0] for row in block.rows[end:]]), block.rows[:end]
    if following.type == "table" and not following.label:
        following.label = heading
        return [*before, block]
    return [*before, block, Block("text", block.page, text=heading, min_conf=block.min_conf)]


def _sentence_in_table(before: Block | None, block: Block, after: Block | None) -> bool:
    """One line of a justified paragraph, cut into cells by its wide gaps."""
    if not (before and after and before.type == after.type == "text" and len(block.rows) == 1):
        return False
    line = join_words(block.rows[0])
    return not any(h.strip() for h in block.headers) and not block.label and len(line.split()) >= 8 \
        and not re.search(r"[.:;!?]$", before.text) and before.page == after.page


def tidy_blocks(blocks: list[Block]) -> list[Block]:
    joined: list[Block] = []
    position = 0
    while position < len(blocks):
        block = blocks[position]
        after = blocks[position + 1] if position + 1 < len(blocks) else None
        if block.type == "table" and _sentence_in_table(joined[-1] if joined else None, block, after):
            joined[-1].text = join_words([joined[-1].text, *block.rows[0], after.text])
            joined[-1].min_conf = min(joined[-1].min_conf, block.min_conf, after.min_conf)
            position += 2
            continue
        joined.append(block)
        position += 1
    result: list[Block] = []
    for position, block in enumerate(joined):
        following = joined[position + 1] if position + 1 < len(joined) else None
        if block.type == "text":
            block.text = fix_dates(block.text)
            result.append(block)
            continue
        block.headers = [clean_label(h) if not UNIT.fullmatch(h.strip()) else h for h in block.headers]
        _repair_printed_ones(block)
        block.rows = [[clean_label(row[0]), *map(clean_cell, row[1:])] for row in block.rows]
        block.rows = [row for row in block.rows if any(row)] or block.rows[:1]
        amounts = any(re.search(r"[£$€]|\b(?:19|20)\d{2}\b", h) for h in block.headers[1:])      # else a column of company names
        if amounts and not block.label and re.fullmatch(r"(?:the )?(?:group|company)", block.headers[0].strip(), re.I):
            block.label, block.headers[0] = block.headers[0].strip(), ""
        _drop_columns(block)
        _repair_nominal_headers(block.headers)
        _repair_pound_headers(block)
        _name_groups(block.headers)
        if _header_only(block) and following and following.type == "table" and len(following.headers) == len(block.headers) \
                and not (block.label and following.label):
            above = [join_words([h, *(row[c] for row in block.rows)]) for c, h in enumerate(block.headers)]
            following.headers = [join_words([a, h]) for a, h in zip(above, following.headers)]
            following.label = following.label or block.label
            continue
        result.extend(_split_headings(block, following))
    result = [block for block in result if block.type != "text" or not _scrap(block)]
    tidy_headings([result])
    return result


def merge_split_columns(table: Block) -> None:
    """Figures aligned to the left fall into two columns, one named "2023 £" and one without a name; no row fills both."""
    filled = lambda column: {i for i, row in enumerate(table.rows) if column < len(row) and row[column].strip()}
    figures = lambda column: all(re.fullmatch(r"[-–—]|[£$€(\s-]*\d[\d,.]*\s*\)?", table.rows[i][column].strip()) for i in filled(column))
    for blank in range(len(table.headers) - 1, 0, -1):
        if table.headers[blank].strip() or not filled(blank) or not figures(blank):
            continue
        named = [c for c in (blank - 1, blank + 1) if 0 < c < len(table.headers)
                 and re.search(r"\b(?:19|20)\d{2}\b|[£$€]", table.headers[c])
                 and filled(c) and figures(c) and not filled(c) & filled(blank)]
        if len(named) != 1:
            continue
        for row in table.rows:
            if blank < len(row):
                row[named[0]] = row[named[0]] or row[blank]
                del row[blank]
        del table.headers[blank]
