"""The three tables as Stata files (version 118: Stata 14 or newer), and a comparison of every cell with the CSV files.
Needs pandas and pyreadstat (requirements-release.txt)."""
from __future__ import annotations

import csv
import datetime
import gzip
import itertools
from concurrent.futures import ProcessPoolExecutor

from .common import TABLES, Release

VARIABLES = {
    "FilingID": "Filing (key: links the three files)", "Name": "Company name", "CRN": "Company number (text, keeps leading zeros)",
    "Year": "Year of the accounts", "PeriodEnd": "End of the accounting period", "Source": "Where the text came from",
    "Status": "ok / needs_review / no_notes", "NotesGood": "Number of notes labelled good", "NotesLikely": "Number of notes labelled likely",
    "NotesCheck": "Number of notes labelled check", "MissingNotes": "Numbers of notes that must exist but were not found",
    "DirectorTransactionNotes": "Notes about transactions with directors", "Preferred": "1 = the filing to use for this company and period",
    "SplitBy": "How the notes were separated", "IssueCodes": "Codes of the doubts found", "IssueDetails": "Doubts found, in words",
    "MentionsConvertible": "1 = the notes mention convertible", "ConvertibleSentence": "Sentences that mention convertible",
    "Number": "Note number as printed", "Section": "Note heading", "Subsection": "Subheading inside the note",
    "Text": "Full text, tables included", "Page": "Page of the PDF", "Label": "good / likely / check / missing; empty = not a note",
    "Reasons": "Reasons for the label", "DirectorTransactions": "Marks transactions with directors", "TableLabel": "Text above the table",
    "LineItem": "Row name", "Column": "Column name", "ColumnYear": "Year of the column", "Amount": "Figure as printed",
    "Value": "Figure as a number", "Unit": "Unit as printed", "Currency": "GBP / EUR / USD",
    "Helper": "What the Haiku helper confirmed, changed or suggested; empty = nothing",
    "HelperDid": "What the helper did to this figure; empty = nothing",
    "HelperSuggests": "Reading the helper suggested but that was not used", "NoteLabel": "Label of the note: good / likely / check",
}
WHOLE = ("Year", "NotesGood", "NotesLikely", "NotesCheck", "Page", "ColumnYear")
YES_NO = ("Preferred", "MentionsConvertible")
PART = 400_000


def convert(config: str, table: str) -> str:
    import numpy as np
    import pandas as pd
    release = Release(config)
    data = pd.read_csv(release.exports / f"{table}.csv.gz", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    empty = [c for c in data if c.startswith("Helper") and (data[c] == "").all()]      # a version without the helper
    data = data.drop(columns=empty)
    for column in data:
        if column in WHOLE:
            numbers = pd.to_numeric(data[column].replace("", np.nan))
            if numbers.max() >= 32000:
                raise ValueError(f"{table}.{column}: {numbers.max()} is too large")
            data[column] = numbers.astype("float32") if numbers.isna().any() else numbers.astype("int16")
        elif column == "Value":
            data[column] = pd.to_numeric(data[column].replace("", np.nan)).astype("float64")
        elif column in YES_NO:
            if not data[column].isin(["True", "False"]).all():
                raise ValueError(f"{table}.{column}: not only True and False")
            data[column] = (data[column] == "True").astype("int8")
        elif column == "PeriodEnd":
            data[column] = pd.to_datetime(data[column].replace("", None), format="%Y-%m-%d")
    long = [c for c in data if c != "PeriodEnd" and not pd.api.types.is_numeric_dtype(data[c]) and data[c].str.len().max() > 50]
    if table == "filings" and "Name" in long and data["Name"].str.encode("utf-8").str.len().max() <= 2045:
        long.remove("Name")
    release.path("stata").mkdir(exist_ok=True)
    data.to_stata(release.path("stata") / f"{table}.dta", version=118, write_index=False, convert_strl=long,
                  convert_dates={"PeriodEnd": "td"} if "PeriodEnd" in data else None,
                  variable_labels={c: VARIABLES.get(c, c) for c in data}, data_label=release.settings.get("stata_label", release.name)[:80])
    return f"{table}: {len(data)} rows" + (f", empty columns left out: {', '.join(empty)}" if empty else "")


def compare(config: str, table: str, first: int, last: int) -> tuple[int, dict]:
    import pyreadstat
    release = Release(config)
    frame, _ = pyreadstat.read_dta(str(release.out / "stata" / f"{table}.dta"), row_offset=first, row_limit=last - first)
    names, wrong, rows = list(frame.columns), {}, 0
    with gzip.open(release.exports / f"{table}.csv.gz", "rt", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        places = [header.index(name) for name in names]
        dropped = [i for i, name in enumerate(header) if name not in names]
        for source, cells in zip(itertools.islice(reader, first, last), frame.itertuples(index=False, name=None)):
            rows += 1
            if any(source[i] for i in dropped):
                wrong["a column left out has content"] = wrong.get("a column left out has content", 0) + 1
            for name, place, cell in zip(names, places, cells):
                if not same(source[place], cell):
                    wrong[name] = wrong.get(name, 0) + 1
    return rows, wrong


def same(text: str, cell) -> bool:
    if isinstance(cell, str):
        return text == cell
    if cell is None or cell != cell:
        return text == ""
    if isinstance(cell, (datetime.date, datetime.datetime)):
        return text == cell.strftime("%Y-%m-%d")
    if text in ("True", "False"):
        return (text == "True") == bool(cell)
    return text != "" and float(text) == float(cell)


def stata(release: Release) -> None:
    facts = release.read("facts.json")
    with ProcessPoolExecutor(2) as pool:            # each table needs a few GB
        for line in pool.map(convert, [release.config] * 3, ("notes", "note_figures", "filings")):
            print(line, flush=True)
    parts = [(table, first, min(first + PART, facts["tables"][table]["rows"]))
             for table in TABLES for first in range(0, facts["tables"][table]["rows"], PART)]
    checked, wrong = dict.fromkeys(TABLES, 0), {}
    with ProcessPoolExecutor(5) as pool:
        for (table, *_), (rows, found) in zip(parts, pool.map(compare, [release.config] * len(parts), *zip(*parts))):
            checked[table] += rows
            for name, number in found.items():
                wrong[f"{table}.{name}"] = wrong.get(f"{table}.{name}", 0) + number
    if wrong or any(checked[t] != facts["tables"][t]["rows"] for t in TABLES):
        raise SystemExit(f"Stata files differ from the CSV files: {wrong or checked}")
    print("every cell equal to the CSV files:", checked)
