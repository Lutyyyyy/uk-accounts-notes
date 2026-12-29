"""Split a run into tiles of whole companies, and seal a share of companies for the final quality check.

python evaluation/tiles.py --config runs/example.yaml [--size 10000] [--sealed 0.01] [--seed 170]

Writes, next to the run's data folder:
    tiles/tile_01.csv ...   filing_id, crn: every indexed filing once, all years of a company in one tile,
                            companies in a fixed random order, about --size filings per tile
    tiles/pilot.csv         the first whole companies of tile 01, about 1,000 filings
and in the project:
    review/sealed/companies_<run>.csv   filing_id, crn of the sealed companies (still read and built like all
                                        others, but never drawn for a review round)
Refuses to overwrite existing tiles or a sealed list: a draw is made once and kept.
"""
from __future__ import annotations

import argparse
import csv
import random
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline.config import load_config  # noqa: E402


def _write(path: Path, rows: list[tuple[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(["filing_id", "crn"])
        out.writerows(rows)


def make_tiles(by_company: dict[str, list[str]], size: int, seed: int) -> list[list[tuple[str, str]]]:
    companies = sorted(by_company)
    random.Random(seed).shuffle(companies)
    tiles, current = [], []
    for crn in companies:
        current += [(fid, crn) for fid in sorted(by_company[crn])]
        if len(current) >= size:
            tiles.append(current)
            current = []
    if current:
        tiles.append(current)
    return tiles


def seal(by_company: dict[str, list[str]], share: float, seed: int) -> list[tuple[str, str]]:
    companies = sorted(by_company)
    chosen = sorted(random.Random(seed + 1).sample(companies, round(len(companies) * share)))
    return [(fid, crn) for crn in chosen for fid in sorted(by_company[crn])]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--size", type=int, default=10000)
    parser.add_argument("--sealed", type=float, default=0.01)
    parser.add_argument("--seed", type=int, default=170)
    args = parser.parse_args()
    cfg = load_config(args.config)
    data_dir = Path(cfg["paths"]["data_dir"])
    run = Path(args.config).stem
    tiles_dir = data_dir.parent / "tiles"
    sealed_path = ROOT / "review" / "sealed" / f"companies_{run}.csv"
    if tiles_dir.exists() or sealed_path.exists():
        sys.exit(f"already drawn: {tiles_dir} or {sealed_path}; a draw is made once and kept")

    con = sqlite3.connect(data_dir / "index.sqlite")
    by_company: dict[str, list[str]] = defaultdict(list)
    for fid, crn in con.execute("SELECT filing_id, crn FROM filings"):
        by_company[crn].append(fid)

    tiles = make_tiles(by_company, args.size, args.seed)
    tiles_dir.mkdir()
    for number, rows in enumerate(tiles, 1):
        _write(tiles_dir / f"tile_{number:02d}.csv", rows)
    pilot, seen = [], set()
    for fid, crn in tiles[0]:
        if len(pilot) >= 1000 and crn not in seen:
            break
        pilot.append((fid, crn))
        seen.add(crn)
    _write(tiles_dir / "pilot.csv", pilot)

    sealed = seal(by_company, args.sealed, args.seed)
    sealed_path.parent.mkdir(parents=True, exist_ok=True)
    _write(sealed_path, sealed)
    print(f"{len(tiles)} tiles, sizes {[len(t) for t in tiles]}; pilot {len(pilot)} filings; "
          f"sealed {len({c for _, c in sealed})} companies, {len(sealed)} filings")


if __name__ == "__main__":
    main()
