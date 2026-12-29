"""Nil dashes both OCRs missed: look at the pixels of empty table cells.

A cell is empty where a line of text crosses a column of amounts and no figure or word was read there.
A dash is accepted only if one small flat mark stands there alone, at the height of a dash. No ink, no dash.
"""
from __future__ import annotations

import re
from pathlib import Path
from statistics import median

import numpy
import pymupdf

from ..model import Dash, Document, Page, Rereads, Word
from .merge import AGREED

_COLUMN = re.compile(r"\(?[£$€]?\d{1,3}(?:,\d{3})+\)?|(?:19|20)\d\d|\(?\d{2,3}\)?|[£$€]|£?'?000")
_MARK = re.compile(r"[^0-9A-Za-z£$€%()]+|[oO]{1,2}")          # a misread dash: ":", "_-", "oo"
_DASH = re.compile(r"[-–—]")


def columns(page: Page) -> list[tuple[float, float]]:
    """Left and right edge of the columns of amounts (years and currency signs above them count too)."""
    spans: list[list[float]] = []
    for w in sorted((w for l in page.lines for w in l.words if _COLUMN.fullmatch(w.text) and w.x0 > .35 * page.width),
                    key=lambda w: w.x0):
        if spans and w.x0 < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], w.x1)
            spans[-1][2] += 1
        else:
            spans.append([w.x0, w.x1, 1])
    return [(a, b) for a, b, n in spans if n >= 2 and b - a < .2 * page.width]


def empty_cells(page: Page) -> list[tuple[float, float, float, float]]:
    """Boxes to look at: lines that start with a label or hold an amount, crossed with the columns."""
    cells = []
    spans = columns(page)
    everything = [w for l in page.lines for w in l.words]
    for line in page.lines if spans else []:
        words = [w for w in line.words if re.search(r"[A-Za-z0-9]{2}", w.text)]
        if not words or not (words[0].x0 < .35 * page.width or any(_COLUMN.fullmatch(w.text) for w in words)):
            continue
        top, bottom = median(w.y0 for w in words), median(w.y1 for w in words)
        height = bottom - top
        if height < .006 * page.width:      # specks read as text
            continue
        for a, b in spans:
            x0, x1 = a - .3 * height, b + .5 * height
            here = [w for w in everything if w.x1 > x0 and w.x0 < x1 and w.y0 < bottom - .2 * height and w.y1 > top + .2 * height]
            if any(not _MARK.fullmatch(w.text) or _DASH.fullmatch(w.text) for w in here):      # on any line: pages can have two columns
                continue
            cells.append((x0, top, x1, bottom))
    return cells


def _groups(filled: numpy.ndarray) -> list[tuple[int, int]]:
    edges = numpy.flatnonzero(numpy.diff(numpy.concatenate(([0], filled.astype(int), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def dash_in(ink: numpy.ndarray, height: float) -> tuple[int, int, int, int] | None:
    """The box of a lone dash in a cut-out as high as the line, else None."""
    if not ink.size:
        return None
    extent = [(r[0], r[-1]) if len(r := numpy.flatnonzero(row)) else (0, -1) for row in ink]
    flat = ink.copy()
    for y, (a, b) in enumerate(extent):
        if b - a > 1.3 * height or (b >= a and (a == 0 or b == ink.shape[1] - 1)):      # ruled lines
            flat[y] = False
    found = None
    for y0, y1 in _groups(flat.any(axis=1)):
        pieces = _groups(flat[y0:y1].any(axis=0))
        x0, x1 = pieces[0][0], pieces[-1][1]
        wide, thick, middle = x1 - x0, y1 - y0, (y0 + y1) / 2 / len(ink)
        if (y0 == 0 or y1 == len(ink)) and thick < .25 * height:      # the edge of a neighbouring line or rule
            continue
        if found or len(pieces) > 1 or not (.21 * height <= wide <= 1.2 * height and .05 * height <= thick <= .3 * height
                                            and wide >= 1.5 * thick and .3 <= middle <= .85):
            return None
        if flat[y0:y1, x0:x1].mean() < .6:
            return None
        found = (x0, y0, x1, y1)
    return found


def find_dashes(pdf: str | Path, doc: Document) -> list[Dash]:
    out = []
    with pymupdf.open(pdf) as d:
        for known in doc.pages:
            cells = empty_cells(known)
            if not cells:
                continue
            page = d[known.number - 1]
            if known.rotation is not None:
                page.set_rotation(known.rotation)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(*[known.width / page.rect.width] * 2), colorspace=pymupdf.csGRAY)
            dark = numpy.frombuffer(pix.samples, dtype=numpy.uint8).reshape(pix.height, pix.stride)[:, :pix.width] < 140
            for x0, y0, x1, y1 in cells:
                left, top = max(0, round(x0)), max(0, round(y0))
                box = dash_in(dark[top:round(y1), left:round(x1)], y1 - y0)
                if box:
                    out.append(Dash(known.number, left + box[0], top + box[1], left + box[2], top + box[3]))
    return out


def add_dashes(doc: Document, rereads: Rereads) -> int:
    """Put the dashes found into the lines they stand in; a misread mark in the same place gives way."""
    pages, added = {p.number: p for p in doc.pages}, 0
    for dash in rereads.dashes:
        middle = (dash.y0 + dash.y1) / 2
        lines = [l for l in pages[dash.page].lines if l.y0 <= middle <= l.y1]
        if not lines:
            continue
        line = min(lines, key=lambda l: abs((l.y0 + l.y1) / 2 - middle))
        here = [w for w in line.words if w.x1 > dash.x0 - 3 and w.x0 < dash.x1 + 3]
        if any(not _MARK.fullmatch(w.text) or _DASH.fullmatch(w.text) for w in here):
            continue
        word = Word("-", dash.x0, dash.y0, dash.x1, dash.y1, AGREED)
        line.words = sorted([*(w for w in line.words if not any(w is h for h in here)), word], key=lambda w: w.x0)
        added += 1
    return added
