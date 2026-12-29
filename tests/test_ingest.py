from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pymupdf
import pytest

from pipeline.sources.ch_folder.company import find_company
from pipeline.catalog import get_meta, list_filings
from pipeline.sources.ch_folder.index import build_index
from pipeline.ingest.ocr import _mean_conf, _ocr_page, load_pages, ocr_pdf, parse_tsv
from pipeline.ingest.run import ocr_all
from pipeline.ingest.vision import available
from pipeline.model import Document, Line, Page, Word


def _cfg(tmp_path: Path) -> dict:
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    return {
        "paths": {
            "pdf_dir": pdf_dir,
            "metadata_csv": tmp_path / "metadata.csv",
            "data_dir": tmp_path / "data",
        },
        "ocr": {
            "dpi": 300,
            "psm": 4,
            "lang": "eng",
            "workers": 1,
            "page_timeout_seconds": 30,
        },
    }


def _pdf(path: Path, text: str = "", rotation: int = 0) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=300)
    if text:
        page.insert_text((25, 50), text, fontsize=14)
    if rotation:
        page.set_rotation(rotation)
    doc.save(path)
    doc.close()


def _metadata(path: Path, rows: list[dict]) -> None:
    fields = [
        "CRN", "transaction_id", "barcode", "pages", "date", "type",
        "paper_filed", "description", "made_up_date",
    ]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_index_rerun_preserves_state_and_selects_preferred(tmp_path):
    cfg = _cfg(tmp_path)
    original = "T_orig"
    amended = "T_amended"
    for transaction in (original, amended):
        _pdf(cfg["paths"]["pdf_dir"] / f"00123456_2023_{transaction}.pdf")
    _metadata(cfg["paths"]["metadata_csv"], [
        {"CRN": "00123456", "transaction_id": original, "barcode": "X1", "pages": "1",
         "date": "2024-01-01", "type": "AA", "paper_filed": "", "description": "accounts-full",
         "made_up_date": "2023-12-31"},
        {"CRN": "00123456", "transaction_id": amended, "barcode": "A1", "pages": "1",
         "date": "2024-01-01", "type": "AAMD", "paper_filed": "True",
         "description": "accounts-amended-with-accounts-type-full", "made_up_date": "2023-12-31"},
        {"CRN": "99999999", "transaction_id": "missing", "barcode": "", "pages": "1",
         "date": "2024-01-01", "type": "AA", "paper_filed": "", "description": "accounts-full",
         "made_up_date": "2023-12-31"},
    ])
    counts = build_index(cfg)
    assert counts["metadata_without_pdf"] == 1
    assert get_meta(cfg, f"00123456_2023_{amended}").preferred
    assert not get_meta(cfg, f"00123456_2023_{original}").preferred
    assert get_meta(cfg, f"00123456_2023_{amended}").paper_filed is True
    with sqlite3.connect(cfg["paths"]["data_dir"] / "index.sqlite") as con:
        con.execute("UPDATE filings SET ocr_state='done' WHERE transaction_id=?", (amended,))
        con.commit()
    assert build_index(cfg)["added"] == 0
    with sqlite3.connect(cfg["paths"]["data_dir"] / "index.sqlite") as con:
        assert con.execute("SELECT ocr_state FROM filings WHERE transaction_id=?", (amended,)).fetchone()[0] == "done"
    assert len(list_filings(cfg, crn="00123456")) == 2


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_ocr_blank_and_rotated_pages(tmp_path, rotation):
    cfg = _cfg(tmp_path)
    path = tmp_path / f"rotated_{rotation}.pdf"
    _pdf(path, "ROTATION TEST", rotation)
    doc = ocr_pdf(path, cfg)
    assert len(doc.pages) == 1
    assert "ROTATION" in " ".join(line.text for line in doc.pages[0].lines).upper()
    blank = tmp_path / "blank.pdf"
    _pdf(blank)
    assert ocr_pdf(blank, cfg).pages[0].lines == []


def test_corrupt_pdf_raises(tmp_path):
    cfg = _cfg(tmp_path)
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf")
    with pytest.raises(Exception):
        ocr_pdf(path, cfg)


def test_parse_tsv_keeps_low_confidence_noise():
    tsv = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    tsv += "5\t1\t1\t1\t1\t1\t2\t3\t4\t5\t2.1\tx\n"
    assert parse_tsv(tsv)[0][0].text == "x"
    assert parse_tsv(tsv)[0][0].conf == 2.1


def test_company_name_can_span_two_lines():
    def line(text, y):
        words = [Word(word, x * 20, y, x * 20 + 15, y + 10, 98) for x, word in enumerate(text.split())]
        return Line(words)

    doc = Document("filing", "pdf", [Page(1, 200, 300, [
        line("ACME TRADING", 10), line("LIMITED", 25),
        line("Company registration number 00112233", 50),
    ])])
    assert find_company([doc]) == ("ACME TRADING LIMITED", 0.5)


def test_company_uses_crn_and_repeated_headers_not_accountant():
    def line(text, y):
        return Line([Word(word, x * 20, y, x * 20 + 15, y + 10, 98)
                     for x, word in enumerate(text.split())])

    doc = Document("11323235_2022_transaction", "pdf", [
        Page(1, 200, 300, [line("Registered number: 11323235", 10),
                            line("TAPTAP GIVING LTD", 25),
                            line("Max Accountants Ltd", 40)]),
        Page(2, 200, 300, [line("TapTap Giving Ltd", 10)]),
        Page(3, 200, 300, [line("TapTap Giving Ltd", 10)]),
    ])
    assert find_company([doc]) == ("TAPTAP GIVING LTD", 1.0)

    accountant = Document("12345678_2022_transaction", "pdf", [
        Page(1, 200, 300, [line("Company number 12345678", 10),
                            line("GOOD ACCOUNTANTS LTD", 25)]),
        Page(2, 200, 300, [line("Good Accountants Ltd", 10)]),
    ])
    assert find_company([accountant]) == ("GOOD ACCOUNTANTS LTD", 1.0)


def test_low_confidence_page_retries_rotation_but_normal_page_does_not(tmp_path, monkeypatch):
    path = tmp_path / "page.pdf"
    _pdf(path, "test")
    calls = []

    def recognize(pix, _settings, psm=None):
        if psm is not None:
            return "", []
        calls.append((pix.width, pix.height))
        confidence = 90 if pix.width > pix.height else 20
        chunks = [[Word(f"word{i}", 0, i, 10, i + 1, confidence)] for i in range(16)]
        return "", chunks

    monkeypatch.setattr("pipeline.ingest.ocr._recognize", recognize)
    settings = {"dpi": 72, "rotation_retry_min_words": 15,
                "rotation_retry_min_mean_conf": 60}
    with pymupdf.open(path) as pdf:
        _width, _height, chunks, rotation = _ocr_page(pdf[0], settings)
    assert len(calls) == 4 and rotation in (90, 180, 270)
    assert _mean_conf(chunks)[0] == 90

    calls.clear()

    def good_recognize(pix, _settings, psm=None):
        if psm is not None:
            return "", []
        calls.append((pix.width, pix.height))
        return "", [[Word(f"word{i}", 0, i, 10, i + 1, 90)] for i in range(16)]

    monkeypatch.setattr("pipeline.ingest.ocr._recognize", good_recognize)
    with pymupdf.open(path) as pdf:
        _ocr_page(pdf[0], settings)
    assert len(calls) == 1


def test_left_margin_pass_adds_only_aligned_note_number(tmp_path, monkeypatch):
    path = tmp_path / "margin.pdf"
    _pdf(path, "placeholder")
    main = [[Word("Accounting", 100, 40, 170, 55, 95),
             Word("policies", 175, 40, 230, 55, 95)]]
    strip = [[Word("3.", 25, 41, 38, 54, 88),
              Word("noise", 15, 80, 55, 92, 40),
              Word("4.", 110, 40, 125, 54, 90)]]

    def recognize(_pix, _settings, psm=None):
        return ("", strip) if psm == 6 else ("", main)

    monkeypatch.setattr("pipeline.ingest.ocr._recognize", recognize)
    cfg = _cfg(tmp_path)
    cfg["ocr"].update({"margin_width_share": 0.17, "margin_psm": 6})
    doc = ocr_pdf(path, cfg)
    assert doc.pages[0].lines[0].text == "3. Accounting policies"
    assert all("noise" not in line.text and "4." not in line.text for line in doc.pages[0].lines)
    assert "left17% psm6" in doc.engine


def test_zero_page_and_encrypted_pdfs_fail(tmp_path):
    cfg = _cfg(tmp_path)
    zero = tmp_path / "zero.pdf"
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
    with pytest.raises(ValueError, match="zero pages"):
        ocr_pdf(zero, cfg)

    encrypted = tmp_path / "encrypted.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256,
             owner_pw="owner", user_pw="secret")
    doc.close()
    with pytest.raises(ValueError, match="encrypted"):
        ocr_pdf(encrypted, cfg)


def test_note_number_pattern():
    from pipeline.ingest.ocr import _NOTE_NUMBER
    assert all(_NOTE_NUMBER.fullmatch(t) for t in ("3", "3.", "12)", "2.1", "l.", "1O", "4,"))
    assert not any(_NOTE_NUMBER.fullmatch(t) for t in ("is", "so", "I", "lo", "123", "o", "S"))


@pytest.mark.skipif(not available(), reason="Apple Vision needs macOS")
def test_second_ocr_is_saved_resumed_and_joined_on_load(tmp_path):
    cfg = _cfg(tmp_path)
    cfg["second_ocr"] = {"mode": "vision", "dpi": 300, "margin_width_share": .24, "min_overlap": .5}
    _pdf(cfg["paths"]["pdf_dir"] / "00123456_2023_T.pdf", "Debtors 1,234")
    _metadata(cfg["paths"]["metadata_csv"], [])
    build_index(cfg)
    assert ocr_all(cfg)["done"] == 1
    second = cfg["paths"]["data_dir"] / "pages_second/00/00123456_2023_T.json.gz"
    assert second.is_file() and ocr_all(cfg)["selected"] == 0
    assert (cfg["paths"]["data_dir"] / "pages_third/00/00123456_2023_T.json.gz").is_file()
    assert "apple vision" in load_pages(cfg, "00123456_2023_T").engine
    second.unlink()
    assert ocr_all(cfg)["selected"] == 1 and second.is_file()
    cfg["second_ocr"]["mode"] = "off"
    assert "apple" not in load_pages(cfg, "00123456_2023_T").engine


def test_index_skips_hidden_macos_companion_files(tmp_path):
    import pymupdf
    from pipeline.sources.ch_folder.index import build_index
    pdf_dir, data_dir = tmp_path / "pdfs", tmp_path / "data"
    pdf_dir.mkdir()
    doc = pymupdf.open(); doc.new_page(); doc.save(pdf_dir / "01234567_2012_TX1.pdf")
    (pdf_dir / "._01234567_2012_TX1.pdf").write_bytes(b"\x00\x05\x16\x07")
    meta = tmp_path / "meta.csv"
    meta.write_text("CRN,transaction_id,made_up_date,type,description,pages,paper_filed,barcode,date\n")
    cfg = {"paths": {"pdf_dir": pdf_dir, "data_dir": data_dir, "metadata_csv": meta}}
    assert build_index(cfg)["pdfs"] == 1
