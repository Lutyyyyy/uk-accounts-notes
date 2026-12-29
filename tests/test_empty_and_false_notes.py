"""Notes printed empty, policy paragraphs that are no notes, the web form that skips note numbers, stuck numbers."""
import pytest

from pipeline.ingest.stuck import split_stuck_numbers
from pipeline.model import Block, Document, Line, Mark, Note, Page, Word
from pipeline.profiles.uk_notes.marks import _policy_paragraph, _without_policies
from pipeline.quality.checks import check

LATE = "Creditors: amounts falling due after more than one year"


def page(number, *texts, top=100.0):
    """A page with one line per text; `top` is where the first line stands."""
    lines = []
    for row, text in enumerate(texts):
        y, x, words = top + row * 20, 60.0, []
        for part in text.split():
            words.append(Word(part, x, y, x + 6 * len(part), y + 10, 95))
            x += 6 * len(part) + 4
        lines.append(Line(words))
    return Page(number, 600, 800, lines)


def note(number, title, where, text=""):
    return Note(number, title, where, [Block("text", where, text=text)] if text else [])


def codes(pages, notes):
    return [(issue.code, issue.detail) for issue in check(Document("f", "pdf", pages), notes, {}) if issue.severity == "fail"]


def has(code, found):
    return any(item[0] == code for item in found)


# rule 24
def test_a_heading_with_the_next_heading_right_below_is_printed_empty():
    pages = [page(1, f"3 {LATE}", "4 Share capital", "The company has 100 shares.")]
    assert not has("empty_note", codes(pages, [note("3", LATE, 1), note("4", "Share capital", 1, "The company has 100 shares.")]))


def test_empty_at_the_end_of_a_page():
    pages = [page(1, f"3 {LATE}", "Page 5"), page(2, "4 Share capital", "The company has 100 shares.", top=60)]
    assert not has("empty_note", codes(pages, [note("3", LATE, 1), note("4", "Share capital", 2, "The company has 100 shares.")]))


@pytest.mark.parametrize("lines, title, after", [
    ([f"3 {LATE}", "Bank loans 4,000", "4 Share capital"], LATE, "4"),          # a line was read in between: it was lost
    (["3 Tangible fixed assets", "4 Share capital"], "Tangible fixed assets", "4"),   # not a heading that is often empty
    ([f"3 {LATE}", "5 Share capital"], LATE, "5"),                              # a number is missing in between
])
def test_other_empty_notes_stay_a_fault(lines, title, after):
    found = codes([page(1, *lines, "Some text.")], [note("3", title, 1), note(after, "Share capital", 1, "Some text.")])
    assert has("empty_note", found)


def test_an_empty_last_note_stays_a_fault():
    assert has("empty_note", codes([page(1, f"3 {LATE}")], [note("3", LATE, 1)]))


# rule 25
@pytest.mark.parametrize("lines", [
    ["Turnover", "Turnover represents net invoiced sales of goods, excluding value added tax."],
    ["Turnover", "The turnover shown in the profit and loss account represents amounts invoiced in 2012."],
    ["Going concern", "The accounts are prepared on a going concern basis."],
])
def test_a_policy_is_no_note(lines):
    assert _policy_paragraph(page(1, *lines), 0)


@pytest.mark.parametrize("lines", [
    ["Turnover", "The turnover and profit before tax are attributable to the one principal activity."],
    ["Turnover", "2012 2011"],
    ["Turnover", "Sales of goods 1,200,000"],
    ["Turnover"],
    ["Debtors", "Debtors represent amounts owed to the company."],
])
def test_a_real_note_is_kept(lines):
    assert not _policy_paragraph(page(1, *lines), 0)


def test_a_turnover_heading_that_fits_the_gap_stays_a_note():
    doc = Document("f", "pdf", [page(1, "TURNOVER", "Turnover represents the value of work done.", "Debtors", "Trade debtors 5")])
    before = Mark("note", 1, 0, "1", "Accounting policies")
    turnover, debtors = Mark("note", 1, 0, "", "TURNOVER"), Mark("note", 1, 2, "", "Debtors")
    assert _without_policies(doc, before, [turnover], 1) == [turnover]                 # 1, Turnover, 3
    assert _without_policies(doc, before, [turnover, debtors], 1) == [debtors]         # only one number is free
    other = Mark("note", 1, 0, "1", "Company information")
    assert _without_policies(doc, other, [turnover, debtors], 1) == [turnover, debtors]
    misread = Mark("note", 1, 0, "4", "Accounting policies")
    assert _without_policies(doc, misread, [turnover, debtors], 1) == [turnover, debtors]


# rule 26
def form(number, *texts):
    return page(number, "A LIMITED", "Notes to the Abbreviated Accounts", "for the Period Ended 31st March 2013", *texts, top=40)


POLICY = ["1. Accounting policies", "Basis of measurement and preparation of accounts", "Historical cost."]
NOTES = [note("1", "Accounting policies", 1, "Historical cost."), note("5", "Debtors", 2, "Some text.")]


def test_the_web_form_skips_numbers():
    assert not has("gap_in_numbers", codes([form(1, *POLICY), form(2, "5. Debtors", "Some text.")], NOTES))


def test_a_form_page_without_a_note_may_hold_the_lost_one():
    pages = [form(1, *POLICY), form(2, "5. Debtors", "Some text."), form(3, "lost heading", "Some text.")]
    assert has("gap_in_numbers", codes(pages, NOTES))


def test_two_notes_on_one_page_are_not_this_form():
    pages = [form(1, *POLICY, "5. Debtors", "Some text.")]
    assert has("gap_in_numbers", codes(pages, [NOTES[0], note("5", "Debtors", 1, "Some text.")]))


def test_other_accounts_with_a_gap_stay_a_fault():
    pages = [page(1, "Notes to the accounts", "1. Accounting policies", "Historical cost."), page(2, "5. Debtors", "Some text.")]
    assert has("gap_in_numbers", codes(pages, NOTES))


# rule 27
@pytest.mark.parametrize("text, words", [
    ("2Tangible fixed assets", ["2", "Tangible", "fixed", "assets"]),
    ("3.Debtors", ["3.", "Debtors"]),
    ("10Creditors: amounts falling due within one year", ["10", "Creditors:"]),
])
def test_a_stuck_number_is_split_off(text, words):
    line = split_stuck_numbers(Document("f", "pdf", [page(1, text)])).pages[0].lines[0]
    assert [word.text for word in line.words][:len(words)] == words
    assert line.words[0].x1 == line.words[1].x0


@pytest.mark.parametrize("text", ["2Assets sold for 500", "31March 2012", "50Ordinary shares", "2A Smith Street", "99Debtors", "Debtors"])
def test_other_lines_stay(text):
    line = split_stuck_numbers(Document("f", "pdf", [page(1, text)])).pages[0].lines[0]
    assert line.text == text
