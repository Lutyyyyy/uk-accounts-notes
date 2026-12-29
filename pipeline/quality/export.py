"""Streaming CSV and Excel exports for filing results."""
from __future__ import annotations

import csv
import gzip
import io
import re
from pathlib import Path
from typing import Iterable, Iterator

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

from ..model import Block, FilingResult, HelperMark, render_blocks
from ..profiles import load_profile
from .figures import damaged


_EXCEL_MAX_ROWS = 1_048_576
_EXCEL_MAX_CELL = 32_767
_XLSX_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

NOTE_FIELDS = ["Name", "CRN", "Year", "Number", "Section", "Subsection", "Text", "PeriodEnd",
               "FilingID", "Page", "Source", "Label", "Reasons", "Preferred", "DirectorTransactions", "Helper"]
FIGURE_FIELDS = ["Name", "CRN", "Year", "Number", "Section", "Subsection", "TableLabel", "LineItem",
                 "Column", "ColumnYear", "Amount", "Value", "Unit", "Currency", "NoteLabel", "FilingID", "Page",
                 "HelperDid", "HelperSuggests"]
FILING_FIELDS = ["FilingID", "Name", "CRN", "Year", "PeriodEnd", "Source", "Status", "NotesGood", "NotesLikely", "NotesCheck", "MissingNotes", "DirectorTransactionNotes", "Preferred", "SplitBy",
                 "IssueCodes", "IssueDetails", "MentionsConvertible", "ConvertibleSentence", "Helper"]


def _number(value: str):
    text = value.strip().replace(",", "").replace("£", "").replace("$", "").replace("€", "")
    if text.endswith("%"):
        text = text[:-1].strip()
    if text in {"-", "–", "—"}:
        return 0
    negative = len(text) > 2 and text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", text):
        return None
    result = float(text)
    if result.is_integer():
        result = int(result)
    return -result if negative else result


def _currency(block: Block) -> str:
    printed = " ".join([block.unit, *block.headers])
    if "£" in printed:
        return "GBP"
    if "€" in printed:
        return "EUR"
    if "$" in printed:
        return "USD"
    return ""


def _helper_text(marks: list[HelperMark]) -> str:
    """What the helper model changed, confirmed or suggests, one piece per mark."""
    def where(mark: HelperMark) -> str:
        place = " / ".join(part for part in (mark.row, mark.column) if part)
        return f" [{place}]" if place and mark.what.startswith("figure") else ""

    return "; ".join(f"{mark.kind}: {mark.what}{where(mark)}" + (f" ({mark.ours or 'empty'} -> {mark.helper})" if mark.kind != "confirmed" and mark.helper else "")
                     for mark in marks)


def _helper_cells(marks: list[HelperMark], row: str, column: str, amount: str) -> dict:
    """The marks about one figure: what was done to it, and another reading that nothing confirms."""
    own = [mark for mark in marks if mark.row == row and mark.column == column and mark.what.startswith("figure")]
    did = [f"changed from {mark.ours or 'empty'}" if mark.kind == "changed" else "confirmed" for mark in own
           if mark.kind == "changed" and mark.helper == amount or mark.kind == "confirmed" and mark.ours == amount]
    return {"HelperDid": "; ".join(did), "HelperSuggests": "; ".join(mark.helper for mark in own if mark.kind == "suggested" and mark.ours == amount)}


def _figures(
    result: FilingResult, number: str, section: str, subsection: str, blocks: list[Block], label: str = "",
    helper: list[HelperMark] = [],
) -> Iterator[dict]:
    for block in blocks:
        if block.type != "table":
            continue
        width = max(len(block.headers), max((len(row) for row in block.rows), default=0))
        for row in block.rows:
            line_item = row[0] if row else ""
            for column_index in range(1, width):
                amount = row[column_index] if column_index < len(row) else ""
                value = _number(amount)
                column = block.headers[column_index] if column_index < len(block.headers) else ""
                if value is None:
                    if not damaged(amount) or not re.search(r"\b(?:19|20)\d{2}\b|[£$€]", column):
                        continue
                    value = ""       # an amount that could not be read for certain is kept as printed, never dropped
                year = re.search(r"\b(?:19|20)\d{2}\b", column)
                yield {
                    "Name": result.meta.company, "CRN": result.meta.crn, "Year": result.meta.year,
                    "Number": number, "Section": section, "Subsection": subsection,
                    "TableLabel": block.label, "LineItem": line_item, "Column": column,
                    "ColumnYear": year.group() if year else "", "Amount": amount, "Value": value,
                    "Unit": block.unit, "Currency": _currency(block), "NoteLabel": label, "FilingID": result.meta.filing_id,
                    "Page": block.page, **_helper_cells(helper, line_item, column, amount),
                }


def _excel_safe(value):
    if isinstance(value, str):
        return _XLSX_ILLEGAL.sub("", value[:_EXCEL_MAX_CELL])
    return value


class _ExcelStream:
    def __init__(self, out_dir: Path, stem: str, fields: list[str]):
        self.out_dir, self.stem, self.fields = out_dir, stem, fields
        self.part = 0
        self.rows_in_part = 0
        self.paths: list[Path] = []
        self.truncated = 0
        self.illegal_removed = 0
        self.workbook = None
        self.sheet = None
        self._start()

    def _start(self):
        self.part += 1
        self.workbook = Workbook(write_only=True)
        self.sheet = self.workbook.create_sheet("data")
        self.sheet.freeze_panes = "A2"
        self.sheet.append(self.fields)
        self.rows_in_part = 1

    def _close_part(self):
        path = self.out_dir / (f"{self.stem}.xlsx" if self.part == 1 else f"{self.stem}_{self.part:03d}.xlsx")
        self.workbook.save(path)
        self.paths.append(path)

    def append(self, row: dict):
        if self.rows_in_part >= _EXCEL_MAX_ROWS:
            self._close_part()
            if self.part == 1:
                numbered = self.out_dir / f"{self.stem}_001.xlsx"
                self.paths[0].replace(numbered)
                self.paths[0] = numbered
            self._start()
        cells = []
        for field in self.fields:
            raw = row.get(field, "")
            if isinstance(raw, str) and len(raw) > _EXCEL_MAX_CELL:
                self.truncated += 1
            if isinstance(raw, str):
                self.illegal_removed += len(_XLSX_ILLEGAL.findall(raw[:_EXCEL_MAX_CELL]))
            cell = WriteOnlyCell(self.sheet, value=_excel_safe(raw))
            if isinstance(raw, str):
                cell.data_type = "s"
            if field == "CRN":
                cell.number_format = "@"
            cells.append(cell)
        self.sheet.append(cells)
        self.rows_in_part += 1

    def close(self) -> list[Path]:
        self._close_part()
        return self.paths


def export(results: Iterable[FilingResult], out_dir: str | Path, cfg: dict, total: int = 0) -> dict:
    """Stream raw text to CSV and XLSX.

    CSV is exactly as filed; opening it in Excel may interpret cells beginning with ``=`` as formulas.
    XLSX cells are explicitly strings, with only illegal XML characters and overlong tails removed.
    """
    try:
        from board import finish as board_finish, report as board_report
    except (ImportError, OSError):
        board_report = lambda *args, **kwargs: None
        board_finish = lambda *args, **kwargs: None
    profile = load_profile(cfg)
    export_cfg = cfg.get("export", {})
    compress = export_cfg.get("compress", False)
    excel_names = export_cfg.get("excel", ["notes", "note_figures", "filings"])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    definitions = {"notes": NOTE_FIELDS, "note_figures": FIGURE_FIELDS, "filings": FILING_FIELDS}
    csv_files = {}
    writers = {}
    excel = {
        name: _ExcelStream(out, name, fields)
        for name, fields in definitions.items()
        if name in excel_names
    }
    counts = {name: 0 for name in definitions}
    total_filings = total or (len(results) if hasattr(results, "__len__") else 0)
    filing_count = 0
    board_report("export", 0, total_filings, label="Export")
    try:
        for name, fields in definitions.items():
            path = out / (f"{name}.csv.gz" if compress else f"{name}.csv")
            if compress:
                handle = io.TextIOWrapper(
                    gzip.GzipFile(filename=path, mode="wb", mtime=0),
                    encoding="utf-8-sig", newline="",
                )
            else:
                handle = path.open("w", encoding="utf-8-sig", newline="")
            csv_files[name] = handle
            writers[name] = csv.DictWriter(handle, fieldnames=fields)
            writers[name].writeheader()
        for result in results:
            filing_count += 1
            mentions, sentences = profile.flag_topics(
                result.notes, result.directors_statements, result.directors_report
            )
            result.mentions_convertible = mentions
            result.convertible_sentences = sentences
            filing_row = {
                "FilingID": result.meta.filing_id, "Name": result.meta.company, "CRN": result.meta.crn,
                "Year": result.meta.year, "PeriodEnd": result.meta.period_end, "Source": result.source,
                "Status": result.status, "NotesGood": sum(note.label == "good" for note in result.notes),
                "NotesLikely": sum(note.label == "likely" for note in result.notes),
                "NotesCheck": sum(note.label == "check" for note in result.notes),
                "MissingNotes": ";".join(result.missing_notes),
                "DirectorTransactionNotes": profile.director_notes(result.notes), "Preferred": result.meta.preferred, "SplitBy": result.split_by,
                "IssueCodes": ";".join(issue.code for issue in result.issues),
                "IssueDetails": "; ".join(issue.detail for issue in result.issues),
                "MentionsConvertible": mentions, "ConvertibleSentence": "\n".join(sentences),
                "Helper": _helper_text(result.helper),
            }
            writers["filings"].writerow(filing_row)
            if "filings" in excel:
                excel["filings"].append(filing_row)
            counts["filings"] += 1
            director_groups = (
                ("Directors' report", result.directors_report),
                ("Directors' statements", result.directors_statements),
            )
            for section_name, director_sections in director_groups:
                for section in director_sections:
                    text = render_blocks(section.blocks)
                    note_row = {
                        "Name": result.meta.company, "CRN": result.meta.crn, "Year": result.meta.year,
                        "Number": "", "Section": section_name, "Subsection": section.heading, "Text": text,
                        "PeriodEnd": result.meta.period_end, "FilingID": result.meta.filing_id, "Page": section.page,
                        "Source": result.source, "Preferred": result.meta.preferred,
                        "DirectorTransactions": profile.directors_transactions(text, section.heading),
                    }
                    writers["notes"].writerow(note_row)
                    if "notes" in excel:
                        excel["notes"].append(note_row)
                    counts["notes"] += 1
                    for figure_row in _figures(result, "", section_name, section.heading, section.blocks):
                        writers["note_figures"].writerow(figure_row)
                        if "note_figures" in excel:
                            excel["note_figures"].append(figure_row)
                        counts["note_figures"] += 1
            for note in result.notes:
                sections = [("", note.page, note.blocks)]
                sections.extend((section.heading, section.page, section.blocks) for section in note.subsections)
                for subsection, page, blocks in sections:
                    text = render_blocks(blocks)
                    if text or (subsection if subsection else note.title):
                        note_row = {
                            "Name": result.meta.company, "CRN": result.meta.crn, "Year": result.meta.year,
                            "Number": note.number, "Section": note.title, "Subsection": subsection, "Text": text,
                            "PeriodEnd": result.meta.period_end, "FilingID": result.meta.filing_id, "Page": page,
                            "Source": result.source, "Label": note.label, "Reasons": "; ".join(note.reasons),
                            "DirectorTransactions": profile.directors_transactions(text, note.title, subsection),
                            "Preferred": result.meta.preferred, "Helper": _helper_text(note.helper),
                        }
                        writers["notes"].writerow(note_row)
                        if "notes" in excel:
                            excel["notes"].append(note_row)
                        counts["notes"] += 1
                    for figure_row in _figures(result, note.number, note.title, subsection, blocks, note.label, note.helper):
                        writers["note_figures"].writerow(figure_row)
                        if "note_figures" in excel:
                            excel["note_figures"].append(figure_row)
                        counts["note_figures"] += 1
            for number in result.missing_notes:
                note_row = {
                    "Name": result.meta.company, "CRN": result.meta.crn, "Year": result.meta.year, "Number": number,
                    "PeriodEnd": result.meta.period_end, "FilingID": result.meta.filing_id, "Source": result.source,
                    "Label": "missing", "Reasons": "must exist but was not found", "Preferred": result.meta.preferred,
                }
                writers["notes"].writerow(note_row)
                if "notes" in excel:
                    excel["notes"].append(note_row)
                counts["notes"] += 1
            board_report("export", filing_count, total_filings, label="Export")
    except BaseException:
        board_finish("export", "failed")
        raise
    finally:
        for handle in csv_files.values():
            handle.close()
    xlsx_paths = {name: [str(path) for path in stream.close()] for name, stream in excel.items()}
    csv_suffix = ".csv.gz" if compress else ".csv"
    board_report("export", filing_count, total_filings or filing_count, label="Export")
    board_finish("export")
    return {"counts": counts, "csv": {name: str(out / f"{name}{csv_suffix}") for name in definitions},
            "xlsx": xlsx_paths, "xlsx_cells_truncated": sum(stream.truncated for stream in excel.values()),
            "xlsx_illegal_characters_removed": sum(stream.illegal_removed for stream in excel.values())}
