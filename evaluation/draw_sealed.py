"""Draw filings from the sealed companies for answer keys, once. Prints only counts: nobody working on rules sees which.

python evaluation/draw_sealed.py --config runs/example.yaml [--count 30] [--seed 171]
Every sealed filing has the same chance. Writes eval/sealed/filings.csv (filing_id) and copies the PDFs, numbered, to
eval/sealed/pdf/. eval/ is not in git.
"""
from __future__ import annotations

import argparse
import csv
import random
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pipeline.config import load_config  # noqa: E402


def choose(filing_ids, count: int, seed: int) -> list[str]:
    return random.Random(seed).sample(sorted(filing_ids), count)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=171)
    args = parser.parse_args()
    folder = ROOT / "eval" / "sealed"
    if (folder / "filings.csv").exists():
        sys.exit("already drawn; a draw is made once and kept")
    with (ROOT / "review" / "sealed" / f"companies_{Path(args.config).stem}.csv").open(newline="") as handle:
        sealed = [row["filing_id"] for row in csv.DictReader(handle)]
    index = (Path(load_config(args.config)["paths"]["data_dir"]) / "index.sqlite").resolve()
    with sqlite3.connect(index.as_uri() + "?mode=ro", uri=True) as db:
        paths = dict(db.execute("SELECT filing_id, pdf_path FROM filings").fetchall())
    chosen = choose(sealed, args.count, args.seed)
    (folder / "pdf").mkdir(parents=True, exist_ok=True)
    for number, filing_id in enumerate(chosen, 1):
        shutil.copyfile(paths[filing_id], folder / "pdf" / f"{number:02d}_{filing_id}.pdf")
    with (folder / "filings.csv").open("w", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(["filing_id"])
        out.writerows([filing_id] for filing_id in chosen)
    print(f"drew {len(chosen)} of {len(sealed)} sealed filings, {len({c.split('_')[0] for c in chosen})} companies, seed {args.seed}")


if __name__ == "__main__":
    main()
