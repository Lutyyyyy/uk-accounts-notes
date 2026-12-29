"""Command line. Example for the pilot:

    python -m pipeline index
    python -m pipeline sample
    python -m pipeline run --ids data/pilot.csv
    python -m pipeline score --ids data/pilot.csv --truth benchmark/part1_01-30/json
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter

from .catalog import list_filings
from .config import load_config
from .extract import compare_all, extract_all, iter_results
from .helper.apply import apply_all
from .helper.cases import build_cases
from .ingest.run import ocr_all
from .ingest.sample import select_pilot
from .quality.export import export
from .quality.score import score
from .sources import load_source


def _ids(cfg: dict, path: str | None) -> list[str]:
    if path:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            return [row["filing_id"] for row in csv.DictReader(handle)]
    return [meta.filing_id for meta in list_filings(cfg)]


def _summary(cfg: dict, ids: list[str]) -> dict:
    groups = {"2009-2014": Counter(), "other years": Counter()}
    codes: Counter = Counter()
    for result in iter_results(cfg, ids):
        early = result.meta.year in range(2009, 2015)
        groups["2009-2014" if early else "other years"][result.status] += 1
        codes.update({f"{i.severity}: {i.code}" for i in result.issues})
    return {"status": {k: dict(v) for k, v in groups.items()}, "filings with issue": dict(codes.most_common())}


def main() -> None:
    parser = argparse.ArgumentParser(prog="pipeline", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["index", "sample", "ocr", "extract", "compare", "export", "run", "summary", "score",
                                         "helper-cases", "helper-apply"],
                        help="run = ocr + extract + compare + export")
    parser.add_argument("--ids", help="CSV with a filing_id column; default: every indexed filing")
    parser.add_argument("--truth", help="folder with checked JSON files, for score")
    parser.add_argument("--config")
    args = parser.parse_args()
    cfg = load_config(args.config)
    show = lambda value: print(json.dumps(value, indent=1, ensure_ascii=False), flush=True)

    if args.step == "index":
        return show(load_source(cfg).build_index(cfg))
    if args.step == "sample":
        return show({"selected": len(select_pilot(cfg))})
    ids = _ids(cfg, args.ids)
    if args.step == "helper-cases":
        return show(build_cases(cfg, ids))
    if args.step == "helper-apply":
        return show(apply_all(cfg, ids))
    if args.step in {"ocr", "run"}:
        show(ocr_all(cfg, ids))
    if args.step in {"extract", "run"}:
        show(extract_all(cfg, ids))
    if args.step in {"compare", "extract", "run"}:      # with compare_years off this copies raw to final
        show(compare_all(cfg, ids))
    if args.step in {"export", "run"}:
        show(export(iter_results(cfg, ids), cfg["paths"]["data_dir"] / "exports", cfg, total=len(ids)))
    if args.step in {"summary", "run", "extract"}:
        show(_summary(cfg, ids))
    if args.step == "score":
        print(score(iter_results(cfg, ids), args.truth)["report"])


if __name__ == "__main__":
    main()
