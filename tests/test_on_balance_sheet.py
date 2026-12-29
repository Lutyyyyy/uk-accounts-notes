import pytest

from pipeline.model import Document, Line, Page, Word
from pipeline.profiles.uk_notes.words import directors_transactions
from pipeline.structure import find_marks


def doc(*pages):
    out = []
    for number, lines in enumerate(pages, 1):
        made = []
        for i, text in enumerate(lines):
            y, x, words = 100 + i * 60, 200, []
            for token in text.split():
                words.append(Word(token, x, y, x + 18 * len(token), y + 30, 95)); x += 18 * len(token) + 15
            made.append(Line(words))
        out.append(Page(number, 2480, 3508, made))
    return Document("f", "pdf", out)


def found(*pages):
    return [(m.kind, m.number, m.title) for m in find_marks(doc(*pages), {"structure": {}}) if m.kind == "note"]


TOP = ["ACME LIMITED", "Balance sheet", "As at 31 July 2017", "Current assets 230 99", "Net assets 219 20"]
DECLARATION = ["Director's confirmations", "The directors consider that the Company is entitled to exemption from audit under section 477"]


def test_notes_without_numbers_under_the_balance_sheet_end_at_the_declarations():
    assert found([*TOP, "Notes", "General information", "Acme is a private company limited by shares in England.",
                  "Average number of employees", "The average number of employees during the year was seven.", *DECLARATION]) == [
        ("note", "", "General information"), ("note", "", "Average number of employees")]


def test_numbered_note_on_a_continued_balance_sheet():
    assert found(TOP, ["ACME LIMITED", "Balance sheet (continued)", "As at 31 July 2017", "1. Amended accounts",
                       "These accounts replace the original accounts for the year."]) == [("note", "1", "Amended accounts")]


def test_balance_sheet_without_notes_gives_none():
    assert found([*TOP, *DECLARATION]) == []
    assert found([*TOP, "The notes on page 2 form part of these accounts."]) == []


def test_boxes_and_guidance_of_the_dormant_form_are_not_notes():
    assert found(["AA02", "Dormant company accounts (DCA)", "1 Company details", "2 Date of balance sheet", "3 Accounts"],
                 ["AA02", "Dormant company accounts (DCA)", "4 Date of approval of accounts", "5 Director's signature", "6 Guidance"]) == []


def test_lost_dots_do_not_hide_the_later_notes():
    page = ["ACME LIMITED", "Notes to the accounts", "1 Accounting policies", "11 Accounting convention", "The accounts follow the historical cost convention.",
            "12 Compliance with standards", "The accounts follow the standards that apply.", "2 Share capital", "Allotted and fully paid 1 share"]
    assert [n for _, n, _ in found(page)] == ["1", "2"]


@pytest.mark.parametrize("text, title, expected", [
    ("Nothing was paid.", "Related party transactions", "note"), ("", "Directors' advances, credits and guarantees", "note"),
    ("", "Transactions with directors", "note"), ("Included is an amount owed to the directors of £500.", "Creditors", "mentioned"),
    ("Director's loan account 1,200", "Creditors", "mentioned"), ("Trade creditors 500", "Creditors", ""),
    ("records that are sufficient to show and explain the company's transactions", "Directors' responsibilities", ""),
    ("Wages 500", "Directors' remuneration", ""), ("The company was controlled by the director.", "Controlling party", ""),
])
def test_directors_transactions(text, title, expected):
    assert directors_transactions(text, title) == expected


def test_notice_of_the_meeting_ends_the_notes():
    marks = find_marks(doc(["ACME PLC", "Notes to the accounts", "1 Accounting policies", "The accounts follow the historical cost convention.", "2 Share capital", "One share was issued."],
                           ["Notice of the Annual General Meeting", "Ordinary Resolution", "To receive the accounts"]), {"structure": {}})
    assert [(m.page, m.line) for m in marks if m.kind == "end"] == [(2, 0)]
