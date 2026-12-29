"""Number of shares x nominal value = amount confirms unsure figures of a share capital row."""
import pytest

from pipeline.model import Block, Word
from pipeline.quality.figures import check_table

COLUMNS = ["Number:", "Class:", "Nominal value:", "2014 £", "2013 £"]


def weak(*digits, **other):
    """Figures read with low confidence; `other` gives the second reading of a figure in doubt (d1="7")."""
    found = {(1, d): Word(d, 0, 0, 10, 10, 40) for d in digits}
    found.update({(1, d[1:]): Word(d[1:], 0, 0, 10, 10, 90, alt, True) for d, alt in other.items()})
    return found


def unsure(headers, rows, figures):
    return [i.detail for i in check_table(Block("table", 1, headers=headers, rows=rows), figures) if i.code == "unsure_figure"]


@pytest.mark.parametrize("headers, row, figures", [
    (COLUMNS, ["100", "Ordinary", "£1", "100", "100"], ["1"]),
    (COLUMNS, ["1", "Ordinary", "1", "1", "1"], ["1"]),
    (COLUMNS, ["100,000", "ordinary", "£0.01", "1,000", "1,000"], ["0.01"]),
    (COLUMNS, ["50", "Ordinary", "10p", "5", "5"], ["5", "10"]),
    (["", "2015 £", "2014 £"], ["1 Ordinary share of £1 each", "1", "1"], ["1"]),
    (["", "2015 £", "2014 £"], ["240 A Ordinary shares of £1 each", "240", "240"], ["240"]),
    (["", "2014 No.", "2014 £", "2013 No.", "2013 £"], ["Ordinary shares of £1 each", "2", "2", "2", "2"], ["2"]),
    (["", "Nominal value", "2011 Number", "2011 £"], ["Ordinary shares", "£1 each", "300", "300"], ["1", "300"]),
])
def test_the_product_confirms_the_row(headers, row, figures):
    assert unsure(headers, [row], weak(*figures)) == []


@pytest.mark.parametrize("headers, row, figures", [
    (COLUMNS, ["100", "Ordinary", "£1", "700", "700"], ["1"]),                                  # does not fit
    (["", "2015 £", "2014 £"], ["Bank loans", "1", "1"], ["1"]),                                # no shares
    (["Number:", "Class:", "2014 £"], ["2", "Ordinary", "1"], ["1"]),                           # no nominal value
    (["", "Holding %", "2014 £"], ["1 Ordinary share of £2 each", "1", "1"], ["1"]),            # 1 x 2 is not 1
    (["", "2014 No.", "2013 £"], ["Ordinary shares of £1 each", "2", "2"], ["2"]),              # figures of two years
])
def test_no_product_no_proof(headers, row, figures):
    assert unsure(headers, [row], weak(*figures))


def test_an_amount_that_does_not_fit_stays_unsure_beside_one_that_does():
    assert unsure(COLUMNS, [["100", "Ordinary", "£1", "100", "2"]], weak("1", "2")) == ["2"]


def test_two_different_readings():
    assert unsure(COLUMNS, [["1", "Ordinary", "1", "1", "1"]], weak(d1="4"))                    # ones prove nothing then
    assert unsure(COLUMNS, [["100", "Ordinary", "£1", "100", "100"]], weak(d1="4")) == []       # 100 x 4 is not 100
    assert unsure(COLUMNS, [["100", "Ordinary", "£1", "100", "400"]], weak(d1="4")) == ["£1 | 4"]   # both readings fit


def test_nothing_else_changes():
    block = Block("table", 1, headers=COLUMNS, rows=[["100", "Ordinary", "£1", "100", "100"]])
    check_table(block, weak("1"))
    assert block.rows == [["100", "Ordinary", "£1", "100", "100"]] and block.headers == COLUMNS
