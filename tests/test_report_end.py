from __future__ import annotations

import pytest

from pipeline.model import Document, Line, Page, Word
from pipeline.profiles.uk_notes.marks import find_marks


CFG = {"structure": {}}


def line(text: str, y: float, x: float = 50) -> Line:
    words = []
    cursor = x
    for token in text.split():
        width = max(9, len(token) * 7)
        words.append(Word(token, cursor, y, cursor + width, y + 18))
        cursor += width + 7
    return Line(words)


def document(*pages: list[Line]) -> Document:
    return Document("synthetic", "pdf", [Page(i + 1, 1000, 1400, rows) for i, rows in enumerate(pages)])


def marks_for_trailing(text: str):
    return find_marks(document([
        line("Notes to the accounts", 40, 300),
        line("1 Accounting policies", 110),
        line("The accounts use historical cost.", 160),
        line("2 Share capital", 240),
        line("One share was issued.", 290),
        line(text, 380),
        line("This line must remain in the note.", 430),
    ]), CFG)


def test_centred_multiline_accountants_report_ends_notes_and_drops_page_heading():
    doc = document(
        [
            line("REPEATED PAGE HEADER", 30, 350),
            line("Notes to the accounts", 80, 300),
            line("1 Accounting policies", 150),
            line("The accounts use historical cost.", 200),
            line("2 Share capital", 280),
            line("One share was issued.", 330),
        ],
        [
            line("REPEATED PAGE HEADER", 250, 350),
            line("REPORT OF THE ACCOUNTANTS TO THE DIRECTORS OF", 310, 520),
            line("NAME CONTINUES ON NEXT LINE", 350, 350),
            line("The following reproduces the report.", 410),
        ],
    )

    marks = find_marks(doc, CFG)

    assert [(mark.kind, mark.page, mark.line) for mark in marks if mark.kind == "end"] == [
        ("end", 2, 0),
    ]


@pytest.mark.parametrize("text", [
    "The accountants' report to the directors is available separately.",
    "As set out in the report of the accountants to the directors.",
    "INDEPENDENT AUDITOR'S REPORT TO THE DIRECTORS",
    "DIRECTORS' REPORT",
    "COMPANY INFORMATION",
])
def test_report_lookalikes_do_not_end_notes(text):
    assert not [mark for mark in marks_for_trailing(text) if mark.kind == "end"]


def test_accountants_report_before_later_numbered_note_is_not_the_end():
    doc = document(
        [
            line("Notes to the accounts", 40, 300),
            line("1 Accounting policies", 110),
            line("The accounts use historical cost.", 160),
        ],
        [
            line("CERTIFIED ACCOUNTANTS REPORT TO THE BOARD OF DIRECTORS", 80, 520),
            line("Report body.", 140),
        ],
        [
            line("Notes to the accounts", 40, 300),
            line("2 Creditors", 110),
            line("Trade creditors were due within one year.", 160),
        ],
    )

    marks = find_marks(doc, CFG)

    assert [(mark.number, mark.title) for mark in marks if mark.kind == "note"] == [
        ("1", "Accounting policies"),
        ("2", "Creditors"),
    ]
    assert not [mark for mark in marks if mark.kind == "end"]


def test_report_on_next_page_does_not_drop_an_unfinished_note_line():
    doc = document(
        [
            line("Notes to the accounts", 40, 300),
            line("1 Accounting policies", 110),
            line("The accounts use historical cost.", 160),
            line("2 Ultimate parent entity", 240),
            line("the parent entity is identified above", 1300),
            line("Page 3", 1360, 800),
        ],
        [
            line("ACCOUNTANTS' REPORT TO THE DIRECTORS", 80, 520),
            line("Report body.", 140),
        ],
    )

    assert not [mark for mark in find_marks(doc, CFG) if mark.kind == "end"]


@pytest.mark.parametrize("text", [
    "Accountants' report",
    "Chartered Accountants' report",
    "Accountants' report on the unaudited financial statements to the directors of",
    "Accountants' report to the shareholders on the",
])
def test_headings_known_before_still_end_the_notes(text):
    assert [mark.line for mark in marks_for_trailing(text) if mark.kind == "end"] == [5]


@pytest.mark.parametrize("text", [
    "Report of the Accountants",
    "Report of the accountants to the directors of",
    "Chartered Certified Accountants' report",
    "Chartered certified accountants’ report to the",
    "Accountant's report to the director of",
    "Report to the directors on the preparation of the unaudited",
])
def test_new_headings_end_the_notes(text):
    assert [mark.line for mark in marks_for_trailing(text) if mark.kind == "end"] == [5]
