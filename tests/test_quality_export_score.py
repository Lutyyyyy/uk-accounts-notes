import csv
import gzip
import json

from openpyxl import load_workbook

from pipeline.model import Block, FilingMeta, FilingResult, Note, Subsection
from pipeline.profiles.uk_notes.words import flag_convertible
from pipeline.quality.export import export
from pipeline.quality.score import score


def result(status="ok", notes=None):
    table = Block("table", 4, label="Debt", unit="£", headers=["", "2020 £", "2019 £"],
                  rows=[["Convertible loan", "1,200", "(200)"], ["Cash", "-", "3"]])
    default = [Note("1", "=Accounting policies", 4, [Block("text", 4, "A convert-\nible instrument.")],
                    [Subsection("Basis", 4, [Block("text", 4, "Exact body."), table])])]
    return FilingResult(FilingMeta("00000000_2020_EXAMPLE", crn="00123456", company="Example", year=2020,
                                   period_end="2020-03-31"), status=status, notes=default if notes is None else notes)


def truth():
    return {
        "file_name": "00000000_2020_EXAMPLE.pdf", "year_end": "31 March 2020", "has_notes": "yes",
        "notes": [{"note_number": "1", "note_title": "=Accounting policies", "pdf_page": 4,
                   "text": "A convert-\nible instrument.", "tables": [],
                   "subsections": [{"heading": "Basis", "pdf_page": 4, "text": "Exact body.",
                                    "tables": [{"label": "Debt", "unit": "£", "headers": ["", "2020 £", "2019 £"],
                                                "rows": [["Convertible loan", "1,200", "(200)"], ["Cash", "-", "3"]]}]}]}]
    }


def test_flag_convertible_keeps_ocr_split_sentence_verbatim():
    found, sentences = flag_convertible(result().notes)
    assert found and "A convert-\nible instrument." in sentences


def test_flag_convertible_searches_both_directors_parts_and_keeps_notes_only_api():
    statements = [Subsection("", 2, [Block("text", 2, "A convertible security.")])]
    report = [Subsection("Review", 3, [Block("text", 3, "A convertibility feature.")])]
    assert flag_convertible([]) == (False, [])
    assert flag_convertible([], statements, report) == (
        True, ["A convertibility feature.", "A convertible security."]
    )


def test_export_puts_directors_before_notes_and_exports_their_figures(tmp_path):
    item = result()
    item.directors_report = [Subsection(
        "Review", 2, [Block("table", 2, label="Turnover", headers=["", "2020"], rows=[["Sales", "5"]])]
    )]
    item.directors_statements = [Subsection("Approval", 3, [Block("text", 3, "Approved as filed.")])]
    summary = export([item], tmp_path, {})
    with (tmp_path / "notes.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [(row["Section"], row["Subsection"], row["Number"]) for row in rows[:3]] == [
        ("Directors' report", "Review", ""),
        ("Directors' statements", "Approval", ""),
        ("=Accounting policies", "", "1"),
    ]
    with (tmp_path / "note_figures.csv").open(encoding="utf-8-sig", newline="") as handle:
        figures = list(csv.DictReader(handle))
    assert figures[0]["Section"] == "Directors' report" and figures[0]["Value"] == "5"
    assert summary["counts"] == {"notes": 4, "note_figures": 5, "filings": 1}


def test_exports_can_be_read_back_and_excel_is_safe(tmp_path):
    summary = export(iter([result()]), tmp_path, {})
    assert summary["counts"] == {"notes": 2, "note_figures": 4, "filings": 1}
    with (tmp_path / "notes.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["CRN"] == "00123456" and rows[0]["Text"] == "A convert-\nible instrument."
    with (tmp_path / "note_figures.csv").open(encoding="utf-8-sig", newline="") as handle:
        figures = list(csv.DictReader(handle))
    assert [row["Value"] for row in figures] == ["1200", "-200", "0", "3"]
    workbook = load_workbook(tmp_path / "notes.xlsx", read_only=False, data_only=False)
    sheet = workbook.active
    assert sheet.freeze_panes == "A2"
    assert sheet["B2"].value == "00123456" and sheet["B2"].number_format == "@"
    assert sheet["E2"].value == "=Accounting policies"
    assert sheet["E2"].data_type == "s"


def test_export_removes_only_xlsx_illegal_characters(tmp_path):
    item = result()
    item.notes[0].blocks[0].text = "raw\x01text"
    summary = export([item], tmp_path, {})
    with (tmp_path / "notes.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert list(csv.DictReader(handle))[0]["Text"] == "raw\x01text"
    sheet = load_workbook(tmp_path / "notes.xlsx").active
    assert sheet["G2"].value == "rawtext"
    assert summary["xlsx_illegal_characters_removed"] == 1


def test_compressed_csv_matches_plain_and_is_repeatable(tmp_path):
    plain_dir = tmp_path / "plain"
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    export([result()], plain_dir, {})
    first = export([result()], first_dir, {"export": {"compress": True}})
    second = export([result()], second_dir, {"export": {"compress": True}})
    for name in ("notes", "note_figures", "filings"):
        compressed_path = first_dir / f"{name}.csv.gz"
        assert first["csv"][name] == str(compressed_path)
        with (plain_dir / f"{name}.csv").open(encoding="utf-8-sig", newline="") as handle:
            plain_rows = list(csv.DictReader(handle))
        with gzip.open(compressed_path, "rt", encoding="utf-8-sig", newline="") as handle:
            assert list(csv.DictReader(handle)) == plain_rows
        assert compressed_path.read_bytes() == (second_dir / f"{name}.csv.gz").read_bytes()


def test_excel_can_be_limited_to_filings(tmp_path):
    summary = export([result()], tmp_path, {"export": {"excel": ["filings"]}})
    assert set(tmp_path.glob("*.xlsx")) == {tmp_path / "filings.xlsx"}
    assert summary["xlsx"] == {"filings": [str(tmp_path / "filings.xlsx")]}


def test_convertible_columns_are_on_filings_not_notes(tmp_path):
    export([result()], tmp_path, {})
    with (tmp_path / "notes.csv").open(encoding="utf-8-sig", newline="") as handle:
        notes = csv.DictReader(handle)
        assert "MentionsConvertible" not in notes.fieldnames
        assert "ConvertibleSentence" not in notes.fieldnames
    with (tmp_path / "filings.csv").open(encoding="utf-8-sig", newline="") as handle:
        filing = next(csv.DictReader(handle))
    assert filing["MentionsConvertible"] == "True"
    assert filing["ConvertibleSentence"] == "\n".join(flag_convertible(result().notes)[1])


def test_scorer_is_perfect_against_self_and_lower_for_seeded_error(tmp_path):
    (tmp_path / "07_truth.json").write_text(json.dumps(truth()))
    perfect = score([result()], tmp_path)
    for metric in ("notes_recall", "notes_precision", "subsections_recall", "subsections_precision",
                   "figures_recall", "figures_precision", "text_similarity"):
        assert perfect[metric] == 100
    assert perfect["wrong_but_ok"] == 0 and not perfect["misses"]
    broken = score([result(notes=[])], tmp_path)
    assert broken["notes_recall"] < 100 and broken["figures_recall"] < 100
    assert broken["wrong_but_ok"] == 1 and broken["misses"]
    assert "2009-2014" in broken["report"] and "other_years" in broken["report"]


def test_scorer_ignores_unfinished_blank_truth(tmp_path):
    (tmp_path / "blank.json").write_text(json.dumps({"file_name": "blank.pdf", "notes": []}))
    assert score([], tmp_path)["filings"] == 0


def test_scorer_requires_amount_and_fuzzy_matches_ocr(tmp_path):
    expected = truth()
    (tmp_path / "truth.json").write_text(json.dumps(expected))
    actual = result()
    actual.notes[0].title = "Accounting polic1es"
    actual.notes[0].subsections[0].heading = "1.1 Basis"
    table = actual.notes[0].subsections[0].blocks[1]
    table.headers[1] = "202O £"
    table.rows[0][0] = "Convertib1e loan"
    table.rows[0][1] = "9,999"
    scored = score([actual], tmp_path)
    assert scored["notes_recall"] == 100
    assert scored["subsections_recall"] == 100
    assert scored["figure_amounts_recall"] == 75
    assert scored["figures_recall"] == 75


def test_scorer_amount_values_and_absent_cells(tmp_path):
    expected = truth()
    expected["notes"][0]["subsections"][0]["tables"][0]["rows"] = [["Debt", "(1,200)", ""]]
    (tmp_path / "truth.json").write_text(json.dumps(expected))
    actual = result()
    table = actual.notes[0].subsections[0].blocks[1]
    table.rows = [["Debt", "-1200", "-"]]
    scored = score([actual], tmp_path)
    assert scored["figures_recall"] == 100
    assert scored["figures_precision"] == 50


def test_missing_result_is_listed(tmp_path):
    (tmp_path / "truth.json").write_text(json.dumps(truth()))
    scored = score([], tmp_path)
    assert scored["notes_recall"] == 0
    assert any("no result" in miss for miss in scored["misses"])


def test_export_shows_labels_and_a_row_per_missing_note(tmp_path):
    item = result()
    item.notes[0].label, item.notes[0].reasons = "check", ["does not add up: total"]
    item.missing_notes = ["7"]
    export([item], tmp_path, {})
    with (tmp_path / "notes.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["Label"] == "check" and rows[0]["Reasons"] == "does not add up: total"
    assert (rows[-1]["Number"], rows[-1]["Label"], rows[-1]["Text"]) == ("7", "missing", "")
    with (tmp_path / "filings.csv").open(encoding="utf-8-sig", newline="") as handle:
        filing = next(csv.DictReader(handle))
    assert filing["NotesCheck"] == "1" and filing["MissingNotes"] == "7"
