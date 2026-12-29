from pipeline.ingest.dashes import add_dashes
from pipeline.model import Dash, Document, Line, Page, Rereads, Word
from pipeline.structure.lines import BodyLine
from pipeline.structure.tables import _build_table, _without_low_rules


CFG = {
    "structure": {
        "table_gap_ratio": 0.020,
        "table_soft_gap_ratio": 0.010,
        "table_right_ratio": 0.26,
        "column_tolerance_ratio": 0.035,
        "ocr_money_normalize_min_peers": 1,
    }
}


def body_line(index, words):
    return BodyLine(1, index, 1000, words, min(word.y0 for word in words), max(word.y1 for word in words))


def words(label, value, y, value_box=None):
    result = []
    cursor = 80
    for text in label.split():
        width = max(9, len(text) * 7)
        result.append(Word(text, cursor, y, cursor + width, y + 18))
        cursor += width + 7
    if value is not None:
        x0, y0, x1, y1 = value_box or (850, y, 880, y + 18)
        result.append(Word(value, x0, y0, x1, y1))
    return result


def test_low_wide_flat_rule_is_not_a_cell_and_keeps_the_column():
    lines = [
        body_line(0, words("", "2011", 50)),
        body_line(1, words("Charge for year", "500", 100)),
        body_line(2, words("on disposals", "_", 130, (850, 148, 880, 151))),
        body_line(3, words("At year end", "500", 160)),
    ]

    table = _build_table(lines, CFG)

    assert len(table.headers) == 2
    assert table.rows == [
        ["Charge for year", "500"],
        ["on disposals", ""],
        ["At year end", "500"],
    ]


def test_rule_lookalikes_are_left_alone():
    cases = [
        Word("—", 850, 107, 890, 111),  # a wide dash at the middle height
        Word("_", 850, 118, 870, 121),  # a narrow low dash
        Word("_", 850, 116, 890, 123),  # not flat enough
        Word("amount_", 850, 118, 910, 121),  # not made only of rule characters
    ]
    for mark in cases:
        line = body_line(0, [*words("row name", None, 100), mark])
        assert _without_low_rules([line])[0].words[-1] is mark

    mark = Word("_", 850, 118, 890, 121)
    line = body_line(0, [mark])
    assert _without_low_rules([line])[0].words == [mark]


def test_dash_added_from_pixels_is_left_alone():
    source = Line(words("row name", None, 100))
    document = Document("synthetic", "pdf", [Page(1, 1000, 1400, [source])])
    rereads = Rereads("synthetic", dashes=[Dash(1, 850, 107, 890, 111)])
    assert add_dashes(document, rereads) == 1

    line = body_line(0, source.words)
    assert _without_low_rules([line])[0].words[-1].text == "-"
