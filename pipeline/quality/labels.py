"""One label per note, from the issues found by `checks` and `strict`, with the reasons in plain words.

check:  something in the note is wrong or missing, or looks so
likely: no such fault was found, but the note is not confirmed (`strict`)
good:   no fault was found and both readings give the same note

Numbers of notes that must exist but were not found go to `FilingResult.missing_notes`.
"""
from __future__ import annotations

import re

from ..model import Issue, Note

_REASONS = {
    "missing_number": "its number was not read",
    "duplicate_number": "another note has the same number",
    "empty_note": "no text found",
    "very_long_note": "unusually long, may contain another note",
    "low_confidence": "poorly readable page",
    "blank_row": "row without amounts: {0}",
    "unsure_figure": "unsure figure: {0}",
    "unreadable_figure": "unreadable figure: {0}",
    "blank_total": "a total without an amount: {0}",
    "shifted_column_names": "column names may be shifted",
    "column_names_missing": "column names missing",
    "wrong_sum": "does not add up: {0}",
    "year_differs": "differs from the other year's accounts: {0}",
    "impossible_date": "date that does not exist: {0}",
    "gap_in_numbers": "note {0} after it was not found, its text may be here",
    "later_note_found": "a later heading was not taken as a note: {0}",
}


def _missing(notes: list[Note], issues: list[Issue]) -> list[str]:
    numbers: set[int] = set()
    for issue in issues:
        found = re.match(r"\d+", issue.detail)
        if not found:
            continue
        if issue.code in {"gap_in_numbers", "note_reference_missing", "later_note_found"}:
            numbers.add(int(found.group()))
        elif issue.code == "first_note_not_1":
            numbers.update(range(1, int(found.group())))
    have = {note.number.strip() for note in notes}
    return [str(number) for number in sorted(numbers) if str(number) not in have]


def label_notes(notes: list[Note], issues: list[Issue]) -> list[str]:
    """Sets `label` and `reasons` of every note; returns the numbers of the missing notes."""
    for note in notes:
        note.label, note.reasons = "good", []
    for issue in sorted(issues, key=lambda issue: issue.code == "not_confirmed"):     # faults first
        if issue.note is not None and (issue.code in _REASONS or issue.code == "not_confirmed"):
            note = notes[issue.note]
            if issue.code == "not_confirmed":
                if note.label == "check":
                    continue
                note.label, reason = "likely", issue.detail
            else:
                note.label, reason = "check", _REASONS[issue.code].format(issue.detail)
            if reason not in note.reasons:
                note.reasons.append(reason)
    return _missing(notes, issues)
