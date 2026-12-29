from __future__ import annotations

import argparse
import csv
import json

import pytest

from pipeline.model import Block, FilingMeta, FilingResult, Note, Subsection
from evaluation import evaluate
from evaluation.evaluate import _guard, evaluate_bronze, evaluate_full, evaluate_sealed


def reference(number="1", title="Accounting policies"):
    words = " ".join(f"word{i}" for i in range(40))
    return {
        "file_name": "filing-a.pdf",
        "company": "Example",
        "year_end": "31 December 2023",
        "has_notes": "yes",
        "notes": [{
            "note_number": number,
            "note_title": title,
            "pdf_page": 4,
            "text": f"{words} The balance was 25 pounds.",
            "tables": [{
                "label": "Balances", "unit": "£", "headers": ["Item", "Current"],
                "rows": [["Cash", "100"], ["Narrative row", "n/a"]],
            }],
            "subsections": [{"heading": "Basis", "pdf_page": 4, "text": "Prepared carefully.", "tables": []}],
        }],
    }


def result(number="1", title="Accounting policies"):
    truth = reference(number, title)["notes"][0]
    note = Note(
        number, title, 4,
        [Block("text", 4, text=truth["text"]),
         Block("table", 4, label="Balances", unit="£", headers=["Item", "Current"],
               rows=[["Cash", "100"], ["Narrative row", "n/a"]])],
        [Subsection("Basis", 4, [Block("text", 4, text="Prepared carefully.")])],
    )
    return FilingResult(FilingMeta("filing-a", crn="123"), status="ok", notes=[note])


def scored(tmp_path, truth=None, actual=None):
    (tmp_path / "truth.json").write_text(json.dumps(truth or reference()))
    return evaluate_full(tmp_path, [actual or result()])


def causes(summary):
    return set(summary["rows"][0].causes)


def test_perfect_copy_is_fully_correct(tmp_path):
    summary = scored(tmp_path)
    assert summary["notes_correct"] == 1
    assert summary["filings_correct"] == 1
    assert causes(summary) == set()


def test_number_rule(tmp_path):
    actual = result(number="2")
    assert "number" in causes(scored(tmp_path, actual=actual))


def test_title_rule(tmp_path):
    actual = result(title="Accounting polity")
    assert "title" in causes(scored(tmp_path, actual=actual))


def test_subsection_rule(tmp_path):
    actual = result()
    actual.notes[0].subsections[0].heading = "Basal"
    assert causes(scored(tmp_path, actual=actual)) == {"subsections"}


def test_wrong_figure_and_invented_number_are_wrong(tmp_path):
    actual = result()
    actual.notes[0].blocks[1].rows[0][1] = "101"
    found = causes(scored(tmp_path, actual=actual))
    assert "figure_wrong" in found and "added" in found


def test_missing_figure_rule(tmp_path):
    actual = result()
    actual.notes[0].blocks[1].rows[0][1] = ""
    assert "figure_missing" in causes(scored(tmp_path, actual=actual))


def test_figure_name_rule(tmp_path):
    actual = result()
    actual.notes[0].blocks[1].headers[1] = "Curried"
    assert "name_wrong" in causes(scored(tmp_path, actual=actual))


def test_text_number_multiset_is_checked(tmp_path):
    actual = result()
    actual.notes[0].blocks[0].text = actual.notes[0].blocks[0].text.replace("25", "26")
    found = causes(scored(tmp_path, actual=actual))
    assert {"figure_missing", "figure_wrong", "added"} <= found


def test_row_without_figure_may_not_be_missing(tmp_path):
    actual = result()
    actual.notes[0].blocks[1].rows.pop()
    assert "row_missing" in causes(scored(tmp_path, actual=actual))


def test_text_below_95_percent_is_wrong(tmp_path):
    actual = result()
    actual.notes[0].blocks[0].text = "brief replacement"
    assert "text" in causes(scored(tmp_path, actual=actual))


def test_invented_sentence_is_added_while_misread_word_is_not(tmp_path):
    actual = result()
    actual.notes[0].blocks[0].text += " Completely invented sentence here."
    assert "added" in causes(scored(tmp_path, actual=actual))

    actual = result()
    actual.notes[0].blocks[0].text = actual.notes[0].blocks[0].text.replace("balance", "balence")
    assert causes(scored(tmp_path, actual=actual)) == set()


def test_two_notes_merged_leaves_one_missing(tmp_path):
    truth = reference()
    second = json.loads(json.dumps(truth["notes"][0]))
    second["note_number"], second["note_title"] = "2", "Employees"
    truth["notes"].append(second)
    summary = scored(tmp_path, truth=truth)
    assert summary["notes"] == 2
    assert any("missing_note" in row.causes for row in summary["rows"])


def test_extra_note_is_counted_separately(tmp_path):
    actual = result()
    actual.notes.append(Note("2", "Employees", 5))
    summary = scored(tmp_path, actual=actual)
    assert summary["extra_notes"] == 1
    assert summary["rows"][-1].kind == "extra"
    assert summary["filings_correct"] == 0


def test_no_notes_filing_is_correct(tmp_path):
    truth = {"file_name": "filing-a.pdf", "has_notes": "no", "notes": []}
    summary = scored(tmp_path, truth=truth, actual=FilingResult(FilingMeta("filing-a"), status="no_notes"))
    assert summary["filings_correct"] == 1 and summary["notes"] == 0


def test_missing_result_counts_every_note_wrong(tmp_path):
    (tmp_path / "truth.json").write_text(json.dumps(reference()))
    summary = evaluate_full(tmp_path, [])
    assert summary["notes_correct"] == 0
    assert summary["rows"][0].causes == {"missing_note": ["no result"]}


def args(**overrides):
    values = {"split": "dev", "level": "gold", "round": None, "no_log": False,
              "open_sealed": False}
    values.update(overrides)
    return argparse.Namespace(**values)


def test_heldout_guard_requires_unused_round():
    with pytest.raises(ValueError, match="requires --round"):
        _guard(args(split="heldout"), [])
    with pytest.raises(ValueError, match="already"):
        _guard(args(split="heldout", round=2), [{"level": "gold", "round": "2"}])
    with pytest.raises(ValueError, match="--no-log"):
        _guard(args(split="heldout", round=3, no_log=True), [])


def test_sealed_guard_allows_only_one_opening():
    with pytest.raises(ValueError, match="--open-sealed"):
        _guard(args(level="sealed"), [])
    with pytest.raises(ValueError, match="already"):
        _guard(args(level="sealed", open_sealed=True), [{"level": "sealed"}])


def test_bronze_requires_matching_start_page(tmp_path):
    bronze = {"filing_id": "filing-a", "notes": [{"note_number": "1", "note_title": "Accounting policies", "pdf_page": 3}]}
    (tmp_path / "bronze.json").write_text(json.dumps(bronze))
    summary = evaluate_bronze(tmp_path, [result()])
    assert summary["notes_correct"] == 0


def test_sealed_correct_unsure_and_unanswered(tmp_path):
    path = tmp_path / "answers.csv"
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=("id", "filing_id", "group", "number", "title", "codes", "options", "comment"))
        writer.writeheader()
        for index, code in enumerate(("correct", "unsure", "amount_wrong; heading_wrong"), 1):
            writer.writerow({"id": index, "filing_id": f"f{index}", "number": index, "codes": code})
    summary = evaluate_sealed(path)
    assert (summary["notes"], summary["notes_correct"], summary["unsure"]) == (2, 1, 1)
    assert set(summary["rows"][2].causes) == {"figure_wrong", "title"}
    with path.open("a", newline="") as handle:
        handle.write("4,f4,,4,,,,\n")
    with pytest.raises(ValueError, match="unanswered"):
        evaluate_sealed(path)


def test_run_writes_notes_and_history(tmp_path, monkeypatch):
    root = tmp_path / "eval"
    reference_dir = root / "gold" / "dev"
    reference_dir.mkdir(parents=True)
    (reference_dir / "truth.json").write_text(json.dumps(reference()))
    monkeypatch.setattr(evaluate, "load_config", lambda path: {})
    monkeypatch.setattr(evaluate, "iter_results", lambda cfg, ids: iter([result()]))
    monkeypatch.setattr(evaluate, "_git", lambda *arguments: "test-tag")
    arguments = argparse.Namespace(
        root=root, level="gold", split="dev", config=None, tag=None, round=None,
        out=tmp_path / "out", no_log=False, open_sealed=False,
    )
    summary = evaluate.run(arguments)
    assert summary["notes_correct"] == 1
    assert list(csv.DictReader((tmp_path / "out" / "notes.csv").open()))[0]["correct"] == "true"
    history = list(csv.DictReader((root / "history.csv").open()))
    assert history[0]["level"] == "gold" and history[0]["notes_correct"] == "1"


@pytest.mark.parametrize("printed, ours, expected", [
    ("due on 31st March", "due on 81st March", {"figure_missing", "figure_wrong", "added"}),   # a digit inside a word
    ("under FRS102 rules", "under FRS 102 rules", set()),                                      # only the space differs
    ("a sum of 1,234 pounds", "a sum of 1234 pounds", set()),
    ("a sum of 1 234 pounds", "a sum of 1,234 pounds", set()),
    ("the company is solvent", "the company 1s solvent", set()),
    ("the company is solvent", "the company is 1 solvent", {"figure_wrong", "added"}),
])
def test_numbers_inside_text(tmp_path, printed, ours, expected):
    truth, actual = reference(), result()
    truth["notes"][0]["text"] += " " + printed
    actual.notes[0].blocks[0].text += " " + ours
    assert causes(scored(tmp_path, truth, actual)) == expected


def test_misread_words_after_an_added_word_are_not_added(tmp_path):
    actual = result()
    actual.notes[0].blocks[0].text = "Zebra " + actual.notes[0].blocks[0].text.replace("balance", "balence")
    summary = scored(tmp_path, actual=actual)
    assert summary["rows"][0].causes == {"added": ["zebra"]}


def test_sealed_keys_are_scored_once_and_only_on_purpose():
    with pytest.raises(ValueError, match="--open-sealed"):
        _guard(args(level="sealed-keys"), [])
    with pytest.raises(ValueError, match="already"):
        _guard(args(level="sealed-keys", open_sealed=True), [{"level": "sealed-keys"}])
    _guard(args(level="sealed-keys", open_sealed=True), [{"level": "sealed"}])      # the note checks are a separate score


def test_missing_heading_row_is_counted_but_not_wrong(tmp_path):
    truth = reference()
    truth["notes"][0]["tables"][0]["rows"].insert(0, ["COST", ""])
    summary = scored(tmp_path, truth)
    assert summary["notes_correct"] == 1 and summary["rows"][0].heading_rows == ["COST"]
    truth["notes"][0]["tables"][0]["rows"].insert(1, ["Stock", "7"])
    assert "row_missing" in causes(scored(tmp_path, truth))


def test_heading_row_answer_alone_leaves_the_note_correct(tmp_path):
    path = tmp_path / "answers.csv"
    path.write_text("id,filing_id,group,number,title,codes,options,comment\n1,f1,,1,,heading_row,,\n2,f2,,2,,heading_row; amount_wrong,,\n")
    summary = evaluate_sealed(path)
    assert (summary["notes"], summary["notes_correct"]) == (2, 1)


def test_missing_pound_sign_is_no_fault_but_a_missing_nil_is(tmp_path):
    truth, actual = reference(), result()
    truth["notes"][0]["tables"][0].update(headers=["Item", "£"], rows=[["Cash", "100"], ["Disposals", "-"]])
    table = actual.notes[0].blocks[1]
    table.headers, table.rows = ["Item", ""], [["Cash", "100"], ["Disposals", "-"]]
    assert scored(tmp_path, truth, actual)["notes_correct"] == 1
    assert table.headers == ["Item", ""]
    table.rows = [["Cash", "100"], ["Disposals", ""]]
    assert "figure_missing" in causes(scored(tmp_path, truth, actual))


def test_a_list_number_before_the_filing_id_is_dropped():
    from pathlib import Path
    from pipeline.quality.score import _filing_id
    assert _filing_id({"file_name": "51_07592365_2013_abc.pdf"}, Path("x.json")) == "07592365_2013_abc"
    assert _filing_id({"file_name": "07592365_2013_abc.pdf"}, Path("x.json")) == "07592365_2013_abc"


@pytest.mark.parametrize("chosen", [{"level": "gold", "split": "heldout", "round": 1}, {"level": "sealed-keys", "open_sealed": True}])
def test_one_time_sets_are_not_scored_or_logged_without_all_results(tmp_path, monkeypatch, chosen):
    import json
    from evaluation import evaluate
    folder = tmp_path / ("sealed/keys" if chosen["level"] == "sealed-keys" else "gold/heldout")
    folder.mkdir(parents=True)
    (folder / "51_07592365_2013_abc.json").write_text(json.dumps({"file_name": "51_07592365_2013_abc.pdf", "notes": []}))
    monkeypatch.setattr(evaluate, "load_config", lambda path: {})
    monkeypatch.setattr(evaluate, "iter_results", lambda cfg, ids: [])
    given = args(**{"root": tmp_path, "tag": "t", "out": tmp_path / "out", "config": None, **chosen})
    with pytest.raises(ValueError, match="no result"):
        evaluate.run(given)
    assert not (tmp_path / "history.csv").exists() and not (tmp_path / "out").exists()


def test_a_dot_after_the_note_number_is_no_fault(tmp_path):
    assert scored(tmp_path, truth=reference(number="1."))["notes_correct"] == 1
    assert "number" in causes(scored(tmp_path, truth=reference(number="1.1")))


def _with_table(source, headers, rows):
    if isinstance(source, dict):
        source["notes"][0]["tables"][0].update(headers=headers, rows=rows)
    else:
        source.notes[0].blocks[1].headers, source.notes[0].blocks[1].rows = headers, rows
    return source


def test_a_row_name_on_two_lines_may_be_two_rows_in_the_key(tmp_path):
    truth = _with_table(reference(), ["", "Total £"], [["At 1 May 2014", ""], ["and 30 April 2015", "50"]])
    ours = _with_table(result(), ["", "Total £"], [["At 1 May 2014 and 30 April 2015", "50"]])
    assert scored(tmp_path, truth, ours)["notes_correct"] == 1
    wrong = _with_table(result(), ["", "Total £"], [["At 1 May 2014 and 30 April 2015", "60"]])
    assert scored(tmp_path, truth, wrong)["notes_correct"] == 0
    cut = _with_table(result(), ["", "Total £"], [["At 1 May 2014", "50"]])
    assert scored(tmp_path, truth, cut)["notes_correct"] == 0


def test_a_list_without_column_names_may_be_text_in_ours_if_word_for_word(tmp_path):
    truth = _with_table(reference(), ["", ""], [["Computer equipment", "- 25% on cost"], ["Vehicles", "- 20% on cost"]])
    for text, right in (("Computer equipment - 25% on cost Vehicles - 20% on cost", 1), ("Computer equipment - 25% on cost", 0),
                        ("Computer equipment - 28% on cost Vehicles - 20% on cost", 0)):
        ours = result()
        ours.notes[0].blocks[1] = Block("text", 4, text=text)
        assert scored(tmp_path, truth, ours)["notes_correct"] == right
