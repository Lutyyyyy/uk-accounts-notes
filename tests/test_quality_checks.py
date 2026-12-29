from pipeline.model import Block, Document, Line, Note, Page, Subsection, Word
from pipeline.quality.checks import check, decide_status


def line(text, conf=100):
    words = [Word(word, i * 30, 0, i * 30 + 20, 10, conf) for i, word in enumerate(text.split())]
    return Line(words)


def positioned(words):
    return Line([Word(text, x, y, x + 20, y + 10, conf) for text, x, y, conf in words])


def document(*texts, conf=100):
    return Document("filing", "pdf", [Page(1, 600, 800, [line(text, conf) for text in texts])])


def note(number="1", title="Policy", text="Body", *, table=None):
    blocks = [Block("text", 1, text)] if text else []
    if table:
        blocks.append(table)
    return Note(number, title, 1, blocks)


CFG = {"checks": {"min_mean_conf": 70, "min_figure_conf": 70, "very_long_note_words": 5,
                  "total_tolerance": .01, "keywords": ["convertible"]}}


def codes(doc, notes):
    return [(issue.code, issue.severity) for issue in check(doc, notes, CFG)]


def test_number_checks_pass_and_fail():
    doc = document("1 Policy", "Body", "2 Employees", "Body", "3 Tax", "Body")
    assert not {"gap_in_numbers", "duplicate_number", "numbers_not_increasing", "first_note_not_1", "missing_number"} & {
        code for code, _ in codes(doc, [note("1"), note("2"), note("3")])}
    assert ("missing_number", "fail") in codes(doc, [note("1"), note("")])
    assert ("duplicate_number", "fail") in codes(doc, [note("1"), note("1")])
    assert ("numbers_not_increasing", "fail") in codes(doc, [note("1"), note("3"), note("2")])
    assert ("first_note_not_1", "fail") in codes(doc, [note("2")])


def test_gap_in_the_numbers_needs_review():
    assert ("gap_in_numbers", "fail") in codes(document("1 A", "3 C"), [note("1"), note("3")])


def test_empty_and_very_long_note_pass_and_fail():
    assert ("empty_note", "fail") in codes(document("1 Empty"), [note(text="")])
    assert ("very_long_note", "fail") in codes(document("1 Long"), [note(text="one two three four five six")])
    found = codes(document("1 Fine"), [note(text="one two")])
    assert "empty_note" not in {x[0] for x in found} and "very_long_note" not in {x[0] for x in found}


def test_low_confidence_for_page_and_table_pass_and_fail():
    assert ("low_confidence", "fail") in codes(document("1 Policy", "Body", conf=60), [note()])
    low_table = Block("table", 1, headers=["", "2020"], rows=[["Cash", "1"]], min_conf=60)
    low_doc = document("1 Policy", "Cash 1")
    low_doc.pages[0].lines[1].words[1].conf = 60
    assert ("unsure_figure", "warn") in codes(low_doc, [note(table=low_table)])
    assert "low_confidence" not in {x[0] for x in codes(document("1 Policy"), [note()])}


def test_wrong_sum_pass_and_fail_and_is_only_warning():
    good = Block("table", 1, headers=["", "2020"], rows=[["Cash", "2"], ["Debt", "3"], ["Total", "5"]])
    bad = Block("table", 1, headers=["", "2020"], rows=[["Cash", "2"], ["Debt", "3"], ["Total", "6"]])
    assert "wrong_sum" not in {x[0] for x in codes(document("1 Policy"), [note(table=good)])}
    assert ("wrong_sum", "warn") in codes(document("1 Policy"), [note(table=bad)])
    roll_forward = Block("table", 1, headers=["", "2020"], rows=[
        ["Cost", ""], ["At 1 January", "100"], ["Additions", "20"],
        ["Disposals", "(10)"], ["At 31 December", "115"]])
    assert ("wrong_sum", "warn") in codes(document("1 Policy"), [note(table=roll_forward)])


def test_keyword_lost_and_notes_missing_pass_and_fail():
    assert ("keyword_lost", "fail") in codes(document("1 Policy", "A convertible instrument"), [note(text="A bond")])
    assert "keyword_lost" not in {x[0] for x in codes(document("1 Policy", "A convertible instrument"),
                                                       [note(text="A convertible instrument")])}
    notes_doc = document("Notes to the financial statements")
    assert ("notes_missing", "fail") in codes(notes_doc, [])
    assert "notes_missing" not in {x[0] for x in codes(document("Balance sheet"), [])}


def test_status_rules():
    clean_doc, clean_notes = document("1 Policy"), [note()]
    assert decide_status(clean_doc, clean_notes, [], CFG) == "ok"
    assert decide_status(clean_doc, clean_notes, check(document("1 Policy"), [note(text="")], CFG), CFG) == "needs_review"
    assert decide_status(document("Balance sheet"), [], [], CFG) == "no_notes"
    issue = check(document("Notes to the accounts"), [], CFG)
    assert decide_status(document("Notes to the accounts"), [], issue, CFG) == "needs_review"


def test_later_note_and_missing_note_column_reference():
    later = document("1 Policy", "Body", "2 Employees")
    assert ("later_note_found", "fail") in codes(later, [note("1")])
    page = Page(1, 600, 800, [
        positioned([("Balance", 10, 10, 100), ("sheet", 40, 10, 100)]),
        positioned([("Notes", 200, 30, 100), ("2020", 400, 30, 100)]),
        positioned([("Cash", 10, 50, 100), ("2", 200, 50, 100), ("500", 400, 50, 100)]),
    ])
    doc = Document("f", "pdf", [page])
    assert ("note_reference_missing", "fail") in codes(doc, [note("1")])


def test_notes_sign_rejects_sentences_and_loan_notes_but_accepts_split_heading_and_column():
    assert decide_status(document("The notes on pages 5 to 10 form part of these accounts"), [], [], CFG) == "no_notes"
    assert decide_status(document("Loan notes 5,000"), [], [], CFG) == "no_notes"
    split = document("NOTES TO THE", "FINANCIAL STATEMENTS")
    assert decide_status(split, [], check(split, [], CFG), CFG) == "needs_review"
    page = Page(1, 600, 800, [
        positioned([("Notes", 200, 20, 100), ("2020", 400, 20, 100)]),
        positioned([("Cash", 10, 40, 100), ("1", 200, 40, 100), ("5", 400, 40, 100)]),
    ])
    column_doc = Document("f", "pdf", [page])
    assert decide_status(column_doc, [], check(column_doc, [], CFG), CFG) == "needs_review"


def test_keyword_lost_compares_counts_and_ignores_headers_footers():
    page = Page(1, 600, 1000, [
        positioned([("convertible", 10, 5, 100)]),
        positioned([("convertible", 10, 300, 100), ("convertible", 100, 300, 100)]),
        positioned([("convertible", 10, 980, 100)]),
    ])
    doc = Document("f", "pdf", [page])
    assert ("keyword_lost", "fail") in codes(doc, [note(text="convertible")])
    assert "keyword_lost" not in {x[0] for x in codes(doc, [note(text="convertible convertible")])}


def test_table_confidence_uses_figure_words_not_block_minimum():
    page = Page(1, 600, 800, [positioned([
        ("Cash", 10, 100, 10), ("1,200", 200, 100, 80), ("-", 300, 100, 5)])])
    doc = Document("f", "pdf", [page])
    table = Block("table", 1, headers=["", "2020", "2019"], rows=[["Cash", "1,200", "-"]], min_conf=5)
    cfg = {"checks": {**CFG["checks"], "min_mean_conf": 0}}
    assert "low_confidence" not in {x.code for x in check(doc, [note(table=table)], cfg)}
    page.lines[0].words[1].conf = 60
    assert [(x.detail, x.severity) for x in check(doc, [note(table=table)], cfg) if x.code == "unsure_figure"] == [("1,200", "warn")]


def test_all_unnumbered_notes_get_one_warning():
    issues = check(document("Policy", "Employees"), [note(""), note("", "Employees")], CFG)
    assert [(x.code, x.severity) for x in issues].count(("unnumbered_notes", "warn")) == 1
    assert "missing_number" not in {x.code for x in issues}



def figures_doc(*amounts, conf=100, **word):
    """One row per amount: "Item" and the amount."""
    page = Page(1, 600, 800, [positioned([("Item", 10, 50 + 20 * i, 100), (a, 200, 50 + 20 * i, conf)]) for i, a in enumerate(amounts)])
    for line_ in page.lines:
        for key, value in word.items():
            setattr(line_.words[1], key, value)
    table = Block("table", 1, headers=["", "2020"], rows=[["Item", a] for a in amounts])
    return Document("f", "pdf", [page]), note(text="", table=table)


def test_figure_in_doubt_is_flagged_with_the_other_reading_and_filing_stays_ok():
    doc, n = figures_doc("4,325", doubt=True, alt="1,325")
    issues = check(doc, [n], CFG)
    assert [(i.code, i.detail, i.page) for i in issues] == [("unsure_figure", "4,325 | 1,325", 1)]
    assert decide_status(doc, [n], issues, CFG) == "ok"


def test_amount_that_lost_its_comma_is_flagged():
    doc, n = figures_doc("116,551", "11655")
    assert [i.detail for i in check(doc, [n], CFG) if i.code == "unsure_figure"] == ["11655"]


def test_dated_row_without_any_amount_needs_review():
    rows = [["Cost", ""], ["At 1 January 2011", ""], ["Additions", "5,000"]]
    table = Block("table", 1, headers=["", "2011"], rows=rows)
    assert ("blank_row", "fail") in codes(document("1 Policy"), [note(table=table)])
    rows[1][1] = "-"
    assert "blank_row" not in {c for c, _ in codes(document("1 Policy"), [note(table=table)])}


def test_page_numbers_dates_and_sentences_are_not_note_references():
    page = Page(1, 600, 800, [
        positioned([("Note", 200, 30, 100), ("£", 400, 30, 100)]),
        positioned([("Debtors", 10, 50, 100), ("1", 200, 50, 100), ("500", 400, 50, 100)]),
        positioned([("The", 10, 70, 100), ("notes", 60, 70, 100), ("4", 200, 70, 100), ("form", 300, 70, 100), ("part", 400, 70, 100)]),
        positioned([("Page", 100, 90, 100), ("7", 200, 90, 100)]),
    ])
    heading = Page(2, 600, 800, [
        positioned([("Notes", 10, 30, 100), ("to", 60, 30, 100), ("the", 100, 30, 100), ("accounts", 140, 30, 100)]),
        positioned([("December", 10, 50, 100), ("31", 15, 50, 100), ("500", 400, 50, 100)]),
    ])
    assert "note_reference_missing" not in {c for c, _ in codes(Document("f", "pdf", [page, heading]), [note("1")])}


def test_address_is_no_later_note_and_unnumbered_note_above_note_one_only_warns():
    doc = document("1 Policy", "Body", "2 Woodside Crescent")
    assert "later_note_found" not in {c for c, _ in codes(doc, [note("1")])}
    assert ("missing_number", "warn") in codes(doc, [note("", "Statutory information"), note("1")])
