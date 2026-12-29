import json
import sqlite3
from types import SimpleNamespace

import pytest

from pipeline.model import Document, Line, Page, Word
from pipeline.decider.repair import build_request, parse_marks, run_repairs


def doc(filing_id="f"):
    def row(words, y):
        return Line([Word(word, i * 50, y, i * 50 + 35, y + 10) for i, word in enumerate(words)])
    return Document(filing_id, "pdf", [Page(1, 600, 800, [
        row(["Notes", "to", "the", "financial", "statements"], 10),
        row(["1.", "Accounting", "policies", "2020"], 30),
        row(["Body"], 50),
        row(["2", "Employees"], 70),
    ])])


def config(max_usd=10):
    return {"llm": {"mode": "haiku", "model": "claude-haiku-5-5", "max_usd": max_usd,
                    "batch_discount": .5, "usd_per_mtok_in": .1, "usd_per_mtok_out": .5,
                    "max_tokens": 20}}


def test_build_request_and_parse_marks_validate_source_lines():
    request = build_request(doc(), config())
    assert request["model"] == "claude-haiku-5-5"
    assert request["thinking"] == {"type": "disabled"}
    assert request["output_config"]["effort"] == "low"
    assert not ({"temperature", "top_p", "top_k"} & request.keys())
    message = {"marks": [{"kind": "note", "page": 1, "line": 1,
                          "number": "1", "title": "Accounting policies"}]}
    marks = parse_marks(doc(), message, config())
    assert marks[0].heading_words == [3]
    with pytest.raises(ValueError):
        parse_marks(doc(), {"marks": [{**message["marks"][0], "title": "Invented"}]}, config())
    with pytest.raises(ValueError):
        parse_marks(doc(), {"marks": [message["marks"][0], message["marks"][0]]}, config())


def test_parse_marks_tolerates_ocr_number_title_and_neighbour_line():
    item = doc()
    item.pages[0].lines[1].words[0].text = "l."
    item.pages[0].lines[1].words[1].text = "Accountlng"
    marks = parse_marks(item, {"marks": [{"kind": "note", "page": 1, "line": 0,
                                          "number": "1", "title": "Accounting policies"}]}, config())
    assert marks[0].line == 1 and marks[0].number == "1"
    assert marks[0].title == "Accountlng policies" and marks[0].heading_words == [3]
    unnumbered = parse_marks(doc(), {"marks": [{"kind": "note", "page": 1, "line": 1,
                                                "number": "", "title": "Accounting policies"}]}, config())
    assert unnumbered[0].number == ""


class FakeBatches:
    def __init__(self):
        self.created = []

    def create(self, *, requests):
        self.created.append(requests)
        return SimpleNamespace(id="batch_1")

    def retrieve(self, batch_id):
        return SimpleNamespace(processing_status="ended")

    def results(self, batch_id):
        payload = json.dumps({"marks": [{"kind": "note", "page": 1, "line": 1,
                                         "number": "1", "title": "Accounting policies"}]})
        for request in self.created[0]:
            message = SimpleNamespace(content=[SimpleNamespace(text=payload)], stop_reason="end_turn",
                                      usage=SimpleNamespace(input_tokens=20, output_tokens=10))
            yield SimpleNamespace(custom_id=request["custom_id"],
                                  result=SimpleNamespace(type="succeeded", message=message))

    def list(self):
        return []


class FakeClient:
    def __init__(self, batches=None):
        self.messages = SimpleNamespace(batches=batches or FakeBatches())
        self.retry_values = []

    def with_options(self, *, max_retries):
        self.retry_values.append(max_retries)
        return self


def test_budget_cap_and_restart_do_not_submit_twice(tmp_path):
    fake = FakeBatches()
    client = FakeClient(fake)
    # One reservation costs about 0.000035; real usage plus another reservation exceeds this cap.
    cfg = config(max_usd=.000036)
    docs = [doc("first"), doc("second")]
    first = run_repairs(docs, cfg, client, tmp_path / "ledger.sqlite")
    assert len(fake.created) == 1 and len(fake.created[0]) == 1
    assert sum(value == "budget reached" for value in first.values()) == 1
    assert isinstance(first["first"], list)
    second = run_repairs(docs, cfg, client, tmp_path / "ledger.sqlite")
    assert len(fake.created) == 1
    assert isinstance(second["first"], list) and second["second"] == "budget reached"
    with sqlite3.connect(tmp_path / "ledger.sqlite") as db:
        status, actual = db.execute("select status, actual_usd from requests where filing_id='first'").fetchone()
    assert status == "done" and actual is not None
    assert client.retry_values == [0, 0]


def test_off_mode_never_calls_client(tmp_path):
    client = SimpleNamespace(messages=None)
    assert run_repairs([doc()], {"llm": {"mode": "off"}}, client, tmp_path / "ledger.json") == {"f": "llm disabled"}


def test_no_candidate_pages_makes_no_request(tmp_path):
    empty = Document("empty", "pdf", [Page(1, 600, 800, [Line([Word("Balance", 0, 0, 30, 10)])])])
    client = FakeClient()
    assert run_repairs([empty], config(), client, tmp_path / "ledger.sqlite") == {"empty": "no candidate pages"}
    assert not client.messages.batches.created


def test_batches_are_split_and_prompts_not_stored(tmp_path):
    client = FakeClient()
    cfg = config(max_usd=1)
    cfg["llm"]["batch_size"] = 1
    run_repairs([doc("a"), doc("b")], cfg, client, tmp_path / "ledger.sqlite")
    assert len(client.messages.batches.created) == 2
    with sqlite3.connect(tmp_path / "ledger.sqlite") as db:
        columns = {row[1] for row in db.execute("pragma table_info(requests)")}
    assert "params" not in columns and "prompt" not in columns


class DelayedBatches(FakeBatches):
    def __init__(self):
        super().__init__()
        self.retrieves = 0

    def retrieve(self, batch_id):
        self.retrieves += 1
        return SimpleNamespace(processing_status="in_progress" if self.retrieves == 1 else "ended")


def test_finished_batch_stores_raw_for_document_not_in_call(tmp_path):
    batches = DelayedBatches()
    client = FakeClient(batches)
    ledger = tmp_path / "ledger.sqlite"
    run_repairs([doc("a"), doc("b")], config(), client, ledger)
    assert isinstance(run_repairs([doc("a")], config(), client, ledger)["a"], list)
    with sqlite3.connect(ledger) as db:
        status, raw = db.execute("select status,raw_output from requests where filing_id='b'").fetchone()
    assert status == "raw" and raw
    result = run_repairs([doc("b")], config(), client, ledger)
    assert isinstance(result["b"], list) and len(batches.created) == 1


class BadTitleBatches(FakeBatches):
    def results(self, batch_id):
        payload = json.dumps({"marks": [{"kind": "note", "page": 1, "line": 1,
                                         "number": "1", "title": "Invented"}]})
        request = self.created[0][0]
        message = SimpleNamespace(content=[SimpleNamespace(text=payload)], stop_reason="end_turn",
                                  usage=SimpleNamespace(input_tokens=20, output_tokens=10))
        yield SimpleNamespace(custom_id=request["custom_id"],
                              result=SimpleNamespace(type="succeeded", message=message))


def test_bad_parse_repeats_from_raw_after_code_or_document_fix(tmp_path):
    batches = BadTitleBatches()
    client = FakeClient(batches)
    ledger = tmp_path / "ledger.sqlite"
    assert "invalid marks" in run_repairs([doc()], config(), client, ledger)["f"]
    corrected = doc()
    corrected.pages[0].lines[1].words[1].text = "Invented"
    corrected.pages[0].lines[1].words.pop(2)
    assert isinstance(run_repairs([corrected], config(), client, ledger)["f"], list)
    assert len(batches.created) == 1


class RefusalBatches(FakeBatches):
    def results(self, batch_id):
        for request in self.created[0]:
            message = SimpleNamespace(content=[SimpleNamespace(text='{"marks": []}')], stop_reason="refusal",
                                      usage=SimpleNamespace(input_tokens=20, output_tokens=3))
            yield SimpleNamespace(custom_id=request["custom_id"],
                                  result=SimpleNamespace(type="succeeded", message=message))


def test_refusal_records_real_usage(tmp_path):
    ledger = tmp_path / "ledger.sqlite"
    run_repairs([doc()], config(), FakeClient(RefusalBatches()), ledger)
    with sqlite3.connect(ledger) as db:
        actual = db.execute("select actual_usd from requests").fetchone()[0]
    assert actual is not None


def test_budget_reached_is_retried_after_cap_increase(tmp_path):
    ledger = tmp_path / "ledger.sqlite"
    client = FakeClient()
    assert run_repairs([doc()], config(max_usd=0), client, ledger)["f"] == "budget reached"
    assert isinstance(run_repairs([doc()], config(max_usd=1), client, ledger)["f"], list)


class OrphanBatches(FakeBatches):
    def create(self, *, requests):
        self.created.append(requests)
        raise TimeoutError("connection lost after submission")

    def list(self):
        return [SimpleNamespace(id="orphan_batch")]


def test_ambiguous_submission_is_found_before_any_resubmit(tmp_path):
    batches = OrphanBatches()
    client = FakeClient(batches)
    ledger = tmp_path / "ledger.sqlite"
    assert "uncertain" in run_repairs([doc()], config(), client, ledger)["f"]
    recovered = run_repairs([doc()], config(), client, ledger)
    assert isinstance(recovered["f"], list)
    assert len(batches.created) == 1


class Rejected(Exception):
    status_code = 400


class RejectOnceBatches(FakeBatches):
    def create(self, *, requests):
        self.created.append(requests)
        if len(self.created) == 1:
            raise Rejected("bad request")
        return SimpleNamespace(id="batch_2")

    def results(self, batch_id):
        payload = json.dumps({"marks": [{"kind": "note", "page": 1, "line": 1,
                                         "number": "1", "title": "Accounting policies"}]})
        request = self.created[-1][0]
        message = SimpleNamespace(content=[SimpleNamespace(text=payload)], stop_reason="end_turn",
                                  usage=SimpleNamespace(input_tokens=20, output_tokens=10))
        yield SimpleNamespace(custom_id=request["custom_id"],
                              result=SimpleNamespace(type="succeeded", message=message))


def test_clear_rejection_releases_budget_and_retries_once(tmp_path):
    batches = RejectOnceBatches()
    client = FakeClient(batches)
    ledger = tmp_path / "ledger.sqlite"
    assert "rejected" in run_repairs([doc()], config(), client, ledger)["f"]
    assert isinstance(run_repairs([doc()], config(), client, ledger)["f"], list)
    assert len(batches.created) == 2


class ErrorOnceBatches(RejectOnceBatches):
    def create(self, *, requests):
        self.created.append(requests)
        return SimpleNamespace(id=f"batch_{len(self.created)}")

    def results(self, batch_id):
        if batch_id == "batch_1":
            yield SimpleNamespace(custom_id=self.created[0][0]["custom_id"],
                                  result=SimpleNamespace(type="errored"))
        else:
            yield from super().results(batch_id)


def test_errored_result_is_uncharged_and_retried_once(tmp_path):
    batches = ErrorOnceBatches()
    client = FakeClient(batches)
    ledger = tmp_path / "ledger.sqlite"
    run_repairs([doc()], config(), client, ledger)
    with sqlite3.connect(ledger) as db:
        assert db.execute("select status,reserved_usd,actual_usd from requests").fetchone() == ("retry", 0, None)
    assert isinstance(run_repairs([doc()], config(), client, ledger)["f"], list)


def test_prompt_explains_exclusions_and_has_example():
    prompt = build_request(doc(), config())["messages"][0]["content"].casefold()
    for phrase in ("continued", "balance-sheet", "table caption", "column header", "subsection", "end mark", "example"):
        assert phrase in prompt

