"""Faults found in a hand check: dirt beside amounts, dates confused with amounts, titles, false notes."""
import pytest

from pipeline.model import Block, Document, Line, Page, Word
from pipeline.quality.figures import _clean_amount, check_table, damaged
from pipeline.profiles.uk_notes.marks import find_marks
from pipeline.structure.tables import _header_cell
from pipeline.structure.tidy import merge_split_columns

CFG = {"structure": {}}


def table(headers, rows): return Block("table", 1, headers=headers, rows=rows)


@pytest.mark.parametrize("text, date", [("31.12.2013", True), ("31/03/12", True), ("311211", True), ("30610", True),
                                        ("25.102", False), ("401910", False), ("133.799", False), ("2013", True)])
def test_dates_and_amounts(text, date): assert _header_cell(text) is date


@pytest.mark.parametrize("cell, result", [
    ("{58,205)", ("(58,205)", True)), ("20,300 £", ("20,300", True)), ("12,513*", ("12,513", True)), ("1,254;656", ("1,254,656", True)),
    ("26!", ("26", False)), ("§38,562", ("538,562", False)), ("§,592,973", ("5,592,973", False)), ("§6,051", ("56,051", False)),
    ("84,513-", ("84,513", False)), ("(2,151", ("(2,151)", False)), ("51 304", ("51,304", False)), ("4,176 592", ("4,176,592", False)), ("198,123 ea Sele", ("198,123", False)),
    ("1,234", None), ("(5)", None), ("-", None), ("25%", None), ("31 December", None), ("£'000", None), ("0 001", None),
])
def test_clean_amount(cell, result): assert _clean_amount(cell) == result


def test_doubtful_repair_stays_only_if_the_table_adds_up():
    good = table(["", "2013 £"], [["Cost", "100,000"], ["Additions", "51 304"], ["", "151,304"]])
    assert not check_table(good, {}) and good.rows[1][1] == "51,304"
    bad = table(["", "2013 £"], [["Cost", "100,000"], ["Additions", "51 304"], ["Other", "7,000"]])
    assert [i.code for i in check_table(bad, {})] == ["unreadable_figure"] and bad.rows[1][1] == "51 304"


def test_second_reading_comes_before_cleaning():
    block = table(["", "2013 £"], [["Cost", "2,226"], ["Additions", "26!"], ["", "2,487"]])
    word = Word("26!", 0, 0, 1, 1, 90, "261", True)
    check_table(block, {(1, "26"): word})
    assert block.rows[1][1] == "261"


def test_two_amounts_in_one_cell_are_reported():
    assert damaged("98 (4,838)") and not damaged("4,838") and not damaged("31 December 2020")


def test_total_without_amount():
    block = table(["", "2013 £", "2012 £"], [["A shares", "6,703", "1"], ["B shares", "859", "-"], ["", "7,562", ""]])
    assert "blank_total" in [i.code for i in check_table(block, {})]


def test_split_column_is_joined():
    block = table(["", "2023 £", "", "2022 £"], [["Trade debtors", "", "11,513", "22,390"], ["Other debtors", "0", "", "3,070"]])
    merge_split_columns(block)
    assert block.headers == ["", "2023 £", "2022 £"] and block.rows == [["Trade debtors", "11,513", "22,390"], ["Other debtors", "0", "3,070"]]
    subtotal = table(["", "2023 £", ""], [["Trade debtors", "5", "6"]])
    merge_split_columns(subtotal)
    assert len(subtotal.headers) == 3


def page(*lines):
    """(y, x, text) per line; a leading number may sit higher than its title: (y, x, text, number, number_y)"""
    made = []
    for y, x, text, *number in lines:
        words, at = [], x
        if number: words.append(Word(number[0], 60, number[1], 70, number[1] + 10))
        for w in text.split():
            words.append(Word(w, at, y, at + 6 * len(w), y + 10)); at += 6 * len(w) + 4
        made.append(Line(words))
    return Document("x", "pdf", [Page(1, 600, 850, made)])


def notes(doc): return [(m.number, m.title) for m in find_marks(doc, CFG) if m.kind == "note"]


def placed_line(y, *words):
    return Line([Word(text, x, y, x + max(6, 6 * len(text)), y + 10) for text, x in words])


def placed_doc(*lines):
    return Document("x", "pdf", [Page(1, 600, 850, list(lines))])


@pytest.mark.parametrize("heading, following, expected", [
    ([('Share', 90), ('capita!', 130), ('2013', 440), ('2012', 510)], "Ignored title", "Share capital"),
    ([('Share', 90), ('capital', 130), ('2013', 440), ('2012', 510)], "Ignored title", "Share capital"),
    ([('Important!', 90)], "Actual heading", "Actual heading"),
])
def test_only_a_certain_terminal_exclamation_is_repaired_in_a_numbered_title(heading, following, expected):
    doc = placed_doc(
        placed_line(40, ("Notes", 60), ("to", 100), ("the", 120), ("accounts", 145)),
        placed_line(80, ("1", 60), ("Accounting", 90), ("policies", 155)),
        placed_line(120, ("2", 60), *heading),
        placed_line(140, (following, 90)),
        placed_line(180, ("3", 60), ("Employees", 90)),
    )
    assert notes(doc) == [("1", "Accounting policies"), ("2", expected), ("3", "Employees")]


def numbered_row_doc(sequence_reaches_row):
    lines = [placed_line(40, ("Notes", 60), ("to", 100), ("the", 120), ("accounts", 145))]
    last = 9 if sequence_reaches_row else 4
    lines.extend(placed_line(40 + number * 30, (str(number), 60), (f"Heading{number}", 90)) for number in range(1, last + 1))
    lines.extend([
        placed_line(360, ("value:", 360), ("£", 480), ("£", 550)),
        placed_line(380, ("10", 70), ("ordinary", 140), ("10p", 360), ("]", 480), ("1", 550)),
    ])
    return placed_doc(*lines)


def test_a_nonsequential_numbered_table_row_is_not_a_note():
    assert [number for number, _ in notes(numbered_row_doc(False))] == ["1", "2", "3", "4"]
    assert notes(numbered_row_doc(True))[-1] == ("10", "ordinary")


def test_title_over_two_lines_with_the_number_between_them():
    doc = page((40, 60, "Notes to the accounts"), (80, 90, "Accounting policies", "1", 80), (100, 90, "The accounts are prepared under the rules."),
               (200, 90, "Transactions with"), (222, 90, "directors", "2", 217), (250, 90, "The director was owed money."))
    assert notes(doc) == [("1", "Accounting policies"), ("2", "Transactions with directors")]


def test_address_is_no_note():
    doc = page((40, 60, "Notes to the accounts"), (80, 90, "Basis of preparation", "1", 80), (120, 90, "Employees", "2", 120),
               (160, 90, "General information", "3", 160), (200, 90, "The Slipway", "26", 200), (220, 90, "Marina Keep"))
    assert [n for n, _ in notes(doc)] == ["1", "2", "3"]


def test_quote_behind_the_number():
    doc = page((40, 60, "Notes to the accounts"), (80, 90, "Accounting policies", "1", 80), (120, 90, "Intangible fixed assets", "2", 120),
               (160, 90, "Tangible fixed assets", "3‘", 160))
    assert [n for n, _ in notes(doc)] == ["1", "2", "3"]
