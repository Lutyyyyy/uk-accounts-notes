"""OCR pages -> one checked FilingResult JSON per filing."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from typing import Iterable, Iterator

from .catalog import get_meta, list_filings
from .ingest.ocr import load_pages, load_second
from .model import Document, FilingMeta, FilingResult, Issue, Mark, load_json, save_json
from .profiles import load_profile
from .quality.checks import check, decide_status
from .quality.labels import label_notes
from .quality.strict import doubts
from .quality.years import compare_company
from .sources import load_source
from .structure import build_notes, find_directors, find_marks


def result_path(cfg: dict, filing_id: str) -> Path:
    return Path(cfg["paths"]["data_dir"]) / "results" / filing_id[:2] / f"{filing_id}.json"


def raw_path(cfg: dict, filing_id: str) -> Path:
    return Path(cfg["paths"]["data_dir"]) / "results_raw" / filing_id[:2] / f"{filing_id}.json"


def process(doc: Document, meta: FilingMeta, cfg: dict, marks: list[Mark] | None = None,
            split_by: str | None = None) -> FilingResult:
    """`marks` come from the LLM repair; without them the rules find the headings."""
    result = FilingResult(meta, source=doc.source,
                          split_by="rules" if marks is None else split_by or "haiku")
    structure_marks = find_marks(doc, cfg) if marks is None else marks
    result.notes = build_notes(doc, structure_marks, cfg)
    result.directors_statements, result.directors_report = find_directors(doc, cfg, structure_marks)
    result.issues = check(doc, result.notes, cfg)
    result.missing_notes = label_notes(result.notes, result.issues)
    result.status = decide_status(doc, result.notes, result.issues, cfg)
    result.mentions_convertible, result.convertible_sentences = load_profile(cfg).flag_topics(
        result.notes, result.directors_statements, result.directors_report
    )
    return result


def confirm(result: FilingResult, second: Document | None, cfg: dict) -> None:
    """"good" only for the notes that the second reading alone also gives; the others become "likely"."""
    try:
        others = None if second is None else build_notes(second, find_marks(second, cfg), cfg)
    except ValueError:          # the second reading alone may give no usable headings
        others = []
    result.issues += doubts(result.notes, others)
    result.missing_notes = label_notes(result.notes, result.issues)


def extract_one(cfg: dict, filing_id: str) -> str:
    meta = get_meta(cfg, filing_id)
    try:
        doc = load_pages(cfg, filing_id)
        meta.company = load_source(cfg).company_for(doc, [])[0]
        result = process(doc, meta, cfg)
        if cfg.get("checks", {}).get("confirm_notes", True):
            confirm(result, load_second(cfg, filing_id), cfg)
    except Exception as exc:    # one broken filing must not stop the run; it is recorded as failed
        code = "no_ocr" if isinstance(exc, FileNotFoundError) else "exception"
        result = FilingResult(meta, issues=[Issue(code, f"{type(exc).__name__}: {exc}")])
    save_json(result, raw_path(cfg, filing_id))
    save_json(result, result_path(cfg, filing_id))
    return result.status


def extract_all(cfg: dict, filing_ids: Iterable[str]) -> dict[str, int]:
    try:
        from board import finish as board_finish, report as board_report
    except (ImportError, OSError):
        board_report = lambda *args, **kwargs: None
        board_finish = lambda *args, **kwargs: None
    ids = list(filing_ids)
    done: Counter = Counter()
    board_report("extract", 0, len(ids), label="Extract")
    try:
        with ProcessPoolExecutor(cfg["ocr"]["workers"]) as ex:
            for count, status in enumerate(ex.map(partial(extract_one, cfg), ids, chunksize=20), 1):
                done[status] += 1
                board_report("extract", count, len(ids), done.get("failed", 0), "Extract")
    except BaseException:
        board_finish("extract", "failed")
        raise
    board_finish("extract")
    return dict(done)


def _compare_one(cfg: dict, filing_ids: list[str]) -> Counter:
    results, done = [], Counter()
    for filing_id in filing_ids:
        path = raw_path(cfg, filing_id)
        if path.exists():
            results.append(load_json(FilingResult, path))
        else:
            done["no raw"] += 1
    if cfg.get("checks", {}).get("compare_years", True):
        done += compare_company(results)
    else:                       # comparison off: the final results are the raw ones, for the whole company
        done["copied"] += len(results)
    for result in results:
        save_json(result, result_path(cfg, result.meta.filing_id))
    return done


def compare_all(cfg: dict, filing_ids: Iterable[str]) -> dict[str, int]:
    """Compare neighbouring years of every company that has a filing here, from its raw results, into the final results."""
    try:
        from board import finish as board_finish, report as board_report
    except (ImportError, OSError):
        board_report = lambda *args, **kwargs: None
        board_finish = lambda *args, **kwargs: None
    wanted, companies = set(filing_ids), {}
    for meta in list_filings(cfg):
        companies.setdefault(meta.crn, []).append(meta.filing_id)
    groups = [ids for crn, ids in companies.items() if crn and wanted.intersection(ids)]
    total: Counter = Counter()
    board_report("compare", 0, len(groups), label="Compare years")
    try:
        with ProcessPoolExecutor(cfg["ocr"]["workers"]) as ex:
            for count, done in enumerate(ex.map(partial(_compare_one, cfg), groups, chunksize=10), 1):
                total += done
                board_report("compare", count, len(groups), label="Compare years")
    except BaseException:
        board_finish("compare", "failed")
        raise
    board_finish("compare")
    return dict(total)


def iter_results(cfg: dict, filing_ids: Iterable[str]) -> Iterator[FilingResult]:
    helped = bool(cfg.get("helper", {}).get("use", False))
    for filing_id in filing_ids:
        path = result_path(cfg, filing_id)
        if helped and (other := path.parents[2] / "results_helped" / path.parent.name / path.name).exists():
            path = other
        if path.exists():
            yield load_json(FilingResult, path)
