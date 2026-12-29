from pipeline.model import Document, Line, Page, Word
from pipeline.structure import build_notes, find_marks


CFG = {
    "structure": {
        "heading_left_ratio": 0.24,
        "note_header_top_ratio": 0.22,
        "max_heading_words": 18,
        "paragraph_gap_ratio": 1.15,
        "table_gap_ratio": 0.020,
        "table_soft_gap_ratio": 0.010,
        "table_right_ratio": 0.26,
        "column_tolerance_ratio": 0.035,
        "missing_heading_left_tolerance_ratio": 0.050,
        "missing_heading_gap_ratio": 0.65,
        "ocr_money_normalize_min_peers": 1,
    }
}


def line(text: str, y: float, x: float = 100) -> Line:
    words = []
    cursor = x
    for token in text.split():
        width = max(9, len(token) * 7)
        words.append(Word(token, cursor, y, cursor + width, y + 18))
        cursor += width + 7
    return Line(words)


def document(*lines: Line) -> Document:
    return Document("synthetic", "pdf", [Page(1, 1000, 1400, list(lines))])


def notes(doc: Document):
    return build_notes(doc, find_marks(doc, CFG), CFG)


def test_inline_policy_subheadings_are_split_from_the_following_sentence():
    doc = document(
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 80, 50),
        line("Basis of preparation The full financial statements have been prepared under historical cost.", 140),
        line("1a. Basis Of Accounting The accounts have been prepared under historical cost.", 210),
        line("1d. Stocks", 280),
        line("Stocks are valued at the lower of cost and net realisable value.", 320),
        line("te. Taxation Corporation tax payable is provided on taxable profits.", 390),
        line("Deferred taxation: Deferred tax is recognised on timing differences.", 460),
        line("2 Employees", 560, 50),
        line("The average number of employees was two.", 600),
    )

    note = notes(doc)[0]
    assert [sub.heading for sub in note.subsections] == [
        "Basis of preparation", "1a. Basis Of Accounting", "1d. Stocks", "te. Taxation",
        "Deferred taxation:",
    ]
    text = " ".join(block.text for sub in note.subsections for block in sub.blocks if block.type == "text")
    assert "The full financial statements have been prepared" in text
    assert "The accounts have been prepared" in text
    assert "Corporation tax payable is provided" in text


def test_inline_decimal_family_can_have_its_own_numbering_sequence():
    doc = document(
        line("Notes to the accounts", 30, 300),
        line("2 Accounting policies", 80, 50),
        line("1.1 ACCOUNTING CONVENTION The accounts are prepared under historical cost.", 140),
        line("1.2 TURNOVER Turnover represents invoiced sales.", 210),
        line("3 Employees", 320, 50),
        line("The average number of employees was two.", 360),
    )

    note = notes(doc)[0]
    assert [sub.heading for sub in note.subsections] == ["1.1 ACCOUNTING CONVENTION", "1.2 TURNOVER"]
    assert note.subsections[0].blocks[0].text.startswith("The accounts are prepared")


def test_sentences_dates_table_rows_and_colon_introductions_are_not_subheadings():
    doc = document(
        line("Notes to the accounts", 30, 300),
        line("3 Other disclosures", 80, 50),
        line("Turnover represents net invoiced sales.", 140),
        line("Deferred tax Is recognised on timing differences.", 190),
        line("The accounts have been prepared under historical cost.", 240),
        line("Trade debtors 100 200", 290),
        line("31 January 2012:", 340),
        line("3 1 January 2013:", 390),
        line("And signed on their behalf by:", 440),
        line("A Director", 480),
        line("Creditors include:", 530),
        line("Bank loans 100 200", 570),
        line("Paid during the year:", 620),
        line("Interest 10 20", 660),
        line("This is stated after charging:", 710),
        line("Depreciation 30 40", 750),
        line("Goodwill:", 820),
        line("Goodwill is amortised over five years.", 860),
        line("Deferred taxation:", 930),
        line("Provision is made for timing differences.", 970),
        line("4 Employees", 1080, 50),
        line("The average number of employees was two.", 1120),
    )

    note = notes(doc)[0]
    assert [sub.heading for sub in note.subsections] == ["Goodwill:", "Deferred taxation:"]



def test_a_capital_letter_inside_a_sentence_starts_no_new_sentence():
    doc = document(
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 80, 50),
        line("The accounts have been prepared under historical cost.", 140),
        line("Members holding A ordinary shares are each entitled to appoint a director.", 210),
        line("1e. Trade Marks Are Written Off Over A 4 Year Period", 280),
        line("2 Employees", 560, 50),
        line("The average number of employees was two.", 600),
    )
    assert not [s for s in notes(doc)[0].subsections if s.heading in ("Members holding", "1e. Trade")]
