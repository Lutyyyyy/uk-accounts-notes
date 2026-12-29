"""Marks -> notes: which lines belong to which note, without page headers and footers."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..model import Document, Line, Mark, Note, Subsection
from ..profiles import load_profile
from .lines import UNIT, BodyLine, join_words, settings
from .tables import body_blocks, share_headers
from .words import correct_heading, correct_text, drop_scrap


_PAGE_NUMBER = re.compile(
    r"^(?:page\s*)?[-–—.]*\s*(?:\d{1,3}|\d{1,3}\s+of\s+\d{1,3})\s*[-–—.]*$",
    re.I,
)
_CONTINUED = re.compile(
    r"^(?:"
    r"(?:[.·_=~*a-z]*\s+)?(?:[.·_=~*seot]+\s+)*continued[.·_=~*]*"
    r"|[^\w]*(?:notes?\s+to\s+(?:the\s+)?(?:abbreviated\s+)?(?:accounts|statements)"
    r"|(?:financial\s+)?statements)\s*\(continued\)[^\w]*"
    r"|\(continued\)\s*)$",
    re.I,
)
_DELIVERY = re.compile(r"^this document was delivered using electronic communications", re.I)
_DELIVERY_CONT = re.compile(
    r"^(?:the registrar's rules relating to electronic form|1072 of the Companies Act 2006)", re.I
)
_DOCUSIGN = re.compile(r"docu\s*sign\s+envelope\b", re.I)


def _validate(doc: Document, marks: list[Mark]) -> None:
    previous = (0, -1)
    seen_note = False
    seen_end = False
    for position, mark in enumerate(marks):
        if mark.page < 1 or mark.page > len(doc.pages):
            raise ValueError(f"mark {position}: page {mark.page} is out of range")
        lines = doc.pages[mark.page - 1].lines
        if mark.line < 0 or mark.line >= len(lines):
            raise ValueError(f"mark {position}: line {mark.line} is out of range on page {mark.page}")
        location = (mark.page, mark.line)
        if location < previous:
            raise ValueError(f"mark {position}: marks are out of printed order")
        if location == previous and position:
            raise ValueError(f"mark {position}: two marks share page {mark.page}, line {mark.line}")
        if seen_end:
            raise ValueError(f"mark {position}: mark follows the end mark")
        if mark.kind == "note":
            seen_note = True
        elif mark.kind == "subsection" and not seen_note:
            raise ValueError(f"mark {position}: subsection appears before the first note")
        elif mark.kind == "end":
            if not seen_note:
                raise ValueError(f"mark {position}: end appears before the first note")
            seen_end = True
        if mark.heading_words is not None:
            if not mark.heading_words:
                raise ValueError(f"mark {position}: heading_words must not be empty")
            for offset, count in enumerate(mark.heading_words):
                line_index = mark.line + offset
                if line_index >= len(lines):
                    raise ValueError(f"mark {position}: heading extends beyond page {mark.page}")
                if count < 0 or count > len(lines[line_index].words):
                    raise ValueError(f"mark {position}: heading word count is out of range")
        previous = location


def _normal(text: str) -> str:
    return re.sub(r"\W+", " ", text.casefold()).strip()


def _repeated_furniture(
    doc: Document, start_page: int, end_page: int, cfg: dict | None = None
) -> set[tuple[int, int]]:
    options = settings(cfg or {})
    top_ratio = float(options.get("furniture_top_ratio", 0.18))
    similarity = float(options.get("fuzzy_header_similarity", 0.88))
    occurrences: dict[str, list[tuple[int, int]]] = {}
    for page in doc.pages[start_page - 1:end_page]:
        for index, line in enumerate(page.lines):
            if line.y0 > page.height * 0.18 and line.y1 < page.height * 0.90:
                continue
            key = _normal(line.text)
            if line.y0 > page.height * 0.90:
                key = re.sub(r"\s*\b\d{1,3}$", "", key)
            if len(key) >= 4 and sum(char.isalpha() for char in key) >= 3:
                occurrences.setdefault(key, []).append((page.number, index))
    furniture: set[tuple[int, int]] = set()
    for locations in occurrences.values():
        if len({page for page, _ in locations}) >= 2:
            furniture.update(locations)
    headings = [
        (page.number, index, _normal(line.text))
        for page in doc.pages[start_page - 1:end_page]
        for index, line in enumerate(page.lines)
        if line.y0 < page.height * top_ratio
        and len(_normal(line.text)) >= 8
        and sum(char.isupper() for char in line.text if char.isalpha())
            >= 0.8 * max(1, sum(char.isalpha() for char in line.text))
    ]
    for left, (page, index, text) in enumerate(headings):
        for other_page, other_index, other_text in headings[left + 1:]:
            if page != other_page and SequenceMatcher(None, text, other_text).ratio() >= similarity:
                furniture.update({(page, index), (other_page, other_index)})
    return furniture


def _generic_furniture(line: BodyLine, source: Line, page_height: float, cfg: dict) -> bool:
    text = line.text.strip()
    if not text:
        return True
    page_line = re.match(r"^page\s+[\dIl|]+\b", text, re.I)
    if page_line or re.match(r"^page\s+\S{1,3}$", text, re.I):
        return True
    if line.y0 < page_height * 0.20 and re.match(r"^for the \w+ ended\b", text, re.I):
        return True
    if all(word.conf < 20 for word in line.words) and not re.search(r"\d|[A-Za-z][a-z]{2}|[A-Z]{4}", text):
        return True
    if _PAGE_NUMBER.fullmatch(text) and (
        line.y0 < page_height * 0.20 or line.y1 > page_height * 0.78
    ):
        return True
    profile = load_profile(cfg)
    if line.y0 < page_height * 0.20 and (profile.NOTES_HEADER.search(text) or profile.PERIOD_HEADER.search(text)):
        return True
    if _CONTINUED.search(text) and (
        len(text.split()) <= 4 or re.search(r"\b(?:notes?|statements?|accounts)\b", text, re.I)
    ):
        return True
    if (line.y0 < page_height * 0.20 or line.y1 > page_height * 0.78) and re.search(
        r"\S.+\s+\(continued\)\s*$", text, re.I
    ):
        return True
    if re.match(r"^\d{1,2}[.,)]?\s+.+\bcontinued\)?\s*$", text, re.I):
        return True
    if _DELIVERY.search(text) or _DELIVERY_CONT.search(text):
        return True
    lower = text.casefold()
    delivery_terms = sum(term in lower for term in (
        "electronic communications", "authenticated in accordance", "registrar's rules",
        "registrar’s rules", "electronic form", "manner of delivery", "section 1072",
    ))
    if delivery_terms >= 1 or re.search(r"registrar.s rules", lower) or _DOCUSIGN.search(text):
        return True
    if re.match(r"^(?:the\s+)?companies act 2006\.?$", text, re.I):
        return True
    if line.y0 < page_height * 0.16 and len(text.split()) <= 14:
        if re.search(r"\b(?:limited|ltd|plc|llp)\b|company registration number", text, re.I):
            return True
    return False


def _borrowed_header_start(doc: Document, mark: Mark) -> int:
    page = doc.pages[mark.page - 1]
    start = mark.line
    for index in range(mark.line - 1, max(-1, mark.line - 5), -1):
        line = page.lines[index]
        text = line.text.strip()
        if _CONTINUED.search(text):
            continue
        if line.x0 > page.width * 0.55 and len(line.words) <= 8 and _header_only(line):
            start = index
            continue
        break
    return start


def _header_only(line: Line) -> bool:
    for word in line.words:
        token = word.text.strip().strip("|:;,.()[]{}")
        if not token:
            continue
        if UNIT.fullmatch(token) or token.casefold() in {"no", "number"}:
            continue
        if token.isdigit() and len(token) == 4 and 1900 <= int(token) <= 2100:
            continue
        if any(c.isdigit() for c in token):
            return False
        if re.search(r"[£$€]", token):
            return False
    return True


def _body_stop(doc: Document, mark: Mark | None) -> Mark | None:
    if mark is None or mark.kind != "note":
        return mark
    start = _borrowed_header_start(doc, mark)
    if start == mark.line:
        return mark
    return Mark(mark.kind, mark.page, start, mark.number, mark.title, mark.heading_words)


def _slice_lines(
    doc: Document,
    start: Mark,
    stop: Mark | None,
    furniture: set[tuple[int, int]],
    cfg: dict,
    borrowed_start: int | None = None,
) -> list[BodyLine]:
    result: list[BodyLine] = []
    stop_page = stop.page if stop else len(doc.pages)
    for page_no in range(start.page, stop_page + 1):
        page = doc.pages[page_no - 1]
        first = start.line if page_no == start.page else 0
        if page_no == start.page and borrowed_start is not None:
            first = borrowed_start
        last = stop.line if stop and page_no == stop.page else len(page.lines)
        for index in range(first, last):
            source = page.lines[index]
            words = list(source.words)
            borrowed = page_no == start.page and index < start.line
            if page_no == start.page and index >= start.line and start.heading_words is not None:
                offset = index - start.line
                if offset < len(start.heading_words):
                    words = words[start.heading_words[offset]:]
            elif page_no == start.page and index == start.line and start.heading_words is None:
                words = []
            line = BodyLine(page_no, index, page.width, words, source.y0, source.y1, borrowed)
            if not words or (page_no, index) in furniture:
                continue
            continued_title = re.sub(r"\s*\(continued\)\s*$", "", line.text, flags=re.I)
            if continued_title != line.text and index:
                repeated = _normal(f"{page.lines[index - 1].text} {continued_title}")
                expected = _normal(f"{start.number or ''} {start.title}")
                if repeated == expected:
                    if result and (result[-1].page, result[-1].index) == (page_no, index - 1):
                        result.pop()
                    continue
            if _generic_furniture(line, source, page.height, cfg):
                continue
            result.append(line)
    return result


def build_notes(doc: Document, marks: list[Mark], cfg: dict) -> list[Note]:
    _validate(doc, marks)
    note_marks = [mark for mark in marks if mark.kind == "note"]
    if not note_marks:
        return []
    end = next((mark for mark in marks if mark.kind == "end"), None)
    last_page = end.page if end else len(doc.pages)
    furniture = _repeated_furniture(doc, note_marks[0].page, last_page, cfg)
    notes: list[Note] = []
    for note_index, note_mark in enumerate(note_marks):
        next_note = note_marks[note_index + 1] if note_index + 1 < len(note_marks) else end
        contained = [
            mark for mark in marks if mark.kind == "subsection"
            and (mark.page, mark.line) > (note_mark.page, note_mark.line)
            and (next_note is None or (mark.page, mark.line) < (next_note.page, next_note.line))
        ]
        boundaries = contained + ([next_note] if next_note else [])
        first_stop = boundaries[0] if contained else _body_stop(doc, next_note)
        borrow = _borrowed_header_start(doc, note_mark)
        note_lines = _slice_lines(doc, note_mark, first_stop, furniture, cfg, borrow)
        note = Note(
            note_mark.number,
            correct_heading(note_mark.title),
            note_mark.page,
            body_blocks(note_lines, cfg),
        )
        header_context = note_lines if note_lines and all(
            line.words[0].x0 > line.page_width * 0.55 for line in note_lines
        ) else []
        for sub_index, subsection_mark in enumerate(contained):
            stop = boundaries[sub_index + 1] if sub_index + 1 < len(contained) else _body_stop(doc, next_note)
            borrow = (
                subsection_mark.line
                if sub_index == 0 and header_context
                else _borrowed_header_start(doc, subsection_mark)
            )
            sub_lines = _slice_lines(doc, subsection_mark, stop, furniture, cfg, borrow)
            if sub_index == 0 and header_context:
                sub_lines = header_context + sub_lines
            title = correct_heading(subsection_mark.title)
            heading = join_words([subsection_mark.number, title]) if subsection_mark.number else title
            note.subsections.append(Subsection(heading, subsection_mark.page, body_blocks(sub_lines, cfg)))
        share_headers([note.blocks, *(subsection.blocks for subsection in note.subsections)])
        for blocks in [note.blocks, *(subsection.blocks for subsection in note.subsections)]:
            for block in blocks:
                if block.type == "text":
                    block.text = drop_scrap(block.text)
                    if len(block.text.split()) > 1:
                        block.text = correct_text(block.text)
            blocks[:] = [block for block in blocks if block.type != "text" or block.text]
        notes.append(note)
    return notes
