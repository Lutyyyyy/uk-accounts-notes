import pytest

from pipeline.model import Block
from pipeline.structure.tidy import tidy_blocks


def _tidy(headers, rows, unit=""):
    block = Block("table", 1, unit=unit, headers=list(headers), rows=[list(row) for row in rows])
    return tidy_blocks([block])[0]


@pytest.mark.parametrize("header", ["2015 E", "31.12.12 E", "27.3.14 F", "Total &", "Nominal value. E"])
def test_false_letter_at_the_end_of_a_money_column_becomes_pound(header):
    block = _tidy(["", header], [["Balance", "1,234"]])
    assert block.headers == ["", header[:-1] + "£"]


def test_supported_money_names_and_glued_letter_become_pound():
    block = _tidy(
        ["", "Intangible assets E", "Tangible assets £", "Investments F", "Total £E"],
        [["Cost", "2", "32,568", "28,088", "60,658"]],
    )
    assert block.headers == [
        "", "Intangible assets £", "Tangible assets £", "Investments £", "Total £",
    ]


def test_lone_e_after_share_value_columns_becomes_pound():
    block = _tidy(
        ["Number", "Class", "Nominal value", "E"],
        [["70", "Ordinary A Shares", "£1", "70"]],
    )
    assert block.headers == ["Number", "Class", "Nominal value", "£"]


@pytest.mark.parametrize("headers, rows, unit", [
    (["", "Motor vehicle £", "Fittings &", "Fixtures"], [["Cost", "4,496", "2,055", "2,055"]], ""),
    (["", "2015 £", "Class E"], [["Ordinary", "100", "100"]], ""),
    (["", "2011 &"], [["Trade debtors", "Nil"]], ""),
    (["", "Total E"], [["Ownership", "50%"]], ""),
    (["", "A", "B", "C", "D", "E", "F"], [["Columns", "1", "2", "3", "4", "5", "6"]], ""),
    (["", "Tangible assets €", "Total E"], [["Cost", "1", "1"]], ""),
    (["", "Tangible assets £", "Total E"], [["Cost", "1", "1"]], "$"),
    (["", "Total £000"], [["Cost", "1"]], ""),
])
def test_pound_lookalikes_stay_unchanged(headers, rows, unit):
    block = _tidy(headers, rows, unit)
    assert block.headers == headers
    assert block.rows == rows
