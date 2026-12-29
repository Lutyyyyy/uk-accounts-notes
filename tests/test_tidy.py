"""Faults found in the check of 100 "good" notes by hand."""
from pipeline.model import Block
from pipeline.quality.figures import check_table
from pipeline.structure.tidy import clean_cell, clean_label, fix_dates, tidy_blocks


def table(headers, rows, label=""):
    return Block("table", 1, label=label, headers=headers, rows=rows)


def text(words):
    return Block("text", 1, text=words)


def low_text(words, confidence=20):
    return Block("text", 1, text=words, min_conf=confidence)


def test_stray_marks_go_and_figures_stay():
    assert [clean_cell(c) for c in ("106,968 ~", "410°", "63,575 -", "; -", "—_—", "_", "102,671 ©", "(1,234)", "2 years")] == [
        "106,968", "410", "63,575", "-", "—", "", "102,671", "(1,234)", "2 years"]
    assert clean_label("Total current tax ;") == "Total current tax"
    assert clean_label("Total tax {credit)/charge") == "Total tax (credit)/charge"
    assert clean_label("‘D’ Shares") == "‘D’ Shares"


def test_terminal_marks_on_single_figures_go_but_signs_and_dates_stay():
    cells = ("7,929,", "0)", "(2,693)", "(2,693", "-50", "2010,", "25%]")
    assert [clean_cell(cell) for cell in cells] == [
        "7,929", "0", "(2,693)", "(2,693", "-50", "2010,", "25%]",
    ]


def test_vertical_ocr_signs_are_ones_only_in_figure_columns():
    repaired = tidy_blocks([table(
        ["", "Number", "Class", "Nominal value", "2013 £", "2012 £", ""],
        [["Ordinary", "I", "L", "£]", "l", "|", "["], ["Preference", "100", "Ordinary", "£1", "100", "100", "100"]],
    )])[0]
    assert repaired.rows == [
        ["Ordinary", "1", "L", "£1", "1", "1", "1"],
        ["Preference", "100", "Ordinary", "£1", "100", "100", "100"],
    ]
    assert tidy_blocks([table(["", "No."], [["A", "}"], ["B", "£}"]])])[0].rows == [["A", "1"], ["B", "£1"]]
    assert tidy_blocks([table(["Number", "Class", "Nominal valuc"], [["I", "Ordinary", "]"]])])[0].rows == [["1", "Ordinary", "1"]]


def test_vertical_ocr_lookalikes_stay_out_of_words_and_split_rules():
    block = tidy_blocks([table(
        ["", "Class", "2013 £", "", "Notes"],
        [["I", "L", "100", "|", "}"], ["Ordinary", "I", "200", "", "text"]],
    )])[0]
    assert block.headers == ["", "Class", "2013 £", "Notes"]
    assert block.rows == [["I", "L", "100", "}"], ["Ordinary", "I", "200", "text"]]


def test_a_speck_beside_a_heading_row_is_not_a_one():
    block = tidy_blocks([table(["", "£"], [["Additions", "]"], ["NET BOOK VALUE", "|"], ["At 31 October 2013", "4,000"]])])[0]
    assert block.rows == [["Additions", "1"], ["NET BOOK VALUE", ""], ["At 31 October 2013", "4,000"]]


def test_only_the_first_of_the_month_is_repaired():
    assert fix_dates("At | December 2011") == "At 1 December 2011"
    assert fix_dates("At OL January 2023") == "At 01 January 2023"
    assert fix_dates("At 11 January 2023 I paid") == "At 11 January 2023 I paid"


def test_rates_in_two_columns_become_one():
    block = tidy_blocks([table(["", "", ""], [["Leasehold", "10% Straight Line", ""], ["Fixtures", "", "25% Reducing"]])])[0]
    assert block.rows == [["Leasehold", "10% Straight Line"], ["Fixtures", "25% Reducing"]]


def test_lone_dash_column_joins_its_figures():
    block = tidy_blocks([table(["", "2013 £", "2012 £", ""], [["a", "5", "", "7"], ["b", "6", "-", ""]])])[0]
    assert block.headers == ["", "2013 £", "2012 £"] and block.rows == [["a", "5", "7"], ["b", "6", "-"]]


def test_items_and_subtotals_in_two_columns_stay_apart():
    rows = [["a", "5", ""], ["b", "6", ""], ["total", "", "11"]]
    assert tidy_blocks([table(["", "", "£"], [list(r) for r in rows])])[0].rows == rows


def test_group_and_company_name_both_years():
    block = tidy_blocks([table(["", "Group 2020 £", "2019 £", "Company 2020 £", "2019 £"], [["a", "1", "2", "3", "4"]])])[0]
    assert block.headers == ["", "Group 2020 £", "Group 2019 £", "Company 2020 £", "Company 2019 £"]


def test_heading_at_the_end_belongs_to_the_next_table():
    first, second = tidy_blocks([table(["", "£"], [["Balance", "5"], ["Company", ""]]), table(["", "£"], [["Balance", "6"]])])
    assert first.rows == [["Balance", "5"]] and second.label == "Company"


def test_dated_row_without_figure_stays_to_be_reported():
    assert len(tidy_blocks([table(["", "£"], [["a", "5"], ["At 31 December 2013", ""]]), text("Next.")])[0].rows) == 2


def test_line_of_a_paragraph_is_not_a_table():
    blocks = tidy_blocks([text("provision of services from"), table(["", "", ""], [["Crunch Ltd which at the year end has shareholders. Purchases:", "£1,161,251", "(2022:"]]), text("£1,388,520) was due.")])
    assert [b.type for b in blocks] == ["text"] and "£1,161,251 (2022: £1,388,520)" in blocks[0].text


def test_unreadable_figure_is_reported():
    rows = [["Total", "wow.", "{"], ["Other", "-", "nil"], ["Class", "Ordinary", "5"]]
    found = check_table(table(["", "2017 Number", "2016 Number"], rows), {})
    assert [i.detail for i in found if i.code == "unreadable_figure"] == ["Total: wow.", "Total: {"]


def test_company_above_the_names_is_a_column_title_not_the_table_title():
    names = tidy_blocks([table(["Company", "Country", "%"], [["A Ltd", "England", "100"]])])[0]
    figures = tidy_blocks([table(["Company", "2013 £"], [["Loss", "5"]])])[0]
    assert (names.label, names.headers[0]) == ("", "Company") and (figures.label, figures.headers[0]) == ("Company", "")


def test_text_column_headings_already_on_the_next_table_go():
    blocks = tidy_blocks([
        text("Group Company 2023 2022 2023 2022 £ £ £ £"),
        table(["", "Group 2023 £", "Group 2022 £", "Company 2023 £", "Company 2022 £"], [["Tax", "1", "2", "3", "4"]]),
    ])
    assert len(blocks) == 1 and blocks[0].headers[1] == "Group 2023 £"


def test_text_column_headings_fill_empty_columns_but_a_width_mismatch_stays():
    filled = tidy_blocks([text("2023 2022 £ £"), table(["", "", ""], [["Tax", "1", "2"]])])
    stayed = tidy_blocks([text("2023 2022 £ £"), table(["", ""], [["Tax", "1"]])])
    assert filled[0].headers == ["", "2023 £", "2022 £"]
    assert [block.type for block in stayed] == ["text", "table"]


def test_group_text_becomes_only_an_unlabelled_table_label():
    moved = tidy_blocks([text("Group"), table(["", "£"], [["Tax", "1"]])])
    stayed = tidy_blocks([text("Company"), table(["", "£"], [["Tax", "1"]], label="Parent")])
    assert len(moved) == 1 and moved[0].label == "Group"
    assert [block.type for block in stayed] == ["text", "table"]


def test_split_nominal_value_headers_are_put_over_the_printed_columns():
    blocks = tidy_blocks([
        table(["", "Nominal 2014 value Number", "2014 £"], [["Ordinary shares £1 each", "1,000", "10"]]),
        text("Nominal Number Amount value £"),
        table(["", "", ""], [["Ordinary shares £1 each", "1,000", "10"]]),
    ])
    assert blocks[0].headers == ["", "Nominal value", "2014 Number", "2014 £"]
    assert blocks[1].headers == ["", "Nominal value", "Number", "Amount £"]
    assert blocks[0].rows == blocks[1].rows == [["Ordinary shares", "£1 each", "1,000", "10"]]


def test_nominal_value_stays_in_the_label_when_a_row_has_none():
    rows = [["Ordinary shares £1 each", "10", "10"], ["Share premium", "", "5"]]
    assert tidy_blocks([table(["Nominal value", "Number", "£"], rows)])[0].rows == rows


def test_low_confidence_scraps_go_but_meaningful_short_text_stays():
    blocks = tidy_blocks([
        low_text("oy", 65.8), low_text("2 Ck", 40), low_text("-Il-", 37),
        low_text("No"), low_text("Nil"), low_text("None"), low_text("EMI"), low_text("N/A"),
        low_text("12"), low_text("—"), low_text("at"), low_text("£"), low_text("ee", 94),
    ])
    assert [block.text for block in blocks] == ["No", "Nil", "None", "EMI", "N/A", "12", "—", "at", "£", "ee"]


def test_years_in_the_first_rows_become_the_column_names():
    own = tidy_blocks([table(["", "", ""], [["YEAR", "2014 £", "“2013 £"], ["Bank loans", "41,619", "16,054"]])])[0]
    units = tidy_blocks([table(["", "", ""], [["", "2023", "2022"], ["", "£", "£"], ["Fees", "481,681", "400,223"]])])[0]
    assert (own.headers, own.rows) == (["YEAR", "2014 £", "2013 £"], [["Bank loans", "41,619", "16,054"]])
    assert (units.headers, units.rows) == (["", "2023 £", "2022 £"], [["Fees", "481,681", "400,223"]])


def test_a_table_of_years_names_the_columns_of_the_table_below():
    blocks = tidy_blocks([table(["", "", ""], [["", "(2015", "2014"]]), table(["", "£", "£"], [["Sales", "19,306", "18,016"]])])
    assert len(blocks) == 1 and blocks[0].headers == ["", "2015 £", "2014 £"]


def test_rows_that_only_look_like_years_stay_rows():
    for row in (["Number of shares", "2000", "1999"], ["", "2013", "44,149"], ["", "2000", "2000"]):
        block = tidy_blocks([table(["", "", ""], [row, ["Issued", "10", "12"]])])[0]
        assert block.rows[0] == row and not any(block.headers)


def test_short_words_and_four_digit_amounts_stay():
    kept = tidy_blocks([low_text("Cost"), low_text("(a)"), low_text("£1m"), low_text("Total")])
    amounts = tidy_blocks([table(["", "", ""], [["", "2000", "1950"], ["Issued", "10", "12"]])])[0]
    assert [block.text for block in kept] == ["Cost", "(a)", "£1m", "Total"]
    assert amounts.rows[0] == ["", "2000", "1950"]
