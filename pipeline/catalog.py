"""The filing catalog: one SQLite table of filings and their OCR state. Any source fills it; every step reads it."""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import fields
from pathlib import Path

from .model import FilingMeta


META_COLUMNS = tuple(field.name for field in fields(FilingMeta))


def _db_path(cfg: dict) -> Path:
    return Path(cfg["paths"]["data_dir"]) / "index.sqlite"


def connect(cfg: dict) -> sqlite3.Connection:
    con = sqlite3.connect(_db_path(cfg))
    con.row_factory = sqlite3.Row
    return con


def ensure_schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS filings (
            filing_id TEXT PRIMARY KEY,
            crn TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            year INTEGER,
            period_end TEXT NOT NULL DEFAULT '',
            transaction_id TEXT NOT NULL DEFAULT '',
            account_type TEXT NOT NULL DEFAULT '',
            amended INTEGER NOT NULL DEFAULT 0,
            paper_filed INTEGER,
            barcode TEXT NOT NULL DEFAULT '',
            pdf_pages INTEGER NOT NULL DEFAULT 0,
            preferred INTEGER NOT NULL DEFAULT 1,
            pdf_path TEXT NOT NULL,
            filing_date TEXT NOT NULL DEFAULT '',
            ocr_state TEXT NOT NULL DEFAULT 'pending'
                CHECK (ocr_state IN ('pending', 'done', 'failed')),
            ocr_error TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS filings_crn ON filings(crn);
        CREATE INDEX IF NOT EXISTS filings_state ON filings(ocr_state);
        """
    )


def set_preferred(con: sqlite3.Connection) -> None:
    rows = con.execute(
        "SELECT filing_id, crn, period_end, year, filing_date, amended, transaction_id FROM filings"
    ).fetchall()
    groups: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        key_date = row["period_end"] or (str(row["year"]) if row["year"] is not None else "")
        groups[(row["crn"], key_date)].append(row)
    con.execute("UPDATE filings SET preferred = 0")
    for candidates in groups.values():
        winner = max(
            candidates,
            key=lambda row: (row["filing_date"], row["amended"], row["transaction_id"]),
        )
        con.execute("UPDATE filings SET preferred = 1 WHERE filing_id = ?", (winner["filing_id"],))


def _to_meta(row: sqlite3.Row) -> FilingMeta:
    values = {name: row[name] for name in META_COLUMNS}
    values["amended"] = bool(values["amended"])
    values["preferred"] = bool(values["preferred"])
    if values["paper_filed"] is not None:
        values["paper_filed"] = bool(values["paper_filed"])
    return FilingMeta(**values)


def get_meta(cfg: dict, filing_id: str) -> FilingMeta:
    with closing(connect(cfg)) as con:
        row = con.execute("SELECT * FROM filings WHERE filing_id = ?", (filing_id,)).fetchone()
    if row is None:
        raise KeyError(filing_id)
    return _to_meta(row)


def list_filings(cfg: dict, **filters) -> list[FilingMeta]:
    unknown = set(filters) - set(META_COLUMNS)
    if unknown:
        raise TypeError(f"unknown filters: {sorted(unknown)}")
    where, params = [], []
    for name, value in filters.items():
        if value is None:
            where.append(f"{name} IS NULL")
        else:
            where.append(f"{name} = ?")
            params.append(int(value) if isinstance(value, bool) else value)
    sql = "SELECT * FROM filings"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY filing_id"
    with closing(connect(cfg)) as con:
        rows = con.execute(sql, params).fetchall()
    return [_to_meta(row) for row in rows]
