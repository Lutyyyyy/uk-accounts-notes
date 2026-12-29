from pipeline.model import Block, FilingMeta, FilingResult, Issue, Note
from pipeline.quality.years import compare, compare_company, one_digit_off


def filing(year, rows, headers=None, title="Debtors", issues=()):
    block = Block("table", 1, headers=headers or ["", str(year), str(year - 1)], rows=[list(r) for r in rows])
    return FilingResult(FilingMeta(f"f{year}", "01", year=year, period_end=f"{year}-12-31"), notes=[Note("3", title, 1, [block])], issues=list(issues))


def cell(result, row, column):
    return result.notes[0].blocks[0].rows[row][column]


def test_same_figure_confirms_and_clears_a_doubt():
    old = filing(2012, [["Trade debtors", "4,325", "100"]], issues=[Issue("unsure_figure", "4,325 | 4,825", "warn", 1, 0)])
    new = filing(2013, [["Trade debtors", "900", "4,325"]])
    assert compare(old, new)["same"] == 1
    assert old.issues == [] and old.notes[0].label == "good"


def test_second_reading_is_used_if_the_other_year_prints_it():
    old = filing(2012, [["Trade debtors", "4,325", "100"]], issues=[Issue("unsure_figure", "4,325 | 4,825", "warn", 1, 0)])
    new = filing(2013, [["Trade debtors", "900", "4,825"]])
    assert compare(old, new)["settled"] == 1
    assert cell(old, 0, 1) == "4,825" and [i.code for i in old.issues] == ["figure_settled"] and old.notes[0].label == "good"


def test_one_digit_off_is_flagged_but_never_changed():
    old, new = filing(2012, [["Trade debtors", "4,325", "100"]]), filing(2013, [["Trade debtors", "900", "4,825"]])
    compare(old, new)
    assert (cell(old, 0, 1), cell(new, 0, 2)) == ("4,325", "4,825")
    assert old.notes[0].reasons == ["differs from the other year's accounts: Trade debtors, 2012: 4,325 here, 4,825 in the 2013 accounts"]
    assert new.notes[0].label == "check"


def test_only_the_side_without_a_right_sum_is_flagged():
    old = filing(2012, [["Trade", "4,325", "1"], ["Other", "1,000", "1"], ["", "5,325", "2"]])
    new = filing(2013, [["Trade", "900", "4,825"], ["Cash", "5", "7"]])
    compare(old, new)
    assert old.notes[0].label == "good" and new.notes[0].label == "check"


def test_restated_figures_and_other_notes_are_left_alone():
    old = filing(2012, [["Trade debtors", "4,325", "100"]])
    assert compare(old, filing(2013, [["Trade debtors", "900", "7,910"]]))["other"] == 1
    assert not compare(old, filing(2013, [["Trade debtors", "900", "4,825"]], title="Share capital"))
    assert old.notes[0].label == "good"


def test_company_is_compared_by_neighbouring_years_and_can_be_repeated():
    results = [filing(2012, [["Trade", "4,325", "1"]]), filing(2013, [["Trade", "900", "4,825"]]), filing(2015, [["Trade", "8", "901"]])]
    for _ in range(2):
        assert compare_company(results)["pairs of years"] == 1
        assert [len(r.issues) for r in results] == [1, 1, 0]


def test_one_digit_off():
    assert one_digit_off("4,325", "4,825") and one_digit_off("1,042", "91,042") and one_digit_off("(512)", "572")
    assert not one_digit_off("12", "13") and not one_digit_off("4,325", "4,325") and not one_digit_off("4,325", "5,825")


def test_closing_balance_is_compared_with_the_next_opening_balance():
    old = filing(2012, [["At 1 January 2012", "500", "70"], ["Additions", "1,500", "-"], ["At 31 December 2012", "2,000", "70"]], ["", "Plant", "Cars"])
    new = filing(2013, [["At 1 January 2013", "2,600", "70"], ["At 31 December 2013", "2,600", "70"]], ["", "Plant", "Cars"])
    done = compare(old, new)
    assert done["same"] == 1 and done["one digit off"] == 1
    assert old.notes[0].label == "good" and new.notes[0].label == "check"      # the older one adds up


def test_year_end_in_march():
    old = filing(2012, [["At 31 March 2012", "2,000"]], ["", "£"]); old.meta.period_end = "2012-03-31"
    new = filing(2013, [["At 1 April 2012", "2,000"]], ["", "Total"]); new.meta.period_end = "2013-03-31"
    assert compare(old, new)["same"] == 1


def test_one_pound_is_rounding():
    old, new = filing(2012, [["Trade", "4,325", "1"]]), filing(2013, [["Trade", "900", "4,326"]])
    assert compare(old, new)["rounding"] == 1 and old.issues == new.issues == []
