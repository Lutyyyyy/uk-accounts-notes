"""Document -> marks -> notes. Built by job B."""
from __future__ import annotations

from ..model import Document, Mark, Note
from ..profiles import load_profile
from .build import build_notes as _build_notes


def find_marks(doc: Document, cfg: dict) -> list[Mark]:
    """Find note and subsection headings, in printed order. [] when the filing has no notes."""
    return load_profile(cfg).find_marks(doc, cfg)


def find_directors(doc: Document, cfg: dict, marks: list[Mark]):
    return load_profile(cfg).find_directors(doc, cfg, marks)


def build_notes(doc: Document, marks: list[Mark], cfg: dict) -> list[Note]:
    """Copy the words between marks into notes, rebuilding paragraphs and tables. Marks may come from an LLM."""
    return _build_notes(doc, marks, cfg)
