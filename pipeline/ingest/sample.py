"""Select a reproducible, stratified OCR pilot."""
from __future__ import annotations

import csv
import random
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from ..catalog import connect


def _account_group(description: str) -> str:
    text = description.lower()
    if "micro" in text or "dormant" in text:
        return "micro_dormant"
    if "small" in text or "abridged" in text or "total-exemption" in text:
        return "small"
    return "full_larger"


def _strata(row: dict) -> dict[str, str]:
    year = row["year"]
    return {
        "year_group": "2009_2014" if year is not None and 2009 <= year <= 2014 else "other",
        "account_group": _account_group(row["account_type"]),
        "format_group": "electronic" if row["barcode"].upper().startswith("X") else "paper_looking",
        "page_group": "short" if row["pdf_pages"] <= 5 else ("medium" if row["pdf_pages"] <= 15 else "long"),
    }


def _read_must_include(path_value, base: Path) -> list[str]:
    if not path_value:
        return []
    path = Path(path_value)
    if not path.is_absolute():
        path = base / path
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return [row["filing_id"] for row in csv.DictReader(handle) if row.get("filing_id")]


def select_pilot(cfg: dict) -> list[str]:
    settings = cfg["sample"]
    target = int(settings["size"])
    early_target = int(settings["years_2009_2014"])
    rng = random.Random(int(settings["seed"]))
    with closing(connect(cfg)) as con:
        rows = [dict(row) for row in con.execute("SELECT * FROM filings WHERE preferred = 1")]
    by_id = {row["filing_id"]: row for row in rows}
    chosen: list[dict] = []
    company_counts: Counter[str] = Counter()
    project_root = Path(cfg["paths"]["data_dir"]).parent
    for filing_id in dict.fromkeys(_read_must_include(settings.get("must_include"), project_root)):
        if filing_id not in by_id:
            raise KeyError(f"must_include filing not indexed: {filing_id}")
        row = by_id[filing_id]
        if company_counts[row["crn"]] >= 2:
            raise ValueError(f"must_include has more than two filings for {row['crn']}")
        chosen.append(row)
        company_counts[row["crn"]] += 1

    if len(chosen) > target:
        raise ValueError("must_include is larger than the pilot sample")

    chosen_ids = {row["filing_id"] for row in chosen}
    wanted = {"2009_2014": early_target, "other": target - early_target}
    already = Counter(_strata(row)["year_group"] for row in chosen)
    for group, count in already.items():
        if count > wanted[group]:
            raise ValueError(f"must_include exceeds the quota for {group}")
    buckets: dict[str, dict[tuple[str, str, str], list[dict]]] = {
        "2009_2014": defaultdict(list), "other": defaultdict(list)
    }
    for row in rows:
        if row["filing_id"] in chosen_ids:
            continue
        strata = _strata(row)
        key = (strata["account_group"], strata["format_group"], strata["page_group"])
        buckets[strata["year_group"]][key].append(row)
    for group in buckets.values():
        for candidates in group.values():
            rng.shuffle(candidates)

    for year_group in ("2009_2014", "other"):
        keys = sorted(buckets[year_group])
        rng.shuffle(keys)
        needed = wanted[year_group] - already[year_group]
        while needed > 0:
            progress = False
            for key in keys:
                candidates = buckets[year_group][key]
                while candidates and company_counts[candidates[-1]["crn"]] >= 2:
                    candidates.pop()
                if candidates:
                    row = candidates.pop()
                    chosen.append(row)
                    company_counts[row["crn"]] += 1
                    needed -= 1
                    progress = True
                    if needed == 0:
                        break
            if not progress:
                raise ValueError(f"not enough eligible filings in {year_group}")

    output = Path(cfg["paths"]["data_dir"]) / "pilot.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        fieldnames = ["filing_id", "year_group", "account_group", "format_group", "page_group"]
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in chosen:
            writer.writerow({"filing_id": row["filing_id"], **_strata(row)})
    return [row["filing_id"] for row in chosen]
