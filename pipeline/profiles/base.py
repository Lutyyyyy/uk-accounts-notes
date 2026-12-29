"""Interface supplied by a document profile. Every name below is required (see ARCHITECTURE.md)."""
from __future__ import annotations

import re
from typing import Any, Protocol

from ..model import Document, Mark, Note


class Profile(Protocol):
    NOTES_HEADER: re.Pattern      # page header of the section, removed as furniture by structure/build.py
    PERIOD_HEADER: re.Pattern     # "for the year ended ..." page header, removed the same way

    def find_marks(self, doc: Document, cfg: dict) -> list[Mark]: ...

    def find_directors(self, doc: Document, cfg: dict, marks: list[Mark]): ...

    def flag_topics(self, notes: list[Note], statements: Any, report: Any) -> tuple[bool, list[str]]: ...

    def director_notes(self, notes: list[Note]) -> str: ...

    def directors_transactions(self, text: str, *titles: str) -> str: ...
