from pipeline.model import Word
from pipeline.structure.lines import BodyLine
from pipeline.structure.tables import _build_table


CFG = {
    "structure": {
        "table_gap_ratio": 0.020,
        "table_soft_gap_ratio": 0.010,
        "table_right_ratio": 0.26,
        "column_tolerance_ratio": 0.035,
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


def table(*rows):
    return _build_table(list(rows), CFG)


def row(block, name):
    return next(item for item in block.rows if item[0] == name)


def test_lone_sign_in_figure_column_recovers_zero_from_peer_rows():
    block = table(
        line(100, ("£", 850)),
        line(130, ("Cost", 80)),
        line(160, ("At 1 January", 80), ("100", 850)),
        line(190, ("Additions", 80), ("-", 850)),
        line(220, ("Disposals", 80), ("0", 850)),
        line(250, ("Revaluations", 80), (")", 850)),
        line(280, ("Transfers", 80), ("0", 850)),
        line(310, ("At 31 December", 80), ("100", 850)),
    )
    assert row(block, "Revaluations") == ["Revaluations", "0"]


def test_second_reading_can_supply_a_dash_without_peer_rows():
    block = table(
        line(100, ("£", 850)),
        line(130, ("Opening balance", 80), ("100", 850)),
        line(160, ("Adjustment", 80), (")", 850), alt="-"),
        line(190, ("Closing balance", 80), ("100", 850)),
    )
    assert row(block, "Adjustment") == ["Adjustment", "-"]


def test_ambiguous_second_reading_punctuation_does_not_supply_a_dash():
    block = table(
        line(100, ("£", 850)),
        line(130, ("Opening balance", 80), ("100", 850)),
        line(160, ("Adjustment", 80), (")", 850), alt="_"),
        line(190, ("Closing balance", 80), ("100", 850)),
    )
    assert row(block, "Adjustment") == ["Adjustment", ""]


def test_non_nil_second_reading_blocks_zero_inference():
    block = table(
        line(100, ("£", 850)),
        line(130, ("First", 80), ("0", 850)),
        line(160, ("Missing", 80), (")", 850), alt="101"),
        line(190, ("Second", 80), ("0", 850)),
    )
    assert row(block, "Missing") == ["Missing", ""]


def test_real_bracket_heading_wrap_and_next_line_figure_are_unchanged():
    block = table(
        line(100, ("£", 850)),
        line(130, ("Opening", 80), ("10", 850)),
        line(160, ("Research (note 4)", 80)),
        line(190, ("Cost", 80)),
        line(220, ("Amounts due", 80), (")", 850)),
        line(250, ("under agreements", 120), ("10", 850)),
        line(280, ("At 31 March 2012", 80), (")", 850)),
        line(310, ("10", 850)),
    )
    labels = [item[0] for item in block.rows]
    assert "Research (note 4)" in labels
    assert "Cost" in labels
    assert "Amounts due ) under agreements" in labels
    assert "At 31 March 2012 )" in labels


def test_dash_beside_label_and_total_contradiction_do_not_gain_a_value():
    block = table(
        line(100, ("£", 850)),
        line(130, ("First", 80), ("0", 850)),
        line(160, ("Second", 80), ("0", 850)),
        line(190, ("Missing", 80), (")", 850)),
        line(220, ("Total", 80), ("5", 850)),
        line(250, ("Redeemable shares -", 80)),
    )
    assert row(block, "Redeemable shares -") == ["Redeemable shares -", ""]
    assert row(block, "Missing") == ["Missing", ""]


def test_closing_balance_contradiction_does_not_gain_a_zero():
    block = table(
        line(100, ("£", 850)),
        line(130, ("At 1 January", 80), ("10", 850)),
        line(160, ("Additions", 80), ("0", 850)),
        line(190, ("Missing", 80), (")", 850)),
        line(220, ("Transfers", 80), ("0", 850)),
        line(250, ("At 31 December", 80), ("15", 850)),
    )
    assert row(block, "Missing") == ["Missing", ""]


def test_missing_closing_balance_does_not_ignore_nonzero_opening_balance():
    block = table(
        line(100, ("£", 850)),
        line(130, ("At 1 January", 80), ("10", 850)),
        line(160, ("Additions", 80), ("0", 850)),
        line(190, ("Transfers", 80), ("0", 850)),
        line(220, ("At 31 December", 80), (")", 850)),
    )
    assert row(block, "At 31 December") == ["At 31 December", ""]


def test_mixed_nil_styles_in_the_same_section_are_not_guessed():
    block = table(
        line(100, ("£", 850)),
        line(130, ("Depreciation", 80)),
        line(160, ("Opening balance", 80), ("0", 850)),
        line(190, ("Charge", 80), ("0", 850)),
        line(220, ("On disposals", 80), ("-", 850)),
        line(250, ("Closing balance", 80), (")", 850)),
    )
    assert row(block, "Closing balance") == ["Closing balance", ""]


def test_ambiguous_nil_peer_blocks_zero_inference():
    block = table(
        line(100, ("£", 850)),
        line(130, ("Depreciation", 80)),
        line(160, ("Charge", 80), ("0", 850)),
        line(190, ("On disposals", 80), ("_", 850)),
        line(220, ("Closing balance", 80), (")", 850)),
        line(250, ("Other", 80), ("0", 850)),
    )
    assert row(block, "Closing balance") == ["Closing balance", ""]
