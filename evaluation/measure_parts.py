"""What each part of the pipeline does: switch it off, score the answer keys again. Nothing is written except the report folder.

    python evaluation/measure_parts.py parts --set NAME=KEYS_FOLDER[:CONFIG] [--set ...] --out FOLDER [--only TEXT] [--workers 6]

The saved readings are used, so no scan is read again. Every variant runs from the saved pages through the last-year check
in memory. parts.csv: notes right without the part, notes lost and gained against the full pipeline, labels.
    python evaluation/measure_parts.py replay --set ... --out FOLDER --commit HASH --commit HASH ...

    python evaluation/measure_parts.py trace  --set ... --out FOLDER

`trace` reads the saved results: where the wrong notes first go wrong (trace.csv, trace_notes.csv).
`replay` scores the code as it was at each commit, on the same pages and without the last-year check: replay.csv says which
notes each step fixed or broke. Parts overlap, so the losses do not add up; with small key sets a difference of a few notes proves little.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import pickle
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

same = lambda value, *_, **__: value
nothing = lambda *_, **__: None
none_found = lambda *_, **__: []

# group, name, what changes: a cfg entry ("section.key", value), or ("module:function", what stands in its place)
PARTS = [
    ("reading", "second reading (Apple Vision)", [("second_ocr.mode", "off")]),
    ("reading", "first reading (Tesseract)", [("@only_second", True)]),
    ("reading", "third reading where the two differ", [("ingest.tiebreak:settle", lambda *_: Counter())]),
    ("reading", "nil dashes found in the pixels", [("second_ocr.nil_dashes", False)]),
    ("reading", "single digits only the second reading saw", [("ingest.merge:_single_digit_column", lambda *_: False)]),
    ("notes", "missing numbers looked for between notes", [("profiles.uk_notes.marks:_missing_number_marks", none_found)]),
    ("notes", "missing numbers looked for after the last note", [("profiles.uk_notes.marks:_trailing_missing_marks", none_found)]),
    ("notes", "notes without numbers", [("profiles.uk_notes.marks:_unnumbered_notes", none_found)]),
    ("notes", "notes on the balance sheet page", [("profiles.uk_notes:find_on_balance_sheet", none_found), ("profiles.uk_notes.marks:find_on_balance_sheet", none_found)]),
    ("notes", "false note numbers dropped from the sequence", [("profiles.uk_notes.marks:_sequence_interruptions", lambda *_: set()),
                                                                ("profiles.uk_notes.marks:_lost_dots", lambda *_: set()), ("profiles.uk_notes.marks:_far_jumps", lambda *_: set())]),
    ("notes", "subheadings", [("profiles.uk_notes.marks:_subsections", none_found)]),
    ("notes", "stuck note numbers split off", [("ingest.stuck:split_stuck_numbers", same)]),
    ("notes", "page headings and footers left out", [("structure.build:_repeated_furniture", lambda *_: set()), ("structure.build:_generic_furniture", lambda *_: False)]),
    ("words", "misread words corrected from the word list", [("structure.words:correct_text", same)]),
    ("words", "misread headings corrected", [("structure.words:correct_heading", same)]),
    ("words", "scraps after the text dropped", [("structure.words:drop_scrap", same)]),
    ("tables", "specks left out", [("structure.tables:_without_specks", same)]),
    ("tables", "tidy step as a whole", [("structure.tidy", False)]),
    ("tables", "column headings stored as text go to their table", [("structure.tidy:tidy_headings", nothing)]),
    ("tables", "empty and false columns dropped", [("structure.tidy:_drop_columns", nothing)]),
    ("tables", "split columns joined", [("structure.tidy:merge_split_columns", nothing)]),
    ("tables", "misread 1s", [("structure.tidy:_repair_printed_ones", nothing)]),
    ("tables", "pound signs in column names", [("structure.tidy:_repair_pound_headers", nothing)]),
    ("tables", "dates in row names", [("structure.tables:_repair_row_dates", nothing)]),
    ("tables", "years and dates over two columns", [("structure.tables:_repair_spanning_years", nothing), ("structure.tables:_repair_spanning_full_dates", nothing),
                                                     ("structure.tables:_drop_false_year_column", nothing)]),
    ("tables", "row names on several lines", [("structure.tables:_row_name_continues", lambda *_: False)]),
    ("tables", "lost zeros put back", [("structure.tables:_repair_lost_values", None)]),
    ("tables", "column names shared between tables of a note", [("structure.tables:share_headers", nothing)]),
    ("checks", "figures settled by the sums", [("quality.figures:_settle", lambda block, weak, sums: (sums, []))]),
    ("checks", "damaged figures repaired", [("quality.figures:_repair", none_found)]),
    ("checks", "comparison with the next year's accounts", [("checks.compare_years", False)]),
]


def swap(target: str, stand_in) -> None:
    """Put `stand_in` in place of a function in every pipeline module that has imported it."""
    import importlib
    module, name = target.split(":")
    original = getattr(importlib.import_module(f"pipeline.{module}"), name)
    if stand_in is None:                        # a function that returns its first argument changed: hand it back as it came
        stand_in = same
    for loaded in [m for key, m in list(sys.modules.items()) if key.startswith("pipeline") and m]:
        for key, value in list(vars(loaded).items()):
            if value is original:
                setattr(loaded, key, stand_in)


def companies(cfg: dict, wanted: set[str]) -> list[list[str]]:
    """All read filings of every company with an answer key: the last-year check needs the neighbours."""
    from pipeline.catalog import list_filings
    crns = {filing_id.split("_", 1)[0] for filing_id in wanted}
    groups: dict[str, list[str]] = {}
    pages = Path(cfg["paths"]["data_dir"]) / "pages"
    for meta in list_filings(cfg):
        if meta.crn in crns and (pages / meta.crn[:2] / f"{meta.filing_id}.json.gz").exists():
            groups.setdefault(meta.crn, []).append(meta.filing_id)
    return list(groups.values())


def key_ids(folder: Path) -> set[str]:
    return {re.sub(r"^\d\d_", "", path.stem) for path in folder.glob("*.json")}


def one_result(cfg: dict, filing_id: str):
    """A filing from its saved pages, before the last-year check."""
    from pipeline import extract as x
    meta = x.get_meta(cfg, filing_id)
    doc = x.load_pages(cfg, filing_id)
    meta.company = x.load_source(cfg).company_for(doc, [])[0]
    result = x.process(doc, meta, cfg)
    if cfg.get("checks", {}).get("confirm_notes", True):
        x.confirm(result, x.load_second(cfg, filing_id), cfg)
    return result


def neighbours(job) -> list:
    """The other years of the companies, made once by the full pipeline: they only serve the last-year check."""
    from pipeline.config import load_config
    config, ids = job
    cfg = load_config(config or None)
    return [one_result(cfg, filing_id) for filing_id in ids]


def results_of(cfg: dict, wanted: set[str], others: list) -> list:
    from pipeline.quality.years import compare_company
    made = [one_result(cfg, filing_id) for filing_id in sorted(wanted)]
    if cfg.get("checks", {}).get("compare_years", True):
        groups: dict[str, list] = {}
        for result in [*made, *others]:
            groups.setdefault(result.meta.crn, []).append(result)
        for results in groups.values():
            compare_company(results)
    return made


def summary(rows) -> dict:
    notes = [r for r in rows if r.kind == "reference"]
    labels = {label: [r.correct for r in notes if r.our_label == label] for label in ("good", "likely", "check")}
    return {"notes": len(notes), "right": [f"{r.filing_id}|{i}" for i, r in enumerate(notes) if r.correct],
            "extra": len(rows) - len(notes), "labels": {k: [sum(v), len(v)] for k, v in labels.items()},
            "causes": dict(Counter(cause for r in notes for cause in r.causes))}


def run(job) -> dict:
    set_name, folder, config, store, group, name, changes = job
    changes = changes if changes is not None else next(p[2] for p in PARTS if p[1] == name)
    import pipeline.extract  # noqa: F401  loads every module before the swaps
    from pipeline.config import load_config
    from evaluation.evaluate import evaluate_full
    cfg = copy.deepcopy(load_config(config or None))
    for target, value in changes:
        if target == "@only_second":
            from pipeline.ingest.ocr import load_second
            swap("ingest.ocr:load_pages", load_second)
        elif ":" in target:
            swap(target, value)
        else:
            section, key = target.split(".")
            cfg[section][key] = value
    wanted = key_ids(Path(folder))
    try:
        return {"set": set_name, "group": group, "part": name} | summary(evaluate_full(Path(folder), results_of(cfg, wanted, pickle.loads(Path(store).read_bytes())))["rows"])
    except Exception as error:
        return {"set": set_name, "group": group, "part": name, "error": f"{type(error).__name__}: {error}"}


def watched(name: str, results, total: int) -> list:
    """The results as a list, with a line of progress now and then."""
    found = []
    for result in results:
        found.append(result)
        if len(found) % 10 == 0 or len(found) == total:
            print(f"{name}: {len(found)}/{total}", file=sys.stderr, flush=True)
    return found


def prepare(one: tuple[str, str, str], out: Path, workers: int) -> Path:
    """neighbours of one set, kept in the report folder; delete the file after a change of the rules"""
    from pipeline.config import load_config
    name, folder, config = one
    store = out / f"neighbours_{name}.pickle"
    if not store.exists():
        wanted = key_ids(Path(folder))
        ids = [i for group in companies(load_config(config or None), wanted) for i in group if i not in wanted]
        with ProcessPoolExecutor(workers) as pool:
            made = [r for batch in pool.map(neighbours, [(config, ids[k:k + 10]) for k in range(0, len(ids), 10)]) for r in batch]
        store.write_bytes(pickle.dumps(made))
    return store


def parts(sets: list[tuple[str, str, str]], out: Path, workers: int = 6, only: str = "") -> list[dict]:
    chosen = [p for p in PARTS if only.casefold() in f"{p[0]} {p[1]}".casefold()]
    out.mkdir(parents=True, exist_ok=True)
    sets = [(*s, str(prepare(s, out, workers))) for s in sets]
    jobs = [(*s, group, name, None) for group, name, _ in chosen for s in sets]
    jobs = [(*s, "", "full pipeline", []) for s in sets] + jobs
    with ProcessPoolExecutor(workers, max_tasks_per_child=1) as pool:       # a fresh process each: the swaps must not stay
        found = watched("measure parts", pool.map(run, jobs), len(jobs))
    full = {r["set"]: r for r in found if r["part"] == "full pipeline"}
    rows = []
    for r in found:
        row = {"set": r["set"], "group": r["group"], "part": r["part"], "error": r.get("error", "")}
        if not row["error"]:
            before, now = set(full[r["set"]]["right"]), set(r["right"])
            row |= {"notes": r["notes"], "right": len(now), "lost_without": len(before - now), "gained_without": len(now - before), "extra": r["extra"],
                    **{label: "/".join(map(str, r["labels"][label])) for label in ("good", "likely", "check")}}
        rows.append(row)
    with (out / "parts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, ["set", "group", "part", "notes", "right", "lost_without", "gained_without", "extra", "good", "likely", "check", "error"])
        writer.writeheader()
        writer.writerows(rows)
    (out / "parts.json").write_text(json.dumps(found, indent=1), encoding="utf-8")
    return rows


OLD = """
import json, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from pipeline import extract as x
from pipeline.config import load_config
from pipeline.model import save_json
cfg = load_config(sys.argv[2] or None)
if not sys.argv[2]:
    data = Path(sys.argv[3])
    cfg["paths"]["data_dir"] = data
for filing_id in json.loads(sys.stdin.read()):
    meta = x.get_meta(cfg, filing_id)
    doc = x.load_pages(cfg, filing_id)
    result = x.process(doc, meta, cfg)
    if hasattr(x, "confirm"):
        x.confirm(result, x.load_second(cfg, filing_id), cfg)
    save_json(result, Path(sys.argv[4]) / f"{filing_id}.json")
"""


def replay_one(job) -> dict:
    """The code of one commit in its own process and folder; scored with the scorer of today."""
    import subprocess
    import tempfile
    from pipeline.model import FilingResult, load_json
    from evaluation.evaluate import evaluate_full
    (name, folder, config), commit = job
    with tempfile.TemporaryDirectory() as place:
        code, made = Path(place) / "code", Path(place) / "made"
        code.mkdir(), made.mkdir()
        archive = subprocess.run(["git", "archive", commit, "pipeline"], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(code)], input=archive, check=True)
        subprocess.run([sys.executable, "-c", OLD, str(code), str((ROOT / config).resolve()) if config else "", str(ROOT / "data"), str(made)],
                       input=json.dumps(sorted(key_ids(Path(folder)))), text=True, check=True, cwd=place)
        results = [load_json(FilingResult, path) for path in sorted(made.glob("*.json"))]
    title = subprocess.run(["git", "log", "-1", "--format=%h %s", commit], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    return {"set": name, "step": title} | summary(evaluate_full(Path(folder), results)["rows"])


def replay(sets, commits: list[str], out: Path, workers: int) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(workers) as pool:
        found = watched("replay rules", pool.map(replay_one, [(s, commit) for s in sets for commit in commits]), len(sets) * len(commits))
    rows, before = [], {}
    for r in found:
        now, last = set(r["right"]), before.get(r["set"])
        rows.append({"set": r["set"], "step": r["step"], "notes": r["notes"], "right": len(now), "fixed": len(now - last) if last is not None else "",
                     "broken": len(last - now) if last is not None else "", "extra": r["extra"], **{k: "/".join(map(str, v)) for k, v in r["labels"].items()}})
        before[r["set"]] = now
    with (out / "replay.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (out / "replay.json").write_text(json.dumps(found, indent=1), encoding="utf-8")
    return rows


STAGES = ("note not found or its number wrong", "subheadings", "numbers in the running text", "table: a word or figure misread",
          "table: all read, but wrongly arranged", "only extra words (page headings, specks)", "title or words of the text misread")
IN_TABLES = ("name_wrong", "row_missing", "figure_wrong", "figure_missing")


def tokens(text) -> set[str]:
    return set(re.findall(r"\w+", re.sub(r"(?<=\d)[,.](?=\d)", "", str(text)).casefold()))


def stage(causes: dict[str, list[str]], unread: set[str]) -> str:
    """The first step at which a wrong note went wrong. `unread`: words of its tables that no reading of the pages has."""
    found = set(causes)
    if found & {"missing_note", "number"}:
        return STAGES[0]
    if "subsections" in found:
        return STAGES[1]
    if details := [d for cause in IN_TABLES for d in causes.get(cause, [])]:
        if all("text number" in d for d in details):
            return STAGES[2]
        return STAGES[3] if unread else STAGES[4]
    return STAGES[5] if found == {"added"} else STAGES[6]


def trace(sets, out: Path) -> list[dict]:
    """Saved results against the keys: where wrong notes first go wrong, and how many single figures are right."""
    from pipeline.config import load_config
    from pipeline.extract import iter_results
    from pipeline.ingest.ocr import load_pages
    from evaluation import evaluate as e
    rows, notes = [], []
    for name, folder, config in sets:
        cfg, counts, figures = load_config(config or None), Counter(), Counter()
        results = {r.meta.filing_id: r for r in iter_results(cfg, sorted(key_ids(Path(folder))))}
        keys = {}
        for path in Path(folder).glob("*.json"):
            key = json.loads(path.read_text(encoding="utf-8"))
            keys[e._filing_id(key, path)] = key.get("notes") or []
        place: Counter = Counter()
        for row in (r for r in e.evaluate_full(Path(folder), results.values())["rows"] if r.kind == "reference"):
            note = keys[row.filing_id][place[row.filing_id]]
            place[row.filing_id] += 1
            total = len(e._truth_figures([note]))
            figures["figures"] += total
            figures["figures_wrong"] += min(total, sum("text number" not in d for c in ("name_wrong", "figure_wrong", "figure_missing") for d in row.causes.get(c, [])))
            figures["value_wrong"] += min(total, sum("text number" not in d for c in ("figure_wrong", "figure_missing") for d in row.causes.get(c, [])))
            if "missing_note" in row.causes:
                figures["figures_wrong"] += total
                figures["value_wrong"] += total
            if row.correct:
                counts["right"] += 1
                continue
            first = int(note.get("pdf_page") or 1)
            read = {t for page in load_pages(cfg, row.filing_id).pages[first - 1:first + 2] for line in page.lines for w in line.words for t in tokens(w.text)}
            wanted = {t for body in e._bodies(note) for table in body.get("tables", [])
                      for text in (*table.get("headers", []), *(c for r in table.get("rows", []) for c in r)) for t in tokens(text)}
            where = stage(row.causes, wanted - read)
            counts[where] += 1
            notes.append({"set": name, "stage": where, "label": row.our_label, "filing_id": row.filing_id, "number": row.number, "title": row.title,
                          "causes": "|".join(row.causes), "details": "; ".join(d for v in row.causes.values() for d in v)[:500]})
        rows.append({"set": name, "right": counts["right"], **{s: counts[s] for s in STAGES}, **figures})
    out.mkdir(parents=True, exist_ok=True)
    for file, content in (("trace.csv", rows), ("trace_notes.csv", notes)):
        with (out / file).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, list(content[0]))
            writer.writeheader()
            writer.writerows(content)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["parts", "replay", "trace"])
    parser.add_argument("--set", action="append", required=True, help="NAME=KEYS_FOLDER[:CONFIG]")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only", default="")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--commit", action="append", default=[])
    args = parser.parse_args()
    sets = []
    for text in args.set:
        name, rest = text.split("=", 1)
        folder, _, config = rest.partition(":")
        sets.append((name, folder, config))
    steps = {"replay": lambda: replay(sets, args.commit, args.out, args.workers), "trace": lambda: trace(sets, args.out),
             "parts": lambda: parts(sets, args.out, args.workers, args.only)}
    for row in steps[args.step]():
        print(" | ".join(str(v) for v in row.values()))


if __name__ == "__main__":
    main()
