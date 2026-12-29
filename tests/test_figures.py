from pipeline.model import Block, Document, Issue, Line, Note, Page, Word
from pipeline.quality.figures import check_table, weak_figures
from pipeline.quality.labels import label_notes
from pipeline.quality.sums import check_sums

ASSETS = [["Cost", "", "", ""], ["At 1 January 2012", "1,000", "500", "1,500"], ["Additions", "200", "-", "200"], ["Disposals", "(100)", "-", "(100)"],
          ["At 31 December 2012", "1,100", "500", "1,600"], ["Depreciation", "", "", ""], ["At 1 January 2012", "300", "100", "400"],
          ["Charge for the year", "150", "50", "200"], ["At 31 December 2012", "450", "150", "600"], ["Net book value", "", "", ""],
          ["At 31 December 2012", "650", "350", "1,000"], ["At 31 December 2011", "700", "400", "1,100"]]


def table(rows, *headers):
    return Block("table", 1, headers=["", *headers], rows=[list(row) for row in rows])


def assets(row=None, column=None, value=None):
    block = table(ASSETS, "Plant", "Cars", "Total")
    if row is not None:
        block.rows[row][column] = value
    return block


def test_fixed_assets_are_proven_down_and_across():
    sums = check_sums(assets())
    assert not sums.wrong
    assert {(r, c) for r in (1, 2, 3, 4, 6, 7, 8, 10, 11) for c in (1, 3)} <= sums.proven


def test_one_wrong_digit_is_noticed_in_any_row():
    for row in (1, 2, 4, 6, 7, 8, 10, 11):
        assert check_sums(assets(row, 1, "9,999")).wrong, ASSETS[row]


def test_totals_without_label_subtotals_and_unprinted_minus_signs():
    assert not check_sums(table([["Trade", "700"], ["Other", "310"], ["", "1,010"]], "2012")).wrong
    assert check_sums(table([["Trade", "700"], ["Other", "310"], ["", "1,070"]], "2012")).wrong[0].expected == 1010
    subtotal = [["UK", "700"], ["Abroad", "300"], ["", "1,000"], ["Deferred", "50"], ["Total", "1,050"]]
    assert not check_sums(table(subtotal, "2012")).wrong
    assert not check_sums(table([["Gross", "900"], ["Less: paid", "200"], ["", "700"]], "2012")).wrong


def test_tables_that_are_not_sums_raise_no_alarm():
    assert not check_sums(table([["Rent", "900"], ["Audit", "200"], ["Pension", "700"]], "2012")).wrong
    assert not check_sums(table([["A", "5"], ["B", "7"], ["", "6"]], "Interest rate")).wrong
    assert not check_sums(table([["A", "500", "400"], ["B", "300", "200"]], "Total 2012", "Total 2011")).wrong


def test_rounding_is_allowed_for_pounds_but_not_for_small_numbers():
    assert not check_sums(table([["A", "500"], ["B", "300"], ["", "801"]], "£")).wrong
    assert check_sums(table([["A", "5"], ["B", "3"], ["", "9"]], "Number")).wrong


def doubtful(text, alt):
    return Document("f", "pdf", [Page(1, 600, 800, [Line([Word(text, 0, 0, 10, 10, 90, alt, True)])])])


def test_sum_settles_a_doubt_between_two_readings_and_reports_it():
    block = table([["Trade", "4,325"], ["Other", "1,000"], ["", "2,325"]], "2012")
    issues = check_table(block, weak_figures(doubtful("4,325", "1,325"), 70))
    assert block.rows[0][1] == "1,325" and [i.code for i in issues] == ["figure_settled"]


def test_doubt_is_cleared_by_a_right_sum_and_kept_without_one():
    weak = weak_figures(doubtful("4,325", "1,325"), 70)
    assert check_table(table([["Trade", "4,325"], ["Other", "1,000"], ["", "5,325"]], "2012"), weak) == []
    lone = table([["Trade", "4,325"]], "2012")
    assert [i.detail for i in check_table(lone, weak)] == ["4,325 | 1,325"] and lone.rows[0][1] == "4,325"


def test_sign_specks_are_removed_only_when_a_sum_decides():
    block = table([["A", "50"], ["B", "50"], ["C", "-50"], ["", "150"]], "2014 £")
    check_table(block, {})
    assert block.rows[2][1] == "50"

    unmatched = table([
        ["Cost", ""], ["At 1 January 2012", "(2,693"], ["At 31 December 2012", "2,693"],
        ["Depreciation", ""], ["At 1 January 2012", "673"], ["Charge", "890"], ["At 31 December 2012", "1,563"],
        ["Net book value", ""], ["At 31 December 2012", "1,130"], ["At 31 December 2011", "2,020"],
    ], "Total £")
    check_table(unmatched, {})
    assert unmatched.rows[1][1] == "2,693"

    bracket = table([["A", "300"], ["B", "231]"], ["", "531]"], ["C", "11]"]], "2014 £")
    bracket.rows[1][1] = "231"
    check_table(bracket, {})
    assert [r[1] for r in bracket.rows] == ["300", "231", "531", "11]"]      # "11]" can be 111

    for cell in ("-50", "- 580", "(2,693"):
        lone = table([["Amount", cell]], "2014 £")
        check_table(lone, {})
        assert lone.rows[0][1] == cell


def test_figures_in_a_nameless_column_flag_shifted_column_names():
    notes = [Note("1", "Debtors", 1, blocks=[table([["Trade", "", "5"]], "2012", "")])]
    issues = check_table(notes[0].blocks[0], {})
    for issue in issues:
        issue.note = 0
    label_notes(notes, issues)
    assert notes[0].label == "check"
    assert notes[0].reasons == ["column names may be shifted"]


def test_labels_name_the_reason_and_the_missing_notes():
    notes = [Note("1", "Policies", 1), Note("2", "Debtors", 1), Note("5", "Capital", 2)]
    missing = label_notes(notes, [
        Issue("wrong_sum", "total, 2012: printed 6, the items give 5", "warn", 1, 1),
        Issue("gap_in_numbers", "3", "fail", 1, 1), Issue("gap_in_numbers", "4", "fail", 1, 1),
        Issue("note_reference_missing", "6"), Issue("figure_settled", "4 -> 1", "warn", 2, 2),
    ])
    assert missing == ["3", "4", "6"]
    assert [n.label for n in notes] == ["good", "check", "good"]
    assert notes[1].reasons[0] == "does not add up: total, 2012: printed 6, the items give 5" and len(notes[1].reasons) == 3


def test_amounts_under_no_column_name_are_flagged():
    codes = lambda block: [issue.code for issue in check_table(block, {})]
    assert codes(table([["Trade", "4,325", "1,200"]], "£", "£")) == ["column_names_missing"]
    assert codes(table([["", '"2023', "2022"]], "", "")) == ["column_names_missing"]
    assert codes(table([["Trade", "4,325", "1,200"]], "2012 £", "2011 £")) == []
    assert codes(table([["Trade", "4,325"]], "£")) == []
    assert codes(table([["Plant", "25%", "3 years"]], "", "")) == []
