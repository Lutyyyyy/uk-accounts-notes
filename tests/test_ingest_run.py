from __future__ import annotations

import csv
import sqlite3
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import pymupdf

from pipeline.sources.ch_folder.index import build_index
from pipeline.ingest.ocr import load_pages
from pipeline.ingest.run import ocr_all


def test_ocr_all_continues_after_corrupt_and_resumes_after_stop(tmp_path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    good_id = "00112233_2024_good"
    bad_id = "00112233_2023_bad"
    zero_id = "00112233_2022_zero"
    encrypted_id = "00112233_2021_encrypted"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "GOOD LIMITED")
    doc.save(pdf_dir / f"{good_id}.pdf")
    doc.close()
    (pdf_dir / f"{bad_id}.pdf").write_bytes(b"bad")
    zero = pdf_dir / f"{zero_id}.pdf"
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n",
    ]
    raw = b"%PDF-1.4\n"
    offsets = []
    for item in objects:
        offsets.append(len(raw))
        raw += item
    xref = len(raw)
    raw += (f"xref\n0 3\n0000000000 65535 f \n{offsets[0]:010d} 00000 n \n"
            f"{offsets[1]:010d} 00000 n \ntrailer\n<< /Size 3 /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    zero.write_bytes(raw)
    encrypted = pymupdf.open()
    encrypted.new_page()
    encrypted.save(pdf_dir / f"{encrypted_id}.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256,
                   owner_pw="owner", user_pw="secret")
    encrypted.close()
    metadata = tmp_path / "meta.csv"
    with metadata.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "CRN", "transaction_id", "barcode", "pages", "date", "type",
            "paper_filed", "description", "made_up_date",
        ])
        writer.writeheader()
        writer.writerows([
            {"CRN": "00112233", "transaction_id": "good", "pages": "1", "date": "2025-01-01",
             "type": "AA", "description": "accounts-full", "made_up_date": "2024-12-31"},
            {"CRN": "00112233", "transaction_id": "bad", "pages": "1", "date": "2024-01-01",
             "type": "AA", "description": "accounts-full", "made_up_date": "2023-12-31"},
            {"CRN": "00112233", "transaction_id": "zero", "pages": "0", "date": "2023-01-01",
             "type": "AA", "description": "accounts-full", "made_up_date": "2022-12-31"},
            {"CRN": "00112233", "transaction_id": "encrypted", "pages": "1", "date": "2022-01-01",
             "type": "AA", "description": "accounts-full", "made_up_date": "2021-12-31"},
        ])
    cfg = {
        "paths": {"pdf_dir": pdf_dir, "metadata_csv": metadata, "data_dir": tmp_path / "data"},
        "ocr": {"dpi": 300, "psm": 4, "lang": "eng", "workers": 1, "page_timeout_seconds": 30},
    }
    build_index(cfg)
    first = ocr_all(cfg, filing_ids=[good_id])
    assert first["done"] == 1
    result = ocr_all(cfg)
    assert result["done"] == 0
    assert result["failed"] == 3
    assert load_pages(cfg, good_id).filing_id == good_id
    assert ocr_all(cfg)["selected"] == 3
    with sqlite3.connect(cfg["paths"]["data_dir"] / "index.sqlite") as con:
        states = dict(con.execute("SELECT filing_id, ocr_state FROM filings"))
    assert states[good_id] == "done"
    assert states[bad_id] == "failed"
    assert states[zero_id] == "failed"
    assert states[encrypted_id] == "failed"


def test_large_id_list_missing_output_and_broken_pool_retry(tmp_path, monkeypatch):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    ids = ["00112233_2024_first", "00445566_2024_second"]
    for filing_id in ids:
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 72), "GOOD LIMITED")
        doc.save(pdf_dir / f"{filing_id}.pdf")
        doc.close()
    metadata = tmp_path / "meta.csv"
    with metadata.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "CRN", "transaction_id", "barcode", "pages", "date", "type",
            "paper_filed", "description", "made_up_date",
        ])
        writer.writeheader()
        for filing_id in ids:
            crn, _year, transaction = filing_id.split("_", 2)
            writer.writerow({"CRN": crn, "transaction_id": transaction, "pages": "1",
                             "date": "2025-01-01", "type": "AA",
                             "description": "accounts-full", "made_up_date": "2024-12-31"})
    cfg = {
        "paths": {"pdf_dir": pdf_dir, "metadata_csv": metadata, "data_dir": tmp_path / "data"},
        "ocr": {"dpi": 300, "psm": 4, "lang": "eng", "workers": 1,
                "page_timeout_seconds": 30, "rotation_retry_min_words": 15,
                "rotation_retry_min_mean_conf": 60},
    }
    build_index(cfg)
    assert ocr_all(cfg, filing_ids=ids)["done"] == 2
    huge_ids = [f"missing-{i}" for i in range(100_000)] + ids
    assert ocr_all(cfg, filing_ids=huge_ids)["selected"] == 0

    for filing_id in ids:
        crn = filing_id.split("_", 1)[0]
        (Path(cfg["paths"]["data_dir"]) / "pages" / crn[:2] / f"{filing_id}.json.gz").unlink()

    class Pool:
        generations = 0

        def __init__(self, max_workers):
            self.generation = Pool.generations
            Pool.generations += 1

        def submit(self, function, *args):
            future = Future()
            if self.generation == 0:
                future.set_exception(BrokenProcessPool("killed"))
            else:
                try:
                    future.set_result(function(*args))
                except Exception as exc:
                    future.set_exception(exc)
            return future

        def shutdown(self, wait=True, cancel_futures=False):
            pass

    monkeypatch.setattr("pipeline.ingest.run.concurrent.futures.ProcessPoolExecutor", Pool)
    result = ocr_all(cfg, filing_ids=ids)
    assert result["done"] == 2
    assert result["failed"] == 0
    assert Pool.generations == 2
    with sqlite3.connect(cfg["paths"]["data_dir"] / "index.sqlite") as con:
        assert dict(con.execute("SELECT filing_id, ocr_state FROM filings")) == {
            filing_id: "done" for filing_id in ids
        }
