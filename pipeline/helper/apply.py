"""Which answers of the helper are accepted, and what they do. data/results/ is only read; the outcome goes to data/results_helped/.

No word or figure of the helper enters the data unless one of our own readings or a sum confirms it:
- figure: only if it is one of our two readings, or the table adds up with it. Otherwise ours stays and the helper's is a suggestion.
  A cell with words is never replaced, and a sign we read goes only if the sum proves it.
- column name: fills an empty name only, and only with words we read on that page.
- row: figures only if we read them in that line; a row name that goes on in the next line is joined with it.
- boundaries (missing note, note number, empty note, false note): the helper only says which of our lines is meant; the text is
  built anew from our own reading.
- "nothing is printed there": the warning goes, nothing else changes.
A note whose doubts are all settled becomes "likely", never "good", and stays "check" if it shows a fault nobody asked about. Everything done is listed in Note.helper.
"""
from __future__ import annotations

import copy
import json
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from functools import partial
from pathlib import Path

from ..catalog import get_meta
from ..extract import confirm, process, result_path
from ..ingest.ocr import load_pages, load_second
from ..ingest.stuck import HEADING
from ..model import Block, Document, FilingResult, HelperMark, Mark, Note, load_json, save_json, to_dict
from ..profiles.uk_notes.marks import change_notes
from ..quality.checks import _main_number, _note_column_references
from ..quality.figures import _column_names_missing, _digits, _share_products, _shifted_column_names, weak_figures
from ..quality.sums import _DATED, _TOTAL, _fits as _adds_up, amount, check_sums
from ..structure import find_marks
from .cases import _plain, folder, note_blocks

SETTLED = "settled by the helper model, not confirmed by a second reading"
_FOREIGN = re.compile(r"accountants?.{0,3} report|report (?:of|to) the (?:accountants?|directors?|board)|company information|registered office", re.I)
_MOVEMENT = re.compile(r"\b(?:charged?|additions?|disposals?|transfers?|revaluations?|provided|provision for|eliminated|written|profit|loss|dividends?|"
                       r"advances?|repaid|repayments?|impairment)\b", re.I)
_DELIVERY = re.compile(r"delivered using electronic communications|registrar.?s rules|^\W*(?:the )?companies act 2006\W*$|manner of delivery", re.I)


def helped_path(cfg: dict, filing_id: str) -> Path:
    return Path(cfg["paths"]["data_dir"]) / "results_helped" / filing_id[:2] / f"{filing_id}.json"


def read_answer(path: Path) -> dict | None:
    try:
        text = json.loads(path.read_text(encoding="utf-8"))["answer"]
        found = json.loads(re.search(r"\{.*\}", text, re.S)[0])
        return found if isinstance(found, dict) else None
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _figure(text) -> str:
    """A figure without pound sign, commas and spaces; brackets and minus stay, they are its sign."""
    return re.sub(r"[£$€,\s]", "", str(text)).replace("–", "-").replace("—", "-").rstrip(".")


def _is_figure(text: str) -> bool:
    return bool(re.fullmatch(r"\(?-?\d+(?:\.\d+)?\)?", _figure(text))) and str(text).count("(") == str(text).count(")")


def _place(text) -> tuple[int, int] | None:
    found = re.fullmatch(r"\s*(\d+):(\d+)\s*", str(text or ""))
    return (int(found[1]), int(found[2])) if found else None


def _line(doc: Document, place: tuple[int, int] | None):
    if not place or not 1 <= place[0] <= len(doc.pages) or place[1] >= len(doc.pages[place[0] - 1].lines):
        return None
    return doc.pages[place[0] - 1].lines[place[1]]


# ---------- boundaries ----------

def _heading_mark(doc: Document, place: tuple[int, int] | None, heading: str, number: str) -> Mark | None:
    """A mark for the heading the helper names, written with the words we read. None if our line says something else."""
    line = _line(doc, place)
    if line is None or not _plain(heading):
        return None
    words = [word.text for word in line.words]
    # the number, misread or with dirt around it, stands before the title: "Z Debtors", "3.~=- Share capital"
    before = next((at for at, word in enumerate(words) if re.search(r"[A-Za-z]{3}", word)), 0)
    skip, best = max(((first, count) for first in range(before + 1) for count in range(first + 1, len(words) + 1)),
                     key=lambda cut: (_alike(" ".join(words[cut[0]:cut[1]]), heading), cut[0]))
    title, used = " ".join(words[skip:best]), [best]
    after = _line(doc, (place[0], place[1] + 1))
    if after and best == len(words) and _alike(title, heading) < .95:         # a heading on two lines
        more = [word.text for word in after.words]
        count = max(range(len(more) + 1), key=lambda n: _alike(" ".join([title, *more[:n]]), heading))
        if count:
            title, used = " ".join([title, *more[:count]]), [best, count]
    if _alike(title, heading) < .8:
        return None
    return Mark("note", place[0], place[1], number, title.strip(" .:-") if title.strip(" .:-") else title, used)


def _alike(a: str, b: str) -> float:
    return SequenceMatcher(None, _plain(a), _plain(b), autojunk=False).ratio()


def _fits(marks: list[Mark], place: tuple[int, int], number: str, end: Mark | None) -> bool:
    """The number lies between the numbers printed before and after this place, and the notes have not ended yet."""
    if end and place >= (end.page, end.line):
        return False
    value = _main_number(number)
    numbered = [(mark, _main_number(mark.number)) for mark in marks if mark.kind == "note" and (mark.page, mark.line) != place]
    before = [n for mark, n in numbered if n is not None and (mark.page, mark.line) < place]
    after = [n for mark, n in numbered if n is not None and (mark.page, mark.line) > place]
    return value is not None and value <= 40 and (not before or before[-1] < value) and (not after or value < after[0])


def _boundaries(doc: Document, marks: list[Mark], cases: list[tuple[dict, dict]]):
    """-> places to drop, marks to add, the places of the notes concerned with what was done, and the numbers that are not used."""
    drop: set[tuple[int, int]] = set()
    add: list[Mark] = []
    said: dict[tuple[int, int], list[str]] = {}
    unused: list[str] = []
    notes = [mark for mark in marks if mark.kind == "note"]
    end = next((mark for mark in marks if mark.kind == "end"), None)
    current = lambda: [mark for mark in notes if (mark.page, mark.line) not in drop | {(m.page, m.line) for m in add}] + add
    say = lambda at, what: said.setdefault(at, []).append(what)
    # the notes that were found come first: a line that is no note of its own may belong to one of them
    for case, answer in sorted(cases, key=lambda pair: (pair[0]["kind"] != "missing", pair[1].get("kind") == "part")):
        if case["kind"] == "missing":
            if answer.get("line") is None:
                unused.append(case["number"])
                continue
            place = _place(answer["line"])
            mark = _heading_mark(doc, place, str(answer.get("heading") or ""), case["number"])
            taken = next((other for other in current() if (other.page, other.line) == place), None)
            if mark and not (taken and taken.number) and _fits(sorted(current(), key=lambda m: (m.page, m.line)), place, mark.number, end):
                add.append(mark)
                say(place, f"its number {mark.number} was read" if taken else f"note {mark.number} was found")
            continue
        place = (case["page"], case["line"])
        at = next((index for index, mark in enumerate(notes) if (mark.page, mark.line) == place), None)
        if at is None or place in drop or place in {(mark.page, mark.line) for mark in add}:       # settled by another answer
            continue
        own = notes[at]
        if case["kind"] == "number":
            number = str(answer.get("number") or "").strip(" .()")
            if answer.get("kind") == "note" and number.isdigit():
                if _fits(sorted(current(), key=lambda m: (m.page, m.line)), place, number, end):
                    add.append(Mark("note", own.page, own.line, number, own.title, own.heading_words))
                    say(place, f"its number {number} was read")
            elif answer.get("kind") == "part":
                above = sorted((mark for mark in current() if (mark.page, mark.line) < place), key=lambda m: (m.page, m.line))
                if above and not _heading_between(doc, (above[-1].page, above[-1].line), place):
                    drop.add(place)
                    say((above[-1].page, above[-1].line), f'"{own.title}" is no note of its own and belongs to this one')
        elif case["kind"] == "empty" and answer.get("from") and own.number:       # without a number it may be no note at all
            first, last = _place(answer["from"]), _place(answer.get("to"))
            while last and last > place and (line := _line(doc, last)) is not None and _DELIVERY.search(line.text):
                last = (last[0], last[1] - 1) if last[1] else None
            if not first or not last or not place < first <= last or _line(doc, last) is None:
                continue
            inside = [mark for mark in notes if place < (mark.page, mark.line) <= last]
            following = str((_main_number(own.number) or 0) + 1)
            if inside and all(mark.number != following for mark in inside):
                drop.update((mark.page, mark.line) for mark in inside)
                say(place, "its text was found")
    return drop, add, said, unused


def _numbered_heading(text: str) -> bool:
    """'4] Debtors', '4. Share capital': the numbered heading of a note, also with a misread full stop."""
    found = re.match(r"\W*(\d{1,2})[.)\]]?\s+([A-Z].*)", text.strip())
    return bool(found) and int(found[1]) <= 40 and any(
        HEADING.fullmatch(" ".join(found[2].split()[:count]).rstrip(".:")) for count in range(1, 9))


def _heading_between(doc: Document, start: tuple[int, int], end: tuple[int, int]) -> bool:
    return any(_numbered_heading(" ".join(word.text for word in line.words)) for page in range(start[0], end[0] + 1)
               for at, line in enumerate(doc.pages[page - 1].lines) if start < (page, at) < end)


def _rebuild(cfg: dict, doc: Document, result: FilingResult, cases: list[tuple[dict, dict]]) -> list[str]:
    """Moves the boundaries the helper settled and builds the changed notes anew. Returns the numbers that are not used."""
    marks = find_marks(doc, cfg)
    drop, add, said, unused = _boundaries(doc, marks, cases)
    if not drop and not add:
        return unused
    changed = change_notes(doc, marks, cfg, drop, add)
    fresh = process(doc, result.meta, cfg, changed, split_by=result.split_by)
    if len(fresh.notes) != len([mark for mark in changed if mark.kind == "note"]):
        return unused
    confirm(fresh, load_second(cfg, result.meta.filing_id), cfg)
    content = lambda note: json.dumps([note.number, note.title, note.page, to_dict(note)["blocks"], to_dict(note)["subsections"]], sort_keys=True)
    old = {content(note): note for note in result.notes}
    if _words(result.notes) - _words(fresh.notes):          # something would be lost
        return unused
    places = [(mark.page, mark.line) for mark in changed if mark.kind == "note"]
    for index, (note, place) in enumerate(zip(fresh.notes, places)):
        if content(note) in old:
            fresh.notes[index] = old[content(note)]
        else:
            if note.label == "good":
                note.label, note.reasons = "likely", []
            note.helper += [HelperMark("changed", what, note.page) for what in said.get(place) or ["the note after it was separated from its text"]]
            if note.label == "likely" and SETTLED not in note.reasons:
                note.reasons.append(SETTLED)
    result.notes = fresh.notes
    result.missing_notes = [number for number in result.missing_notes if number in fresh.missing_notes]
    return unused


def _note_inside(note: Note) -> str:
    """A line of a note that was built anew and looks like the numbered heading of another note."""
    lines = [line for block in note_blocks(note) for line in (block.text.splitlines() + [block.label] + [row[0] for row in block.rows])]
    lines += [section.heading for section in note.subsections]
    for line in lines:
        if _numbered_heading(line):
            return line.strip()[:60]
    return ""


def _lost_figure(block: Block) -> str:
    """The name of a row without figures whose total does not add up without it: 517, "Charge for year" empty, 2,613."""
    for column in range(1, max(len(row) for row in block.rows)):
        items: list[tuple[int, float]] = []
        blank = ""
        for index, row in enumerate(block.rows):
            name, cell = row[0].strip(), row[column].strip() if column < len(row) else ""
            if not any(text.strip() for text in row[1:]):
                if _MOVEMENT.search(name):
                    blank = blank or (name if items else "")
                else:                                   # a heading such as "Cost" starts a new group
                    items, blank = [], ""
                continue
            value = amount(cell)
            if value is None:
                if cell:                                # not readable: nothing can be said about this group
                    items, blank = [], ""
                continue
            if items and (not name or _TOTAL.search(name) or _DATED.search(name)):
                if blank and not _adds_up(items, value):
                    return blank
                items, blank = [], ""
            items.append((index, value))
    return ""


def _other_fault(note: Note) -> str:
    """A sign of a fault nobody asked the helper about. Settling one doubt says nothing about the rest of the note."""
    if inside := _note_inside(note):
        return f"another note may be inside: {inside}"
    for block in note_blocks(note):
        if _FOREIGN.search(" ".join([block.text, block.label, *(row[0] for row in block.rows)])):
            return "text of another part of the accounts may be inside"
        if block.type != "table" or not block.rows:
            continue
        names = [_header(block, at).strip() for at in range(1, max(len(row) for row in block.rows))]
        filled = [any(re.search(r"\d", row[at]) for row in block.rows if at < len(row)) for at in range(1, len(names) + 1)]
        if any(names) and any(full and not name for full, name in zip(filled, names)):
            return "a column with figures has no name"
        if any(len(set(re.findall(r"\b(?:19|20)\d{2}\b", name))) > 1 and not re.search(r"\bto\b|-|–", name) for name in names):
            return "two years in one column name"
        if re.match(r"\W*total\b", block.headers[0] if block.headers else "", re.I):
            return "a row name stands in the column names"
        last = block.rows[-1]
        if last[0].strip() and any(filled) and not any(cell.strip() for cell in last[1:]):
            return "the last row has no figures"
        if lost := _lost_figure(block):
            return f"row without amounts, and the total does not add up without it: {lost}"
        if len(block.rows) == 1 and any(name and not cell.strip() for name, cell in zip(names, last[1:])):
            return "the only row has an empty cell"
    return ""


def _words(notes: list[Note]) -> Counter:
    """All words in the notes, headings too, without the numbers of notes."""
    parts = []
    for note in notes:
        parts += [note.title, *(section.heading for section in note.subsections)]
        for block in note_blocks(note):
            parts += [block.text, block.label, *block.headers, *(cell for row in block.rows for cell in row)]
    return Counter(word for word in (_plain(piece) for part in parts for piece in part.split()) if len(word) > 2)


# ---------- figures, rows and column names ----------

def _confirmed_by_sum(block: Block, row: int, column: int, value: str) -> bool:
    before = check_sums(block)
    trial = copy.deepcopy(block)
    trial.rows[row][column] = value
    after = check_sums(trial)
    if len(after.wrong) > len(before.wrong):
        return False
    return (row, column) in after.proven or (row, column) in _share_products(trial, {})


def _cells(note: Note, page: int, value: str) -> list[tuple[Block, int, int]]:
    return [(block, r, c) for block in note_blocks(note) if block.type == "table" and block.page == page
            for r, row in enumerate(block.rows) for c, cell in enumerate(row) if c and cell.strip() == value]


def _header(block: Block, column: int) -> str:
    return block.headers[column] if column < len(block.headers) else ""


def _one_figure(note: Note, block: Block | None, row: int, column: int, ours: str, theirs: str, other_readings: list[str], page: int) -> bool:
    """Settles one figure. True: the doubt is gone."""
    if "," in ours and re.fullmatch(r"\(?-?\d{1,3}(?:\.\d{3})+\)?", theirs):     # "1.000" where we read "1,909": the comma of thousands
        theirs = theirs.replace(".", ",")
    where = {"page": page, "row": block.rows[row][0] if block else "", "column": _header(block, column) if block else ""}
    if _figure(theirs) == _figure(ours) and _is_figure(ours):
        note.helper.append(HelperMark("confirmed", "figure", **where, ours=ours, helper=theirs))
        return True
    if block and _is_figure(theirs):
        words = bool(re.search(r"[A-Za-z]{3}", ours))                  # "Ordinary £1": a cell with words is no misread figure
        if words and _digits(ours) == _digits(theirs):
            note.helper.append(HelperMark("confirmed", "figure", **where, ours=ours, helper=theirs))
            return True
        signed = (_is_figure(ours) and re.search(r"[(-]", _figure(ours)) or re.fullmatch(r"\(.*\)", ours.strip())) and not re.search(r"[(-]", _figure(theirs))
        # a sign we read is not lost on the word of the second reading alone
        reading = not words and not signed and any(_figure(other) == _figure(theirs) for other in other_readings if other)
        only_dirt = not words and not signed and _digits(ours) == _digits(theirs) and not _is_figure(ours) and "(" not in theirs and "-" not in theirs
        if reading or only_dirt or _confirmed_by_sum(block, row, column, theirs):
            why = "our second reading" if reading else "our digits" if only_dirt else "the sum"
            note.helper.append(HelperMark("changed", f"figure, confirmed by {why}", **where, ours=ours, helper=theirs))
            block.rows[row][column] = theirs
            return True
    if theirs and theirs not in {"unreadable", "?"}:
        note.helper.append(HelperMark("suggested", "figure", **where, ours=ours, helper=theirs))
    return False


def _apply_figure(note: Note, case: dict, answer: dict) -> bool:
    theirs, ours = str(answer.get("figure") or "").strip(), case["ours"]
    cells = _cells(note, case["page"], ours)
    if len(cells) == 1:
        block, row, column = cells[0]
        return _one_figure(note, block, row, column, ours, theirs, [case["alt"]], case["page"])
    return _one_figure(note, None, 0, 0, ours, theirs, [], case["page"])


def _apply_columns(doc: Document, note: Note, case: dict, answer: dict) -> bool:
    names = answer.get("names")
    tables = [block for block in note_blocks(note) if block.type == "table" and block.rows and block.page == case["page"]]
    if not isinstance(names, list) or len(tables) != 1 or len(names) != len(tables[0].headers) - 1:
        return False
    block, names = tables[0], [re.sub(r"\s+", " ", str(name)).strip() for name in names]
    read = {_plain(word.text) for line in doc.pages[case["page"] - 1].lines for word in line.words}
    known = all(_plain(word) in read for name in names for word in name.split() if _plain(word))
    empty = [at for at, name in enumerate(block.headers[1:]) if not name.strip()]
    agree = all(_plain(ours) == _plain(theirs) for ours, theirs in zip(block.headers[1:], names) if ours.strip())
    fill = [at for at in empty if names[at]]
    if not fill:
        return False
    trial = copy.deepcopy(block)
    for at in fill:
        trial.headers[at + 1] = names[at]
    done = known and agree and not _column_names_missing(trial) and not _shifted_column_names(trial)
    for at in fill:
        note.helper.append(HelperMark("changed" if done else "suggested", "column name", case["page"], column=names[at], ours="", helper=names[at]))
    if done:
        block.headers = trial.headers
    return done


def _apply_row(doc: Document, note: Note, case: dict, answer: dict) -> bool:
    figures = answer.get("figures")
    block = next((b for b in note_blocks(note) if b.type == "table" and b.rows == case["rows"]), None)
    if not isinstance(figures, list) or block is None or "?" in figures:
        return False
    at, width = case["row"], len(block.headers) - 1
    figures = [str(figure).strip() for figure in figures]
    name = block.rows[at][0]
    if not any(figures):
        if answer.get("continues"):
            return False
        note.helper.append(HelperMark("confirmed", "no figure is printed in this row", case["page"], row=name))
        return True
    if len(figures) != width:
        return False
    following = block.rows[at + 1] if at + 1 < len(block.rows) else None
    if answer.get("continues") and following and [_figure(x) for x in following[1:]] == [_figure(x) for x in figures]:
        joined = f"{name} {following[0]}".strip()
        block.rows[at:at + 2] = [[joined, *following[1:]]]
        note.helper.append(HelperMark("changed", "a row name on two lines was joined", case["page"], row=joined))
        return True
    if answer.get("continues"):
        return False
    key = _plain(name)
    lines = [line for line in doc.pages[case["page"] - 1].lines if _plain(line.text).startswith(key)]
    nth = sum(_plain(row[0]) == key for row in block.rows[:at])
    total = sum(_plain(row[0]) == key for row in block.rows)
    read = {_figure(text) for word in lines[nth].words for text in (word.text, word.alt) if text} if len(lines) == total else set()
    # the figures already stand in a row without a name, just above or below: it is this row
    twin = next((r for r in (at + 1, at - 1) if 0 <= r < len(block.rows) and not block.rows[r][0].strip()
                 and [_figure(x) for x in block.rows[r][1:]] == [_figure(x) for x in figures]), None)
    if twin is not None and not all(_figure(figure) in read for figure in figures if figure):
        block.rows[min(at, twin):max(at, twin) + 1] = [[name, *block.rows[twin][1:]]]
        note.helper.append(HelperMark("changed", "a row name and its figures were joined", case["page"], row=name))
        return True
    trial = copy.deepcopy(block)
    trial.rows[at] = [name, *figures]
    sums = check_sums(trial)
    good = len(sums.wrong) <= len(check_sums(block).wrong) and all(
        not figure or (_is_figure(figure) or _figure(figure) == "-") and (_figure(figure) in read or (at, column) in sums.proven)
        for column, figure in enumerate(figures, 1))
    for column, figure in enumerate(figures, 1):
        if figure:
            note.helper.append(HelperMark("changed" if good else "suggested", "figure in a row we read as empty", case["page"], row=name,
                                          column=_header(block, column), helper=figure))
    if good:            # what we misread as the end of the row name was this figure: "At 31 January 2011 A00_"
        dirt = re.fullmatch(r"(.*\b(?:19|20)\d{2})\s+(.+)", name)
        trial.rows[at][0] = dirt[1] if dirt and not re.search(r"[A-Za-z]{4}", dirt[2]) else name
        block.rows[at] = trial.rows[at]
        for mark in note.helper[-len([figure for figure in figures if figure]):]:
            mark.row = block.rows[at][0]
    return good


def _apply_table(note: Note, case: dict, answer: dict, weak) -> set[str]:
    """Compares the helper's own copy of the table with ours. Returns the reasons that are settled."""
    tables = [block for block in note_blocks(note) if block.type == "table" and block.rows]
    if len(tables) != 1 or not isinstance(answer.get("rows"), list):
        return set()
    block = tables[0]
    figure = lambda cell: bool(re.search(r"\d", str(cell))) or _figure(cell) == "-"
    ours = [(r, [(c, cell) for c, cell in enumerate(row) if c and cell.strip()]) for r, row in enumerate(block.rows)]
    ours = [(r, cells) for r, cells in ours if any(figure(cell) for _, cell in cells)]
    theirs = [[str(cell).strip() for cell in row[1:] if str(cell).strip()] for row in answer["rows"] if isinstance(row, list)]
    theirs = [cells for cells in theirs if any(figure(cell) for cell in cells)]
    if len(ours) != len(theirs) or any(len(a[1]) != len(b) for a, b in zip(ours, theirs)) or any("?" in cell for row in theirs for cell in row):
        return set()
    differ = [(r, c, cell, other) for (r, cells), row in zip(ours, theirs) for (c, cell), other in zip(cells, row) if _figure(cell) != _figure(other)]
    reasons = {reason for reason in note.reasons if reason.partition(": ")[0] in
               {"does not add up", "differs from the other year's accounts", "a total without an amount", "unsure figure", "unreadable figure"}}
    if not differ:
        note.helper.append(HelperMark("confirmed", "all figures of the table", block.page))
        return reasons
    trial = copy.deepcopy(block)
    for r, c, _, other in differ:
        trial.rows[r][c] = other
    before, after = check_sums(block), check_sums(trial)
    years = {_figure(found[1]) for reason in reasons if (found := re.search(r"here, (\S+) in the", reason))}
    def certain(r: int, c: int, cell: str, other: str) -> bool:
        word = weak.get((block.page, _digits(cell)))
        return _is_figure(other) and ((r, c) in after.proven or bool(word and word.doubt and _figure(word.alt) == _figure(other)) or _figure(other) in years)
    good = len(after.wrong) <= len(before.wrong) and all(certain(*item) for item in differ)
    for r, c, cell, other in differ:
        note.helper.append(HelperMark("changed" if good else "suggested", "figure, confirmed by our readings or the sum" if good else "figure",
                                      block.page, block.rows[r][0], _header(block, c), cell, other))
    if good:
        block.rows = trial.rows
        return reasons
    return set()


# ---------- one filing ----------

def help_filing(cfg: dict, doc: Document, result: FilingResult, cases: list[tuple[dict, dict]]) -> FilingResult:
    """`cases`: pairs of case and answer. Changes and returns `result`."""
    weak = weak_figures(doc, float(cfg.get("checks", {}).get("min_figure_conf", 70)))
    before = list(result.notes)
    # boundaries first: they build notes anew, and what is settled inside a note afterwards must stay
    unused = _rebuild(cfg, doc, result, [(case, answer) for case, answer in cases if case["kind"] in {"missing", "number", "empty"}])
    settled: dict[int, tuple[Note, set[str]]] = {}
    for case, answer in cases:
        note = _note_of(case, before, result.notes)
        if note is None or note.label != "check":
            continue
        gone = settled.setdefault(id(note), (note, set()))[1]
        kind = case["kind"]
        if kind == "table":
            gone |= _apply_table(note, case, answer, weak)
        elif (kind == "figure" and _apply_figure(note, case, answer) or kind == "columns" and _apply_columns(doc, note, case, answer)
              or kind == "row" and _apply_row(doc, note, case, answer)):
            gone.add(case["reason"])
        elif kind == "empty" and note.number and "from" in answer and answer["from"] is None:
            gone.add(case["reason"])
            note.helper.append(HelperMark("confirmed", "nothing is printed under this heading", note.page))
        elif kind == "number" and answer.get("kind") == "unnumbered":
            gone.add(case["reason"])
            note.helper.append(HelperMark("confirmed", "no number is printed", note.page))
    for note, gone in settled.values():
        _clear(note, gone)
    references = _note_column_references(doc)
    for number in unused:
        if number in result.missing_notes and int(number) not in references:
            result.missing_notes.remove(number)
            result.helper.append(HelperMark("confirmed", f"note number {number} is not used"))
            for note in result.notes:
                _clear(note, {reason for reason in note.reasons if re.match(
                    rf"(?:note {number} after it was not found|a later heading was not taken as a note: {number}\b)", reason)}, f"note number {number} is not used")
    for note in result.notes:
        if SETTLED in note.reasons and (fault := _other_fault(note)):
            note.label, note.reasons = "check", [fault]
    for note, following in zip(result.notes, result.notes[1:]):
        if SETTLED in note.reasons and not following.number and following.label == "check":
            note.label, note.reasons = "check", [f"the heading after it has no number, its text may belong here: {following.title[:60]}"]
    return result


def _clear(note: Note, gone: set[str], what: str = "") -> None:
    if note.label != "check" or not gone:
        return
    if what:
        note.helper.append(HelperMark("confirmed", what, note.page))
    note.reasons = [reason for reason in note.reasons if reason not in gone]
    if not note.reasons:
        note.label, note.reasons = "likely", [SETTLED]


def _note_of(case: dict, before: list[Note], now: list[Note]) -> Note | None:
    """The note a case is about: the same one, or after a boundary moved the one that has the same doubt now."""
    if case["note"] is None or case["note"] >= len(before):
        return None
    old = before[case["note"]]
    if any(note is old for note in now):
        return old
    same = [note for note in now if case.get("reason") in note.reasons and any(block.page == case["page"] for block in note_blocks(note))]
    return same[0] if len(same) == 1 else None


def apply_one(cfg: dict, item: tuple[str, list[dict]]) -> Counter:
    filing_id, cases = item
    answers = folder(cfg) / "out"
    pairs = [(case, answer) for case in cases if (answer := read_answer(answers / f"{case['id']}.json"))]
    if not pairs:
        return Counter()
    result = load_json(FilingResult, result_path(cfg, filing_id))
    before = Counter(note.label for note in result.notes)
    try:
        help_filing(cfg, load_pages(cfg, filing_id), result, pairs)
    except Exception as exc:                        # the filing then keeps its own result
        return Counter({f"error: {type(exc).__name__}: {exc}": 1})
    save_json(result, helped_path(cfg, filing_id))
    done = Counter(filings=1, answers=len(pairs))
    done.update(f"{mark.kind}: {re.sub(r'\d+|\".*\"', '..', mark.what)}" for note in result.notes for mark in note.helper)
    after = Counter(note.label for note in result.notes)
    done.update({f"{label} before": count for label, count in before.items()} | {f"{label} after": count for label, count in after.items()})
    return done


def apply_all(cfg: dict, filing_ids) -> dict[str, int]:
    try:
        from board import finish as board_finish, report as board_report
    except (ImportError, OSError):
        board_report = lambda *args, **kwargs: None
        board_finish = lambda *args, **kwargs: None
    wanted, cases = set(filing_ids), {}
    with (folder(cfg) / "cases.jsonl").open(encoding="utf-8") as handle:
        for case in map(json.loads, handle):
            if case["filing"] in wanted and case.get("pics"):
                cases.setdefault(case["filing"], []).append(case)
    total: Counter = Counter()
    board_report("helper-apply", 0, len(cases), label="Apply helper answers")
    try:
        with ProcessPoolExecutor(cfg["ocr"]["workers"]) as pool:
            for count, done in enumerate(pool.map(partial(apply_one, cfg), cases.items(), chunksize=20), 1):
                total += done
                board_report("helper-apply", count, len(cases), label="Apply helper answers")
    except BaseException:
        board_finish("helper-apply", "failed")
        raise
    board_finish("helper-apply")
    return dict(total)
