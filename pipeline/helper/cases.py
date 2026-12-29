"""Finished results -> one case (question + pictures) per doubt of a "check" note."""
from __future__ import annotations

import json
import re
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from functools import partial
from pathlib import Path

import pymupdf

from ..catalog import connect
from ..extract import result_path
from ..ingest.ocr import load_pages
from ..model import Block, Document, FilingResult, Line, Mark, Note, Page, load_json
from ..quality.checks import _main_number
from ..quality.figures import _digits, weak_figures
from ..structure import find_marks
from . import questions as q

DPI = 120
MAX_ROWS = 60           # longer tables are not asked about
MAX_MISSING = 4         # more missing numbers than this in one filing: something else is wrong
MAX_PAGES = 4


def folder(cfg: dict) -> Path:
    return Path(cfg["paths"]["data_dir"]) / "helper"


def note_blocks(note: Note) -> list[Block]:
    return [block for part in (note, *note.subsections) for block in part.blocks]


def _box(line: Line) -> tuple[float, float, float, float]:
    return line.x0, line.y0, line.x1, line.y1


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _picture(pdf, page: Page, top: float, bottom: float, out: Path, box=None) -> str:
    sheet = pdf[page.number - 1]
    if page.rotation:
        sheet.set_rotation(page.rotation)
    scale = sheet.rect.width / page.width
    clip = pymupdf.Rect(0, max(0, top * scale), sheet.rect.width, min(sheet.rect.height, bottom * scale))
    picture = sheet.get_pixmap(clip=clip, dpi=DPI, colorspace=pymupdf.csRGB, alpha=False)
    if box:
        zoom = DPI / 72 * scale
        x0, y0, x1, y1 = (round(value * zoom + pad) for value, pad in zip(box, (-7, -5, 7, 5)))
        for side in ((x0, y0, x1, y0 + 2), (x0, y1 - 2, x1, y1), (x0, y0, x0 + 2, y1), (x1 - 2, y0, x1, y1)):
            picture.set_rect(pymupdf.IRect(*side) & picture.irect, (255, 0, 0))
    picture.save(out)
    return out.name


def _pdf_path(cfg: dict, filing_id: str) -> str:
    with closing(connect(cfg)) as con:
        return con.execute("SELECT pdf_path FROM filings WHERE filing_id = ?", (filing_id,)).fetchone()["pdf_path"]


class _Filing:
    def __init__(self, cfg: dict, filing_id: str):
        self.cfg, self.id = cfg, filing_id
        self.result = load_json(FilingResult, result_path(cfg, filing_id))
        self.doc: Document = load_pages(cfg, filing_id)
        self.marks = [mark for mark in find_marks(self.doc, cfg) if mark.kind in {"note", "end"}]
        self.weak = weak_figures(self.doc, float(cfg.get("checks", {}).get("min_figure_conf", 70)))
        self.cases: list[dict] = []

    def span(self, note: Note) -> tuple[Mark, Mark | None] | None:
        own = [mark for mark in self.marks if (mark.kind, mark.number, mark.title, mark.page) == ("note", note.number, note.title, note.page)]
        if len(own) != 1:
            return None
        at = self.marks.index(own[0])
        return own[0], self.marks[at + 1] if at + 1 < len(self.marks) else None

    def add(self, kind: str, note: int | None, question: str, pictures: list[str], **more) -> None:
        if pictures:
            self.cases.append({"id": f"{self.id}-{len(self.cases) + 1}", "filing": self.id, "kind": kind, "note": note,
                               "question": question, "pics": pictures, **more})

    def name(self, tag: str) -> Path:
        return folder(self.cfg) / "pics" / f"{self.id}_{len(self.cases) + 1}_{tag}.png"


def _lines(page: Page, start: int = 0) -> list[str]:
    return [f"{page.number}:{index} {line.text}" for index, line in enumerate(page.lines) if index >= start]


def _figure_word(filing: _Filing, note: Note, start: Mark, end: Mark | None, value: str):
    """The line and word a doubt is about, None if it is not certain which one is meant."""
    for page_no in sorted({block.page for block in note_blocks(note) if block.type == "table"}):
        page = filing.doc.pages[page_no - 1]
        first = start.line if page_no == start.page else 0
        last = end.line if end and end.page == page_no else len(page.lines)
        weak = filing.weak.get((page_no, _digits(value))) if re.search(r"\d", value) else None
        inside = [(line, word) for line in page.lines[first:last] for word in line.words]
        found = [(line, word) for line, word in inside if word is weak] or [
            (line, word) for line, word in inside if word.text.strip() == value]
        if len(found) == 1:
            return page, *found[0]
    return None


def _note_cases(filing: _Filing, index: int, note: Note, pdf) -> None:
    span = filing.span(note)
    if not span:
        return
    start, end = span
    page = filing.doc.pages[start.page - 1]
    bottom = page.lines[end.line].y0 - 5 if end and end.page == start.page else page.height
    top = page.lines[start.line].y0 - 10
    tables = [block for block in note_blocks(note) if block.type == "table" and block.rows]
    here = [block for block in tables if block.page == start.page]
    whole = False
    for reason in note.reasons:
        kind, _, detail = reason.partition(": ")
        if kind in {"unsure figure", "unreadable figure"}:
            value = (detail.split(" | ")[0] if kind == "unsure figure" else detail.rsplit(": ", 1)[-1]).strip()
            found = _figure_word(filing, note, start, end, value)
            if not found:
                whole = True
                continue
            where, line, word = found
            high = max(20, line.y1 - line.y0)
            filing.add("figure", index, q.FIGURE, [_picture(pdf, where, line.y0 - 7 * high, line.y1 + 5 * high, filing.name("figure"),
                                                            (word.x0, word.y0, word.x1, word.y1))],
                       reason=reason, page=where.number, ours=value, alt=word.alt)
        elif kind in {"column names missing", "column names may be shifted"}:
            block = here[0] if len(here) == 1 else None
            if block:
                shown = "\n".join(" | ".join(row) for row in block.rows)
                filing.add("columns", index, q.COLUMNS % (shown, len(block.headers) - 1),
                           [_picture(pdf, page, top, bottom, filing.name("columns"))], reason=reason, page=page.number)
        elif kind == "row without amounts":
            _row_case(filing, index, note, here, detail, reason, (page, start, end, top, bottom), pdf)
        elif reason == "its number was not read":
            line = page.lines[start.line]
            high = max(20, line.y1 - line.y0)
            notes = [f"{other.number} {other.title}" for other in filing.result.notes]
            filing.add("number", index, q.NUMBER % ("; ".join(notes[max(0, index - 2):index]) or "none", "; ".join(notes[index + 1:index + 3]) or "none"),
                       [_picture(pdf, page, line.y0 - 14 * high, line.y1 + 10 * high, filing.name("number"), _box(line))],
                       reason=reason, page=page.number, line=start.line)
        elif reason == "no text found":
            pages = [page] + ([filing.doc.pages[page.number]] if start.line > len(page.lines) - 8 and page.number < len(filing.doc.pages) else [])
            lines = [text for sheet in pages for text in _lines(sheet, start.line if sheet is page else 0)][:70]
            pictures = [_picture(pdf, sheet, top if sheet is page else 0, sheet.height, filing.name(f"empty{sheet.number}")) for sheet in pages]
            filing.add("empty", index, q.EMPTY % (note.title, "\n".join(lines)), pictures, reason=reason, page=page.number, line=start.line)
        elif kind in {"does not add up", "differs from the other year's accounts", "a total without an amount"}:
            whole = True
    if whole and len(tables) == 1 and here and len(here[0].rows) <= MAX_ROWS:
        filing.add("table", index, q.TABLE % note.title, [_picture(pdf, page, top, bottom, filing.name("table"))], page=page.number)


def _row_case(filing: _Filing, index: int, note: Note, tables: list[Block], name: str, reason: str, where, pdf) -> None:
    page, start, end, top, bottom = where
    last = end.line if end and end.page == page.number else len(page.lines)
    key = _plain(name)
    for block in tables:
        for at, row in enumerate(block.rows):
            if _plain(row[0]) != key or not key or any(cell.strip() for cell in row[1:]):
                continue
            nth = sum(_plain(other[0]) == key for other in block.rows[:at])
            lines = [line for line in page.lines[start.line + 1:last] if _plain(line.text).startswith(key)]
            if len(lines) != sum(_plain(other[0]) == key for other in block.rows):
                continue
            filing.add("row", index, q.ROW % (len(block.headers) - 1, " | ".join(header or "(no name)" for header in block.headers[1:])),
                       [_picture(pdf, page, top, bottom, filing.name("row"), _box(lines[nth]))],
                       reason=reason, page=page.number, row=at, rows=block.rows)


def _missing_cases(filing: _Filing, pdf) -> None:
    notes = [(number, note) for note in filing.result.notes if (number := _main_number(note.number)) is not None]
    if len(filing.result.missing_notes) > MAX_MISSING:
        return
    for text in filing.result.missing_notes:
        number = int(text)
        first = max((note.page for other, note in notes if other < number), default=None)
        last = min((note.page for other, note in notes if other > number), default=None)
        if first is None and last is None:
            continue
        first = first or max(1, last - 1)
        last = last or min(len(filing.doc.pages), first + 2)
        pages = [filing.doc.pages[at - 1] for at in range(first, min(last, first + MAX_PAGES - 1) + 1)]
        if not pages:
            continue
        lines = [line for page in pages for line in _lines(page)]
        known = "; ".join(f"{note.number} {note.title}" for _, note in notes) or "none"
        filing.add("missing", None, q.MISSING % (", ".join(str(page.number) for page in pages), known, text, text, text, "\n".join(lines)),
                   [_picture(pdf, page, 0, page.height, filing.name(f"missing{page.number}")) for page in pages], number=text)


def filing_cases(cfg: dict, filing_id: str) -> list[dict]:
    path = result_path(cfg, filing_id)
    if not path.exists():
        return []
    head = load_json(FilingResult, path)
    if not head.missing_notes and all(note.label != "check" for note in head.notes):
        return []
    try:
        filing = _Filing(cfg, filing_id)
        with pymupdf.open(_pdf_path(cfg, filing_id)) as pdf:
            for index, note in enumerate(filing.result.notes):
                if note.label == "check":
                    _note_cases(filing, index, note, pdf)
            _missing_cases(filing, pdf)
        return filing.cases
    except Exception as exc:            # one broken filing must not stop the run
        return [{"id": f"{filing_id}-0", "filing": filing_id, "kind": "error", "error": f"{type(exc).__name__}: {exc}"}]


def build_cases(cfg: dict, filing_ids) -> dict[str, int]:
    """Writes data/helper/cases.jsonl and pics/. `ask.py` is copied beside them, so the folder can go to another machine."""
    out = folder(cfg)
    (out / "pics").mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    temporary = out / "cases.jsonl.tmp"
    with temporary.open("w", encoding="utf-8") as handle, ProcessPoolExecutor(cfg["ocr"]["workers"]) as pool:
        for cases in pool.map(partial(filing_cases, cfg), filing_ids, chunksize=20):
            for case in cases:
                counts[case["kind"]] = counts.get(case["kind"], 0) + 1
                handle.write(json.dumps(case, ensure_ascii=False) + "\n")
    temporary.replace(out / "cases.jsonl")
    (out / "ask.py").write_text(Path(__file__).with_name("ask.py").read_text(encoding="utf-8"), encoding="utf-8")
    return counts
