from __future__ import annotations

import pytest

from pipeline.model import Block, Document, Line, Mark, Page, Word
from pipeline.structure import build_notes, find_marks
from pipeline.structure.tidy import tidy_blocks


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


def line(text: str, y: float, x: float = 50, conf: float = 100) -> Line:
    words = []
    cursor = x
    for token in text.split():
        width = max(9, len(token) * 7)
        words.append(Word(token, cursor, y, cursor + width, y + 18, conf))
        cursor += width + 7
    return Line(words)


def row(groups: list[tuple[str, float]], y: float) -> Line:
    words = []
    for text, x in groups:
        cursor = x
        for token in text.split():
            width = max(9, len(token) * 7)
            words.append(Word(token, cursor, y, cursor + width, y + 18))
            cursor += width + 7
    return Line(sorted(words, key=lambda word: word.x0))


def document(*pages: list[Line]) -> Document:
    return Document("synthetic", "pdf", [Page(i + 1, 1000, 1400, lines) for i, lines in enumerate(pages)])


def test_balance_sheet_notes_column_is_not_a_note_section():
    doc = document([
        line("Abbreviated balance sheet", 80, 300),
        row([("Notes", 650), ("2023", 800), ("2022", 900)], 130),
        row([("Fixed assets", 60), ("2", 700), ("1,000", 850)], 180),
        line("The notes form part of these financial statements", 900, 200),
    ])
    assert find_marks(doc, CFG) == []


def test_number_variants_chain_missing_number_continuation_and_end():
    doc = document([
        line("Notes to the accounts", 40, 300),
        line("l. Accounting policies", 110, 50),
        line("Policy body ends here.", 160, 120),
        line("Fixed assets", 240, 52),
        row([("Cost", 120), ("100", 850)], 285),
        row([("3 Creditors", 50), ("2023", 800), ("2022", 900)], 370),
        row([("Trade creditors", 120), ("50", 820), ("40", 920)], 415),
        line("3 Creditors (continued)", 500, 50),
        line("More creditor text.", 545, 120),
        line("Detailed profit and loss account", 650, 50),
    ])
    marks = find_marks(doc, CFG)
    assert [(mark.kind, mark.number, mark.title) for mark in marks] == [
        ("note", "1", "Accounting policies"),
        ("note", "2", "Fixed assets"),
        ("note", "3", "Creditors"),
        ("end", "", ""),
    ]


def test_unnumbered_notes_and_accounting_policy_subsections():
    doc = document(
        [
            line("NOTES TO THE ACCOUNTS", 40, 300),
            line("ACCOUNTING POLICIES", 110, 80),
            line("Basis of accounting", 180, 120),
            line("The accounts use historical cost.", 225, 120),
        ],
        [
            line("NOTES TO THE ACCOUNTS", 40, 300),
            line("ACCOUNTING POLICIES (continued)", 90, 120),
            line("Turnover", 150, 120),
            line("Turnover is recognised on delivery.", 195, 120),
            line("FIXED ASSETS", 280, 80),
            row([("Cost", 120), ("100", 850)], 330),
            line("SHARE CAPITAL", 430, 80),
            row([("Ordinary shares", 120), ("10", 850)], 480),
        ],
    )
    marks = find_marks(doc, CFG)
    assert [mark.title for mark in marks if mark.kind == "note"] == [
        "ACCOUNTING POLICIES", "FIXED ASSETS", "SHARE CAPITAL"
    ]
    assert [mark.title for mark in marks if mark.kind == "subsection"] == [
        "Basis of accounting", "Turnover"
    ]


def test_lettered_accounting_policy_subsections_keep_their_prefixes():
    doc = document([line("NOTES TO THE ACCOUNTS", 40, 300),
                    line("1. ACCOUNTING POLICIES", 100),
                    line("1a. Basis of accounting", 150),
                    line("Accounts use historical cost.", 190),
                    line("1b. Depreciation", 240),
                    line("Equipment is depreciated.", 280),
                    line("2. TURNOVER", 350),
                    line("Sales arise in the UK.", 390)])
    marks = find_marks(doc, CFG)
    assert [mark.title for mark in marks if mark.kind == "subsection"] == [
        "1a. Basis of accounting", "1b. Depreciation"
    ]


def test_build_paragraphs_across_pages_drops_furniture_and_dehyphenates():
    doc = document(
        [
            line("Example Limited", 20, 350),
            line("1 Accounting policies", 100, 50),
            line("The com-", 180, 120, 87),
        ],
        [
            line("Example Limited", 20, 350),
            line("Notes to the accounts", 55, 330),
            line("pany recognises revenue as earned.", 120, 120, 73),
            line("2 Fixed assets", 240, 50),
            row([("2023", 820), ("2022", 920)], 240),
            row([("£", 850), ("£", 950)], 285),
            row([("Cost", 120), ("100", 820), ("90", 920)], 340),
        ],
    )
    marks = [
        Mark("note", 1, 1, "1", "Accounting policies", None),
        Mark("note", 2, 3, "2", "Fixed assets", [3]),
    ]
    notes = build_notes(doc, marks, CFG)
    assert notes[0].blocks[0].text == "The company recognises revenue as earned."
    assert notes[0].blocks[0].min_conf == 73
    table = notes[1].blocks[0]
    assert table.type == "table"
    assert table.headers == ["", "2023 £", "2022 £"]
    assert table.rows == [["Cost", "100", "90"]]


def test_page_count_at_the_page_edge_is_furniture():
    doc = document([
        line("1 Accounting policies", 100, 50),
        line("Policy text.", 160, 120),
        line("6 of 7", 1250, 850),
    ])
    note = build_notes(doc, [Mark("note", 1, 0, "1", "Accounting policies")], CFG)[0]
    assert [block.text for block in note.blocks] == ["Policy text."]


def test_table_headers_above_heading_belong_only_to_following_note():
    doc = document([
        line("1 Accounting policies", 100, 50),
        line("Policy text.", 160, 120),
        row([("Tangible", 820)], 260),
        row([("2 Fixed assets", 50), ("fixed", 820)], 300),
        row([("assets", 820)], 335),
        row([("£", 850)], 370),
        row([("Cost", 120), ("100", 820)], 420),
    ])
    marks = [
        Mark("note", 1, 0, "1", "Accounting policies", None),
        Mark("note", 1, 3, "2", "Fixed assets", [3]),
    ]
    notes = build_notes(doc, marks, CFG)
    assert all("Tangible" not in block.text for block in notes[0].blocks)
    assert notes[1].blocks[0].headers == ["", "Tangible fixed assets £"]
    assert notes[1].blocks[0].rows == [["Cost", "100"]]


def test_rate_list_is_a_table_but_sentence_with_number_is_text():
    doc = document([
        line("1 Accounting policies", 100, 50),
        line("Assets are written off over 4 years.", 170, 120),
        line("Fixtures and", 250, 120),
        row([("equipment", 120), ("- 20% reducing balance", 650)], 275),
        row([("Motor vehicles", 120), ("- 25% reducing balance", 650)], 320),
    ])
    notes = build_notes(doc, [Mark("note", 1, 0, "1", "Accounting policies")], CFG)
    assert notes[0].blocks[0].type == "text"
    assert notes[0].blocks[0].text == "Assets are written off over 4 years."
    table = notes[0].blocks[1]
    assert table.type == "table"
    assert table.rows == [
        ["Fixtures and equipment", "-", "20% reducing balance"],
        ["Motor vehicles", "-", "25% reducing balance"],
    ]


@pytest.mark.parametrize(
    "marks, message",
    [
        ([Mark("note", 2, 0, "1", "X")], "page 2 is out of range"),
        ([Mark("note", 1, 9, "1", "X")], "line 9 is out of range"),
        ([Mark("subsection", 1, 0, "", "X")], "subsection appears before"),
        ([Mark("note", 1, 1, "1", "X"), Mark("note", 1, 0, "2", "Y")], "out of printed order"),
        ([Mark("note", 1, 0, "1", "X", [99])], "heading word count is out of range"),
    ],
)
def test_bad_marks_raise_clear_value_errors(marks, message):
    doc = document([line("1 X", 100), line("body", 150)])
    with pytest.raises(ValueError, match=message):
        build_notes(doc, marks, CFG)


def test_missing_headings_are_numbered_only_when_the_gap_count_matches():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("4 Employees", 90, 50),
        line("The average number was 2.", 130, 120),
        line("Tangible assets", 220, 120),
        row([("Cost", 120), ("8,093", 850)], 260),
        line("Debtors", 340, 120),
        row([("Trade debtors", 120), ("100", 850)], 380),
        line("7 Creditors", 470, 50),
        row([("Trade creditors", 120), ("50", 850)], 510),
    ])
    notes = [mark for mark in find_marks(doc, CFG) if mark.kind == "note"]
    assert [(mark.number, mark.title) for mark in notes] == [
        ("4", "Employees"), ("5", "Tangible assets"), ("6", "Debtors"), ("7", "Creditors")
    ]

    ambiguous = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        line("Policy body.", 130, 120),
        line("Debtors", 220, 120),
        row([("Trade debtors", 120), ("100", 850)], 260),
        line("Creditors", 340, 120),
        row([("Trade creditors", 120), ("50", 850)], 380),
        line("3 Share capital", 470, 50),
        row([("Shares", 120), ("10", 850)], 510),
    ])
    notes = [mark for mark in find_marks(ambiguous, CFG) if mark.kind == "note"]
    assert [mark.number for mark in notes] == ["1", "", "", "3"]


def test_lone_note_number_overlapping_the_title_above_belongs_to_that_title():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        line("Policy body.", 140, 120),
        line("Intangible fixed assets", 220, 160),
        line("2", 238, 120),
        row([("Cost", 160), ("12,009", 850)], 290),
        line("Tangible fixed assets", 360, 160),
        line("3", 378, 120),
        row([("Cost", 160), ("7,046", 850)], 430),
    ])

    assert [(mark.number, mark.title) for mark in find_marks(doc, CFG) if mark.kind == "note"] == [
        ("1", "Accounting policies"),
        ("2", "Intangible fixed assets"),
        ("3", "Tangible fixed assets"),
    ]


def test_policy_heading_is_not_a_missing_note_and_address_is_not_numbered():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        line("Revenue recognition", 180, 120),
        line("Revenue is recognised on delivery.", 220, 120),
        line("3 General information", 310, 50),
        line("The registered office is:", 350, 120),
        line("13 Cumberland Terrace", 400, 50),
    ])
    assert [(m.number, m.title) for m in find_marks(doc, CFG) if m.kind == "note"] == [
        ("1", "Accounting policies"), ("3", "General information")
    ]


def test_fuzzy_detailed_accounts_heading_ends_notes():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("1 Debtors", 90, 50),
        row([("Trade debtors", 120), ("100", 850)], 140),
        line("Deta1led Trading and Profit and Loss Acc0unt", 260, 50),
        row([("Turnover", 120), ("1,000", 850)], 310),
    ])
    marks = find_marks(doc, CFG)
    assert [(mark.kind, mark.line) for mark in marks if mark.kind == "end"] == [("end", 3)]
    assert build_notes(doc, marks, CFG)[0].blocks[0].rows == [["Trade debtors", "100"]]


def test_figures_only_page_after_last_note_ends_notes():
    doc = document(
        [
            line("Notes to the accounts", 30, 300),
            line("1 Debtors", 90, 50),
            line("Trade debtors were outstanding.", 140, 120),
        ],
        [
            row([("2024", 800), ("2023", 900)], 40),
            row([("Note", 500), ("1", 800), ("2", 900)], 90),
            row([("3", 500), ("100", 800), ("90", 900)], 140),
        ],
    )
    assert [(mark.kind, mark.page, mark.line) for mark in find_marks(doc, CFG)] == [
        ("note", 1, 1), ("end", 2, 0)
    ]


def test_same_line_sentence_keeps_title_in_body_and_colon_title_is_short():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("5 Fixed asset investments represent the investment in share capital of Subsidiary Limited.", 330, 50),
        line("6 Creditors:", 430, 50),
        row([("Trade creditors", 120), ("2010", 850)], 470),
    ])
    marks = find_marks(doc, CFG)
    notes = build_notes(doc, marks, CFG)
    assert [(note.number, note.title) for note in notes] == [
        ("5", "Fixed asset investments"), ("6", "Creditors:")
    ]
    assert notes[0].blocks[0].text == (
        "Fixed asset investments represent the investment in share capital of Subsidiary Limited."
    )


def test_colon_title_wraps_and_descriptive_table_headings_become_subsections():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("5 Creditors:", 90, 50),
        line("Amounts falling due within one year", 120, 90),
        line("(a) Analysis of charge in the year", 210, 120),
        row([("Corporation tax", 120), ("100", 850)], 250),
        line("Factors affecting the tax charge for the year", 330, 120),
        line("The tax assessed differs from the standard rate.", 370, 120),
        line("Remuneration of highest paid director:", 450, 120),
        row([("Emoluments", 120), ("50", 850)], 490),
    ])
    marks = find_marks(doc, CFG)
    note = build_notes(doc, marks, CFG)[0]
    assert note.title == "Creditors: Amounts falling due within one year"
    assert [subsection.heading for subsection in note.subsections] == [
        "(a) Analysis of charge in the year",
        "Factors affecting the tax charge for the year",
        "Remuneration of highest paid director:",
    ]


def test_policy_subheadings_continue_under_repeated_note_heading():
    doc = document(
        [
            line("Notes to the accounts", 30, 300),
            line("2 Employees", 90, 50),
            line("The average number of employees was two.", 140, 120),
            line("3 Accounting policies", 250, 50),
            line("Basis of preparation", 310, 120),
            line("The accounts were prepared under the historical cost convention.", 350, 120),
        ],
        [
            line("Notes to the accounts (continued)", 30, 300),
            line("3 Accounting policies (continued)", 80, 50),
            line("Turnover", 150, 120),
            line("Turnover represents amounts receivable for services.", 190, 120),
            line("4 Debtors", 300, 50),
            row([("Trade debtors", 120), ("100", 850)], 340),
        ],
    )
    notes = build_notes(doc, find_marks(doc, CFG), CFG)
    assert [subsection.heading for subsection in notes[1].subsections] == [
        "Basis of preparation", "Turnover"
    ]


def test_alternate_ocr_decimal_requires_adjacent_sequence_evidence():
    suspect = line("1411 Revenue", 180, 120)
    suspect.words[0].alt = "11"
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        suspect,
        line("Revenue is recognised when services are supplied.", 220, 120),
        line("1.2 Debtors", 300, 120),
        line("Debtors are stated after provisions.", 340, 120),
        line("2 Employees", 450, 50),
    ])
    notes = build_notes(doc, find_marks(doc, CFG), CFG)
    assert [subsection.heading for subsection in notes[0].subsections] == [
        "1.1 Revenue", "1.2 Debtors"
    ]

    unproved = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        line("1411 Revenue", 180, 120),
        line("Revenue is recognised when services are supplied.", 220, 120),
        line("2 Employees", 450, 50),
    ])
    assert build_notes(unproved, find_marks(unproved, CFG), CFG)[0].subsections == []


def test_restarted_footnote_number_does_not_hide_continuing_note_sequence():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        line("2 Employees", 180, 50),
        line("3 Fixed assets", 270, 50),
        line("Notes", 360, 120),
        line("1 Investment in a group undertaking", 410, 120),
        line("4 Creditors", 500, 50),
        line("5 Share capital", 590, 50),
    ])

    assert [(mark.number, mark.title) for mark in find_marks(doc, CFG) if mark.kind == "note"] == [
        ("1", "Accounting policies"),
        ("2", "Employees"),
        ("3", "Fixed assets"),
        ("4", "Creditors"),
        ("5", "Share capital"),
    ]


def test_currency_table_heading_is_not_recovered_as_a_note_title():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("1 Accounting policies", 90, 50),
        line("Policies are applied consistently.", 130, 120),
        line("2 Tangible fixed assets", 220, 50),
        row([("Cost", 120), ("£", 850)], 300),
        row([("At 31 December", 120), ("100", 850)], 340),
    ])
    assert [mark.title for mark in find_marks(doc, CFG) if mark.kind == "note"] == [
        "Accounting policies", "Tangible fixed assets"
    ]


def test_table_sentence_group_rows_and_ocr_money_symbols():
    doc = document([
        line("1 Operating loss", 40, 50),
        line("Operating loss is stated after charging", 100, 120),
        row([("2024", 800), ("2023", 900)], 150),
        row([("£", 820), ("£", 920)], 180),
        line("Amortisation and impairment", 220, 120),
        row([("Software", 120), ("8.093", 800), ("7,000", 900)], 260),
        row([("Fixtures", 120), (".", 800), ("-", 900)], 300),
        row([("Equipment", 120), ("~", 800), ("1,000", 900)], 340),
        row([("Licences", 120), ("9,000", 800), ("6,000", 900)], 380),
    ])
    blocks = build_notes(doc, [Mark("note", 1, 0, "1", "Operating loss")], CFG)[0].blocks
    assert blocks[0].text == "Operating loss is stated after charging"
    table = blocks[1]
    assert table.rows == [
        ["Amortisation and impairment", "", ""],
        ["Software", "8,093", "7,000"],
        ["Fixtures", "-", "-"],
        ["Equipment", "-", "1,000"],
        ["Licences", "9,000", "6,000"],
    ]


def test_dotted_rates_and_share_values_are_not_money_normalized():
    doc = document([
        line("1 Rates", 40, 50),
        row([("Metric", 120), ("Rate %", 800)], 100),
        row([("Tax rate", 120), ("8.093", 800)], 150),
        row([("Prior rate", 120), ("7,000", 800)], 190),
    ])
    table = build_notes(doc, [Mark("note", 1, 0, "1", "Rates")], CFG)[0].blocks[0]
    assert table.rows[0][1] == "8.093"


def test_lowercase_sentence_continuation_before_rate_row_stays_text():
    doc = document([
        line("1 Accounting policies", 40, 50),
        line("Depreciation is provided to write off each asset over its estimated", 100, 120),
        line("useful life", 130, 120),
        row([("Fixtures", 120), ("-", 800), ("25% on cost", 900)], 170),
    ])
    blocks = build_notes(
        doc, [Mark("note", 1, 0, "1", "Accounting policies")], CFG
    )[0].blocks
    assert blocks[0].text.endswith("estimated useful life")
    assert blocks[1].label == ""


def test_figureless_line_above_first_row_is_not_always_its_prefix():
    doc = document([
        line("1 Borrowings", 40, 50),
        row([("2024", 800), ("2023", 900)], 100),
        line("Repayable by instalments", 165, 120),
        row([("Bank loans", 120), ("100", 800), ("90", 900)], 190),
        line("Operating lease costs", 240, 120),
        row([("- Other", 135), ("20", 800), ("10", 900)], 280),
        line("Amounts due", 330, 120),
        row([("within one year", 150), ("50", 800), ("40", 900)], 370),
    ])
    rows = build_notes(doc, [Mark("note", 1, 0, "1", "Borrowings")], CFG)[0].blocks[0].rows
    assert rows == [
        ["Repayable by instalments", "", ""],
        ["Bank loans", "100", "90"],
        ["Operating lease costs", "", ""],
        ["- Other", "20", "10"],
        ["Amounts due within one year", "50", "40"],
    ]


def test_statutory_information_before_note_one_is_unnumbered():
    doc = document([
        line("Notes to the accounts", 30, 300),
        line("Statutory information", 90, 80),
        line("The company is incorporated in England.", 130, 120),
        line("1 Accounting policies", 220, 50),
        line("The accounts use historical cost.", 260, 120),
    ])
    assert [(m.number, m.title) for m in find_marks(doc, CFG) if m.kind == "note"] == [
        ("", "Statutory information"), ("1", "Accounting policies")
    ]


def test_missing_notes_at_start_and_end_use_sequence_evidence():
    doc = document([
        line("Balance sheet", 30, 300),
        row([("Notes", 500), ("2024", 800)], 70),
        row([("Fixed assets", 100), ("4", 500), ("100", 800)], 110),
        line("Notes to the accounts", 200, 300),
        line("Statutory information", 270, 120),
        line("The company is registered in England.", 310, 120),
        line("2 Accounting policies", 390, 50),
        line("The accounts use historical cost.", 430, 120),
        line("3 Debtors", 510, 50),
        row([("Trade debtors", 120), ("100", 850)], 550),
        line("Creditors", 640, 120),
        row([("Trade creditors", 120), ("50", 850)], 680),
        line("Schedule to the Detailed Accounts", 780, 50),
    ])
    assert [(m.number, m.title) for m in find_marks(doc, CFG) if m.kind == "note"] == [
        ("1", "Statutory information"), ("2", "Accounting policies"),
        ("3", "Debtors"), ("4", "Creditors"),
    ]


def test_year_like_amount_in_first_row_is_not_a_header():
    doc = document([
        line("1 Assets", 300, 50),
        row([("2024", 850)], 350),
        row([("£", 870)], 380),
        row([("Assets", 120), ("2014", 850)], 420),
        row([("Liabilities", 120), ("1,000", 850)], 460),
    ])
    table = build_notes(doc, [Mark("note", 1, 0, "1", "Assets")], CFG)[0].blocks[0]
    assert table.headers == ["", "2024 £"]
    assert table.rows == [["Assets", "2014"], ["Liabilities", "1,000"]]


def test_ocr_number_inside_multiline_header_does_not_start_rows():
    doc = document([
        line("1 Loss", 300, 50),
        row([("Period from", 800)], 350),
        row([("Year to", 650), ("27 May 09 to", 800)], 380),
        row([("31 May 11", 650), ("31 May 10", 800)], 410),
        row([("£", 700), ("£", 850)], 440),
        row([("Depreciation", 120), ("100", 700), ("90", 850)], 480),
    ])
    table = build_notes(doc, [Mark("note", 1, 0, "1", "Loss")], CFG)[0].blocks[0]
    assert table.rows == [["Depreciation", "100", "90"]]


def test_misread_and_split_dates_stay_with_the_table_below():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Share capital", 320),
        row([("Number", 80), ("Class", 300), ("31.8.12", 700), ("31.8.1]", 850)], 400),
        row([("£", 720), ("£", 870)], 425),
        row([("Ordinary", 80), ("100", 707), ("90", 857)], 460),
    ])
    assert len(tables) == 1
    assert tables[0].headers[-2:] == ["31.8.12 £", "31.8.11 £"]
    assert tables[0].rows[0][-2:] == ["100", "90"]

    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Creditors", 320),
        row([("31,5.12", 700), ("3112 11", 850)], 400),
        row([("£", 720), ("£", 870)], 425),
        row([("Repayable", 80), ("120,000", 690), ("100,000", 840)], 460),
    ])
    assert len(tables) == 1
    assert tables[0].headers[1:] == ["31.5.12 £", "31.12.11 £"]

    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Share capital", 320),
        row([("31 12.12", 700), ("3112 11", 850)], 400),
        row([("£", 720), ("£", 870)], 425),
        row([("Ordinary", 80), ("100", 707), ("90", 857)], 460),
    ])
    assert len(tables) == 1
    assert tables[0].headers[1:] == ["31.12.12 £", "31.12.11 £"]


def test_a_row_of_round_totals_is_not_a_row_of_dates():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Share capital", 320),
        row([("2014", 500), ("2014", 600), ("2013", 700), ("2013", 800)], 400),
        row([("Ordinary A", 80), ("100", 507), ("100", 607), ("100", 707), ("100", 807)], 440),
        row([("Ordinary B", 80), ("200", 507), ("200", 607), ("200", 707), ("200", 807)], 470),
        row([("300", 507), ("300", 607), ("300", 707), ("300", 807)], 500),
    ])
    assert tables[0].rows[-1] == ["", "300", "300", "300", "300"]


def test_multiline_period_dates_stay_with_the_table_below():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Directors emoluments", 320),
        row([("Period", 700), ("Period", 850)], 375),
        row([("28.3.14", 700), ("1.4.13", 850)], 400),
        row([("to", 720), ("to", 870)], 425),
        row([("26.3.15 |", 700), ("27.3.14", 850)], 450),
        row([("£", 720), ("£", 870)], 475),
        row([("Remuneration", 80), ("39,922", 690), ("32,363", 840)], 510),
    ])
    assert len(tables) == 1
    assert tables[0].headers[1:] == ["Period 28.3.14 to 26.3.15 £", "Period 1.4.13 to 27.3.14 £"]


def test_amounts_that_resemble_dates_remain_rows():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Assets", 320),
        row([("2024", 850)], 375),
        row([("£", 870)], 400),
        row([("First amount", 80), ("25.102", 850)], 440),
        row([("Second amount", 80), ("401910", 850)], 470),
        row([("Dated item", 80), ("31.12", 850)], 500),
    ])
    assert tables[0].rows == [
        ["First amount", "25,102"],
        ["Second amount", "401910"],
        ["Dated item", "31.12"],
    ]


def _tables(lines, heading_words=None):
    """Line 0 is the page header, line 1 the note heading."""
    doc = Document("x", "pdf", [Page(1, 1000, 1400, lines)])
    note = build_notes(doc, [Mark("note", 1, 1, "1", "Title", heading_words)], CFG)[0]
    blocks = note.blocks + [b for s in note.subsections for b in s.blocks]
    return note, [b for b in blocks if b.type == "table"], [b.text for b in blocks if b.type == "text"]


def test_header_phrases_stay_whole_and_wrap_within_their_column():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Tangible fixed assets", 320),
        row([("Plant and", 500), ("Office", 680), ("Motor", 840)], 400),
        row([("machinery", 500), ("equipment", 665), ("vehicles", 830)], 425),
        row([("£", 575), ("£", 725), ("£", 880)], 450),
        row([("Cost at 1 January", 80), ("257,068", 537), ("6,893", 700), ("1,200", 855)], 500),
        row([("Additions", 80), ("8,811", 551), ("300", 714), ("500", 869)], 530),
    ])
    assert tables[0].headers[1:] == ["Plant and machinery £", "Office equipment £", "Motor vehicles £"]


def test_title_over_two_years_applies_to_both():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Operating leases", 320),
        row([("Land and buildings", 680)], 400),
        row([("2011", 660), ("2010", 830)], 425),
        row([("After five years", 80), ("135,060", 640), ("135,060", 810)], 500),
        row([("Within one year", 80), ("5,060", 654), ("5,060", 824)], 530),
    ])
    assert tables[0].headers[1:] == ["Land and buildings 2011", "Land and buildings 2010"]


def test_centred_column_names_merge_with_adjacent_right_aligned_figures():
    block = Block(
        "table", 1, headers=["Group", "Development £", "", "Goodwill £", ""],
        rows=[["At year end", "", "10", "", "20"]],
    )

    assert tidy_blocks([block]) == [Block(
        "table", 1, label="Group", headers=["", "Development £", "Goodwill £"],
        rows=[["At year end", "10", "20"]],
    )]


def test_centred_group_names_apply_to_both_years():
    block = Block(
        "table", 1,
        headers=["", "2014 £", "Group 2013 £", "2014 £", "Company 2013 £"],
        rows=[["Trade debtors", "10", "9", "8", "7"]],
    )

    assert tidy_blocks([block])[0].headers == [
        "", "Group 2014 £", "Group 2013 £", "Company 2014 £", "Company 2013 £",
    ]


def test_right_side_header_after_data_starts_the_next_outer_table():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Investments", 320),
        row([("Name", 80), ("Profit/(loss)", 680)], 400),
        row([("£", 760)], 425),
        row([("Example Limited", 80), ("306,612", 700)], 470),
        line("Investments in", 540, 700),
        line("subsidiary companies", 565, 690),
        row([("Company", 80), ("£", 760)], 600),
        line("Cost or valuation", 650, 80),
        row([("At year end", 80), ("511,600", 700)], 690),
    ])

    assert len(tables) == 2
    assert tables[0].rows == [["Example Limited", "306,612"]]
    assert tables[1].label == "Company"
    assert tables[1].headers == ["", "Investments in subsidiary companies £"]


def test_share_class_gets_its_own_column():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Called up share capital", 320),
        row([("Number", 80), ("Class", 300), ("Nominal", 560), ("2012", 700), ("2011", 850)], 400),
        row([("value", 575), ("£", 720), ("£", 870)], 425),
        row([("100", 80), ("Ordinary", 300), ("£1", 595), ("100", 707), ("100", 857)], 460),
    ])
    assert tables[0].headers[:3] == ["Number", "Class", "Nominal value"]
    assert tables[0].rows == [["100", "Ordinary", "£1", "100", "100"]]


def test_introducing_sentence_is_text_and_badly_read_dash_stays_in_its_column():
    _, tables, texts = _tables([
        line("Notes to the financial statements", 60),
        line("1. Operating loss", 320),
        row([("2012", 700), ("2011", 850)], 400),
        line("Operating loss is stated after charging", 440, x=80),
        row([("Depreciation", 80), ("13,676", 686)], 480),
        Line(row([("Audit fees", 80), ("9,036", 693)], 510).words + [Word("-", 868, 510, 878, 528, 30)]),
    ])
    assert texts == ["Operating loss is stated after charging"]
    assert tables[0].rows == [["Depreciation", "13,676", ""], ["Audit fees", "9,036", "-"]]


def test_specks_are_dropped_but_weakly_read_words_and_commas_stay():
    _, tables, texts = _tables([
        line("Notes to the financial statements", 60),
        line("1. Tangible fixed assets", 320),
        row([("2012", 850)], 400),
        row([("Cost", 80), (".", 500)], 440),
        row([("Additions", 80), ("2,171", 843)], 480),
        line("Depreciation", 520, x=80, conf=0),
        row([("Charge for the year", 80), ("220", 857)], 560),
        line("The company is limited by shares , registered in Scotland and is trading.", 760),
        line("— EEE", 800, x=800, conf=6),
    ])
    assert tables[0].rows == [["Cost", ""], ["Additions", "2,171"], ["Depreciation", ""], ["Charge for the year", "220"]]
    assert texts == ["The company is limited by shares , registered in Scotland and is trading."]


def test_row_name_continues_after_its_figures():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Share capital", 320),
        row([("2024", 700), ("2023", 850)], 400),
        row([("100 ordinary shares of £1", 80), ("100", 700), ("100", 850)], 440),
        line("each", 470, x=80),
    ])
    assert tables[0].rows == [["100 ordinary shares of £1 each", "100", "100"]]


def test_row_name_ending_in_linking_word_continues_into_its_figures():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Taxation", 320),
        row([("2024", 700), ("2023", 850)], 400),
        line("Profit multiplied by the rate of", 440, x=80),
        row([("Corporation Tax applicable:", 80), ("18,396", 686), ("31,064", 836)], 465),
    ])
    assert tables[0].rows == [
        ["Profit multiplied by the rate of Corporation Tax applicable:", "18,396", "31,064"],
    ]


def test_row_name_continues_when_table_detection_split_off_the_second_line():
    _, tables, texts = _tables([
        line("Notes to the financial statements", 60),
        line("1. Taxation", 320),
        row([("2024", 700), ("2023", 850)], 400),
        row([("Profit before taxation:", 80), ("91,978", 686), ("155,319", 836)], 440),
        line("Profit or loss on ordinary activities before taxation multiplied by the rate of", 480, x=80),
        row([("Corporation Tax applicable:", 80), ("18,396", 686), ("31,064", 836)], 510),
    ])
    assert texts == []
    assert tables[-1].rows[0] == [
        "Profit or loss on ordinary activities before taxation multiplied by the rate of Corporation Tax applicable:",
        "18,396", "31,064",
    ]


def test_group_headings_lowercase_movements_and_complete_rows_do_not_join():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Fixed assets", 320),
        row([("2024", 850)], 400),
        line("Cost", 440, x=80),
        row([("additions", 110), ("2,171", 843)], 470),
        line("Depreciation:", 510, x=80),
        row([("charge for the year", 110), ("220", 857)], 540),
        row([("Services of", 80), ("10", 864)], 580),
        row([("products", 80), ("20", 864)], 610),
    ])
    assert tables[0].rows == [
        ["Cost", ""],
        ["additions", "2,171"],
        ["Depreciation:", ""],
        ["charge for the year", "220"],
        ["Services of", "10"],
        ["products", "20"],
    ]


def test_year_alone_at_the_top_of_a_page_is_a_header_not_a_page_number():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        row([("1. Debtors", 50), ("2010", 850)], 200),
        row([("£", 870)], 230),
        row([("Trade debtors", 80), ("3,710", 843)], 270),
        row([("Other debtors", 80), ("3,016", 843)], 300),
    ], [2])
    assert tables[0].headers[1:] == ["2010 £"]


def test_rows_whose_cells_are_words_stay_rows():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Share based payments", 320),
        row([("2020", 700), ("2019", 850)], 400),
        row([("Option pricing model used", 80), ("Scholes", 679), ("Scholes", 829)], 440),
        row([("Exercise price", 80), ("1974", 700), ("1974", 850)], 470),
        row([("Expected volatility", 80), ("50", 714), ("50", 864)], 500),
    ])
    assert tables[0].headers[1:] == ["2020", "2019"]
    assert [r[1:] for r in tables[0].rows] == [["Scholes", "Scholes"], ["1974", "1974"], ["50", "50"]]


def test_restated_belongs_to_one_year_only():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60),
        line("1. Debtors", 320),
        row([("2012", 700), ("2011", 850)], 400),
        row([("As restated", 800)], 425),
        row([("Trade debtors", 80), ("5,060", 694), ("5,160", 844)], 470),
        row([("Other debtors", 80), ("1,060", 694), ("1,160", 844)], 500),
    ])
    assert tables[0].headers[1:] == ["2012", "2011 As restated"]


def test_table_module_works_without_notes():
    from pathlib import Path
    from pipeline.structure import tables
    from pipeline.structure.lines import BodyLine

    source = Path(tables.__file__).read_text()
    assert "Note" not in source and "Mark" not in source
    printed = [row([("2012", 700)], 400), row([("Cash at bank", 80), ("5,060", 694)], 440)]
    lines = [BodyLine(1, i, 1000, l.words, l.y0, l.y1) for i, l in enumerate(printed)]
    block, = tables.body_blocks(lines, CFG)
    assert (block.headers, block.rows) == (["", "2012"], [["Cash at bank", "5,060"]])


def test_wrapped_sentence_about_the_balance_sheet_date_does_not_end_the_notes():
    doc = document([
        line("Notes to the abbreviated accounts", 60),
        line("1 Accounting policies", 200),
        line("Deferred tax is recognised on all timing differences that exist at the end of the period and at the", 260, x=80),
        line("balance sheet date.", 285, x=80),
        line("2 Tangible fixed assets", 360),
        row([("Cost", 80), ("5,000", 700)], 400),
        line("3 Share capital", 500),
        line("The company has one ordinary share.", 540, x=80),
        line("Balance sheet", 900),
    ])
    marks = find_marks(doc, CFG)
    assert [m.number for m in marks if m.kind == "note"] == ["1", "2", "3"]
    assert [(m.kind, m.line) for m in marks if m.kind == "end"] == [("end", 8)]


def test_table_captions_are_not_notes_that_lost_their_number():
    from pipeline.profiles.uk_notes.marks import _table_caption

    captions = ["Cost", "Net book values", "Allotted, called up and fully paid:", "Nominal Number Amount", "revaluations"]
    assert all(_table_caption(text) for text in captions)
    assert not any(_table_caption(text) for text in ["Debtors", "Share capital", "Called up share capital", "Taxation"])


def test_a_wide_bar_is_a_ruled_line_and_not_a_one():
    def cell(width):
        total = row([("Total share capital", 80), ("|", 850)], 490)
        total.words[-1].x1 = 850 + width
        _, tables, _ = _tables([
            line("Notes to the financial statements", 60), line("1. Share capital", 320),
            row([("2013", 840)], 375), row([("£", 850)], 400), row([("Ordinary shares", 80), ("2", 850)], 460), total,
        ])
        return tables[0].rows[-1][1]
    assert cell(8) == "1"
    assert cell(70) == ""


def test_charge_and_on_disposals_are_two_rows():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60), line("1. Tangible fixed assets", 320),
        row([("2011", 850)], 375), row([("£", 870)], 400),
        row([("At", 80)], 430), row([("Charge for year", 80), ("1,651", 850)], 460), row([("on disposals", 80)], 490),
        row([("At 31 March 2011", 80), ("1,651", 850)], 520),
    ])
    assert tables[0].rows == [["At", ""], ["Charge for year", "1,651"], ["on disposals", ""], ["At 31 March 2011", "1,651"]]


def test_a_sentence_above_a_table_is_not_a_row_name():
    from pipeline.structure.tables import _join_row_names_split_from_tables as join
    table = lambda: Block("table", 1, headers=["", "2011"], rows=[["Sales and administration", "50"]])
    lead = Block("text", 1, text="The average number of staff during the year amounted to")
    assert [b.type for b in join([lead, table()])] == ["text", "table"]
    first = Block("text", 1, text="Loss before taxation multiplied by the rate of")
    assert join([first, table()])[0].rows[0][0] == "Loss before taxation multiplied by the rate of Sales and administration"


@pytest.mark.parametrize("first, second, joined", [
    ("100 ordinary shares of £1", "each", True), ("Provision for", "diminution in value", True), ("Effects of: .", "adjustment", False),
    ("Leasehold improvements", "d) Intangible assets", False), ("Charge for year", "on disposals", False), ("At", "additions", False),
])
def test_which_second_lines_continue_a_row_name(first, second, joined):
    from pipeline.structure.tables import _row_name_continues
    assert _row_name_continues(first, second) is joined


def test_a_row_name_on_three_lines_with_figures_beside_the_last():
    _, tables, _ = _tables([
        line("Notes to the financial statements", 60), line("1. Taxation", 320),
        row([("2015", 850)], 375), row([("£", 870)], 400), row([("Current tax", 80), ("90", 850)], 430),
        row([("Profit on ordinary activities", 80)], 460), row([("multiplied by the standard rate of corporation tax", 80)], 490),
        row([("in the UK", 80), ("100", 850)], 520),
    ])
    assert tables[0].rows[-1] == ["Profit on ordinary activities multiplied by the standard rate of corporation tax in the UK", "100"]


def test_a_balance_date_is_a_complete_row_name():
    from pipeline.structure.tables import _row_name_continues
    assert not _row_name_continues("At 30 September 2011", "the Companies Act 2006,")
    assert not _row_name_continues("At 31 March 2013", "ee")
    assert not _row_name_continues("Depreciation and", "At1 April 2012")
    assert _row_name_continues("Provided for the period and", "at 31 March 2010")
    assert _row_name_continues("At 1 April 2012", "and 31 March 2013")
    from pipeline.structure.tables import _separate_row_name
    assert not _separate_row_name("At 1 April 2010", "")      # figures printed one line lower
    assert _separate_row_name("1 Ordinary shares of £1 each", "the Companies Act 2006,")
