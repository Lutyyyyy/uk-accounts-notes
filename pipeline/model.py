"""Shared formats. Every part of the pipeline talks through these types and nothing else.

Document    what a source (OCR now, iXBRL later) produces: pages of words with positions
Mark        where a note or subsection heading starts; rules or an LLM can produce marks
Note        a note with its text and tables, built from marks by copying words from the Document
FilingResult the master record of one filing (one JSON file)
"""
from __future__ import annotations

import dataclasses
import gzip
import json
import os
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Status = Literal["ok", "needs_review", "no_notes", "failed"]


# ---------- input side ----------

@dataclass
class Word:
    text: str
    x0: float            # position in page units (see Page.width), origin top left
    y0: float
    x1: float
    y1: float
    conf: float = 100.0  # 0-100
    alt: str = ""        # the other OCR's reading of a figure, only where they differ
    doubt: bool = False  # the OCRs read different digits here and nothing has settled it


@dataclass
class Line:
    """One visual row across the full page width, words sorted left to right.

    A table row (label + figures) is ONE line. Use the gaps between words to find columns.
    """
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float: return min(w.x0 for w in self.words)
    @property
    def x1(self) -> float: return max(w.x1 for w in self.words)
    @property
    def y0(self) -> float: return min(w.y0 for w in self.words)
    @property
    def y1(self) -> float: return max(w.y1 for w in self.words)


@dataclass
class Page:
    number: int          # 1-based PDF page
    width: float
    height: float
    lines: list[Line] = field(default_factory=list)  # top to bottom
    rotation: int | None = None  # rotation the page was read at; None = as stored in the PDF


@dataclass
class Document:
    filing_id: str       # PDF file name without extension
    source: str          # "pdf" | "ixbrl"
    pages: list[Page] = field(default_factory=list)
    engine: str = ""     # e.g. "tesseract 5.5.5 psm4 dpi300"

    def line(self, page: int, line: int) -> Line:
        return self.pages[page - 1].lines[line]


@dataclass
class Reread:
    """One figure the two OCRs read differently, read again from an enlarged cut-out."""
    page: int
    x0: float
    y0: float
    text: str                    # first OCR
    alt: str                     # second OCR
    tesseract: list[str] = field(default_factory=list)
    vision: str = ""


@dataclass
class Dash:
    """A nil dash found in the pixels of an empty table cell that both OCRs left empty."""
    page: int
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class Rereads:
    filing_id: str
    items: list[Reread] = field(default_factory=list)
    dashes: list[Dash] = field(default_factory=list)


# ---------- boundaries ----------

@dataclass
class Mark:
    """A boundary. The body of a note/subsection runs from the end of its heading to the next mark.

    `page` is Page.number, `line` is the 0-based index in Page.lines.
    A heading can cover several lines and share each of them with column headers or body text:
        3. Creditors: amounts falling due   2013   2012      heading_words = [6, 3]
           within one year                  £      £
    `heading_words[k]` = how many leading words of line `line + k` belong to the heading, number included.
    None = all words of `line`. Every other word on those lines stays in the body.
    kind "end" closes the notes (e.g. a detailed profit and loss account follows); number/title unused.
    """
    kind: Literal["note", "subsection", "end"]
    page: int
    line: int
    number: str = ""             # as printed, without trailing dot: "1", "12", "1.2"
    title: str = ""              # as printed, without the number and without "(continued)"
    heading_words: list[int] | None = None


# ---------- output side ----------

@dataclass
class Block:
    """A paragraph or a table, in printed order. Exactly one of text/rows is filled."""
    type: Literal["text", "table"]
    page: int
    text: str = ""
    label: str = ""                                          # caption printed above the table
    unit: str = ""                                           # "£", "£000", "" if not printed
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)      # each row as long as headers
    min_conf: float = 100.0                                  # lowest word confidence inside


@dataclass
class Subsection:
    heading: str
    page: int
    blocks: list[Block] = field(default_factory=list)


@dataclass
class HelperMark:
    """What a helper model did to a note: every change, confirmation and suggestion stays visible."""
    kind: Literal["changed", "confirmed", "suggested"]
    what: str                    # in plain words
    page: int = 0
    row: str = ""                # row and column name, only for a figure of a table
    column: str = ""
    ours: str = ""
    helper: str = ""


@dataclass
class Note:
    number: str
    title: str
    page: int
    blocks: list[Block] = field(default_factory=list)        # content before the first subsection
    subsections: list[Subsection] = field(default_factory=list)
    label: Literal["good", "likely", "check"] = "good"       # good: confirmed; likely: no fault found, not confirmed. Set by quality/labels.py
    reasons: list[str] = field(default_factory=list)         # why to check it, in plain words
    helper: list[HelperMark] = field(default_factory=list)   # filled by pipeline/helper only


@dataclass
class Issue:
    code: str                    # short fixed name, e.g. "gap_in_numbers"
    detail: str = ""
    severity: Literal["fail", "warn"] = "fail"   # any "fail" prevents status ok
    page: int | None = None
    note: int | None = None      # position in FilingResult.notes, None if it concerns the filing


@dataclass
class FilingMeta:
    filing_id: str
    crn: str = ""
    company: str = ""
    year: int | None = None      # year of period_end
    period_end: str = ""         # ISO date
    transaction_id: str = ""
    account_type: str = ""       # Companies House description
    amended: bool = False
    paper_filed: bool | None = None
    barcode: str = ""
    pdf_pages: int = 0
    preferred: bool = True       # the one to use when a company-year has several filings


@dataclass
class FilingResult:
    meta: FilingMeta
    source: str = "pdf"
    status: Status = "failed"
    issues: list[Issue] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    missing_notes: list[str] = field(default_factory=list)   # numbers that must exist but were not found
    directors_statements: list[Subsection] = field(default_factory=list)
    directors_report: list[Subsection] = field(default_factory=list)      # one per heading, [] if none
    split_by: str = "rules"      # "rules" | "haiku" | "local:<model>"
    mentions_convertible: bool = False
    convertible_sentences: list[str] = field(default_factory=list)
    helper: list[HelperMark] = field(default_factory=list)   # about the filing, e.g. a note number that is not used


# ---------- JSON ----------

def to_dict(obj) -> dict:
    return dataclasses.asdict(obj)


def from_dict(cls, data):
    """Inverse of to_dict for the dataclasses above. Unknown keys raise TypeError."""
    if data is None:
        return None
    origin = typing.get_origin(cls)
    if origin is list:
        return [from_dict(typing.get_args(cls)[0], x) for x in data]
    if origin in (typing.Union, types.UnionType):
        inner = [a for a in typing.get_args(cls) if a is not type(None)]
        return from_dict(inner[0], data)
    if dataclasses.is_dataclass(cls):
        hints = typing.get_type_hints(cls)
        unknown = set(data) - set(hints)
        if unknown:
            raise TypeError(f"{cls.__name__}: unknown keys {sorted(unknown)}")
        return cls(**{k: from_dict(hints[k], v) for k, v in data.items()})
    return data


def save_json(obj, path: str | Path) -> None:
    """Write atomically, so an interrupted run never leaves half a file. `.gz` paths are compressed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(to_dict(obj), ensure_ascii=False, separators=(",", ":")).encode()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(gzip.compress(raw, mtime=0) if path.suffix == ".gz" else raw)
    os.replace(tmp, path)


def load_json(cls, path: str | Path):
    path = Path(path)
    raw = path.read_bytes()
    return from_dict(cls, json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw))


# ---------- benchmark format (benchmark/EXAMPLE.json) ----------

def to_benchmark(notes: list[Note]) -> list[dict]:
    """Notes in the layout of the hand-made transcriptions: text and tables in separate fields."""
    def body(page, blocks):
        return {
            "pdf_page": page,
            "text": "\n\n".join(b.text for b in blocks if b.type == "text"),
            "tables": [{"label": b.label, "unit": b.unit, "headers": b.headers, "rows": b.rows}
                       for b in blocks if b.type == "table"],
        }
    return [{"note_number": n.number, "note_title": n.title, **body(n.page, n.blocks),
             "subsections": [{"heading": s.heading, **body(s.page, s.blocks)} for s in n.subsections]}
            for n in notes]


def render_blocks(blocks: list[Block]) -> str:
    """Blocks as plain text: paragraphs as printed, table rows as cells joined by " | "."""
    rendered: list[str] = []
    for block in blocks:
        if block.type == "text":
            if block.text:
                rendered.append(block.text)
        else:
            if block.label:
                rendered.append(block.label)
            if block.headers and any(block.headers):
                rendered.append(" | ".join(block.headers))
            rendered.extend(" | ".join(row) for row in block.rows)
    return "\n".join(rendered)
