"""Info sheet (one page, PDF) and README from the counts, the measured accuracy and the texts in the settings file."""
from __future__ import annotations

import html
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path

from pipeline.config import ROOT

from .common import LABELS, Release, fill

TEMPLATES = Path(__file__).with_name("templates")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def share(part: float, whole: float = 1, digits: int = 0) -> str:
    return f"{100 * part / whole:.{digits}f}"


def span(pair, dash: str = "–") -> str:
    return f"{share(pair[0])}{dash}{share(pair[1])}%"


def values(release: Release, plain: bool = False) -> dict:
    """What the templates may use. `plain`: for the README, with ordinary dashes and without HTML."""
    facts, measured, settings = release.read("facts.json"), release.read("measured.json", {}), release.settings
    filings, notes, figures = (facts["tables"][t] for t in ("filings", "notes", "note_figures"))
    text = (lambda x: str(x).replace("–", "-")) if plain else (lambda x: html.escape(str(x), quote=False))
    dash = "-" if plain else "–"
    out = {
        "filings": f"{filings['rows']:,}", "companies": f"{filings['companies']:,}", "years": f"{filings['first_year']}{dash}{filings['last_year']}",
        "notes": f"{facts['notes']:,}", "note_rows": f"{notes['rows']:,}", "figure_rows": f"{figures['rows']:,}",
        "figures_short": f"{figures['rows'] / 1e6:.1f} million" if figures["rows"] >= 1e6 else f"{figures['rows']:,}",
        "pages": f"{facts['pages']:,}", "missing": f"{filings.get('missing', 0):,}",
        "missing_share": share(filings.get("missing", 0), facts["notes"], 1), "no_notes": f"{filings.get('no_notes', 0):,}",
        "preferred": f"{filings['preferred']:,}", "column_year_share": share(figures.get("column_year", 0), figures["rows"]),
        "value_empty": f"{figures.get('value_empty', 0):,}", "measured": bool(measured),
    }
    for label in LABELS:
        out[f"{label}_share"] = share(filings.get(label, 0), facts["notes"], 1)
    if measured:
        out |= {"checked": measured["notes"], "all": share(measured["all"]) + "%", "all_range": span(measured["all_range"], dash)}
        for label, x in measured["labels"].items():
            out |= {f"{label}_right": share(x["right"], x["total"]) + "%", f"{label}_count": f"{x['right']} of {x['total']}",
                    f"{label}_range": span(x["range"], dash)}
    for key in ("title", "subtitle", "version", "contents", "slips", "no_notes_kind", "helper"):
        out[key] = text(settings.get(key, ""))
    strict = settings.get("strict_test") or {}
    out["strict"] = bool(strict)
    out |= {f"strict_{key}": text(value) for key, value in ({"note": ""} | strict).items()}
    if plain and out.get("strict_note"):
        out["strict_note"] = "\n" + textwrap.fill(out["strict_note"].replace("“", '"').replace("”", '"'), 82, initial_indent="  ", subsequent_indent="  ")
    example = settings.get("example") or {}
    out["example"] = bool(example)
    if example and not plain:
        out |= {"example_caption": text(example["caption"]), "example_more": text(example.get("more", "")),
                "example_rows": "".join("<tr>" + "".join(f"<td>{text(c)}</td>" for c in row[:-1]) + f'<td class="n">{text(row[-1])}</td></tr>'
                                        for row in example["rows"])}
    rows = settings.get("comparison") or []
    out["comparison"] = "" if plain else "".join(
        f'<tr><td>{text(a)}</td><td class="n">{text(b)}</td><td class="n"><b>{text(c)}</b></td></tr>' for a, b, c in rows)
    return out


def sheet(release: Release) -> Path:
    page = fill((TEMPLATES / "info_sheet.html").read_text(encoding="utf-8"), values(release))
    source = release.path("info_sheet.html")
    source.write_text(page, encoding="utf-8")
    if example := release.settings.get("example"):
        shutil.copyfile(release.data / example["picture"], release.path("example.png"))
    target = release.path("info_sheet.pdf")
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([CHROME, "--headless", "--no-first-run", f"--user-data-dir={profile}", "--no-pdf-header-footer",
                        f"--print-to-pdf={target}", source.resolve().as_uri()], check=True, capture_output=True, timeout=90)
    import pymupdf
    with pymupdf.open(target) as pdf:
        if len(pdf) != 1:
            raise SystemExit(f"the info sheet has {len(pdf)} pages: shorten the texts in {release.config}")
    readme = fill((TEMPLATES / "README.txt").read_text(encoding="utf-8"), values(release, plain=True))
    release.path("README.txt").write_text(readme, encoding="utf-8")
    return target
