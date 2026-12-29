import pytest
from pathlib import Path

from pipeline.config import load_config
from pipeline.ingest.lines import build_lines
from pipeline.model import *
from pipeline.model import Mark

PAGES = sorted((Path(__file__).parent / "fixtures/pages").glob("*.json.gz"))


@pytest.mark.skipif(not (Path(__file__).parent / "fixtures/pages").exists(), reason="saved pages of real filings are not published")
def test_fixtures_load_and_round_trip(tmp_path):
    assert len(PAGES) == 10
    for p in PAGES:
        doc = load_json(Document, p)
        assert doc.filing_id == p.name.removesuffix(".json.gz")
        assert [x.number for x in doc.pages] == list(range(1, len(doc.pages) + 1))
        save_json(doc, tmp_path / "x.json.gz")
        assert load_json(Document, tmp_path / "x.json.gz") == doc


def test_result_round_trip(tmp_path):
    r = FilingResult(FilingMeta("a", year=2012), notes=[
        Note("1", "T", 3, [Block("text", 3, "hi")], [Subsection("S", 3, [Block("table", 3, headers=["", "£"], rows=[["a", "1"]])])])],
        issues=[Issue("x", page=2)])
    save_json(r, tmp_path / "r.json")
    assert load_json(FilingResult, tmp_path / "r.json") == r
    b = to_benchmark(r.notes)[0]
    assert b["text"] == "hi" and b["subsections"][0]["tables"][0]["rows"] == [["a", "1"]]


def test_split_row_is_joined():
    rows = build_lines([[Word("Cost", 10, 100, 50, 120)], [Word("Next", 10, 130, 50, 150)], [Word("5,400", 400, 103, 450, 122)]])
    assert [r.text for r in rows] == ["Cost 5,400", "Next"]


def test_config():
    assert load_config()["paths"]["data_dir"].is_absolute()


def test_mark_round_trip(tmp_path):
    for m in (Mark("note", 5, 21, "3", "Creditors", [6, 3]), Mark("end", 9, 0)):
        save_json(m, tmp_path / "m.json")
        assert load_json(Mark, tmp_path / "m.json") == m


def test_directors_texts_round_trip(tmp_path):
    r = FilingResult(FilingMeta("a"), directors_statements=[Subsection("", 2, [Block("text", 2, "x")])],
                     directors_report=[Subsection("Going concern", 4)])
    save_json(r, tmp_path / "r.json")
    assert load_json(FilingResult, tmp_path / "r.json") == r
