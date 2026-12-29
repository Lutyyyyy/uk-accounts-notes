"""Counts of an export for the info sheet and the README."""
from __future__ import annotations

import sqlite3
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from .common import LABELS, TABLES, Release


def _numbers(text: str) -> int:
    return len([part for part in text.replace(";", ",").split(",") if part.strip()])


def count(config: str, table: str) -> dict:
    release, seen = Release(config), Counter()
    companies, years = set(), set()
    for row in release.rows(table):
        seen["rows"] += 1
        if table == "filings":
            companies.add(row["CRN"])
            if row["Year"]:
                years.add(int(row["Year"]))
            for label in LABELS:
                seen[label] += int(row[f"Notes{label.capitalize()}"] or 0)
            seen["missing"] += _numbers(row["MissingNotes"])
            seen["filings_missing"] += bool(row["MissingNotes"])
            seen["preferred"] += row["Preferred"] == "True"
            seen[row["Status"]] += 1
        elif table == "note_figures":
            seen["column_year"] += bool(row["ColumnYear"])
            seen["value_empty"] += not row["Value"]
    if table == "filings":
        seen.update(companies=len(companies))
        return dict(seen) | {"first_year": min(years), "last_year": max(years)}
    return dict(seen)


def facts(release: Release) -> dict:
    with ProcessPoolExecutor(3) as pool:
        tables = dict(zip(TABLES, pool.map(count, [release.config] * 3, TABLES)))
    index = release.data / "index.sqlite"
    with sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True) as db:
        pages = db.execute("SELECT sum(pdf_pages) FROM filings").fetchone()[0]
    result = {"tables": tables, "pages": pages, "notes": sum(tables["filings"].get(label, 0) for label in LABELS)}
    release.write("facts.json", result)
    return result
