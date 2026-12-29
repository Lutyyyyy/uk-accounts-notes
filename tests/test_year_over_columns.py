from pipeline.model import Word
from pipeline.structure.lines import BodyLine
from pipeline.structure.tables import _repair_spanning_years


def _line(*words):
    made = [Word(text, x0, 100, x1, 118) for text, x0, x1 in words]
    line = BodyLine(1, 0, 1000, made, 100, 118)
    return [("", ["", "", "", ""], line, False)]


def _repair(headers, raw, anchors=(500, 640, 780, 910), rows=None):
    result = list(headers)
    _repair_spanning_years(result, rows or [["Ordinary", "1", "1", "1", "1"]], _line(*raw), list(anchors))
    return result


def test_year_spanning_number_and_money_repairs_both_names():
    headers = ["", "2013 No.", "2013 £", "2012 No.", "£"]
    assert _repair(headers, [("2013", 500, 540), ("2012", 820, 860)]) == [
        "", "2013 No.", "2013 £", "2012 No.", "2012 £",
    ]


def test_extra_columns_and_all_existing_names_stay_in_place():
    headers = ["", "2013 No.", "2013 £", "2012", "No.", "2012 £", ""]
    rows = [["Ordinary", "1", "", "1", "1", "", "1"]]
    anchors = (500, 640, 680, 780, 910, 1040)
    assert _repair(headers, [("2013", 480, 500), ("2012", 700, 740)], anchors, rows) == [
        "", "2013 No.", "2013 £", "2012", "2012 No.", "2012 £", "",
    ]


def test_lookalikes_are_left_alone():
    cases = [
        (["Number", "Class", "Nominal value", "2012 £"], [("2012", 830, 870)], (200, 400, 650), None),
        (["", "2011 No of Shares", "Value £"], [("2011", 490, 530)], (460, 570), None),
        (["", "2013 No.", "2013 £", "2012 No.", "2012 £"], [("2013", 550, 590), ("2012", 820, 860)], None, None),
        (["Notes", "2012 £", "2011 £"], [("2012", 650, 690), ("2011", 840, 880)], (500, 700), None),
        (["", "2013 No.", "2013 £", "2012 No.", "£"], [("2012", 470, 490)], None, None),
        (["", "2013 No.", "2013 £", "2012", "No.", "2012 £", ""], [("2012", 700, 740)],
         (500, 640, 680, 780, 910, 1040),
         [["Ordinary", "1", "not empty", "1", "1", "", "1"]]),
    ]
    for headers, raw, anchors, rows in cases:
        assert _repair(headers, raw, anchors or (500, 640, 780, 910), rows) == headers
