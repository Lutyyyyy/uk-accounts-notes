"""LLM boundary repair. The model marks headings; local code retains the text."""
from __future__ import annotations

import hashlib
import itertools
import json
import re
import sqlite3
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable

from ..model import Document, Mark


_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"marks": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "kind": {"type": "string", "enum": ["note", "subsection", "end"]},
            "page": {"type": "integer"}, "line": {"type": "integer"},
            "number": {"type": "string"}, "title": {"type": "string"},
        },
        "required": ["kind", "page", "line", "number", "title"],
    }}},
    "required": ["marks"],
}


def _candidate_pages(doc: Document) -> list[int]:
    heading = re.compile(r"\bnotes?\s+to\s+the\s+(?:financial\s+statements|accounts)\b", re.I)
    numbered = re.compile(r"^\s*\d+(?:\.\d+)*[.,)]?\s+[A-Za-z]", re.I)
    candidates = [page.number for page in doc.pages if any(
        heading.search(line.text) or numbered.search(line.text) for line in page.lines
    )]
    if not candidates:
        return []
    lo, hi = min(candidates), max(candidates)
    return [page.number for page in doc.pages if lo <= page.number <= hi]


def _shown_line(page, line_index: int) -> str:
    words = page.lines[line_index].words
    rendered = []
    for previous, word in itertools.pairwise(words):
        rendered.append(previous.text)
        if word.x0 - previous.x1 >= page.width * .06:
            rendered.append("|")
    if words:
        rendered.append(words[-1].text)
    return " ".join(rendered)


def build_request(doc: Document, cfg: dict) -> dict:
    pages = set(_candidate_pages(doc))
    lines = [f"p{page.number} l{index}: {_shown_line(page, index)}"
             for page in doc.pages if page.number in pages for index in range(len(page.lines))]
    prompt = (
        "Mark boundaries only. A note heading starts a numbered or clearly unnumbered disclosure; a subsection "
        "is a titled division inside it; an end mark is the first line clearly after all notes. Do not mark continued "
        "headings again. Balance-sheet items, table captions, row labels and column headers are not headings. "
        "Return title without number. Correct a number only when the sequence makes it certain, otherwise use \"\". "
        "Example: '3. Employees' -> note, number '3', title 'Employees'. Never return body text.\n\n"
        + "\n".join(lines)
    )
    llm = cfg.get("llm", {})
    return {
        "model": llm.get("model", "claude-haiku-5-5"),
        "max_tokens": int(llm.get("max_tokens", 4096)),
        "thinking": {"type": "disabled"},
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": _SCHEMA}},
        "messages": [{"role": "user", "content": prompt}],
    }


def _get(value: Any, key: str, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _message_data(message: Any) -> dict:
    if isinstance(message, dict) and "marks" in message:
        return message
    if isinstance(message, str):
        data = json.loads(message)
        if isinstance(data, dict):
            return data
    for block in _get(message, "content", []):
        parsed = _get(block, "parsed_output") or _get(block, "input")
        if isinstance(parsed, dict) and "marks" in parsed:
            return parsed
        if text := _get(block, "text"):
            data = json.loads(text)
            if isinstance(data, dict):
                return data
    raise ValueError("message has no structured marks")


def _word(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _word_similarity(left: str, right: str) -> float:
    a, b = _word(left), _word(right)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _number_like(value: str) -> bool:
    token = value.casefold().strip()
    return token in {"|", ".", ","} or bool(re.fullmatch(r"(?:\d+|[il])(?:[.,)]|\.\d+)*", token))


def _find_heading(page, supplied_line: int, title: str) -> tuple[int, list[int], str]:
    target = [part for part in title.split() if _word(part)]
    if not target:
        raise ValueError("heading has no title")
    neighbours = [supplied_line, supplied_line - 1, supplied_line + 1]
    for start in neighbours:
        if not 0 <= start < len(page.lines):
            continue
        target_index = 0
        counts = []
        printed = []
        for offset in range(4):
            line_index = start + offset
            if line_index >= len(page.lines):
                break
            words = page.lines[line_index].words
            cursor = 0
            if offset == 0:
                while cursor < len(words) and _number_like(words[cursor].text):
                    cursor += 1
            first_match = cursor
            matched_here = 0
            while cursor < len(words) and target_index < len(target):
                if _word_similarity(words[cursor].text, target[target_index]) < .75:
                    break
                printed.append(words[cursor].text)
                cursor += 1
                target_index += 1
                matched_here += 1
            if matched_here:
                counts.append(cursor)
            elif offset == 0:
                break
            else:
                counts.append(0)
            if target_index == len(target):
                while counts and counts[-1] == 0:
                    counts.pop()
                return start, counts, " ".join(printed)
            # A mismatch after some title words is treated as a column header;
            # continuation may resume at the start of the next visual line.
            if matched_here == 0 and first_match < len(words):
                break
    raise ValueError(f"title is not at p{page.number} near l{supplied_line}: {title}")


def parse_marks(doc: Document, message: Any, cfg: dict) -> list[Mark]:
    data = _message_data(message)
    raw_marks = data.get("marks")
    if not isinstance(raw_marks, list):
        raise ValueError("marks must be a list")
    pages = {page.number: page for page in doc.pages}
    marks = []
    previous = None
    for raw in raw_marks:
        if not isinstance(raw, dict) or set(raw) != {"kind", "page", "line", "number", "title"}:
            raise ValueError("invalid mark fields")
        kind, page_number, line_index = raw["kind"], raw["page"], raw["line"]
        number, title = raw["number"], raw["title"]
        if kind not in {"note", "subsection", "end"} or not isinstance(page_number, int) or not isinstance(line_index, int):
            raise ValueError("invalid mark type")
        if not isinstance(number, str) or not isinstance(title, str) or page_number not in pages:
            raise ValueError("invalid mark values")
        if not 0 <= line_index < len(pages[page_number].lines):
            raise ValueError("mark refers to a missing line")
        if kind == "end":
            if number or title:
                raise ValueError("end marks cannot have a number or title")
            actual_line, counts, printed = line_index, None, ""
        else:
            actual_line, counts, printed = _find_heading(pages[page_number], line_index, title)
        position = (page_number, actual_line)
        if previous is not None and position <= previous:
            raise ValueError("marks are not strictly ordered")
        previous = position
        marks.append(Mark(kind, page_number, actual_line, number if kind != "end" else "",
                          printed if kind != "end" else "", counts))
    return marks


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""create table if not exists requests (
        filing_id text primary key, custom_id text unique not null, status text not null,
        reserved_usd real not null default 0, actual_usd real, estimated_input_tokens integer,
        batch_id text, raw_output text, stop_reason text, marks_json text, error text,
        retry_count integer not null default 0)""")
    db.execute("create table if not exists batches (batch_id text primary key, status text not null)")
    db.commit()
    return db


def _custom_id(filing_id: str, retry: int = 0) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", filing_id)
    digest = hashlib.sha256(filing_id.encode()).hexdigest()[:10]
    suffix = f"_r{retry}" if retry else ""
    return f"{safe[:48]}_{digest}{suffix}"[:64]


def _reservation(params: dict, llm: dict) -> tuple[int, float]:
    characters = len(json.dumps(params, ensure_ascii=False, separators=(",", ":")))
    input_tokens = (characters + 1) // 2
    output_tokens = int(params["max_tokens"])
    discount = float(llm.get("batch_discount", .5))
    cost = discount * (input_tokens * float(llm.get("usd_per_mtok_in", .1))
                       + output_tokens * float(llm.get("usd_per_mtok_out", .5))) / 1_000_000
    return input_tokens, cost


def _actual_cost(message: Any, llm: dict) -> float:
    usage = _get(message, "usage", {})
    input_tokens = int(_get(usage, "input_tokens", 0) or 0) + int(_get(usage, "cache_creation_input_tokens", 0) or 0)
    output_tokens = int(_get(usage, "output_tokens", 0) or 0)
    multiplier = 5 if input_tokens > 100_000 else 1
    return float(llm.get("batch_discount", .5)) * multiplier * (
        input_tokens * float(llm.get("usd_per_mtok_in", .1))
        + output_tokens * float(llm.get("usd_per_mtok_out", .5))) / 1_000_000


def _batch_id(batch: Any) -> str:
    value = _get(batch, "id")
    if not value:
        raise ValueError("batch response has no id")
    return str(value)


def _items(value: Any) -> Iterable:
    data = _get(value, "data")
    return data if data is not None else value


def _store_result(db: sqlite3.Connection, item: Any, llm: dict) -> None:
    custom_id = str(_get(item, "custom_id"))
    row = db.execute("select * from requests where custom_id=?", (custom_id,)).fetchone()
    if row is None:
        return
    result = _get(item, "result")
    result_type = _get(result, "type", "unknown")
    if result_type in {"errored", "canceled", "expired"}:
        retry_count = row["retry_count"] + 1
        status = "retry" if retry_count <= 1 else "error"
        db.execute("update requests set status=?, reserved_usd=0, batch_id=null, error=?, retry_count=? where filing_id=?",
                   (status, f"batch result: {result_type}", retry_count, row["filing_id"]))
        return
    if result_type != "succeeded":
        db.execute("update requests set status='error', reserved_usd=0, error=? where filing_id=?",
                   (f"batch result: {result_type}", row["filing_id"]))
        return
    message = _get(result, "message")
    actual = _actual_cost(message, llm)
    stop_reason = _get(message, "stop_reason")
    try:
        raw = json.dumps(_message_data(message), ensure_ascii=False, separators=(",", ":"))
    except Exception:
        raw = None
    if stop_reason in {"refusal", "max_tokens"}:
        db.execute("update requests set status='error', reserved_usd=0, actual_usd=?, raw_output=?, stop_reason=?, error=? where filing_id=?",
                   (actual, raw, stop_reason, f"model stop_reason: {stop_reason}", row["filing_id"]))
    else:
        db.execute("update requests set status='raw', reserved_usd=0, actual_usd=?, raw_output=?, stop_reason=?, error=null where filing_id=?",
                   (actual, raw, stop_reason, row["filing_id"]))


def _collect_batches(db: sqlite3.Connection, batches: Any, llm: dict) -> None:
    batch_ids = [row[0] for row in db.execute("select distinct batch_id from requests where status='submitted' and batch_id is not null")]
    for batch_id in batch_ids:
        try:
            batch = batches.retrieve(batch_id)
            if _get(batch, "processing_status") != "ended":
                continue
            returned = set()
            for item in batches.results(batch_id):
                returned.add(str(_get(item, "custom_id")))
                _store_result(db, item, llm)
            missing = list(db.execute("select filing_id,custom_id,retry_count from requests where status='submitted' and batch_id=?",
                                      (batch_id,)))
            for row in missing:
                if row["custom_id"] in returned:
                    continue
                retry_count = row["retry_count"] + 1
                status = "retry" if retry_count <= 1 else "error"
                db.execute("update requests set status=?,reserved_usd=0,batch_id=null,error='batch returned no result',retry_count=? where filing_id=?",
                           (status, retry_count, row["filing_id"]))
            db.execute("update batches set status='ended' where batch_id=?", (batch_id,))
            db.commit()
        except Exception:
            continue


def _recover_orphans(db: sqlite3.Connection, batches: Any, llm: dict) -> None:
    orphans = list(db.execute("select * from requests where status in ('reserved','uncertain') and batch_id is null"))
    if not orphans:
        return
    try:
        listed = list(_items(batches.list()))
    except Exception:
        return
    found = set()
    unresolved_batch = False
    for batch in listed:
        batch_id = _batch_id(batch)
        try:
            results = list(batches.results(batch_id))
        except Exception:
            unresolved_batch = True
            continue
        for item in results:
            custom_id = str(_get(item, "custom_id"))
            row = next((entry for entry in orphans if entry["custom_id"] == custom_id), None)
            if row is None:
                continue
            found.add(custom_id)
            db.execute("insert or replace into batches(batch_id,status) values (?,?)", (batch_id, "ended"))
            db.execute("update requests set status='submitted', batch_id=? where filing_id=?", (batch_id, row["filing_id"]))
            _store_result(db, item, llm)
    if not unresolved_batch:
        for row in orphans:
            if row["custom_id"] not in found:
                db.execute("update requests set status='retry', reserved_usd=0, error='orphan not found' where filing_id=?",
                           (row["filing_id"],))
    db.commit()


def _parse_available(db: sqlite3.Connection, docs: dict[str, Document], cfg: dict,
                     outcomes: dict[str, list[Mark] | str]) -> None:
    for filing_id, doc in docs.items():
        row = db.execute("select * from requests where filing_id=?", (filing_id,)).fetchone()
        if row is None:
            continue
        if row["raw_output"] and row["status"] in {"raw", "parse_error"}:
            try:
                marks = parse_marks(doc, row["raw_output"], cfg)
                marks_json = json.dumps([mark.__dict__ for mark in marks], ensure_ascii=False, separators=(",", ":"))
                db.execute("update requests set status='done', marks_json=?, error=null where filing_id=?",
                           (marks_json, filing_id))
                outcomes[filing_id] = marks
            except Exception as exc:
                db.execute("update requests set status='parse_error', error=? where filing_id=?",
                           (f"invalid marks: {exc}", filing_id))
                outcomes[filing_id] = f"invalid marks: {exc}"
        elif row["status"] == "done" and row["marks_json"]:
            outcomes[filing_id] = [Mark(**raw) for raw in json.loads(row["marks_json"])]
        elif row["status"] in {"error", "parse_error"}:
            outcomes[filing_id] = row["error"] or "repair failed"
    db.commit()


def _clear_rejection(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and 400 <= status < 500


def run_repairs(docs: list[Document], cfg: dict, client: Any, ledger_path: str | Path) -> dict[str, list[Mark] | str]:
    path = Path(ledger_path)
    db = _connect(path)
    llm = cfg.get("llm", {})
    outcomes: dict[str, list[Mark] | str] = {}
    by_id = {doc.filing_id: doc for doc in docs}
    try:
        if llm.get("mode", "off") == "off":
            return {doc.filing_id: "llm disabled" for doc in docs}
        retry_client = client.with_options(max_retries=0)
        batches = retry_client.messages.batches
        _recover_orphans(db, batches, llm)
        _collect_batches(db, batches, llm)
        _parse_available(db, by_id, cfg, outcomes)

        committed = db.execute("select coalesce(sum(coalesce(actual_usd,reserved_usd)),0) from requests").fetchone()[0]
        remaining = max(0.0, float(llm.get("max_usd", 0)) - committed)
        pending = []
        for doc in docs:
            row = db.execute("select * from requests where filing_id=?", (doc.filing_id,)).fetchone()
            if row and row["status"] not in {"retry"}:
                continue
            if not _candidate_pages(doc):
                outcomes[doc.filing_id] = "no candidate pages"
                continue
            params = build_request(doc, cfg)
            estimated_tokens, reserved = _reservation(params, llm)
            if estimated_tokens > 100_000:
                outcomes[doc.filing_id] = "request exceeds 100000 input tokens"
                continue
            if reserved > remaining:
                outcomes[doc.filing_id] = "budget reached"
                continue
            retry_count = row["retry_count"] if row else 0
            custom_id = _custom_id(doc.filing_id, retry_count)
            db.execute("""insert into requests(filing_id,custom_id,status,reserved_usd,estimated_input_tokens,retry_count)
                          values (?,?,?,?,?,?) on conflict(filing_id) do update set
                          custom_id=excluded.custom_id,status='reserved',reserved_usd=excluded.reserved_usd,
                          estimated_input_tokens=excluded.estimated_input_tokens,batch_id=null,raw_output=null,
                          stop_reason=null,marks_json=null,error=null""",
                       (doc.filing_id, custom_id, "reserved", reserved, estimated_tokens, retry_count))
            pending.append((doc.filing_id, custom_id, params))
            remaining -= reserved
        db.commit()

        batch_size = max(1, int(llm.get("batch_size", 2000)))
        for offset in range(0, len(pending), batch_size):
            group = pending[offset:offset + batch_size]
            payload = [{"custom_id": custom_id, "params": params} for _, custom_id, params in group]
            try:
                batch_id = _batch_id(batches.create(requests=payload))
                db.execute("insert or replace into batches(batch_id,status) values (?,?)", (batch_id, "submitted"))
                db.executemany("update requests set status='submitted',batch_id=? where filing_id=?",
                               [(batch_id, filing_id) for filing_id, _, _ in group])
                db.commit()
            except Exception as exc:
                if _clear_rejection(exc):
                    for filing_id, _, _ in group:
                        row = db.execute("select retry_count from requests where filing_id=?", (filing_id,)).fetchone()
                        retry_count = row[0] + 1
                        status = "retry" if retry_count <= 1 else "error"
                        db.execute("update requests set status=?,reserved_usd=0,error=?,retry_count=? where filing_id=?",
                                   (status, f"submission rejected: {exc}", retry_count, filing_id))
                        outcomes[filing_id] = f"submission rejected: {exc}"
                else:
                    for filing_id, _, _ in group:
                        db.execute("update requests set status='uncertain',error=? where filing_id=?",
                                   (f"submission uncertain: {exc}", filing_id))
                        outcomes[filing_id] = f"submission uncertain: {exc}"
                db.commit()

        _collect_batches(db, batches, llm)
        _parse_available(db, by_id, cfg, outcomes)
        for doc in docs:
            if doc.filing_id in outcomes:
                continue
            row = db.execute("select status,error from requests where filing_id=?", (doc.filing_id,)).fetchone()
            outcomes[doc.filing_id] = (row["error"] if row and row["status"] in {"error", "parse_error"}
                                       else "pending")
        return outcomes
    finally:
        db.close()
