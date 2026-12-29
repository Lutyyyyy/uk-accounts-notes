import pytest

from pipeline.structure.tables import _repair_spanning_full_dates


def _repair(headers, rows=None):
    result = list(headers)
    result_rows = [list(row) for row in (rows or [["Ordinary", "1", "1"]])]
    _repair_spanning_full_dates(result, result_rows)
    return result, result_rows


@pytest.mark.parametrize("headers, expected", [
    (["", "31 March 2012 No", "2012 £"], ["", "31 March 2012 No", "31 March 2012 £"]),
    (["", "31 January 2011 No", "2011 £", "31 January 2010 No.", "2010 £"],
     ["", "31 January 2011 No", "31 January 2011 £", "31 January 2010 No.", "31 January 2010 £"]),
    (["", "31 August 2010 No", "2010 £", "31 August 2009 No", "2009 £"],
     ["", "31 August 2010 No", "31 August 2010 £", "31 August 2009 No", "31 August 2009 £"]),
])
def test_full_date_is_copied_across_number_money_pairs(headers, expected):
    repaired, rows = _repair(headers)
    assert repaired == expected
    assert rows == [["Ordinary", "1", "1"]]


def test_empty_torn_date_column_is_folded_into_its_pair():
    headers = ["", "30 September 2012 No.", "2012 £", "30 September", "2011 No.", "2011 £"]
    rows = [["Ordinary shares", "100", "", "", "100", "100"]]
    repaired, repaired_rows = _repair(headers, rows)
    assert repaired == [
        "", "30 September 2012 No.", "30 September 2012 £",
        "30 September 2011 No.", "30 September 2011 £",
    ]
    assert repaired_rows == [["Ordinary shares", "100", "", "100", "100"]]


def test_torn_date_anchor_is_removed_when_its_figure_belongs_to_an_empty_money_column():
    headers = ["", "30 September 2012 No.", "2012 £", "30 September", "2011 No.", "2011 £", ""]
    rows = [["Ordinary shares", "100", "", "100", "100", "", "100"]]
    repaired, repaired_rows = _repair(headers, rows)
    assert repaired == [
        "", "30 September 2012 No.", "30 September 2012 £",
        "30 September 2011 No.", "30 September 2011 £", "",
    ]
    assert repaired_rows == [["Ordinary shares", "100", "100", "100", "", "100"]]


@pytest.mark.parametrize("headers, rows", [
    (["", "31 March 2012 £", "30 June 2012 £"], [["Total", "1", "2"]]),
    (["", "2012 No", "2012 £"], [["Ordinary", "1", "1"]]),
    (["", "Period to 31 March 2012 No", "2012 £"], [["Ordinary", "1", "1"]]),
    (["", "31 March 2012 No", "2012 Number"], [["Ordinary", "1", "1"]]),
    (["", "31 March 2012 No", "2012 £", "30 June 2011 No", "2011 £"],
     [["Ordinary", "1", "1", "1", "1"]]),
    (["", "30 September 2012 No.", "2012 £", "30 September", "2011 No.", "2011 £"],
     [["Ordinary", "100", "100", "figure", "100", "100"]]),
])
def test_lookalikes_stay_unchanged(headers, rows):
    before = (list(headers), [list(row) for row in rows])
    assert _repair(headers, rows) == before
