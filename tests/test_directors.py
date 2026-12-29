from __future__ import annotations

from pipeline import extract
from pipeline.model import Block, Document, FilingMeta, FilingResult, Line, Mark, Note, Page, Subsection, Word
from pipeline.profiles.uk_notes.directors import find_directors


CFG = {
    "structure": {
        "paragraph_gap_ratio": 1.15,
        "table_gap_ratio": 0.020,
        "table_soft_gap_ratio": 0.010,
        "table_right_ratio": 0.26,
        "column_tolerance_ratio": 0.035,
        "directors_heading_max_words": 12,
    }
}


def line(text: str, y: float, x: float = 60, conf: float = 100) -> Line:
    words = []
    cursor = x
    for token in text.split():
        width = max(9, len(token) * 7)
        words.append(Word(token, cursor, y, cursor + width, y + 18, conf))
        cursor += width + 7
    return Line(words)


def document(*pages: list[Line]) -> Document:
    return Document("synthetic", "pdf", [Page(i + 1, 1000, 1400, rows) for i, rows in enumerate(pages)])


def texts(parts) -> str:
    return "\n".join(block.text for part in parts for block in part.blocks if block.type == "text")


def test_balance_sheet_declaration_splits_responsibilities_and_omits_figures():
    doc = document([
        line("BALANCE SHEET", 80, 320),
        line("Fixed assets 10,000", 150),
        line("For the year ending 31 December 2023 the company was entitled to exemption", 650),
        line("STATEMENTS", 710),
        line("The directors acknowledge their responsibilities for keeping accounting records", 750),
        line("Directors' responsibilities:", 810),
        line("The directors are responsible for preparing the financial statements", 850),
        line("The financial statements were approved by the board", 920),
        line("The notes form part of these financial statements", 1250),
    ])
    statements, report = find_directors(doc, CFG, [])
    assert report == []
    assert [part.heading for part in statements] == ["STATEMENTS", "Directors' responsibilities:"]
    assert "Fixed assets" not in texts(statements)
    assert "notes form part" not in texts(statements)


def test_directors_report_spans_continued_pages_and_splits_headings():
    doc = document(
        [
            line("DIRECTORS' REPORT", 80, 300),
            line("The directors present their annual report and financial statements", 150),
            line("PRINCIPAL ACTIVITY", 240),
            line("The principal activity continued to be software development", 285),
        ],
        [
            line("DIRECTORS' REPORT (CONTINUED)", 80, 260),
            line("DIRECTORS' RESPONSIBILITIES", 150),
            line("The directors are responsible for preparing the annual report", 195),
            line("Approved by the directors and signed on their behalf", 980),
            line("A Director", 1030),
        ],
    )
    statements, report = find_directors(doc, CFG, [])
    assert statements == []
    assert [part.heading for part in report] == ["", "PRINCIPAL ACTIVITY", "DIRECTORS' RESPONSIBILITIES", ""]
    assert report[2].page == 2
    assert "CONTINUED" not in texts(report)


def test_members_report_and_standalone_responsibility_statement_are_supported():
    doc = document(
        [
            line("MEMBERS' REPORT", 80, 330),
            line("The members present their report for the year", 150),
        ],
        [
            line("DIRECTORS' RESPONSIBILITIES STATEMENT", 80, 230),
            line("The directors are responsible for preparing financial statements", 145),
            line("These financial statements have been prepared in accordance with the Act", 205),
        ],
    )
    statements, report = find_directors(doc, CFG, [])
    assert [part.heading for part in report] == [""]
    assert [part.heading for part in statements] == ["DIRECTORS' RESPONSIBILITIES STATEMENT"]


def test_note_pages_are_excluded_even_when_they_contain_declaration_language():
    doc = document([
        line("1. Accounting policies", 80),
        line("These financial statements have been prepared in accordance with the Act", 145),
    ])
    marks = [Mark("note", 1, 0, number="1", title="Accounting policies")]
    assert find_directors(doc, CFG, marks) == ([], [])


def test_directors_can_be_disabled_without_changing_the_default():
    doc = document([
        line("STATEMENT OF DIRECTORS' RESPONSIBILITIES", 100),
        line("The directors acknowledge their responsibilities for keeping accounting records", 140),
    ])
    assert find_directors(doc, CFG, [])[0]
    disabled = {**CFG, "structure": {**CFG["structure"], "directors": False}}
    assert find_directors(doc, disabled, []) == ([], [])


def test_statement_anchor_inside_notes_is_not_extracted():
    doc = document([
        line("BALANCE SHEET", 80),
        line("The directors acknowledge their responsibilities for keeping accounting records", 140),
    ])
    marks = [Mark("note", 1, 0, "1", "Accounting policies")]
    assert find_directors(doc, CFG, marks) == ([], [])


def test_statement_continuation_stops_when_notes_start_on_the_next_page():
    doc = document(
        [
            line("BALANCE SHEET", 80),
            line("The directors acknowledge their responsibilities for keeping accounting records", 140),
        ],
        [line("in accordance with the Companies Act", 80), line("Cost 2020 2019", 120)],
    )
    marks = [Mark("note", 2, 0, "1", "Policy")]
    statements, _ = find_directors(doc, CFG, marks)
    assert "Cost 2020 2019" not in texts(statements)


def test_process_finds_marks_once_and_extracts_directors_without_notes(monkeypatch):
    doc = document([line("The directors present their annual report and financial statements", 100)])
    found = [Mark("end", 1, 0)]
    calls = []

    def find_marks(_doc, _cfg):
        calls.append("marks")
        return found

    monkeypatch.setattr(extract, "find_marks", find_marks)
    monkeypatch.setattr(extract, "build_notes", lambda _doc, marks, _cfg: [] if marks is found else None)
    monkeypatch.setattr(
        extract, "find_directors",
        lambda _doc, _cfg, marks: ([Subsection("", 1, [Block("text", 1, "Filed text")])], [])
        if marks is found else ([], []),
    )
    monkeypatch.setattr(extract, "check", lambda *_args: [])
    monkeypatch.setattr(extract, "decide_status", lambda *_args: "ok")
    result = extract.process(doc, FilingMeta("synthetic"), CFG)
    assert calls == ["marks"] and not result.notes and result.directors_statements


def test_report_title_of_one_or_several_directors():
    from pipeline.profiles.uk_notes.directors import _REPORT_TITLE
    for title in ("DIRECTORS' REPORT", "Director's report", "Directors report (continued)", "Members' report"):
        assert _REPORT_TITLE.fullmatch(title), title
    assert not _REPORT_TITLE.fullmatch("Directors Report Registrar")
