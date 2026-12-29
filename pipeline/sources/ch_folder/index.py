"""Companies House folder source: PDFs named CRN_year_transaction plus the filing-history CSV, written into the catalog."""
from __future__ import annotations

import csv
from contextlib import closing
from datetime import date
from pathlib import Path

import pymupdf

from ...catalog import connect, ensure_schema, set_preferred


def _year(value: str) -> int | None:
    try:
        return date.fromisoformat(value).year
    except (TypeError, ValueError):
        return None


def _pdf_parts(path: Path) -> tuple[str, int | None, str]:
    parts = path.stem.split("_", 2)
    if len(parts) != 3:
        return path.stem, None, ""
    crn, raw_year, transaction_id = parts
    return crn, int(raw_year) if raw_year.isdigit() else None, transaction_id


def _page_count(path: Path) -> int:
    try:
        with pymupdf.open(path) as doc:
            return doc.page_count
    except Exception:
        return 0


def _metadata(path: Path) -> tuple[dict[str, dict[str, str]], int]:
    by_id: dict[str, dict[str, str]] = {}
    count = 0
    with path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            count += 1
            transaction_id = row.get("transaction_id", "")
            if transaction_id:
                by_id[transaction_id] = row
    return by_id, count


def build_index(cfg: dict) -> dict:
    """Scan PDFs, join metadata, and update the durable SQLite index."""
    pdf_dir = Path(cfg["paths"]["pdf_dir"])
    data_dir = Path(cfg["paths"]["data_dir"])
    data_dir.mkdir(parents=True, exist_ok=True)
    metadata, metadata_count = _metadata(Path(cfg["paths"]["metadata_csv"]))
    pdfs = sorted(p for p in pdf_dir.glob("*.pdf") if not p.name.startswith("."))   # skip macOS "._" files on exFAT drives
    matched: set[str] = set()
    added = 0

    with closing(connect(cfg)) as con, con:
        ensure_schema(con)
        existing = {row[0] for row in con.execute("SELECT filing_id FROM filings")}
        for pdf in pdfs:
            crn, file_year, transaction_id = _pdf_parts(pdf)
            row = metadata.get(transaction_id)
            if row is not None:
                matched.add(transaction_id)
            period_end = (row or {}).get("made_up_date", "").strip()
            year = _year(period_end) or file_year
            description = (row or {}).get("description", "").strip()
            amended = (row or {}).get("type", "") == "AAMD" or "accounts-amended" in description
            pages_text = (row or {}).get("pages", "").strip()
            pdf_pages = int(pages_text) if pages_text.isdigit() else _page_count(pdf)
            values = (
                pdf.stem,
                (row or {}).get("CRN", "").strip() or crn,
                year,
                period_end,
                transaction_id,
                description,
                int(amended),
                int((row or {}).get("paper_filed", "").strip().lower() == "true"),
                (row or {}).get("barcode", "").strip(),
                pdf_pages,
                str(pdf.resolve()),
                (row or {}).get("date", "").strip(),
            )
            con.execute(
                """
                INSERT INTO filings (
                    filing_id, crn, year, period_end, transaction_id, account_type,
                    amended, paper_filed, barcode, pdf_pages, pdf_path, filing_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(filing_id) DO UPDATE SET
                    crn=excluded.crn, year=excluded.year, period_end=excluded.period_end,
                    transaction_id=excluded.transaction_id, account_type=excluded.account_type,
                    amended=excluded.amended, paper_filed=excluded.paper_filed,
                    barcode=excluded.barcode, pdf_pages=excluded.pdf_pages,
                    pdf_path=excluded.pdf_path, filing_date=excluded.filing_date
                """,
                values,
            )
            added += pdf.stem not in existing
        set_preferred(con)
        con.commit()

    return {
        "pdfs": len(pdfs),
        "metadata_rows": metadata_count,
        "matched": len(matched),
        "metadata_without_pdf": metadata_count - len(matched),
        "pdf_without_metadata": len(pdfs) - len(matched),
        "added": added,
    }
