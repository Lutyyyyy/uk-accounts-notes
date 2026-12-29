"""One HTML page with charts from the files of evaluation/measure_parts.py (parts.csv, trace.csv, replay.csv).

    python evaluation/measure_page.py MEASURE_FOLDER OUT.html [--notes conclusions.html]

`--notes`: the conclusions for this run, written by hand, placed at the top. The page holds counts only: no company, no note.
"""
from __future__ import annotations

import argparse
import csv
import re
from html import escape
from pathlib import Path

READ_RIGHT = {"subheadings", "table: all read, but wrongly arranged", "only extra words (page headings, specks)"}
STAGE_NAMES = {"only extra words (page headings, specks)": "extra words: page headings, page numbers, specks",
               "note not found or its number wrong": "note not found, or its number wrong"}

STYLE = """
:root{color-scheme:light;--bg:#fff;--ink:#191919;--soft:#666;--line:#ddd;--one:#257de0;--two:#f47230}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#191919;--ink:#efefef;--soft:#9c9c9c;--line:#3a3a3a;--one:#338ced;--two:#e76624}}
body{background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,"Segoe UI",sans-serif;max-width:860px;margin:40px auto;padding:0 20px}
h1{font-size:28px;line-height:1.25;margin:0 0 8px}h2{font-size:20px;margin:44px 0 4px}p{margin:8px 0}.soft{color:var(--soft);font-size:14px}
.bar{display:grid;grid-template-columns:minmax(150px,330px) 1fr;gap:12px;align-items:center;padding:4px 0}
.bar:hover{background:color-mix(in srgb,var(--ink) 5%,transparent)}
.name{text-align:right;font-size:14px}.track{display:flex;align-items:center;gap:8px;border-left:1px solid var(--line);padding-right:44px}
.fill{height:16px;border-radius:0 4px 4px 0;background:var(--one);min-width:2px}.two{background:var(--two)}.n{font-size:14px;font-variant-numeric:tabular-nums}
.key{display:flex;flex-wrap:wrap;gap:4px 20px;font-size:14px;margin:10px 0}.key i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;background:var(--one)}
.key i.two{background:var(--two)}table{border-collapse:collapse;width:100%;font-size:14px;margin:10px 0}th,td{text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid var(--line);vertical-align:top}
td.r,th.r{text-align:right}details{margin:10px 0;font-size:14px}summary{cursor:pointer;color:var(--soft)}
@media(max-width:560px){.bar{grid-template-columns:1fr;gap:2px}.name{text-align:left}}
"""


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def bars(rows: list[tuple[str, int, bool, str]]) -> str:
    """(name, value, second colour, tooltip) as horizontal bars on one scale from 0"""
    top = max(value for _, value, _, _ in rows)
    return "".join(f'<div class="bar" title="{escape(tip)}"><div class="name">{escape(name)}</div><div class="track">'
                   f'<div class="fill{" two" if second else ""}" style="width:{100 * value / top:.1f}%"></div><span class="n">{value}</span></div></div>'
                   for name, value, second, tip in rows)


def table(head: list[str], rows: list[list]) -> str:
    cells = lambda tag, row: "".join(f'<{tag}{"" if i == 0 else " class=r"}>{escape(str(c))}</{tag}>' for i, c in enumerate(row))
    return f"<details><summary>As a table</summary><table><tr>{cells('th', head)}</tr>{''.join(f'<tr>{cells(chr(116) + chr(100), r)}</tr>' for r in rows)}</table></details>"


def lost(rows: list[dict]) -> tuple[int, int, dict[str, int]]:
    """All notes, those right with the full pipeline, and right notes per part switched off, over all sets"""
    if bad := [r["part"] for r in rows if r["error"]]:
        raise SystemExit(f"these variants failed, measure them again: {bad}")
    right: dict[str, int] = {}
    for r in rows:
        right[r["part"]] = right.get(r["part"], 0) + int(r["right"])
    notes = sum(int(r["notes"]) for r in rows if r["part"] == "full pipeline")
    return notes, right.pop("full pipeline"), right


def page(folder: Path, conclusions: str = "") -> str:
    notes, full, right = lost(read(folder / "parts.csv"))
    drop = sorted(((name, full - n) for name, n in right.items()), key=lambda x: -x[1])
    shown = [(name, n, False, f"{name}: {full} notes right with it, {full - n} without it") for name, n in drop if n > 0]
    idle = [name for name, n in drop if n <= 0]
    trace = read(folder / "trace.csv")
    stages = [k for k in trace[0] if k not in ("set", "right", "figures", "figures_wrong", "value_wrong")]
    wrong = sorted(((s, sum(int(r[s]) for r in trace)) for s in stages), key=lambda x: -x[1])
    total = sum(n for _, n in wrong)
    figures, off, value = (sum(int(r[k]) for r in trace) for k in ("figures", "figures_wrong", "value_wrong"))
    arranged = sum(n for s, n in wrong if s in READ_RIGHT)
    parts = [f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>What each part does</title><style>{STYLE}</style>",
             "<h1>What each part of the pipeline does, and where it still goes wrong</h1>",
             f"<p class=soft>Measured on {notes} notes with answer keys. Most of them were also used while the rules were written, so this page compares parts; the accuracy to quote is in the README. A note counts as right only if heading, borders, text, every figure and every name are right.</p>", conclusions,
             "<h2>Where wrong notes first go wrong</h2>",
             f"<p>{total} of {notes} notes are wrong in the final version. In {arranged} of them ({100 * arranged / total:.0f}%) everything was read; it was put together wrongly.</p>",
             "<div class=key><span><i></i>read, but put together wrongly</span><span><i class=two></i>misread, lost, or can be either</span></div>",
             bars([(STAGE_NAMES.get(s, s), n, s not in READ_RIGHT, f"{n} of {total} wrong notes") for s, n in wrong]),
             f"<p>Counted as single figures, it looks better: of {figures:,} figures {100 * (1 - value / figures):.0f}% have the right value, and "
             f"{100 * (1 - off / figures):.0f}% also stand under exactly the right row and column name.</p>",
             table(["First fault", "Wrong notes"], [[s, n] for s, n in wrong]),
             "<h2>What is lost when one part is switched off</h2>",
             f"<p>Right notes lost, out of {full}. Measured without the language model, so the total differs a little from the one above. The parts overlap, so the losses do not add up.</p>", bars(shown),
             f"<p><b>No loss on these notes:</b> {escape('; '.join(idle))}.</p><p class=soft>These parts deal with rare cases; the test filings hardly contain any. That does not prove they are useless.</p>" if idle else "",
             table(["Part switched off", "Right notes", "Lost"], [[name, right[name], n] for name, n in drop])]
    if (folder / "replay.csv").exists():
        steps: dict[str, list[int]] = {}
        for r in read(folder / "replay.csv"):
            entry = steps.setdefault(re.sub(r"^\w+ ", "", r["step"]), [0, 0, 0])
            for i, key in enumerate(("right", "fixed", "broken")):
                entry[i] += int(r[key] or 0)
        first, *later = steps.items()
        good = [(name, n[1], False, f"{n[0]} notes right after this step, {n[2]} broken by it") for name, n in later if n[1]]
        parts += ["<h2>What the later rules brought</h2>",
                  f"<p>The code of every step was run again on the same notes: from {first[1][0]} to {later[-1][1][0]} right notes, {sum(n[2] for _, n in later)} broken. "
                  f"{len(good)} of {len(later)} steps repaired a note here. The bars show repaired notes.</p>", bars(good),
                  table(["Step", "Right", "Repaired", "Broken"], [[name, *n] for name, n in steps.items()])]
    return "\n".join([*parts, "</html>"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--notes", type=Path)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(page(args.folder, args.notes.read_text(encoding="utf-8") if args.notes else ""), encoding="utf-8")


if __name__ == "__main__":
    main()
