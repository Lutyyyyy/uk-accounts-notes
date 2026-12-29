"""Second OCR with Apple Vision (macOS, local, free). Same output format as the first OCR; knows nothing about it."""
from __future__ import annotations

import platform
import subprocess
import tempfile
from pathlib import Path

import pymupdf

from ..model import Document, Page, Word
from .lines import build_lines

SOURCE = Path(__file__).with_name("vision.swift")


def available() -> bool:
    return platform.system() == "Darwin"


def build_tool(cfg: dict) -> Path:
    """Compile the small Swift program once, and again when its source changes."""
    tool = Path(cfg["paths"]["data_dir"]) / "bin" / "vision"
    if not tool.is_file() or tool.stat().st_mtime < SOURCE.stat().st_mtime:
        tool.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["swiftc", "-O", str(SOURCE), "-o", str(tool)], check=True, capture_output=True, timeout=300)
    return tool


def parse(output: str, sizes: list[tuple[float, float]]) -> list[list[Word]]:
    """Words per page, in the units of `sizes`."""
    pages: list[list[Word]] = [[] for _ in sizes]
    for row in output.splitlines():
        index, conf, x, y, w, h, text = row.split("\t", 6)
        width, height = sizes[int(index)]
        x, y, w, h = float(x) * width, float(y) * height, float(w) * width, float(h) * height
        pages[int(index)].append(Word(text, round(x, 1), round(y, 1), round(x + w, 1), round(y + h, 1), 100 * float(conf)))
    return pages


def vision_pdf(pdf: str | Path, first: Document, cfg: dict) -> Document:
    """Read every page at the rotation and in the page units of `first`, so that both readings can be compared."""
    o = cfg["second_ocr"]
    tool = build_tool(cfg)
    sizes = [(p.width, p.height) for p in first.pages]
    with tempfile.TemporaryDirectory() as folder, pymupdf.open(pdf) as d:
        files = []
        for page, known in zip(d, first.pages, strict=True):
            if known.rotation is not None:
                page.set_rotation(known.rotation)
            files.append(f"{folder}/{page.number}.png")
            page.get_pixmap(dpi=o["dpi"], colorspace=pymupdf.csGRAY).save(files[-1])
        done = subprocess.run([str(tool), *files], capture_output=True, text=True, check=True, timeout=30 + 10 * len(files))
    words = parse(done.stdout, sizes)
    pages = [Page(p.number, p.width, p.height, build_lines([[w] for w in ws]), p.rotation) for p, ws in zip(first.pages, words)]
    return Document(first.filing_id, "pdf", pages, engine=f"apple vision dpi{o['dpi']}")
