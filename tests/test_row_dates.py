from pipeline.structure.tables import _repair_row_dates


def repaired(label, *, headers=None, other_rows=None):
    rows = [[label, "100"], *(other_rows or [])]
    _repair_row_dates(headers or ["", "£"], rows)
    return rows[0][0]


def test_repairs_misread_31_day_dates_in_row_names():
    for label, expected in [
        ("At 3L March 2013", "At 31 March 2013"),
        ("At 3I July 2011", "At 31 July 2011"),
        ("At 3t December 2013", "At 31 December 2013"),
        ("At 3k March 2012", "At 31 March 2012"),
        ("At 3| October 2010", "At 31 October 2010"),
    ]:
        assert repaired(label) == expected


def test_repairs_year_only_with_same_year_printed_elsewhere_in_table():
    assert repaired("At 3t May 201!", other_rows=[["At 31 May 2011", "90"]]) == "At 31 May 2011"
    assert repaired("At 3t May 20l1", headers=["", "2011 £"]) == "At 31 May 2011"
    assert repaired("At 3t May 201!") == "At 31 May 201!"


def test_leaves_lookalikes_unchanged():
    unchanged = [
        "At 3I April 2011",       # 30-day month
        "3i Group plc",
        "3t lorry",
        "Unit 3I",
        "Series 3L March 2013",  # month is part of a name
        "Code 3] December 2013",
    ]
    for label in unchanged:
        assert repaired(label) == label


def test_never_changes_other_cells():
    rows = [["At 3L March 2013", "3t May 201!", "20l1"]]
    _repair_row_dates(["", "2011", ""], rows)
    assert rows == [["At 31 March 2013", "3t May 201!", "20l1"]]

    rows = [["At 3t May 201!", "2011"]]
    _repair_row_dates(["", "£"], rows)
    assert rows == [["At 31 May 201!", "2011"]]
