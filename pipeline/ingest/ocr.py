"""Convert scanned PDFs to positioned OCR documents."""
from __future__ import annotations

import csv
import io
import os
import re
import subprocess
from pathlib import Path

import pymupdf

from ..model import Document, Page, Rereads, Word
from .lines import build_lines
from .stuck import split_stuck_numbers


def parse_tsv(tsv: str) -> list[list[Word]]:
    chunks: dict[tuple, list[Word]] = {}
    for r in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if r["level"] != "5" or not r["text"].strip():
            continue
        x, y, w, h = (float(r[k]) for k in ("left", "top", "width", "height"))
        chunks.setdefault((r["block_num"], r["par_num"], r["line_num"]), []).append(
            Word(r["text"].strip(), x, y, x + w, y + h, round(float(r["conf"]), 1)))
    return list(chunks.values())


# At least one digit, or a lone l/I/S followed by punctuation: "is" and "so" are words.
_NOTE_NUMBER = re.compile(r"(?=.*\d)[0-9lISO]{1,2}(?:\.[0-9lISO]{1,2})?[.,)]?|[lIS][.,)]")


def _recognize(pix: pymupdf.Pixmap, o: dict, psm: int | None = None) -> tuple[str, list[list[Word]]]:
    out = subprocess.run(
        ["tesseract", "-", "-", "--psm", str(psm or o["psm"]),
         "--dpi", str(o["dpi"]), "-l", o["lang"], "tsv"],
        input=pix.tobytes("png"), capture_output=True, check=True,
        timeout=float(o["page_timeout_seconds"]),
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    ).stdout.decode(errors="replace")
    return out, parse_tsv(out)


def _score(chunks: list[list[Word]]) -> float:
    words = [word for chunk in chunks for word in chunk]
    return sum(max(word.conf, 0) * max(1, sum(c.isalnum() for c in word.text)) for word in words)


def _mean_conf(chunks: list[list[Word]]) -> tuple[float, int]:
    words = [word for chunk in chunks for word in chunk]
    return (sum(word.conf for word in words) / len(words), len(words)) if words else (0.0, 0)


def _overlap(a: Word, b: Word) -> bool:
    return a.x0 < b.x1 and b.x0 < a.x1 and a.y0 < b.y1 and b.y0 < a.y1


def _margin_numbers(
    page: pymupdf.Page, o: dict, chunks: list[list[Word]], rotation: int
) -> list[list[Word]]:
    page.set_rotation(rotation)
    clip = pymupdf.Rect(0, 0, page.rect.width * float(o.get("margin_width_share", 0.17)),
                        page.rect.height)
    pix = page.get_pixmap(dpi=o["dpi"], colorspace=pymupdf.csGRAY, clip=clip)
    _out, strip_chunks = _recognize(pix, o, int(o.get("margin_psm", 6)))
    main_words = [word for chunk in chunks for word in chunk]
    title_lines = [
        line for line in build_lines(chunks)
        if line.text and line.text[0].isalpha()
    ]
    added = []
    for word in (word for chunk in strip_chunks for word in chunk):
        if not _NOTE_NUMBER.fullmatch(word.text) or any(_overlap(word, main) for main in main_words):
            continue
        for line in title_lines:
            vertical = min(word.y1, line.y1) - max(word.y0, line.y0)
            if vertical > 0.5 * min(word.y1 - word.y0, line.y1 - line.y0) and word.x1 <= line.x0:
                added.append([word])
                break
    return added


def _ocr_page(page: pymupdf.Page, o: dict) -> tuple[int, int, list[list[Word]], int]:
    original_rotation = page.rotation
    try:
        pix = page.get_pixmap(dpi=o["dpi"], colorspace=pymupdf.csGRAY)
        _out, chunks = _recognize(pix, o)
        baseline = (_score(chunks), pix.width, pix.height, chunks, original_rotation)
        choices = [baseline]
        mean_conf, word_count = _mean_conf(chunks)
        min_words = int(o.get("rotation_retry_min_words", 15))
        min_conf = float(o.get("rotation_retry_min_mean_conf", 60))
        retry = (
            bool(original_rotation)
            or (word_count > min_words and mean_conf < min_conf)
        )
        if retry:
            for rotation in (0, 90, 180, 270):
                if rotation == original_rotation:
                    continue
                page.set_rotation(rotation)
                pix = page.get_pixmap(dpi=o["dpi"], colorspace=pymupdf.csGRAY)
                _out, rotated = _recognize(pix, o)
                choices.append((_score(rotated), pix.width, pix.height, rotated, rotation))
        if original_rotation:
            best = max(choices, key=lambda item: item[0])
        else:
            recovered = [item for item in choices[1:]
                         if _mean_conf(item[3])[1] > min_words and _mean_conf(item[3])[0] >= min_conf]
            best = max(recovered, key=lambda item: item[0]) if recovered else baseline
        _quality, width, height, chunks, final_rotation = best
        chunks.extend(_margin_numbers(page, o, chunks, final_rotation))
        return width, height, chunks, final_rotation
    finally:
        page.set_rotation(original_rotation)


def ocr_pdf(pdf: str | Path, cfg: dict) -> Document:
    pdf, o = Path(pdf), cfg["ocr"]
    share = round(float(o.get("margin_width_share", 0.17)) * 100)
    margin_psm = int(o.get("margin_psm", 6))
    doc = Document(
        pdf.stem, "pdf",
        engine=f"tesseract psm{o['psm']} dpi{o['dpi']} + left{share}% psm{margin_psm}",
    )
    with pymupdf.open(pdf) as d:
        if d.is_encrypted:
            raise ValueError("encrypted PDF")
        if d.page_count == 0:
            raise ValueError("PDF has zero pages")
        for i, p in enumerate(d, 1):
            width, height, chunks, rotation = _ocr_page(p, o)
            doc.pages.append(Page(i, width, height, build_lines(chunks), rotation))
    return doc


def load_second(cfg: dict, filing_id: str) -> Document | None:
    """The second OCR alone, None if the filing has none or it is switched off."""
    from ..catalog import get_meta
    from ..model import load_json

    path = Path(cfg["paths"]["data_dir"]) / "pages_second" / get_meta(cfg, filing_id).crn[:2] / f"{filing_id}.json.gz"
    if cfg.get("second_ocr", {}).get("mode") != "vision" or not path.is_file():
        return None
    return split_stuck_numbers(load_json(Document, path))


def load_pages(cfg: dict, filing_id: str) -> Document:
    """A filing's saved OCR, joined with the second OCR where that exists and is switched on."""
    from ..model import load_json
    from .dashes import add_dashes
    from ..catalog import get_meta
    from .merge import merge
    from .tiebreak import settle

    crn = get_meta(cfg, filing_id).crn
    data = Path(cfg["paths"]["data_dir"])
    doc = load_json(Document, data / "pages" / crn[:2] / f"{filing_id}.json.gz")
    second = data / "pages_second" / crn[:2] / f"{filing_id}.json.gz"
    if cfg.get("second_ocr", {}).get("mode") == "vision" and second.is_file():
        doc, _ = merge(doc, load_json(Document, second), cfg)
        third = data / "pages_third" / crn[:2] / f"{filing_id}.json.gz"
        if third.is_file():
            rereads = load_json(Rereads, third)
            settle(doc, rereads)
            if cfg["second_ocr"].get("nil_dashes", True):
                add_dashes(doc, rereads)
    return split_stuck_numbers(doc)
