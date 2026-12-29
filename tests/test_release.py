import gzip
import json
import zipfile

import pytest

from release import hand_check, pack
from release.common import Release, fill
from release.facts import _numbers
from release.sheet import TEMPLATES, values


def test_fill_blocks_and_missing_values():
    assert fill("a{{x}}<!--if yes-->b<!--end--><!--if no-->c{{nothing}}<!--end-->", {"x": 1, "yes": True, "no": ""}) == "a1b"
    with pytest.raises(KeyError):
        fill("{{unknown}}", {})


def test_numbers_of_missing_notes():
    assert [_numbers(x) for x in ("", "3", "3, 4", "3; 4;")] == [0, 1, 2, 2]


def _pool():
    return [(f"{c:08}_2012_x{i}", i, label, 1, 1) for c in range(40) for i, label in enumerate(("good", "likely", "likely", "check"))]


def test_choose_one_note_per_company_and_repeatable():
    wanted = {"good": 10, "likely": 15, "check": 5}
    chosen = hand_check.choose(_pool(), wanted, 7)
    assert {x: sum(n[2] == x for n in chosen) for x in wanted} == wanted
    assert len({hand_check.company(n[0]) for n in chosen}) == 30
    assert chosen == hand_check.choose(_pool(), wanted, 7) != hand_check.choose(_pool(), wanted, 8)
    with pytest.raises(SystemExit):
        hand_check.choose(_pool(), {"good": 41}, 7)


def _answers(codes):
    return [{"id": f"N{i}", "filing_id": "f", "codes": c} for i, c in enumerate(codes)]


def test_measure_counts_strictly_and_weights_by_label():
    labels = [{"id": f"N{i}", "filing_id": "f", "label": x} for i, x in enumerate(["good", "good", "likely", "likely", "check"])]
    weights = {"good": 50, "likely": 40, "check": 10}
    m = hand_check.measure(_answers(["correct", "heading_row", "correct", "unsure", "amount_wrong; name_wrong"]), labels, weights, rounds=200)
    assert m["right"] == 3 and m["labels"]["likely"]["right"] == 1
    assert m["all"] == pytest.approx(.5 * 1 + .4 * .5 + .1 * 0)
    assert m["all_range"][0] <= m["all"] <= m["all_range"][1]
    assert m["faults"]["name_wrong"] == 1
    for wrong in (["correct"] * 4, ["correct"] * 4 + [""]):
        with pytest.raises(SystemExit):
            hand_check.measure(_answers(wrong), labels, weights, rounds=10)


def test_wilson():
    low, high = hand_check.wilson(53, 55)
    assert (round(low, 2), round(high, 2)) == (.88, .99)


@pytest.fixture
def release(tmp_path):
    config = tmp_path / "run.yaml"
    config.write_text(f"paths:\n  data_dir: {tmp_path}\nrelease:\n  name: demo\n  exports: exports\n  title: A <b> title\n", encoding="utf-8")
    (tmp_path / "exports").mkdir()
    for table in ("filings", "notes", "note_figures"):
        with gzip.open(tmp_path / "exports" / f"{table}.csv.gz", "wt", encoding="utf-8") as handle:
            handle.write(f"FilingID\n{table}\n")
    made = Release(config)
    counts = {"rows": 4, "good": 1, "likely": 1, "companies": 2, "first_year": 2010, "last_year": 2011, "preferred": 3}
    made.write("facts.json", {"tables": {"filings": counts, "notes": {"rows": 5}, "note_figures": {"rows": 6}}, "pages": 9, "notes": 2})
    return made


def test_templates_work_without_accuracy_helper_or_example(release):
    page = fill((TEMPLATES / "info_sheet.html").read_text(encoding="utf-8"), values(release))
    assert "A &lt;b&gt; title" in page and "{{" not in page and "<!--if" not in page
    assert "Haiku" not in page and "How this was measured" not in page
    text = fill((TEMPLATES / "README.txt").read_text(encoding="utf-8"), values(release, plain=True))
    assert "A <b> title" in text and "Haiku" not in text and "Accuracy" not in text


def test_pack_checks_and_never_overwrites(release):
    for name in ("README.txt", "info_sheet.pdf"):
        release.path(name).write_text(name)
    with pytest.raises(SystemExit, match="missing"):
        pack.pack(release)
    release.path("stata").mkdir()
    for table in ("filings", "notes", "note_figures"):
        (release.path("stata") / f"{table}.dta").write_text(table)
    target = pack.pack(release)
    with zipfile.ZipFile(target) as archive:
        assert archive.read("demo/csv/notes.csv") == b"FilingID\nnotes\n" and len(archive.namelist()) == 8
    with pytest.raises(SystemExit, match="exists"):
        pack.pack(release)


def test_a_config_without_release_block_is_refused(tmp_path):
    config = tmp_path / "x.yaml"
    config.write_text(json.dumps({"paths": {"data_dir": str(tmp_path)}}))
    with pytest.raises(SystemExit):
        Release(config)
