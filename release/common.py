from __future__ import annotations

import csv
import gzip
import json
import re
from pathlib import Path

from pipeline.config import ROOT, load_config

TABLES = ("filings", "notes", "note_figures")
LABELS = ("good", "likely", "check")
csv.field_size_limit(1 << 30)


class Release:
    """Paths and settings of one release. `exports` is only read; everything made here goes to `out`."""

    def __init__(self, config: str | Path):
        self.cfg = load_config(config)
        self.config = str(config)
        self.settings = self.cfg.get("release") or {}
        for key in ("name", "exports"):
            if not self.settings.get(key):
                raise SystemExit(f"{config}: `release: {key}:` is missing")
        self.data = Path(self.cfg["paths"]["data_dir"])
        self.exports = self.data / self.settings["exports"]
        self.name = self.settings["name"]
        self.out = self.data / "release" / self.name
        self.check = ROOT / "review" / "sealed" / f"hand_check_{self.name}"

    def path(self, name: str) -> Path:
        self.out.mkdir(parents=True, exist_ok=True)
        return self.out / name

    def read(self, name: str, default=None):
        path = self.out / name
        if not path.exists():
            if default is not None:
                return default
            raise SystemExit(f"{path} is missing: run the earlier step first")
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, name: str, value) -> None:
        self.path(name).write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    def rows(self, table: str):
        """The rows of an exported table as dicts, without loading the whole table."""
        with gzip.open(self.exports / f"{table}.csv.gz", "rt", encoding="utf-8-sig", newline="") as handle:
            yield from csv.DictReader(handle)


def fill(template: str, values: dict) -> str:
    """`{{key}}` becomes the value; `<!--if key-->...<!--end-->` stays only if the value is there. A missing key is an error."""
    text = re.sub(r"<!--if (\w+)-->\n?(.*?)<!--end-->\n?", lambda m: m[2] if values.get(m[1]) else "", template, flags=re.S)

    def value(match):
        if match[1] not in values:
            raise KeyError(f"no value for {{{{{match[1]}}}}}")
        return str(values[match[1]])
    return re.sub(r"\{\{(\w+)\}\}", value, text)
