"""Conservative checks which decide whether an extraction needs review."""
from __future__ import annotations

import re
from statistics import mean

from ..model import Block, Document, Issue, Note, Status
from .figures import check_table, weak_figures


def _note_text(note: Note) -> str:
    parts = [note.title]
    for block in note.blocks:
        parts.extend([block.text, block.label, *block.headers])
        parts.extend(cell for row in block.rows for cell in row)
    for subsection in note.subsections:
        parts.append(subsection.heading)
        for block in subsection.blocks:
            parts.extend([block.text, block.label, *block.headers])
            parts.extend(cell for row in block.rows for cell in row)
    return "\n".join(x for x in parts if x)


def _has_body(note: Note) -> bool:
    def filled(block) -> bool:
        return bool(block.text.strip() or block.label.strip() or
                    any(x.strip() for x in block.headers) or
                    any(x.strip() for row in block.rows for x in row))
    return any(filled(b) for b in note.blocks) or any(
        any(filled(b) for b in section.blocks) for section in note.subsections
    )


def _main_number(value: str) -> int | None:
    match = re.fullmatch(r"\s*(\d+)(?:\.\d+)*\s*", value)
    return int(match.group(1)) if match else None


def _notes_pages(notes: list[Note]) -> set[int]:
    pages: set[int] = set()
    for note in notes:
        pages.add(note.page)
        pages.update(block.page for block in note.blocks)
        for section in note.subsections:
            pages.add(section.page)
            pages.update(block.page for block in section.blocks)
    return pages


def _notes_sign(doc: Document) -> bool:
    heading = re.compile(r"^\s*notes?\s+to\s+the\s+(?:financial\s+statements|accounts)\s*$", re.I)
    for page in doc.pages:
        texts = [line.text for line in page.lines]
        for index, text in enumerate(texts):
            if heading.match(text) or (index + 1 < len(texts) and heading.match(f"{text} {texts[index + 1]}")):
                return True
    return bool(_note_column_references(doc))


def _reference_header(line) -> list:
    """The word "Note" above a column of note numbers: nothing else stands in the line but years, dates and units."""
    words = [word for word in line.words if re.search(r"\w|[£$€]", word.text)]
    headers = [word for word in words if word.text.casefold().strip(".:") in {"note", "notes"}]
    rest = [word for word in words if word not in headers]
    plain = all(re.fullmatch(r"[\d./|-]+|\W*[£$€][’'0o]*|as|at|restated|unaudited|audited", word.text, re.I) for word in rest)
    return headers if plain else []


def _note_column_references(doc: Document) -> set[int]:
    """Note numbers the balance sheet and profit and loss account refer to: label, number under "Note", then an amount."""
    references: set[int] = set()
    for page in doc.pages:
        for line_index, line in enumerate(page.lines):
            for header in _reference_header(line):
                center = (header.x0 + header.x1) / 2
                tolerance = max(15.0, page.width * .025)
                for later in page.lines[line_index + 1:]:
                    for position, word in enumerate(later.words):
                        number = word.text.strip().strip(".,()")
                        if not (number.isdigit() and 0 < int(number) < 100
                                and abs((word.x0 + word.x1) / 2 - center) <= tolerance):
                            continue
                        label = " ".join(w.text for w in later.words[:position])
                        after = [w.text for w in later.words[position + 1:]]
                        if re.search(r"[A-Za-z]{3}", label) and after and all(
                            re.fullmatch(r"[\d,.()£$€|:_~—–-]+", text) for text in after
                        ):
                            references.add(int(number))
    return references


def _heading_position(doc: Document, note: Note) -> tuple[int, int] | None:
    wanted = re.sub(r"\W+", " ", f"{note.number} {note.title}").strip().casefold()
    for page in doc.pages:
        if page.number != note.page:
            continue
        for index, line in enumerate(page.lines):
            candidate = re.sub(r"\W+", " ", line.text).strip().casefold()
            if candidate.startswith(wanted):
                return page.number, index
    return None


_ADDRESS = re.compile(r"\b(?:street|road|lane|avenue|crescent|close|drive|square|terrace|gardens|house|court|way|place)\b\W*(?:,|$)|"
                      r"\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b", re.I)


def _later_note(doc: Document, notes: list[Note]) -> tuple[int, str] | None:
    numbered = [(note, _main_number(note.number)) for note in notes]
    numbered = [(note, number) for note, number in numbered if number is not None]
    if not numbered:
        return None
    last, number = numbered[-1]
    position = _heading_position(doc, last)
    pattern = re.compile(rf"^\s*{number + 1}(?!\d)[.)]?\s+([A-Z][A-Za-z&'/-]*(?:\s+[A-Za-z][A-Za-z&'/-]*)*)")
    for page in doc.pages:
        if page.number < last.page:
            continue
        for index, line in enumerate(page.lines):
            if position and (page.number, index) <= position:
                continue
            if (match := pattern.match(line.text)) and not _ADDRESS.search(line.text):
                return page.number, match.group(0).strip()
    return None


def _keyword_count(text: str, keyword: str) -> int:
    words = [re.escape(part) for part in keyword.casefold().split()]
    return len(re.findall(rf"(?<!\w){r'\s+'.join(words)}(?!\w)", text.casefold()))


def _tables(note: Note) -> list[Block]:
    return [b for part in (note, *note.subsections) for b in part.blocks if b.type == "table"]


_MONTH_DAYS = {
    "january": 31, "february": 29, "march": 31, "april": 30,
    "may": 31, "june": 30, "july": 31, "august": 31,
    "september": 30, "october": 31, "november": 30, "december": 31,
}
_ROW_DATE = re.compile(
    rf"(?<!\w)(?P<day>[0-9A-Za-z|!]+)\s+(?P<month>{'|'.join(_MONTH_DAYS)})(?!\w)", re.I)
_DATE_LEAD = re.compile(r"(?:\bAt|\bAs\s+at|\bto|\band|\bended)\s*$", re.I)
_OCR_DAY = str.maketrans({"l": "1", "I": "1", "i": "1", "|": "1", "!": "1", "O": "0"})


def _impossible_dates(block: Block) -> list[Issue]:
    issues: list[Issue] = []
    for row in block.rows:
        name = row[0].strip() if row else ""
        for match in _ROW_DATE.finditer(name):
            after = name[match.end():]
            year_after = bool(re.match(r"\s*[,.-]?\s*\d{4}\b", after))
            at_start = not name[:match.start()].strip() and not after.strip(" .,:;-–—")
            day_token = match.group("day")
            attached = re.match(r"(?i:(?:as)?at)(?=[0-9lIOi|!])", day_token)
            attached_at = attached is not None
            if attached:
                day_token = day_token[attached.end():]
            if not re.match(r"[0-9lIOi|!]", day_token) and not re.search(r"\d(?:st|nd|rd|th)$", day_token, re.I):
                continue                    # "AL31 March" is a misread "At", not a day
            if not (year_after or at_start or attached_at or _DATE_LEAD.search(name[:match.start()])):
                continue
            token = re.sub(r"(?:st|nd|rd|th)$", "", day_token, flags=re.I)
            if re.fullmatch(r"(?:19|20)\d{2}", token):
                continue
            has_digit = bool(re.search(r"\d", token))
            harmless = bool(token) and all(char.isdigit() or char in "lIOi|!" for char in token)
            if not has_digit and not harmless:
                continue
            if not harmless:
                issues.append(Issue("impossible_date", name, "warn", block.page))
                break
            day = int(token.translate(_OCR_DAY))
            if day == 0 or day > _MONTH_DAYS.get(match.group("month").casefold().replace("ı", "i"), 31):     # "aprıl" matches "april"
                issues.append(Issue("impossible_date", name, "warn", block.page))
                break
    return issues


def _numbering(notes: list[Note]) -> list[Issue]:
    issues: list[Issue] = []
    if not notes:
        return issues
    if all(not note.number.strip() for note in notes):
        return [Issue("unnumbered_notes", f"{len(notes)} unnumbered notes", "warn", notes[0].page)]
    first_numbered = next(i for i, note in enumerate(notes) if note.number.strip())
    positions: dict[str, list[int]] = {}
    for index, note in enumerate(notes):
        if number := note.number.strip():
            positions.setdefault(number, []).append(index)
        else:      # "Statutory information" is often printed without a number above note 1
            issues.append(Issue("missing_number", note.title, "warn" if index < first_numbered else "fail", note.page, index))
    for number, where in positions.items():
        if len(where) > 1:
            issues.extend(Issue("duplicate_number", number, "fail", notes[i].page, i) for i in where)
    numeric = [(i, n) for i, note in enumerate(notes) if (n := _main_number(note.number)) is not None]
    if numeric and numeric[0][1] != 1:
        index, first = numeric[0]
        issues.append(Issue("first_note_not_1", str(first), "fail", notes[index].page, index))
    for (left_i, left), (right_i, right) in zip(numeric, numeric[1:]):
        if right <= left:
            issues.append(Issue("numbers_not_increasing", f"{notes[left_i].number} then {notes[right_i].number}",
                                "fail", notes[right_i].page))
        issues.extend(Issue("gap_in_numbers", str(number), "fail", notes[left_i].page, left_i) for number in range(left + 1, right))
    return issues


_FORM_PERIOD = re.compile(r"^for the period ended \d{1,2}\s?(?:st|nd|rd|th)\s+\w+\s+20\d\d$", re.I)
_FORM_POLICY = re.compile(r"^basis of measurement and preparation\b", re.I)


def _form_skips_numbers(doc: Document, notes: list[Note]) -> bool:
    """The Companies House web form prints each note on its own page and leaves out the numbers of unused notes.
    A page without the start of a note may hold a lost one, so then the gaps still count."""
    headed = [page.number for page in doc.pages
              if any(re.match(r"notes to the\b", line.text.strip(), re.I) for line in page.lines[:4])
              and any(_FORM_PERIOD.match(line.text.strip()) for line in page.lines[:5])]
    if not headed or not any(_FORM_POLICY.match(line.text.strip()) for page in doc.pages for line in page.lines):
        return False
    starts = [note.page for note in notes]
    last = max(starts + headed)
    return len(set(starts)) == len(starts) and set(starts) >= set(range(min(starts), last + 1))


_OFTEN_EMPTY = re.compile(r"creditors\W+amounts falling due after (?:more than )?one year|investments \(fixed assets\)", re.I)


def _printed_empty(doc: Document, notes: list[Note], index: int) -> bool:
    """A usual heading with nothing under it: the next number follows and no line was read in between."""
    note, after = notes[index], notes[index + 1] if index + 1 < len(notes) else None
    if after is None or not _OFTEN_EMPTY.fullmatch(note.title.strip().rstrip(".:")):
        return False
    number, following = _main_number(note.number), _main_number(after.number)
    here, there = _heading_position(doc, note), _heading_position(doc, after)
    if number is None or following != number + 1 or here is None or there is None or there <= here:
        return False
    if here[0] == there[0]:
        return there[1] == here[1] + 1
    if there[0] != here[0] + 1:
        return False
    page, following_page = doc.pages[here[0] - 1], doc.pages[there[0] - 1]
    return (all(re.fullmatch(r"\W*(?:page\s*)?\d{0,3}\W*", line.text.strip(), re.I) for line in page.lines[here[1] + 1:])
            and all(line.y0 < following_page.height * .22 for line in following_page.lines[:there[1]]))


def _content(doc: Document, notes: list[Note], settings: dict) -> list[Issue]:
    """Checks of single notes: text there, not too long, pages readable, figures."""
    issues: list[Issue] = []
    threshold = float(settings.get("min_mean_conf", 70))
    weak = weak_figures(doc, float(settings.get("min_figure_conf", threshold)))
    confidence = {page.number: mean(words) for page in doc.pages if (words := [w.conf for line in page.lines for w in line.words])}
    for index, note in enumerate(notes):
        found: list[Issue] = []
        if not _has_body(note) and not _printed_empty(doc, notes, index):
            found.append(Issue("empty_note", f"{note.number} {note.title}".strip(), "fail", note.page))
        words = len(re.findall(r"\S+", _note_text(note)))
        if words > int(settings.get("very_long_note_words", 2500)):
            found.append(Issue("very_long_note", f"{words} words", "fail", note.page))
        for page in sorted(_notes_pages([note])):
            if confidence.get(page, 100) < threshold:
                found.append(Issue("low_confidence", f"page {page}: mean {confidence[page]:.1f} < {threshold:g}", "fail", page))
        for block in _tables(note):
            found.extend(check_table(block, weak))
            found.extend(_impossible_dates(block))
        for issue in found:
            issue.note = index
        issues.extend(found)
    return issues


def check(doc: Document, notes: list[Note], cfg: dict) -> list[Issue]:
    settings = cfg.get("checks", cfg)
    issues = _numbering(notes)
    if notes and _form_skips_numbers(doc, notes):
        issues = [issue for issue in issues if issue.code != "gap_in_numbers"]
    issues += _content(doc, notes, settings)
    pages = _notes_pages(notes)
    extracted = "\n".join(_note_text(note) for note in notes)
    page_text_parts = []
    for page in doc.pages:
        if page.number not in pages:
            continue
        has_positions = any(line.y0 >= page.height * .1 for line in page.lines)
        page_text_parts.extend(line.text for line in page.lines
                               if not has_positions or (line.y0 >= page.height * .05 and line.y1 <= page.height * .95))
    page_text = "\n".join(page_text_parts)
    for keyword in settings.get("keywords", []):
        source_count = _keyword_count(page_text, str(keyword))
        extracted_count = _keyword_count(extracted, str(keyword))
        if source_count > extracted_count:
            issues.append(Issue("keyword_lost", f"{keyword}: {source_count} on pages, {extracted_count} extracted", "fail"))
    if later := _later_note(doc, notes):
        issues.append(Issue("later_note_found", later[1], "fail", later[0], len(notes) - 1))
    extracted_numbers = {number for note in notes if (number := _main_number(note.number)) is not None}
    for missing in sorted(_note_column_references(doc) - extracted_numbers):
        issues.append(Issue("note_reference_missing", str(missing), "fail"))
    if not notes and _notes_sign(doc):
        issues.append(Issue("notes_missing", "document contains a notes indicator", "fail"))
    return issues


def decide_status(doc: Document, notes: list[Note], issues: list[Issue], cfg: dict) -> Status:
    if any(issue.severity == "fail" for issue in issues):
        return "needs_review"
    if not notes and not _notes_sign(doc):
        return "no_notes"
    return "ok"
