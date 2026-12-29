from __future__ import annotations

import csv
import json
import shutil
import subprocess
from pathlib import Path

import pymupdf
import pytest

from pipeline.model import Block, FilingMeta, FilingResult, Line, Mark, Note, Page, Document, Word, to_dict
from evaluation import check_page


def png(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=100, height=150)
    page.insert_text((10, 20), "scan")
    page.get_pixmap().save(path)
    doc.close()


def note(text: str = "Some text") -> Note:
    return Note("3", "Debtors", 4, [Block("text", 4, text=text), Block("table", 4, headers=["", "2020"], rows=[["Total", "12"]])])


def items(path: Path, **changes) -> Path:
    picture = path.parent / "scan.png"
    png(picture)
    data = {
        "name": "round1",
        "question": "Correct?",
        "items": [{"id": "N001", "filing_id": "f1", "group": "g", "number": "3", "title": "Debtors", "scans": [{"path": picture.name}], "note": to_dict(note())}],
    }
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_build_is_self_contained_and_script_text_is_harmless(tmp_path):
    source = items(tmp_path / "items.json")
    data = json.loads(source.read_text())
    data["items"][0]["note"] = to_dict(note("hello </script><script>bad()</script>"))
    source.write_text(json.dumps(data), encoding="utf-8")

    out = check_page.build(source)
    page = out.read_text(encoding="utf-8")

    assert "data:image/png;base64," in page
    assert page.lower().count("</script>") == 1
    assert "hello \\u003c/script\\u003e" in page
    assert "check-page:round1:" in page


@pytest.mark.parametrize(
    "change,message",
    [
        ({"items": [{"id": "x"}, {"id": "x"}]}, "item ids"),
        ({"options": [{"key": "1", "code": "a", "label": "A"}, {"key": "1", "code": "b", "label": "B"}]}, "option keys"),
    ],
)
def test_duplicate_ids_or_keys_are_refused(tmp_path, change, message):
    source = items(tmp_path / "items.json", **change)
    with pytest.raises(ValueError, match=message):
        check_page.build(source)


def test_cut_falls_back_to_whole_page(monkeypatch):
    doc = Document("f1", "pdf", [Page(4, 100, 100, [Line([Word("3", 0, 20, 2, 22)])])])
    monkeypatch.setattr(check_page, "load_pages", lambda cfg, filing_id: doc)
    monkeypatch.setattr(check_page, "find_marks", lambda doc, cfg: [])
    entry = {"filing_id": "f1", "page": 4, "pictures": ["a.png"]}
    assert check_page._scan_cuts(entry, note(), {}) == [{"path": "pictures/a.png", "caption": "PDF page 4"}]


def test_before_after_changed_cell_logic_is_in_page(tmp_path):
    source = items(tmp_path / "items.json")
    data = json.loads(source.read_text())
    data["items"][0].pop("note")
    data["items"][0]["before"] = to_dict(note())
    data["items"][0]["after"] = to_dict(Note("3", "Debtors", 4, [Block("table", 4, headers=["", "2020"], rows=[["Total", "13"]])]))
    source.write_text(json.dumps(data), encoding="utf-8")
    page = check_page.build(source).read_text()
    assert "function changed(" in page
    assert "c.classList.add('changed')" in page


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_exported_javascript_toggles_and_exports_csv():
    data = {
        "name": "round",
        "storage_key": "test",
        "options": check_page.DEFAULT_OPTIONS,
        "items": [{"id": "N1", "filing_id": "f", "group": "g", "number": "3", "title": "T"}],
    }
    definitions = check_page.JS.split("options.forEach", 1)[0].replace("__DATA__", check_page._safe_json(data))
    script = definitions + "\npersist=()=>{};render=()=>{};toggle('correct');toggle('amount_wrong');toggle('amount_missing');answer(items[0]).comment='yes';console.log(JSON.stringify({codes:answer(items[0]).codes,csv:csvText()}));"
    run = subprocess.run(["node", "-e", script], text=True, capture_output=True, check=True)
    result = json.loads(run.stdout)
    assert result["codes"] == ["amount_wrong", "amount_missing"]
    assert '"amount_wrong; amount_missing"' in result["csv"]
    assert result["csv"].startswith("\ufeffid,filing_id,group,number,title,codes,options,comment")


def test_served_page_has_serial_saving_and_finish_mode(tmp_path):
    page = check_page.build(items(tmp_path / "items.json")).read_text(encoding="utf-8")
    assert "const SAVED_ANSWERS={};" in page
    assert "if(sending)return" in page
    assert "sendAgain=true" in page
    assert "SERVED?'Finish':'Export CSV'" in page
    assert "Finish anyway?" in page


def test_adapter_selection_is_repeatable_and_keeps_all_differences(tmp_path, monkeypatch):
    folder = tmp_path / "round"
    pictures = folder / "pictures"
    pictures.mkdir(parents=True)
    png(pictures / "p.png")
    entries = [{"id": f"N{i:03}", "group": "g", "filing_id": "f1", "index": 0, "number": "3", "title": "Debtors", "page": 4, "pictures": ["p.png"]} for i in range(20)]
    (folder / "sample.json").write_text(json.dumps({"notes": entries}))
    with (folder / "differences.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "verdict", "details"])
        writer.writeheader()
        for i, entry in enumerate(entries):
            writer.writerow({"id": entry["id"], "verdict": "different" if i < 2 else "not read yet" if i == 2 else "same", "details": "why"})
    result = FilingResult(FilingMeta("f1", crn="123", year=2020), notes=[note()])
    monkeypatch.setattr(check_page, "load_config", lambda path=None: {})
    monkeypatch.setattr(check_page, "iter_results", lambda cfg, ids: iter([result]))
    monkeypatch.setattr(check_page, "_scan_cuts", lambda entry, note, cfg: [{"path": "pictures/p.png"}])

    first, _ = check_page.from_sample(folder)
    chosen1 = [x["id"] for x in json.loads(first.read_text())["items"]]
    second, _ = check_page.from_sample(folder)
    chosen2 = [x["id"] for x in json.loads(second.read_text())["items"]]

    assert chosen1 == chosen2
    assert {"N000", "N001"} <= set(chosen1)
    assert "N002" not in chosen1
    assert len(chosen1) == 7  # both differences plus the minimum five agreements


def test_config_recorded_by_the_sampler_is_relative_to_the_project(tmp_path):
    found = check_page._recorded_config({"config": "runs/example.yaml"}, tmp_path / "review/round1/sample.json", None)
    assert Path(found) == check_page.ROOT / "runs/example.yaml"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_changed_paragraph_is_marked():
    data = {"name": "r", "storage_key": "t", "options": check_page.DEFAULT_OPTIONS, "items": []}
    script = check_page.JS.split("options.forEach", 1)[0].replace("__DATA__", check_page._safe_json(data))
    script += "\nconst o={blocks:[{type:'text',text:'a'}]};console.log(changedText(o,0,0,'a'),changedText(o,0,0,'b'),changedText(null,0,0,'b'))"
    run = subprocess.run(["node", "-e", script], text=True, capture_output=True, check=True)
    assert run.stdout.split() == ["false", "true", "false"]


def test_cut_of_the_only_page_and_of_the_last_note(monkeypatch):
    lines = [Line([Word("1", 0, 10, 2, 12)]), Line([Word("2", 0, 60, 2, 62)])]
    doc = Document("f1", "pdf", [Page(1, 100, 100, lines)])
    monkeypatch.setattr(check_page, "load_pages", lambda cfg, filing_id: doc)
    monkeypatch.setattr(check_page, "find_marks", lambda doc, cfg: [Mark("note", 1, 0, "1", "A"), Mark("note", 1, 1, "2", "B")])
    entry = {"filing_id": "f1", "page": 1, "pictures": ["a.png"]}
    first = check_page._scan_cuts(entry, Note("1", "A", 1), {})[0]
    last = check_page._scan_cuts(entry, Note("2", "B", 1), {})[0]
    assert (first["top"], first["bottom"]) == (.1, .6)
    assert last["top"] == .6 and "bottom" not in last
