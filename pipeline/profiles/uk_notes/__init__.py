"""UK notes document profile."""

from .directors import find_directors
from .marks import find_marks
from .on_balance_sheet import find_on_balance_sheet
from .words import (
    _NOTES_HEADER as NOTES_HEADER,
    _PERIOD_HEADER as PERIOD_HEADER,
    _director_notes as director_notes,
    directors_transactions,
    flag_convertible as flag_topics,
)

__all__ = [
    "NOTES_HEADER", "PERIOD_HEADER", "director_notes", "directors_transactions",
    "find_directors", "find_marks", "find_on_balance_sheet", "flag_topics",
]
