"""The final check by a person: random notes from the sealed companies beside their scans, one note per company, without the label.

draw     draws once, prints counts only, writes check.html (labels.json is apart and is not shown)
score    share of fully correct notes per label, and for all notes weighted by how common each label is -> measured.json
"""
from __future__ import annotations

import csv
import json
import random
import sqlite3
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from pipeline.config import ROOT
from pipeline.extract import iter_results
from pipeline.ingest.ocr import load_pages
from pipeline.model import to_dict

from .common import LABELS, Release

NOTES = {"good": 55, "likely": 80, "check": 15}     # most where the label is common and unsure
CORRECT = {"correct", "heading_row"}                # a missing row that is only a heading is no fault


def company(filing_id: str) -> str:
    return filing_id.split("_", 1)[0]


def choose(pool: list[tuple], wanted: dict[str, int], seed: int) -> list[tuple]:
    """`wanted[label]` random notes per label, never two of one company. The rarest label is drawn first."""
    rng, used, chosen = random.Random(seed), set(), []
    for label, number in sorted(wanted.items(), key=lambda item: sum(x[2] == item[0] for x in pool)):
        notes = [x for x in pool if x[2] == label]
        rng.shuffle(notes)
        taken = 0
        for note in notes:
            if taken == number:
                break
            if company(note[0]) not in used:
                used.add(company(note[0]))
                chosen.append(note)
                taken += 1
        if taken < number:
            raise SystemExit(f"only {taken} of {number} notes labelled {label}: seal more companies or ask for fewer notes")
    rng.shuffle(chosen)
    return chosen


def _notes(job):
    cfg, ids = job
    return [(r.meta.filing_id, i, n.label, n.page, max([n.page, *[b.page for part in (n, *n.subsections) for b in part.blocks]]))
            for r in iter_results(cfg, ids) for i, n in enumerate(r.notes)]


def _item(job):
    import pymupdf
    from evaluation.check_page import _scan_cuts
    cfg, folder, number, (filing_id, index, label, first, last), pdf = job
    result = next(iter_results(cfg, [filing_id]))
    note, doc, name, pictures = result.notes[index], load_pages(cfg, filing_id), f"N{number:03}", []
    with pymupdf.open(pdf) as scan:
        for page_number in range(first, min(last + 1, len(doc.pages)) + 1):       # one page more: the note may be cut short
            page, rotation = scan[page_number - 1], doc.pages[page_number - 1].rotation
            if rotation is not None:
                page.set_rotation(rotation)
            scale = min(1600 / max(page.rect.width, page.rect.height), 3)
            path = folder / "pictures" / f"{name}_p{page_number}.png"
            page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY).save(path)
            pictures.append(path.name)
    shown = {k: v for k, v in to_dict(note).items() if k not in ("label", "reasons", "helper")}
    cuts = _scan_cuts({"filing_id": filing_id, "page": first, "pictures": pictures}, note, cfg)
    return ({"id": name, "filing_id": filing_id, "group": "", "number": note.number, "title": note.title,
             "meta": f"{result.meta.crn}, {result.meta.year or ''}", "scans": cuts, "note": shown, "hint": ""},
            {"id": name, "filing_id": filing_id, "index": index, "label": label})


def draw(release: Release) -> Path:
    from evaluation.check_page import build
    settings, folder = release.settings.get("hand_check") or {}, release.check
    if (folder / "labels.json").exists():
        raise SystemExit("already drawn; a check is drawn once")
    leave_out = set(map(str, settings.get("leave_out", [])))
    for path in settings.get("leave_out_files", []):            # companies whose notes were already seen, e.g. the answer keys
        with (ROOT / path).open(newline="", encoding="utf-8-sig") as handle:
            leave_out |= {company(row["filing_id"]) for row in csv.DictReader(handle)}
    with (ROOT / settings["sealed"]).open(newline="", encoding="utf-8-sig") as handle:
        ids = sorted(row["filing_id"] for row in csv.DictReader(handle) if company(row["filing_id"]) not in leave_out)
    wanted, seed = settings.get("notes") or NOTES, settings.get("seed", 1)
    with ProcessPoolExecutor(6) as pool:
        notes = [n for batch in pool.map(_notes, [(release.cfg, ids[k:k + 60]) for k in range(0, len(ids), 60)]) for n in batch]
        chosen = choose(notes, wanted, seed)
        with sqlite3.connect((release.data / "index.sqlite").resolve().as_uri() + "?mode=ro", uri=True) as db:
            pdf = dict(db.execute("SELECT filing_id, pdf_path FROM filings"))
        (folder / "pictures").mkdir(parents=True)
        made = list(pool.map(_item, [(release.cfg, folder, k, x, pdf[x[0]]) for k, x in enumerate(chosen, 1)]))
    items = {"name": folder.name, "question": "Is the right side the same as the note on the scan?", "items": [a for a, _ in made]}
    (folder / "items.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    page = build(folder / "items.json", folder / "check.html")
    (folder / "labels.json").write_text(json.dumps({"seed": seed, "notes": [b for _, b in made]}), encoding="utf-8")
    print(f"{len(made)} notes of {len({company(b['filing_id']) for _, b in made})} companies,",
          dict(Counter(b["label"] for _, b in made)), "drawn from", len(notes), "notes")
    print(page)
    return page


def wilson(right: int, total: int, z: float = 1.96) -> list[float]:
    share, base = right / total, 1 + z * z / total
    middle = (share + z * z / 2 / total) / base
    half = z * (share * (1 - share) / total + z * z / 4 / total / total) ** .5 / base
    return [middle - half, middle + half]


def weighted(groups: dict[str, list[bool]], weights: dict[str, int]) -> float:
    return sum(weights[label] * sum(v) / len(v) for label, v in groups.items()) / sum(weights[label] for label in groups)


def measure(answers: list[dict], labels: list[dict], weights: dict[str, int], rounds: int = 10_000) -> dict:
    """A note is right only with "correct" or "heading_row"; "can't tell" counts as wrong. No answer: an error."""
    by_id, groups, faults = {row["id"]: row for row in answers}, defaultdict(list), Counter()
    if set(by_id) != {x["id"] for x in labels} or len(by_id) != len(answers):
        raise SystemExit("the answers do not belong to this draw")
    for x in labels:
        codes = set(filter(None, by_id[x["id"]]["codes"].split("; ")))
        if by_id[x["id"]]["filing_id"] != x["filing_id"] or not codes:
            raise SystemExit(f"{x['id']}: no answer, or another filing")
        groups[x["label"]].append(codes <= CORRECT)
        faults.update(codes - CORRECT)
    rng, again = random.Random(1), []
    for _ in range(rounds):
        again.append(weighted({label: rng.choices(v, k=len(v)) for label, v in groups.items()}, weights))
    again.sort()
    return {"notes": len(labels), "right": sum(map(sum, groups.values())),
            "labels": {label: {"right": sum(groups[label]), "total": len(groups[label]), "range": wilson(sum(groups[label]), len(groups[label]))}
                       for label in LABELS if label in groups},
            "all": weighted(groups, weights), "all_range": [again[int(rounds * .025)], again[int(rounds * .975) - 1]],
            "faults": dict(faults.most_common())}


def score(release: Release, answers: str | None = None) -> dict:
    path = Path(answers) if answers else release.check / "results.csv"
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    labels = json.loads((release.check / "labels.json").read_text(encoding="utf-8"))["notes"]
    found = release.read("facts.json")["tables"]["filings"]
    result = measure(rows, labels, {label: found[label] for label in LABELS})
    release.write("measured.json", result)
    for label, x in result["labels"].items():
        print(f"{label}: {x['right']}/{x['total']} = {100 * x['right'] / x['total']:.0f}% ({100 * x['range'][0]:.0f}-{100 * x['range'][1]:.0f}%)")
    print(f"all notes, weighted: {100 * result['all']:.0f}% ({100 * result['all_range'][0]:.0f}-{100 * result['all_range'][1]:.0f}%)")
    return result
