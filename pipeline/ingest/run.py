"""Parallel, resumable OCR runner."""
from __future__ import annotations

import concurrent.futures
import time
from collections import Counter, deque
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing
from pathlib import Path

from ..model import Document, load_json, save_json
from ..catalog import connect, ensure_schema
from .dashes import find_dashes
from .merge import merge
from .ocr import ocr_pdf
from .tiebreak import reread
from .vision import available, build_tool, vision_pdf


def _output_path(data_dir: Path, crn: str, filing_id: str) -> Path:
    return data_dir / "pages" / crn[:2] / f"{filing_id}.json.gz"


def _second_path(data_dir: Path, crn: str, filing_id: str) -> Path:
    return data_dir / "pages_second" / crn[:2] / f"{filing_id}.json.gz"


def _third_path(second_path: str) -> Path:
    return Path(second_path.replace("/pages_second/", "/pages_third/"))


def _second_on(cfg: dict) -> bool:
    return cfg.get("second_ocr", {}).get("mode") == "vision" and available()


def _run_one(pdf_path: str, output_path: str, cfg: dict, second_path: str = "") -> tuple[int, float]:
    """First OCR if it is not saved yet, then the second one. Each is saved as soon as it is done."""
    started = time.monotonic()
    if Path(output_path).is_file():
        doc = load_json(Document, output_path)
    else:
        doc = ocr_pdf(pdf_path, cfg)
        save_json(doc, output_path)
    if second_path:
        second = vision_pdf(pdf_path, doc, cfg)
        joined, _ = merge(doc, second, cfg)
        third = reread(pdf_path, joined, cfg)
        if cfg["second_ocr"].get("nil_dashes", True):
            third.dashes = find_dashes(pdf_path, joined)
        save_json(third, _third_path(second_path))
        save_json(second, second_path)      # last: its presence means that both are there
    return len(doc.pages), time.monotonic() - started


def _set_state(cfg: dict, filing_id: str, state: str, error: str = "") -> None:
    with closing(connect(cfg)) as con, con:
        con.execute(
            "UPDATE filings SET ocr_state = ?, ocr_error = ? WHERE filing_id = ?",
            (state, error, filing_id),
        )


def _select_rows(cfg: dict, filing_ids, limit: int | None) -> list[dict]:
    data_dir = Path(cfg["paths"]["data_dir"])
    with closing(connect(cfg)) as con, con:
        ensure_schema(con)
        if filing_ids is None:
            sql = "SELECT filing_id, crn, pdf_path, ocr_state FROM filings ORDER BY filing_id"
            rows = con.execute(sql).fetchall()
        else:
            ids = list(dict.fromkeys(filing_ids))
            if not ids:
                return []
            con.execute("CREATE TEMP TABLE requested_ids (filing_id TEXT PRIMARY KEY)")
            con.executemany("INSERT INTO requested_ids VALUES (?)", ((item,) for item in ids))
            rows = con.execute(
                """
                SELECT f.filing_id, f.crn, f.pdf_path, f.ocr_state
                FROM filings AS f JOIN requested_ids AS r USING (filing_id)
                ORDER BY f.filing_id
                """
            ).fetchall()

        selected = []
        for raw in rows:
            row = dict(raw)
            output = _output_path(data_dir, row["crn"], row["filing_id"])
            second = not _second_on(cfg) or _second_path(data_dir, row["crn"], row["filing_id"]).is_file()
            if row["ocr_state"] != "done" or not output.is_file() or not second:
                selected.append(row)
                if limit is not None and len(selected) >= int(limit):
                    break
        return selected


def ocr_all(cfg: dict, filing_ids=None, limit=None) -> dict:
    """OCR unfinished filings, recovering once from a killed worker pool."""
    try:
        from board import finish as board_finish, report as board_report
    except (ImportError, OSError):
        board_report = lambda *args, **kwargs: None
        board_finish = lambda *args, **kwargs: None
    data_dir = Path(cfg["paths"]["data_dir"])
    rows = _select_rows(cfg, filing_ids, limit)
    if not rows:
        board_report("ocr", 0, 0, label="OCR")
        board_finish("ocr")
        return {
            "selected": 0, "done": 0, "failed": 0, "pages": 0,
            "seconds": 0.0, "pages_per_second": 0.0,
        }

    if _second_on(cfg):
        build_tool(cfg)     # once, before the workers need it
    workers = max(1, int(cfg["ocr"]["workers"]))
    selected, done, failed, pages = len(rows), 0, 0, 0
    board_report("ocr", 0, selected, label="OCR")
    started = last_report = time.monotonic()
    pending = deque(rows)
    crash_retries: Counter[str] = Counter()
    executor = concurrent.futures.ProcessPoolExecutor(max_workers=workers)
    futures: dict[concurrent.futures.Future, dict] = {}

    def restart_pool(submission_row: dict | None = None) -> None:
        nonlocal executor
        affected = list(futures.values())
        retry_rows = affected + ([submission_row] if submission_row else [])
        if any(crash_retries[row["filing_id"]] >= 1 for row in retry_rows):
            raise BrokenProcessPool("worker pool failed twice; affected filings left unchanged")
        for row in retry_rows:
            crash_retries[row["filing_id"]] += 1
        futures.clear()
        executor.shutdown(wait=False, cancel_futures=True)
        for row in reversed(affected):
            pending.appendleft(row)
        executor = concurrent.futures.ProcessPoolExecutor(max_workers=workers)

    try:
        while pending or futures:
            while pending and len(futures) < workers * 2:
                row = pending[0]
                output = _output_path(data_dir, row["crn"], row["filing_id"])
                try:
                    second = str(_second_path(data_dir, row["crn"], row["filing_id"])) if _second_on(cfg) else ""
                    future = executor.submit(_run_one, row["pdf_path"], str(output), cfg, second)
                except BrokenProcessPool:
                    restart_pool(row)
                    continue
                pending.popleft()
                futures[future] = row

            completed, _ = concurrent.futures.wait(
                futures, timeout=1, return_when=concurrent.futures.FIRST_COMPLETED
            )
            pool_restarted = False
            for future in completed:
                row = futures[future]
                try:
                    page_count, _elapsed = future.result()
                except BrokenProcessPool:
                    restart_pool()
                    pool_restarted = True
                    break
                except Exception as exc:
                    del futures[future]
                    failed += 1
                    _set_state(cfg, row["filing_id"], "failed", f"{type(exc).__name__}: {exc}"[:2000])
                else:
                    del futures[future]
                    done += 1
                    pages += page_count
                    _set_state(cfg, row["filing_id"], "done")
            if pool_restarted:
                continue

            now = time.monotonic()
            if now - last_report >= 30:
                elapsed = max(now - started, 0.001)
                rate = (done + failed) * 60 / elapsed
                remaining = selected - done - failed
                eta = remaining / rate * 60 if rate else float("inf")
                print(
                    f"OCR {done + failed}/{selected}: {rate:.1f} filings/min, "
                    f"ETA {eta / 60:.1f} min, failures {failed}",
                    flush=True,
                )
                board_report("ocr", done, selected, failed, "OCR")
                last_report = now
    except BaseException:
        for future in futures:
            future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        board_finish("ocr", "failed")
        raise
    else:
        executor.shutdown()

    elapsed = time.monotonic() - started
    board_report("ocr", done, selected, failed, "OCR")
    board_finish("ocr")
    return {
        "selected": selected,
        "done": done,
        "failed": failed,
        "pages": pages,
        "seconds": round(elapsed, 3),
        "pages_per_second": round(pages / elapsed, 3) if elapsed else 0.0,
    }
