import sqlite3

from pipeline.catalog import ensure_schema
from pipeline.extract import compare_all, raw_path, result_path
from pipeline.model import Block, FilingMeta, FilingResult, Issue, Note, save_json


def _filing(filing_id, year, rows, issues=()):
    block = Block("table", 1, headers=["", str(year), str(year - 1)], rows=[list(row) for row in rows])
    meta = FilingMeta(filing_id, "01", year=year, period_end=f"{year}-12-31")
    return FilingResult(meta, notes=[Note("3", "Debtors", 1, [block])], issues=list(issues))


def _setup(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    cfg = {"paths": {"data_dir": data_dir}, "ocr": {"workers": 1}}
    ids = ["old_2012", "new_2013"]
    old = _filing(ids[0], 2012, [["Trade", "4,325", "100"], ["Other", "5,325", "200"]], [
        Issue("unsure_figure", "4,325 | 4,825", "warn", 1, 0),
        Issue("unsure_figure", "5,325 | 5,825", "warn", 1, 0),
    ])
    new = _filing(ids[1], 2013, [["Trade", "900", "4,825"], ["Other", "800", "5,325"]])
    with sqlite3.connect(data_dir / "index.sqlite") as con:
        ensure_schema(con)
        con.executemany(
            "INSERT INTO filings (filing_id, crn, year, period_end, pdf_path) VALUES (?, '01', ?, ?, '')",
            [(ids[0], 2012, "2012-12-31"), (ids[1], 2013, "2013-12-31")],
        )
    for result in (old, new):
        save_json(result, raw_path(cfg, result.meta.filing_id))
    return cfg, ids


def _bytes(cfg, ids, path_fn):
    return {filing_id: path_fn(cfg, filing_id).read_bytes() for filing_id in ids}


def test_compare_all_is_repeatable_and_preserves_raw_files(tmp_path):
    cfg, ids = _setup(tmp_path)
    raw_before = _bytes(cfg, ids, raw_path)

    first_counts = compare_all(cfg, ids)
    first_results = _bytes(cfg, ids, result_path)
    second_counts = compare_all(cfg, ids)

    assert first_counts["settled"] == 1
    assert first_counts["doubt cleared"] == 1
    assert second_counts == first_counts
    assert _bytes(cfg, ids, result_path) == first_results
    assert _bytes(cfg, ids, raw_path) == raw_before


def test_comparing_subset_writes_same_results_as_comparing_all(tmp_path):
    cfg, ids = _setup(tmp_path)

    compare_all(cfg, [ids[0]])
    subset_results = _bytes(cfg, ids, result_path)
    compare_all(cfg, ids)

    assert _bytes(cfg, ids, result_path) == subset_results


def test_filing_without_raw_is_counted_and_not_touched(tmp_path):
    cfg, ids = _setup(tmp_path)
    missing = ids[1]
    raw_path(cfg, missing).unlink()
    result_path(cfg, missing).parent.mkdir(parents=True, exist_ok=True)
    result_path(cfg, missing).write_bytes(b"untouched")

    counts = compare_all(cfg, [missing])

    assert counts["no raw"] == 1
    assert result_path(cfg, missing).read_bytes() == b"untouched"


def test_subset_after_changed_raw_equals_fresh_compare(tmp_path):
    """Re-extract one filing (new raw), compare only the other one: final results equal a fresh comparison."""
    cfg, ids = _setup(tmp_path)
    compare_all(cfg, ids)
    changed = _filing(ids[0], 2012, [["Trade", "4,825", "100"], ["Other", "5,325", "200"]])
    save_json(changed, raw_path(cfg, ids[0]))
    compare_all(cfg, [ids[1]])
    after_subset = _bytes(cfg, ids, result_path)

    (tmp_path / "fresh").mkdir()
    fresh_cfg, _ = _setup(tmp_path / "fresh")
    save_json(changed, raw_path(fresh_cfg, ids[0]))
    compare_all(fresh_cfg, ids)
    assert after_subset == _bytes(fresh_cfg, ids, result_path)


def test_comparison_off_copies_raw_over_stale_results(tmp_path):
    cfg, ids = _setup(tmp_path)
    compare_all(cfg, ids)                      # final results now hold settled cells and cleared doubts
    cfg["checks"] = {"compare_years": False}
    counts = compare_all(cfg, [ids[0]])
    assert counts["copied"] == 2
    assert _bytes(cfg, ids, result_path) == _bytes(cfg, ids, raw_path)
