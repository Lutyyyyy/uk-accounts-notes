"""The helper model: which answers are accepted, and that nothing it says enters the data unconfirmed."""
import copy
import json

import pytest

from pipeline.helper import apply as ap
from pipeline.model import Block, Document, FilingMeta, FilingResult, HelperMark, Line, Note, Page, Word, to_dict
from pipeline.quality.export import _helper_cells


def page(number, *texts, top=60.0):
    lines = []
    for row, text in enumerate(texts):
        x, y, words = 60.0, top + row * 40, []
        for part in text.split():
            words.append(Word(part, x, y, x + 6 * len(part), y + 10, 95))
            x += 6 * len(part) + 4
        lines.append(Line(words))
    return Page(number, 600, 800, lines)


def table(rows, headers=("", "2012 £", "2011 £")):
    return Block("table", 1, headers=list(headers), rows=[list(row) for row in rows])


def checked(block, *reasons):
    return Note("2", "Debtors", 1, [block], label="check", reasons=list(reasons))


def figure(ours, alt=""):
    return {"kind": "figure", "note": 0, "page": 1, "ours": ours, "alt": alt, "reason": f"unsure figure: {ours}"}


SUM = [["Trade debtors", "100", "80"], ["Other debtors", "28", "20"], ["", "120", "100"]]


def test_a_figure_both_read_is_confirmed():
    note = checked(table([["Trade debtors", "57", "80"]]))
    assert ap._apply_figure(note, figure("57"), {"figure": "£57"})
    assert note.blocks[0].rows == [["Trade debtors", "57", "80"]] and note.helper[0].kind == "confirmed"


def test_the_second_reading_confirms_a_change():
    note = checked(table([["Trade debtors", "1,832", "80"]]))
    assert ap._apply_figure(note, figure("1,832", "1,882"), {"figure": "1,882"})
    assert note.blocks[0].rows[0][1] == "1,882" and note.helper[0].kind == "changed"


def test_the_sum_confirms_a_change():
    note = checked(table([["Trade debtors", "100", "80"], ["Other debtors", "28", "25"], ["", "120", "105"]]))
    assert ap._apply_figure(note, figure("28"), {"figure": "20"})
    assert note.blocks[0].rows[1][1] == "20"


def test_an_unconfirmed_figure_is_only_a_suggestion():
    note = checked(table([["Trade debtors", "1973", "80"]]))
    assert not ap._apply_figure(note, figure("1973", "1978"), {"figure": "7,573"})
    assert note.blocks[0].rows[0][1] == "1973"
    assert [(mark.kind, mark.helper) for mark in note.helper] == [("suggested", "7,573")]


def test_a_lost_sign_needs_proof():
    note = checked(table([["Loss", "875", "80"]]))
    assert not ap._apply_figure(note, figure("875"), {"figure": "(875)"})
    note = checked(table([["Charge", "95)", "80"]]))
    assert ap._apply_figure(note, figure("95)"), {"figure": "95"}) and note.blocks[0].rows[0][1] == "95"


@pytest.mark.parametrize("answer", ["unreadable", "", "£", "-"])
def test_no_figure_settles_nothing(answer):
    note = checked(table([["Loss", "7", "80"]]))
    assert not ap._apply_figure(note, figure("7"), {"figure": answer})
    assert note.blocks[0].rows[0][1] == "7"


COLUMNS = {"kind": "columns", "note": 0, "page": 1, "reason": "column names missing"}


def test_only_empty_column_names_are_filled_with_words_we_read():
    doc = Document("f", "pdf", [page(1, "2 Debtors", "2012 2011", "£ £", "Trade debtors 1,000 800")])
    note = checked(table([["Trade debtors", "1,000", "800"]], ("", "", "")))
    assert ap._apply_columns(doc, note, COLUMNS, {"names": ["2012 £", "2011 £"]})
    assert note.blocks[0].headers == ["", "2012 £", "2011 £"]
    note = checked(table([["Trade debtors", "1,000", "800"]], ("", "", "")))
    assert not ap._apply_columns(doc, note, COLUMNS, {"names": ["2014 £", "2013 £"]})      # never read on this page
    assert note.blocks[0].headers == ["", "", ""]
    note = checked(table([["Trade debtors", "1,000", "800"]], ("", "2011 £", "")))
    assert not ap._apply_columns(doc, note, COLUMNS, {"names": ["2012 £", "2011 £"]})      # contradicts a name we have
    assert not ap._apply_columns(doc, note, COLUMNS, {"names": "wrong table"})


def row_case(note, at=0):
    return {"kind": "row", "note": 0, "page": 1, "reason": "x", "row": at, "rows": copy.deepcopy(note.blocks[0].rows)}


def test_rows():
    doc = Document("f", "pdf", [page(1, "2 Fixed assets", "At 1 May 2011 530", "At 1 April 2012 and 31", "March 2013 700")])
    one = ("", "£")
    note = checked(table([["At 1 May 2011", ""]], one))
    assert ap._apply_row(doc, note, row_case(note), {"figures": ["530"], "continues": False}) and note.blocks[0].rows == [["At 1 May 2011", "530"]]
    note = checked(table([["At 1 May 2011", ""]], one))
    assert not ap._apply_row(doc, note, row_case(note), {"figures": ["999"], "continues": False}) and note.blocks[0].rows == [["At 1 May 2011", ""]]
    assert ap._apply_row(doc, note, row_case(note), {"figures": [""], "continues": False}) and note.blocks[0].rows == [["At 1 May 2011", ""]]
    note = checked(table([["At 1 April 2012 and 31", ""], ["March 2013", "700"]], one))
    assert ap._apply_row(doc, note, row_case(note), {"figures": ["700"], "continues": True})
    assert note.blocks[0].rows == [["At 1 April 2012 and 31 March 2013", "700"]]


def test_a_whole_table():
    wrong = "does not add up: total, 2012 £: printed 120, the items give 128"
    answer = {"columns": [], "rows": [["Trade debtors", "100", "80"], ["Other debtors", "20", "20"], ["", "120", "100"]]}
    note = checked(table(SUM), wrong)
    assert ap._apply_table(note, {}, answer, {}) == {wrong} and note.blocks[0].rows[1][1] == "20"
    note = checked(table(SUM), wrong)                                                      # the company's own mistake is copied
    assert ap._apply_table(note, {}, {"rows": SUM}, {}) == {wrong} and note.blocks[0].rows == SUM
    note = checked(table(SUM), wrong)
    answer["rows"][1][1] = "29"                                                           # does not add up either
    assert ap._apply_table(note, {}, answer, {}) == set() and note.blocks[0].rows == SUM
    assert ap._apply_table(note, {}, {"rows": answer["rows"][:2]}, {}) == set()


def test_a_settled_note_becomes_likely_never_good():
    note = checked(table(SUM), "a", "b")
    ap._clear(note, {"a"})
    assert (note.label, note.reasons) == ("check", ["b"])
    ap._clear(note, {"b"})
    assert (note.label, note.reasons) == ("likely", [ap.SETTLED])


HEAD = ["A LIMITED", "NOTES TO THE ACCOUNTS"]
CFG = {"profile": "uk_notes", "second_ocr": {"mode": "off"}, "paths": {"data_dir": "/nowhere"}, "checks": {}}


def filing(*lines):
    from pipeline.extract import process
    doc = Document("f", "pdf", [page(1, *HEAD, *lines)])
    return doc, process(doc, FilingMeta("f", "1"), CFG)


def settle(doc, result, *pairs):
    return ap.help_filing(CFG, doc, result, list(pairs))


@pytest.fixture(autouse=True)
def no_second(monkeypatch):
    monkeypatch.setattr(ap, "load_second", lambda cfg, filing_id: None)


POLICY = ["1 Accounting policies", "The accounts are prepared under the historical cost convention."]
LOST = [*POLICY, "Z Debtors", "The debtors are due within one year.", "3 Share capital", "The company has 100 shares."]


def test_a_missing_note_is_built_from_our_own_lines():
    doc, result = filing(*LOST)
    assert result.missing_notes == ["2"]
    settle(doc, result, ({"kind": "missing", "note": None, "number": "2"}, {"line": "1:4", "heading": "Debtors"}))
    assert [(note.number, note.title) for note in result.notes] == [("1", "Accounting policies"), ("2", "Debtors"), ("3", "Share capital")]
    assert result.notes[1].blocks[0].text == "The debtors are due within one year." and result.missing_notes == []
    assert all(note.label != "good" for note in result.notes[:2])


@pytest.mark.parametrize("answer", [
    {"line": "1:4", "heading": "Creditors falling due"},        # not what we read in that line
    {"line": "9:4", "heading": "Debtors"},                      # no such page
    {"line": "1:7", "heading": "The company has 100 shares."},  # behind note 3
])
def test_a_heading_that_does_not_match_changes_nothing(answer):
    doc, result = filing(*LOST)
    before = to_dict(result)
    settle(doc, result, ({"kind": "missing", "note": None, "number": "2"}, answer))
    assert to_dict(result) == before


def test_an_unused_number_takes_the_warning_away():
    doc, result = filing(*POLICY, "3 Share capital", "The company has 100 shares.")
    assert result.notes[0].label == "check"
    settle(doc, result, ({"kind": "missing", "note": None, "number": "2"}, {"line": None}))
    assert result.missing_notes == [] and result.notes[0].label == "likely" and result.helper[0].kind == "confirmed"


def test_marks_reach_the_figure_table():
    marks = [HelperMark("changed", "figure, confirmed by the sum", 1, "Trade", "2012 £", "28", "20"), HelperMark("suggested", "figure", 1, "Trade", "2011 £", "5", "6")]
    assert _helper_cells(marks, "Trade", "2012 £", "20") == {"HelperDid": "changed from 28", "HelperSuggests": ""}
    assert _helper_cells(marks, "Trade", "2011 £", "5") == {"HelperDid": "", "HelperSuggests": "6"}


def test_broken_answers(tmp_path):
    for text in ("no json", '{"id": "x"}', json.dumps({"answer": "[1]"}), json.dumps({"answer": "{broken"})):
        (tmp_path / "a.json").write_text(text)
        assert ap.read_answer(tmp_path / "a.json") is None
    assert ap.read_answer(tmp_path / "none.json") is None


@pytest.mark.parametrize("line, title", [
    ("3.~=- Share capital", "Share capital"), ("_ 3° Share capital", "Share capital"), ("' 4. CALLED UP SHARE CAPITAL", "CALLED UP SHARE CAPITAL"),
    ("@ 1 Accounting policies", "Accounting policies"), ("Share capital 2012 2011", "Share capital"), ("3 Share capital", "Share capital")])
def test_the_title_has_no_scraps_of_the_number(line, title):
    doc = Document("f", "pdf", [page(1, line)])
    assert ap._heading_mark(doc, (1, 0), title, "3").title == title


def test_a_misread_figure_leaves_the_row_name():
    doc = Document("f", "pdf", [page(1, "2 Fixed assets", "At 31 May 2011 A00_ 400", "At 1 May 2012 (End of lease) 7")])
    note = checked(table([["At 31 May 2011 A00_", ""], ["At 1 May 2012 (End of lease)", ""]], ("", "£")))
    assert ap._apply_row(doc, note, row_case(note), {"figures": ["400"]}) and note.blocks[0].rows[0] == ["At 31 May 2011", "400"]
    assert ap._apply_row(doc, note, row_case(note, 1), {"figures": ["7"]}) and note.blocks[0].rows[1] == ["At 1 May 2012 (End of lease)", "7"]


def test_no_note_behind_the_end_of_the_notes():
    from pipeline.model import Mark
    marks = [Mark("note", 1, 0, "1", "Accounting policies")]
    assert ap._fits(marks, (2, 5), "2", None) and ap._fits(marks, (2, 5), "2", Mark("end", 3, 0))
    assert not ap._fits(marks, (2, 5), "2", Mark("end", 2, 5))


def test_an_empty_heading_without_a_number_stays_marked():
    doc, result = filing(*POLICY)
    result.notes.append(Note("", "OPERATING PROFIT", 1, label="check", reasons=["no text found"]))
    ap.help_filing(CFG, doc, result, [({"kind": "empty", "note": 1, "page": 1, "line": 9, "reason": "no text found"}, {"from": None})])
    assert result.notes[1].label == "check"


@pytest.mark.parametrize("line, found", [("2 Share capital Nominal value 2012 Number", True), ("2 Going concern", True), ("3 Debtors", True),
                                         ("2 Ordinary shares of £1 each", False), ("31 December 2012", False), ("Share capital", False)])
def test_another_note_inside_is_noticed(line, found):
    assert bool(ap._note_inside(Note("1", "Accounting policies", 1, [Block("text", 1, text=f"Some text.\n{line}")]))) is found


def test_a_suggested_figure_says_where_it_belongs():
    from pipeline.model import HelperMark
    from pipeline.quality.export import _helper_text

    mark = HelperMark("suggested", "figure in a row we read as empty", 5, row="At 31 March 2014", column="Total", ours="", helper="7,963")
    assert _helper_text([mark]) == "suggested: figure in a row we read as empty [At 31 March 2014 / Total] (empty -> 7,963)"


def test_a_part_goes_to_the_note_that_was_just_found():
    from pipeline.model import Mark
    doc = Document("f", "pdf", [page(1, "l Accounting policies", "Text.", "Turnover", "Sales of goods.", "2 Debtors", "More text.")])
    marks = [Mark("note", 1, 2, "", "Turnover", [1]), Mark("note", 1, 4, "2", "Debtors", [2])]
    part = ({"kind": "number", "note": 0, "page": 1, "line": 2}, {"kind": "part", "number": None})
    found = ({"kind": "missing", "note": None, "number": "1"}, {"line": "1:0", "heading": "Accounting policies"})
    drop, add, said, _ = ap._boundaries(doc, marks, [part, found])
    assert drop == {(1, 2)} and [mark.number for mark in add] == ["1"] and len(said[(1, 0)]) == 2


def test_a_heading_two_answers_name_is_added_once():
    from pipeline.model import Mark
    doc = Document("f", "pdf", [page(1, "l Accounting policies", "Text.", "2 Debtors", "More text.")])
    marks = [Mark("note", 1, 0, "", "Accounting policies", [3]), Mark("note", 1, 2, "2", "Debtors", [2])]
    number = ({"kind": "number", "note": 0, "page": 1, "line": 0}, {"kind": "note", "number": "1"})
    found = ({"kind": "missing", "note": None, "number": "1"}, {"line": "1:0", "heading": "Accounting policies"})
    assert len(ap._boundaries(doc, marks, [number, found])[1]) == 1


def test_a_note_before_a_heading_without_a_number_stays_check():
    note = checked(table([["Trade debtors", "57", "80"]]), "unsure figure: 57")
    after = Note("", "Turnover", 1, [Block("text", 1, "Sales.")], label="check", reasons=["its number was not read"])
    doc = Document("f", "pdf", [page(1, "2 Debtors", "Trade debtors 57 80")])
    result = FilingResult(FilingMeta("f", "1"), notes=[note, after])
    ap.help_filing(CFG, doc, result, [(figure("57"), {"figure": "57"})])
    assert note.label == "check" and "Turnover" in note.reasons[0]


def test_a_cell_with_words_is_never_replaced():
    for ours, theirs, alt in (("Ordinary £1", "1", ""), ("£1 each", "1", "1"), ("4 January", "1", "1")):
        note = checked(table([["Class", ours, "80"]]))
        ap._apply_figure(note, figure(ours, alt), {"figure": theirs})
        assert note.blocks[0].rows[0][1] == ours


def test_a_sign_is_not_lost_on_the_second_reading_alone():
    note = checked(table([["Loss", "(4)", "80"]]))
    assert not ap._apply_figure(note, figure("(4)", "1"), {"figure": "1"})
    assert note.blocks[0].rows[0][1] == "(4)" and note.helper[0].kind == "suggested"


@pytest.mark.parametrize("rows, at", [
    ([["Cost", ""], ["At 31 March 2012", ""], ["", "164"]], 1),
    ([["Cost", ""], ["", "164"], ["At 31 March 2012", ""]], 2)])
def test_figures_beside_their_name_are_joined_not_doubled(rows, at):
    doc = Document("f", "pdf", [page(1, "Cost", "At 31 March 2012", "164")])
    note = checked(table(rows, ("", "£")))
    case = {"kind": "row", "note": 0, "page": 1, "row": at, "rows": copy.deepcopy(rows), "reason": "x"}
    assert ap._apply_row(doc, note, case, {"figures": ["164"], "continues": False})
    assert note.blocks[0].rows == [["Cost", ""], ["At 31 March 2012", "164"]]


def test_a_numbered_heading_between_stops_the_joining():
    doc = Document("f", "pdf", [page(1, "3. Debtors", "Trade debtors 5", "4] Share capital", "Allotted 5")])
    assert ap._heading_between(doc, (1, 0), (1, 3)) and not ap._heading_between(doc, (1, 0), (1, 2))


@pytest.mark.parametrize("block, fault", [
    (table([["A", "1", "2"]], ("", "2012 £", "")), "no name"),
    (table([["A", "1", "2"]], ("", "2015 2014 £", "No.")), "two years"),
    (table([["A", "1", "2"]], ("", "1 April 2014 to 31 March 2015", "x")), ""),
    (table([["A", "1", "2"]], ("Total share capital:", "a", "b")), "row name"),
    (table([["A", "1", "2"], ["Total", "", ""]]), "last row"),
    (table([["A", "1", ""]]), "only row"),
    (table([["A", "1", "2"], ["B", "1", ""]]), ""),
    (Block("text", 1, "Accountants' report to the directors"), "another part"),
    (table([["A", "1", "2"]]), "")])
def test_other_faults(block, fault):
    found = ap._other_fault(checked(block))
    assert fault in found and bool(fault) == bool(found)


def test_a_settled_note_with_another_fault_stays_check():
    note = checked(table([["Trade debtors", "57", "80"], ["Total", "", ""]]), "unsure figure: 57")
    doc, result = filing(*POLICY)
    result.notes = [note]
    settle(doc, result, (figure("57"), {"figure": "57"}))
    assert note.label == "check" and note.reasons == ["the last row has no figures"]


def test_brackets_around_dirt_are_a_sign_too():
    note = checked(table([["Dividends", "(30\u00b0000)", "80"]]))
    assert not ap._apply_figure(note, figure("(30\u00b0000)"), {"figure": "30,000"})
    assert note.blocks[0].rows[0][1] == "(30\u00b0000)"


def test_a_point_for_the_comma_of_thousands():
    note = checked(table([["At 30 April", "1,909", "80"]]))
    assert ap._apply_figure(note, figure("1,909", "1,000"), {"figure": "1.000"})
    assert note.blocks[0].rows[0][1] == "1,000"


@pytest.mark.parametrize("rows, lost", [
    ([["Depreciation", ""], ["At 1 October 2011", "517"], ["Charge for year", ""], ["At 30 September 2012", "2,613"]], "Charge for year"),
    ([["Cost", ""], ["At 1 May 2010", "495"], ["additions", "5"], ["disposals", ""], ["At 30 April 2011", "500"]], ""),
    ([["Cost", ""], ["At", ""], ["additions", "3,101"], ["disposals", ""], ["At 31 March 2012", "3,101"]], ""),
    ([["At 31 March 2012", "775"], ["Net Book Value", ""], ["At 31 March 2012", "2,326"], ["At 31 March 2011", "9"]], "")])
def test_an_empty_row_that_breaks_the_sum(rows, lost):
    assert ap._lost_figure(table(rows, ("", "£"))) == lost
