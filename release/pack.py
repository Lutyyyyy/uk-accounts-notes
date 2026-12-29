"""One zip with everything, checked by unpacking it again."""
from __future__ import annotations

import gzip
import hashlib
import shutil
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import TABLES, Release


def digest(handle) -> str:
    return hashlib.file_digest(handle, "sha256").hexdigest()


def pack(release: Release) -> Path:
    target = release.path(f"{release.name}.zip")
    if target.exists():
        raise SystemExit(f"{target} exists already; rename it or choose another release name")
    with tempfile.TemporaryDirectory(dir=release.out) as folder:
        def unpack(table):
            path = Path(folder) / f"{table}.csv"
            with gzip.open(release.exports / f"{table}.csv.gz", "rb") as source, path.open("wb") as out:
                shutil.copyfileobj(source, out, 1 << 20)
            return f"csv/{table}.csv", path
        with ThreadPoolExecutor(3) as pool:
            files = dict(pool.map(unpack, TABLES))
        files |= {f"stata/{t}.dta": release.out / "stata" / f"{t}.dta" for t in TABLES}
        files |= {"README.txt": release.out / "README.txt", "info_sheet.pdf": release.out / "info_sheet.pdf"}
        if (excel := release.exports / "filings.xlsx").exists():
            files["filings.xlsx"] = excel
        if absent := [name for name, path in files.items() if not path.exists()]:
            raise SystemExit(f"missing: {', '.join(absent)}")
        part = target.with_suffix(".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path in files.items():
                archive.write(path, f"{release.name}/{name}")

        def equal(name):
            with zipfile.ZipFile(part) as archive, archive.open(f"{release.name}/{name}") as packed, files[name].open("rb") as original:
                return digest(packed) == digest(original)
        with ThreadPoolExecutor(6) as pool:
            wrong = [name for name, same in zip(files, pool.map(equal, files)) if not same]
        if wrong:
            raise SystemExit(f"not the same after unpacking: {', '.join(wrong)}")
    part.rename(target)
    print(f"{target}  {target.stat().st_size / 1e6:.0f} MB, {len(files)} files, each the same after unpacking")
    return target
