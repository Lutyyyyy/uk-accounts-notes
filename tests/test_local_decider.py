import json

from pipeline.config import load_config
from pipeline.decider.local import ask_local
from pipeline.extract import process
from pipeline.model import Document, FilingMeta, Line, Page, Word


def doc() -> Document:
    def row(words, y):
        return Line([Word(word, i * 50, y, i * 50 + 35, y + 10) for i, word in enumerate(words)])

    return Document("f", "pdf", [Page(1, 600, 800, [
        row(["Notes", "to", "the", "financial", "statements"], 10),
        row(["1.", "Accounting", "policies"], 30),
        row(["Body"], 50),
    ])])


def config(**overrides) -> dict:
    llm = {"local_model": "test-model", "max_tokens": 20, "num_ctx": 1000, **overrides}
    return {"llm": llm}


def reply(content, prompt_tokens=12, output_tokens=7):
    return {
        "message": {"content": content},
        "prompt_eval_count": prompt_tokens,
        "eval_count": output_tokens,
    }


def good_content() -> str:
    return json.dumps({"marks": [{
        "kind": "note", "page": 1, "line": 1,
        "number": "1", "title": "Accounting policies",
    }]})


def test_good_reply_returns_marks_and_usage():
    marks, usage = ask_local(doc(), config(), lambda _url, _body: reply(good_content()))
    assert marks[0].title == "Accounting policies"
    assert usage["prompt_tokens"] == 12 and usage["output_tokens"] == 7


def test_invalid_json_returns_reason():
    answer, _ = ask_local(doc(), config(), lambda _url, _body: reply("not json"))
    assert isinstance(answer, str) and answer != ""


def test_invented_title_returns_parse_reason():
    content = json.dumps({"marks": [{
        "kind": "note", "page": 1, "line": 1, "number": "1", "title": "Invented",
    }]})
    answer, _ = ask_local(doc(), config(), lambda _url, _body: reply(content))
    assert isinstance(answer, str) and "title is not at" in answer


def test_overlong_prompt_does_not_post():
    called = False

    def post(_url, _body):
        nonlocal called
        called = True
        return reply(good_content())

    answer, _ = ask_local(doc(), config(num_ctx=21), post)
    assert answer == "too long"
    assert called is False


def test_ollama_request_body():
    sent = {}

    def post(url, body):
        sent.update(url=url, body=body)
        return reply(good_content())

    ask_local(doc(), config(), post)
    assert sent["url"] == "http://localhost:11434/api/chat"
    assert sent["body"]["format"]["type"] == "object"
    assert sent["body"]["stream"] is False and sent["body"]["think"] is False
    assert sent["body"]["options"]["temperature"] == 0


def test_process_stores_local_split_by():
    marks, _ = ask_local(doc(), config(), lambda _url, _body: reply(good_content()))
    result = process(doc(), FilingMeta("f"), load_config(), marks, split_by="local:x")
    assert result.split_by == "local:x"
