"""A share-capital total closes the period table above it."""
import pytest

from pipeline.model import Word
from pipeline.structure.lines import BodyLine
from pipeline.structure.tables import _split_region, body_blocks


CFG = {
    "structure": {
        "table_gap_ratio": 0.020,
        "table_soft_gap_ratio": 0.010,
        "table_right_ratio": 0.26,
        "column_tolerance_ratio": 0.035,
        "tidy": False,
    }
}


def line(y, *groups, alt=""):
    words = []
    for text, x in groups:
        cursor = x
        for token in text.split():
            width = max(9, len(token) * 7)
            words.append(Word(token, cursor, y, cursor + width, y + 18))
            cursor += width + 7
    words.sort(key=lambda word: word.x0)
    if alt:
        words[-1].alt = alt
    return BodyLine(1, y, 1000, words, y, y + 18)


def period(y, name, year):
    return line(y, (f"{name} period", 100), (year, 860))


def columns(y):
    return line(
        y,
        ("Class", 100),
        ("Number of shares", 330),
        ("Nominal value per share", 540),
        ("Total", 820),
    )


def ordinary(y, number="1", nominal="1.00", total="1"):
    return line(
        y,
        ("Ordinary shares:", 100),
        (number, 330),
        (nominal, 540),
        (total, 880),
    )


def test_total_stays_above_and_clean_second_reading_supplies_its_figure():
    lines = [
        period(100, "Previous", "2014"),
        columns(130),
        ordinary(160, "3", total="3"),
        line(190, ("Total share capital:", 100), ("ee", 820), alt="3"),
        period(230, "Current", "2015"),
        columns(260),
        ordinary(290, "3", total="3"),
    ]
    first, second = body_blocks(lines, CFG)
    assert first.headers == [
        "Previous period Class", "Number of shares", "Nominal value per share", "2014 Total",
    ]
    assert first.rows[-1] == ["Total share capital:", "", "", "3"]
    assert second.headers == [
        "Current period Class", "Number of shares", "Nominal value per share", "2015 Total",
    ]
    assert second.rows == [["Ordinary shares:", "3", "1.00", "3"]]


def test_scrap_is_not_a_heading_or_a_total_and_exact_product_repairs_one():
    wide_bar = ordinary(160, "|")
    bar = next(word for word in wide_bar.words if word.text == "|")
    bar.x1 = bar.x0 + 25
    lines = [
        period(100, "Previous", "2012"), columns(130), wide_bar,
        line(190, ("Total share capital:", 100), ("gy", 820)),
        period(230, "Current", "2013"), columns(260), ordinary(290, "l", "1,00"),
    ]
    first, second = body_blocks(lines, CFG)
    assert first.rows == [
        ["Ordinary shares:", "1", "1.00", "1"],
        ["Total share capital:", "", "", ""],
    ]
    assert second.headers[0] == "Current period Class"
    assert second.headers[-1] == "2013 Total"
    assert second.rows == [["Ordinary shares:", "1", "1,00", "1"]]


def test_tidy_does_not_move_an_empty_total_to_the_next_table_label():
    cfg = {"structure": {key: value for key, value in CFG["structure"].items() if key != "tidy"}}
    first, second = body_blocks([
        period(100, "Previous", "2012"), columns(130), ordinary(160),
        line(190, ("Total share capital:", 100), ("gy", 820)),
        period(230, "Current", "2013"), columns(260), ordinary(290),
    ], cfg)
    assert first.rows[-1] == ["Total share capital:", "", "", ""]
    assert second.label == ""


def test_damaged_figure_is_used_only_when_the_printed_rows_confirm_it():
    prefix = [
        period(100, "Previous", "2012"), columns(130), ordinary(160, total="3"),
    ]
    suffix = [period(230, "Current", "2013"), columns(260), ordinary(290)]
    matching = prefix + [line(190, ("Total share capital:", 100), ("3!", 820))] + suffix
    degree = prefix + [line(190, ("Total share capital:", 100), ("3°", 820))] + suffix
    leading_dash = prefix + [line(190, ("Total share capital:", 100), ("-3", 820))] + suffix
    mismatch = prefix + [line(190, ("Total share capital:", 100), ("4!", 820))] + suffix
    assert body_blocks(matching, CFG)[0].rows[-1][-1] == "3"
    assert body_blocks(degree, CFG)[0].rows[-1][-1] == "3"
    assert body_blocks(leading_dash, CFG)[0].rows[-1][-1] == "3"
    assert body_blocks(mismatch, CFG)[0].rows[-1][-1] == ""


@pytest.mark.parametrize("changed", [
    {0: period(100, "Forecast", "2012")},
    {5: line(260, ("Class", 100), ("Number", 330), ("Total", 820))},
    {3: line(190, ("Total assets:", 100), ("gy", 820))},
    {4: period(230, "Forecast", "2013")},
])
def test_look_alike_does_not_move_the_old_boundary(changed):
    lines = [
        period(100, "Previous", "2012"), columns(130), ordinary(160),
        line(190, ("Total share capital:", 100), ("gy", 820)),
        period(230, "Current", "2013"), columns(260), ordinary(290),
    ]
    for index, replacement in changed.items():
        lines[index] = replacement
    assert _split_region(lines, CFG, 0, len(lines))[0] == (0, 3)


def test_a_lone_bar_that_does_not_fit_the_product_is_unchanged():
    table = body_blocks([
        period(100, "Previous", "2012"), columns(130), ordinary(160, "|", "2.00", "3"),
    ], CFG)[0]
    assert table.rows == [["Ordinary shares:", "|", "2.00", "3"]]


def test_a_total_share_capital_without_an_amount_is_marked():
    from pipeline.model import Block
    from pipeline.quality.figures import _blank_totals

    names = ["Previous period Class", "Number of shares", "Nominal value per share", "2011 Total"]
    empty = Block("table", 4, headers=names, rows=[["Ordinary shares:", "2", "1.00", "2"], ["Total share capital:", "", "", ""]])
    full = Block("table", 4, headers=names, rows=[["Ordinary shares:", "2", "1.00", "2"], ["Total share capital:", "", "", "2"]])
    unused = Block("table", 4, headers=names, rows=[["Ordinary shares:", "", "", ""], ["Total share capital:", "", "", ""]])
    assert [(issue.code, issue.detail) for issue in _blank_totals(empty)] == [("blank_total", "Total share capital")]
    assert _blank_totals(full) == [] == _blank_totals(unused)
