"""UK-notes words used by otherwise general pipeline stages."""
from __future__ import annotations

import re
from typing import Iterable, Iterator

from ...model import Note, Subsection, render_blocks


_NOTES_HEADER = re.compile(r"^notes?\s+(?:to|\(continued\)|forming\s+part)|^notes?\s*$", re.I)
_PERIOD_HEADER = re.compile(r"^(?:for\s+the\s+)?(?:year|period)\s+ended\b", re.I)
_CONVERTIBLE = re.compile(r"\bconvert(?:-\s*)?ib(?:le|ility)\w*\b", re.I)
_DIRECTORS_TITLE = re.compile(
    r"related part(?:y|ies)|directors?['’]?s?\b.*\b(?:advances?|loans?|credits?|transactions?|guarantees?|current accounts?)\b"
    r"|\b(?:advances?|loans?|credits?|transactions?|guarantees?)\b.*\bdirectors?\b", re.I)
_DIRECTORS_TEXT = re.compile(
    r"\bdirectors?['’]?s?\s+(?:loans?|current\s+accounts?|advances?)\b"
    r"|\b(?:loans?|advances?|transactions?)\s+(?:from|to|by|with|made\s+by|made\s+to)\s+(?:(?:the|a|its|our)\s+)?(?:company['’]s\s+)?directors?\b"
    r"|\b(?:owed|owing|due|lent|loaned|repaid|payable|repayable)\s+(?:to|by|from)\s+(?:(?:the|a|its)\s+)?(?:company['’]s\s+)?directors?\b", re.I)


def _searchable_parts(notes: list[Note], directors: Iterable[Subsection] = ()) -> Iterator[str]:
    for note in notes:
        yield note.title
        for block in note.blocks:
            yield block.text if block.type == "text" else render_blocks([block])
        for section in note.subsections:
            yield section.heading
            for block in section.blocks:
                yield block.text if block.type == "text" else render_blocks([block])
    for section in directors:
        yield section.heading
        for block in section.blocks:
            yield block.text if block.type == "text" else render_blocks([block])


def directors_transactions(text: str, *titles: str) -> str:
    """"note": the heading says it is about dealings with directors or related parties. "mentioned": only the text does."""
    if any(_DIRECTORS_TITLE.search(title) for title in titles):
        return "note"
    return "mentioned" if _DIRECTORS_TEXT.search(" ".join(text.split())) else ""


def _director_notes(notes: list[Note]) -> str:
    """Numbers (or titles) of the notes that are about, or mention, transactions with directors."""
    return ";".join(
        note.number or note.title for note in notes
        if any(directors_transactions(render_blocks(part.blocks), note.title, getattr(part, "heading", "")) for part in (note, *note.subsections))
    )


def flag_convertible(
    notes: list[Note],
    directors_statements: Iterable[Subsection] = (),
    directors_report: Iterable[Subsection] = (),
) -> tuple[bool, list[str]]:
    matches: list[str] = []
    directors = (*directors_report, *directors_statements)
    for part in _searchable_parts(notes, directors):
        if not part:
            continue
        for sentence in re.split(r"(?<=[.!?])(?=\s|$)", part):
            if _CONVERTIBLE.search(sentence) and sentence not in matches:
                matches.append(sentence)
    return bool(matches), matches
