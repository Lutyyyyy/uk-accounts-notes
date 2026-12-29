"""Third reading: only the figures on which the two OCRs disagree, cut out, enlarged and read again by both.

Readings are saved raw; `settle` decides when pages are loaded, so the rule can change without reading again.
A reading wins only when both programs have produced it. One program repeating itself proves nothing.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import pymupdf

from ..model import Document, Reread, Rereads, Word
from .merge import AGREED
from .vision import build_tool, parse


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def doubts(doc: Document) -> list[tuple[int, Word]]:
    return [(page.number, w) for page in doc.pages for line in page.lines for w in line.words if w.doubt]


def _tesseract(image: str, dpi: int, timeout: int) -> str:
    done = subprocess.run(["tesseract", image, "-", "--psm", "7", "--dpi", str(dpi)],
                          capture_output=True, text=True, check=True, timeout=timeout)
    return " ".join(done.stdout.split())


def reread(pdf: str | Path, doc: Document, cfg: dict) -> Rereads:
    """`doc` is the joined document; its doubtful figures are read once more."""
    wanted, out = doubts(doc), Rereads(doc.filing_id)
    if not wanted:
        return out
    timeout = cfg["ocr"]["page_timeout_seconds"]
    pages = {p.number: p for p in doc.pages}
    with pymupdf.open(pdf) as d, tempfile.TemporaryDirectory() as folder:
        large = []
        for i, (number, w) in enumerate(wanted):
            page, known = d[number - 1], pages[number]
            if known.rotation is not None:
                page.set_rotation(known.rotation)
            scale, h = page.rect.width / known.width, w.y1 - w.y0
            clip = pymupdf.Rect((w.x0 - .6 * h) * scale, (w.y0 - .35 * h) * scale,
                                (w.x1 + .6 * h) * scale, (w.y1 + .35 * h) * scale) & page.rect
            readings = []
            for dpi in (300, 600):
                image = f"{folder}/{i}_{dpi}.png"
                page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY).save(image)
                readings.append(_tesseract(image, dpi, timeout))
            large.append(image)
            out.items.append(Reread(number, w.x0, w.y0, w.text, w.alt, readings))
        done = subprocess.run([str(build_tool(cfg)), *large], capture_output=True, text=True, check=True,
                              timeout=30 + 10 * len(large))
        for item, words in zip(out.items, parse(done.stdout, [(1, 1)] * len(large))):
            item.vision = " ".join(w.text for w in words)
    return out


def _supports(reading: str, figure: str) -> bool:
    """The figure stands in this reading as a whole, not as a part of a longer one."""
    parts = [_digits(part) for part in reading.split() if _digits(part)]
    if re.fullmatch(r"\(?\d{1,3}(?: \d{3})+\)?", reading):      # "57 739": one amount whose comma was lost
        parts.append(_digits(reading))
    return _digits(figure) in parts


def settle(doc: Document, rereads: Rereads) -> Counter:
    """Decide the doubts of the joined document. Changes `doc`; returns what was done."""
    known, done = {(r.page, r.x0, r.y0): r for r in rereads.items}, Counter()
    for number, w in doubts(doc):
        r = known.get((number, w.x0, w.y0))
        if r is None or (r.text, r.alt) != (w.text, w.alt):
            done["not read again"] += 1
            continue
        first = _supports(r.vision, w.text)                                    # Vision now reads what Tesseract read
        second = any(_supports(t, w.alt) for t in r.tesseract)                 # Tesseract now reads what Vision read
        if first and not second:
            w.doubt, w.conf = False, AGREED
            done["first confirmed"] += 1
        elif second and not first and _supports(r.vision, w.alt):
            w.text, w.alt, w.doubt, w.conf = w.alt, w.text, False, AGREED
            done["second confirmed"] += 1
        else:
            done["open"] += 1
    return done
