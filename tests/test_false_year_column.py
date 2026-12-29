import pytest

from pipeline.structure.tables import _drop_false_year_column


def test_figures_under_a_false_year_column_go_back_under_the_pound_sign():
    headers = ["", "2015 No.", "2015 £", "2014", "2014 No.", "2014 £"]
    rows = [["Ordinary shares of £1 each", "80", "", "80", "70", "70"], ["", "80", "", "80", "70", "70"]]
    _drop_false_year_column(headers, rows)
    assert headers == ["", "2015 No.", "2015 £", "2014 No.", "2014 £"]
    assert rows == [["Ordinary shares of £1 each", "80", "80", "70", "70"], ["", "80", "80", "70", "70"]]


@pytest.mark.parametrize("headers, row", [
    (["", "2015 No.", "2015 £", "2014", "2014 No.", "2014 £"], ["Shares", "80", "80", "75", "70", "70"]),      # the pound column has its own figure
    (["", "2015 £", "2014"], ["Shares", "", "2"]),                                                            # nothing for 2015
    (["Class", "Number", "Total £", "2014"], ["Ordinary", "35,000", "", "35,000"]),
    (["", "2014 No.", "2014 £", "2014", "2014 No.", "2014 £"], ["Shares", "80", "", "80", "70", "70"]),        # the same year: unclear
    (["", "2015 No.", "2015 £", "2014", "2014 No.", "2014 £"], ["Shares", "80", "", "", "70", "70"]),          # no figure to move
])
def test_other_tables_stay(headers, row):
    before = (list(headers), list(row))
    rows = [row]
    _drop_false_year_column(headers, rows)
    assert (headers, rows[0]) == before
