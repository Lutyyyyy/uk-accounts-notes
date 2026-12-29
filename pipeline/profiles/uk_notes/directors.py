"""Find directors' declarations and reports outside the notes."""
from __future__ import annotations

import re

from ...model import Document, Mark, Subsection
from ...structure.build import _generic_furniture, _repeated_furniture
from ...structure.lines import BodyLine, settings
from ...structure.tables import body_blocks


_REPORT_TITLE = re.compile(
    r"^(?:the\s+)?(?:.?irectors[’']?|.?irector[’']s|members[’']?)\s+report"
    r"(?:\s*\(?continued\)?)?(?:\s+for\s+the\s+(?:year|period)\s+ended\s+.+)?$",
    re.I,
)
_RESPONSIBILITIES_HEADING = re.compile(
    r"^(?:statement\s+of\s+)?(?:the\s+)?directors?(?:[’']s?)?\s+responsibilit(?:y|ies)(?:\s+statement)?\s*[:,.]?$",
    re.I,
)
_STATEMENT_ANCHOR = re.compile(
    r"\bentitled\s+to\s+exemption\b|"
    r"\belected\s+not\s+to\s+(?:include|deliver|file)\b|"
    r"\b(?:directors?|members)\s+(?:acknowledge|acknowledges)\s+(?:their|his|her)\s+responsibilit|"
    r"\b(?:financial statements|accounts|abbreviated accounts)\s+(?:have|has)\s+been\s+prepared"
    r"(?:\s+and\s+delivered)?\s+in\s+accordance\b|"
    r"\b(?:these\s+)?(?:financ\w*\s+statements|accounts)\s+were\s+approved\b|"
    r"\bapproved\s+by\s+the\s+board\b",
    re.I,
)
_BALANCE_TITLE = re.compile(r"\bbalance sheet\b|\bstatement of financial position\b", re.I)
_FOOTER = re.compile(
    r"^(?:the\s+notes?\s+(?:on\s+pages?.*\s+)?form\s+(?:an\s+integral\s+)?part\b|"
    r"company registration (?:number|no\.?)(?:\s*[:.]?\s*[A-Z0-9]+)?\s*$)",
    re.I,
)
_UNHEADED_REPORT_END = re.compile(
    r"^(?:registered office\b|approved by the (?:directors|members)\b|"
    r"signed (?:by order|on behalf)\b|on behalf of the board\b)", re.I
)


def _normal(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("’", "'")).strip()


def _report_title_index(page) -> int | None:
    for index, line in enumerate(page.lines[:10]):
        text = _normal(line.text)
        if _REPORT_TITLE.fullmatch(text) and len(text.split()) <= 14:
            return index
    return None


def _report_page_groups(doc: Document) -> list[list[tuple[int, int]]]:
    """Return consecutive report pages as (page number, title line) groups."""
    titled = {page.number: index for page in doc.pages if (index := _report_title_index(page)) is not None}
    groups: list[list[tuple[int, int]]] = []
    for page_no, title in titled.items():
        if page_no - 1 in titled:
            continue
        group = [(page_no, title)]
        following = page_no + 1
        while following in titled:
            group.append((following, titled[following]))
            following += 1
        groups.append(group)
    return groups


def _body_line(doc: Document, page_no: int, index: int) -> BodyLine:
    page = doc.pages[page_no - 1]
    source = page.lines[index]
    return BodyLine(page_no, index, page.width, list(source.words), source.y0, source.y1)


def _is_noise(line: BodyLine) -> bool:
    if line.min_conf >= 20:
        return False
    words = line.text.split()
    common = re.search(
        r"\b(?:the|and|for|on|by|of|to|were|was|are|is|signed|approved|director|member|date)\b",
        line.text,
        re.I,
    )
    return len(words) <= 2 and common is None


def _usable_line(
    doc: Document, page_no: int, index: int, furniture: set[tuple[int, int]], cfg: dict
) -> BodyLine | None:
    line = _body_line(doc, page_no, index)
    source = doc.pages[page_no - 1].lines[index]
    if (page_no, index) in furniture or _generic_furniture(line, source, doc.pages[page_no - 1].height, cfg):
        return None
    if _FOOTER.match(_normal(line.text)) or _is_noise(line):
        return None
    return line


def _title_case_heading(lines: list[BodyLine], index: int, maximum: int) -> bool:
    line = lines[index]
    text = _normal(line.text)
    if not text or not text[0].isalpha() or len(text.split()) > maximum or re.search(r"\d|[£$€]|[.!?]$", text):
        return False
    if re.search(
        r"\b(?:is|are|was|were|has|have|had|present|presents|held|made|approved|signed|ended)\b",
        text,
        re.I,
    ):
        return False
    if text.casefold() in {"registered office", "director", "designated member"}:
        return False
    tokens = re.findall(r"[A-Za-z]+", text)
    if len(tokens) <= 4 and sum(len(token) <= 2 for token in tokens) >= max(2, len(tokens) // 2):
        return False
    if index + 1 >= len(lines) or lines[index + 1].page != line.page:
        return False
    following = lines[index + 1].text.split()
    if len(following) < 5:
        return False
    previous_gap = line.y0 - lines[index - 1].y1 if index and lines[index - 1].page == line.page else 99
    height = max(1.0, line.y1 - line.y0)
    return previous_gap > height * 0.45


def _report_heading(lines: list[BodyLine], index: int, maximum: int) -> str | None:
    text = _normal(lines[index].text)
    letters = [char for char in text if char.isalpha()]
    all_caps = bool(letters) and sum(char.isupper() for char in letters) >= len(letters) * 0.85
    if all_caps and len(text.split()) <= maximum and not re.search(r"\d|[.!?]$", text):
        return text
    if _title_case_heading(lines, index, maximum):
        return text
    return None


def _signature_column_order(lines: list[BodyLine]) -> list[BodyLine]:
    """Read the registered-office column before the adjacent signature column."""
    if not lines or not re.match(r"^registered office\b", _normal(lines[0].text), re.I):
        return lines
    first = lines[0]
    gaps = [(right.x0 - left.x1, index) for index, (left, right) in enumerate(zip(first.words, first.words[1:]))]
    gap, split = max(gaps, default=(0.0, 0))
    if gap < first.page_width * 0.12:
        return lines

    def fragment(source: BodyLine, words) -> BodyLine:
        return BodyLine(source.page, source.index, source.page_width, list(words), source.y0, source.y1)

    office = [fragment(first, first.words[:split + 1])]
    signature = [fragment(first, first.words[split + 1:])]
    approval: list[BodyLine] = []
    dates: list[BodyLine] = []
    right_started = False
    for line in lines[1:]:
        text = _normal(line.text)
        if re.match(r"^approved by the (?:directors|members)\b", text, re.I):
            approval.append(line)
        elif right_started and re.search(r"\d", text) and len(text.split()) <= 5:
            dates.append(line)
        elif not right_started and line.words[0].x0 < line.page_width * 0.40:
            office.append(line)
        else:
            right_started = True
            signature.append(line)
    return office + signature + approval + dates


def _sections(lines: list[BodyLine], cfg: dict, report: bool) -> list[Subsection]:
    if not lines:
        return []
    maximum = int(settings(cfg).get("directors_heading_max_words", 12))
    sections: list[tuple[str, int, list[BodyLine]]] = []
    heading = ""
    page = lines[0].page
    collected: list[BodyLine] = []

    def flush() -> None:
        nonlocal collected
        if collected:
            if report and not heading:
                collected = _signature_column_order(collected)
            sections.append((heading, page, collected))
            collected = []

    for index, line in enumerate(lines):
        text = _normal(line.text)
        new_heading: str | None = None
        consume = False
        if report:
            new_heading = _report_heading(lines, index, maximum)
            consume = new_heading is not None
            if new_heading is None and heading and _UNHEADED_REPORT_END.match(text):
                new_heading = ""
        elif text == "STATEMENTS":
            new_heading, consume = text, True
        elif _RESPONSIBILITIES_HEADING.fullmatch(text):
            new_heading, consume = text, True
        if new_heading is not None:
            flush()
            heading, page = new_heading, line.page
            if consume:
                continue
        collected.append(line)
    flush()
    return [Subsection(title, first_page, body_blocks(body, cfg)) for title, first_page, body in sections]


def _report_lines(doc: Document, pages: list[tuple[int, int]], cfg: dict) -> list[BodyLine]:
    furniture = _repeated_furniture(doc, pages[0][0], pages[-1][0], cfg)
    result: list[BodyLine] = []
    for page_no, title_index in pages:
        page = doc.pages[page_no - 1]
        for index in range(title_index + 1, len(page.lines)):
            text = _normal(page.lines[index].text)
            if index <= title_index + 2 and re.match(r"^(?:for the\s+)?(?:year|period) ended\b", text, re.I):
                continue
            line = _usable_line(doc, page_no, index, furniture, cfg)
            if line is not None:
                result.append(line)
    return result


def _inside_notes(page: int, line: int, marks: list[Mark]) -> bool:
    first = next((mark for mark in marks if mark.kind == "note"), None)
    if first is None or (page, line) < (first.page, first.line):
        return False
    end = next((mark for mark in marks if mark.kind == "end"), None)
    return end is None or (page, line) < (end.page, end.line)


def _balance_page(page) -> bool:
    return any(_BALANCE_TITLE.search(_normal(line.text)) for line in page.lines[:6])


def _statement_starts(doc: Document, marks: list[Mark], report_pages: set[int]) -> list[tuple[int, int]]:
    starts: list[tuple[int, int]] = []
    for page in doc.pages:
        if page.number in report_pages:
            continue
        balance = _balance_page(page)
        explicit = next((i for i, line in enumerate(page.lines) if _normal(line.text) == "STATEMENTS"), None)
        standalone = next(
            (i for i, line in enumerate(page.lines[:10]) if _RESPONSIBILITIES_HEADING.fullmatch(_normal(line.text))),
            None,
        )
        if explicit is not None and balance and not _inside_notes(page.number, explicit, marks):
            starts.append((page.number, explicit))
            continue
        if standalone is not None and not _inside_notes(page.number, standalone, marks):
            starts.append((page.number, standalone))
            continue
        if not balance:
            continue
        anchor = next((i for i, line in enumerate(page.lines) if _STATEMENT_ANCHOR.search(_normal(line.text))), None)
        if anchor is not None and not _inside_notes(page.number, anchor, marks):
            starts.append((page.number, anchor))
    return starts


def _statement_lines(
    doc: Document, start: tuple[int, int], cfg: dict, marks: list[Mark]
) -> list[BodyLine]:
    start_page, start_line = start
    pages = [start_page]
    repeated_balance_header = False
    following = start_page + 1
    if following <= len(doc.pages):
        next_page = doc.pages[following - 1]
        top = " ".join(line.text for line in next_page.lines[:4])
        if _BALANCE_TITLE.search(top) and re.search(r"continued", top, re.I):
            pages.append(following)
            repeated_balance_header = True
        elif next_page.lines and re.match(
            r"^(?:[a-z]|in accordance\b|these financial statements\b)",
            _normal(next_page.lines[0].text),
            re.I if _normal(next_page.lines[0].text).lower().startswith(("in accordance", "these financial")) else 0,
        ):
            pages.append(following)
    furniture = _repeated_furniture(doc, pages[0], pages[-1], cfg)
    result: list[BodyLine] = []
    for page_no in pages:
        page = doc.pages[page_no - 1]
        first = start_line if page_no == start_page else 0
        for index in range(first, len(page.lines)):
            if _inside_notes(page_no, index, marks):
                break
            if page_no != start_page and repeated_balance_header and index < 5:
                top_text = _normal(page.lines[index].text)
                if index < 3 or _BALANCE_TITLE.search(top_text) or re.match(r"^(?:at\s+)?\d{1,2}\s+\w+\s+20\d{2}$", top_text):
                    continue
            line = _usable_line(doc, page_no, index, furniture, cfg)
            if line is not None:
                result.append(line)
    return result


def find_directors(
    doc: Document, cfg: dict, marks: list[Mark]
) -> tuple[list[Subsection], list[Subsection]]:
    """Return formal directors' declarations and the directors'/members' report."""
    if not cfg.get("structure", {}).get("directors", True):
        return [], []
    report_groups = _report_page_groups(doc)
    report_pages = {page for group in report_groups for page, _ in group}
    reports: list[Subsection] = []
    for group in report_groups:
        reports.extend(_sections(_report_lines(doc, group, cfg), cfg, report=True))

    statements: list[Subsection] = []
    consumed_pages: set[int] = set()
    for start in _statement_starts(doc, marks, report_pages):
        if start[0] in consumed_pages:
            continue
        lines = _statement_lines(doc, start, cfg, marks)
        consumed_pages.update(line.page for line in lines)
        statements.extend(_sections(lines, cfg, report=False))
    return statements, reports
