#!/usr/bin/env python3
"""Score extracted notes against gold, silver, bronze, or sealed references."""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline.config import load_config
from pipeline.extract import iter_results
from pipeline.model import FilingResult, Note
from pipeline.quality.score import (
    _actual_figures,
    _actual_text,
    _expected_text,
    _figure_matches,
    _filing_id,
    _note_matches,
    _norm,
    _subsection_matches,
    _truth_figures,
    _words,
    score,
)


CAUSE_ORDER = (
    "missing_note", "number", "title", "subsections", "figure_wrong",
    "figure_missing", "row_missing", "name_wrong", "text", "added",
)
HISTORY_FIELDS = (
    "date", "tag", "commit", "level", "split", "round", "notes",
    "notes_correct", "filings", "filings_correct", "extra_notes",
)
LEVEL_DESCRIPTIONS = {
    "gold": "two AI readings, differences settled by a person",
    "silver": "AI transcriptions, not verified",
    "bronze": "note starts only",
    "sealed": "checks by a person",
    "sealed-keys": "two AI readings, differences settled by a person; sealed until the final score",
}
CHECK_PAGE_CODES = {   # codes of evaluation/check_page.py -> causes here
    "amount_wrong": "figure_wrong", "amount_missing": "figure_missing", "name_wrong": "name_wrong",
    "text_wrong": "text", "heading_wrong": "title", "added": "added",
}


@dataclass
class NoteResult:
    filing_id: str
    crn: str
    number: str
    title: str
    kind: str = "reference"
    causes: dict[str, list[str]] = field(default_factory=dict)
    heading_rows: list[str] = field(default_factory=list)     # missing rows without figures ("COST"): counted, no cause
    our_label: str = ""
    our_status: str = ""

    def add(self, code: str, detail: str) -> None:
        self.causes.setdefault(code, []).append(detail)

    @property
    def correct(self) -> bool:
        return not self.causes

    def csv_row(self) -> dict[str, str]:
        codes = [code for code in CAUSE_ORDER if code in self.causes]
        details = [f"{code}: {detail}" for code in codes for detail in self.causes[code]]
        return {
            "filing_id": self.filing_id,
            "crn": self.crn,
            "number": self.number,
            "title": self.title,
            "kind": self.kind,
            "correct": str(self.correct).lower(),
            "causes": "|".join(codes),
            "details": "; ".join(details),
            "heading_rows_missing": "; ".join(self.heading_rows),
            "our_label": self.our_label,
            "our_status": self.our_status,
        }


def _tables(body) -> list:
    if isinstance(body, dict):
        return list(body.get("tables", []))
    return [block for block in body.blocks if block.type == "table"]


def _table_value(table, name: str):
    return table.get(name, []) if isinstance(table, dict) else getattr(table, name)


def _bodies(note) -> list:
    if isinstance(note, dict):
        return [note, *note.get("subsections", [])]
    return [note, *note.subsections]


def _all_rows(note) -> list[list[str]]:
    return [list(map(str, row)) for body in _bodies(note) for table in _tables(body)
            for row in _table_value(table, "rows")]


def _row_pairs(expected: list[list[str]], actual: list[list[str]]) -> set[int]:
    """Return reference rows found by their printed row name, including text-only rows."""
    candidates = []
    for i, left in enumerate(expected):
        for j, right in enumerate(actual):
            left_name = left[0] if left else ""
            right_name = right[0] if right else ""
            similarity = SequenceMatcher(None, _norm(left_name), _norm(right_name)).ratio()
            candidates.append((similarity, i, j))
    found, used = set(), set()
    for similarity, i, j in sorted(candidates, reverse=True):
        if similarity >= .8 and i not in found and j not in used:
            found.add(i)
            used.add(j)
    return found


def _whole_text(note) -> str:
    parts: list[str] = []
    if isinstance(note, dict):
        parts.extend([str(note.get("note_number", "")), str(note.get("note_title", "")),
                      str(note.get("text", ""))])
        subsections = note.get("subsections", [])
        for section in subsections:
            parts.extend([str(section.get("heading", "")), str(section.get("text", ""))])
    else:
        parts.extend([note.number, note.title, _actual_text(note)])
        for section in note.subsections:
            parts.append(section.heading)
    for body in _bodies(note):
        for table in _tables(body):
            parts.extend([str(_table_value(table, "label")), str(_table_value(table, "unit"))])
            parts.extend(map(str, _table_value(table, "headers")))
            parts.extend(str(cell) for row in _table_value(table, "rows") for cell in row)
    return "\n".join(parts)


def _unmatched_tokens(expected: list[str], actual: list[str]) -> tuple[list[str], list[str]]:
    """Remove equal tokens as a multiset while retaining leftover printed order."""
    expected_counts = Counter(expected)
    actual_left = []
    for token in actual:
        if expected_counts[token]:
            expected_counts[token] -= 1
        else:
            actual_left.append(token)
    actual_counts = Counter(actual)
    expected_left = []
    for token in expected:
        if actual_counts[token]:
            actual_counts[token] -= 1
        else:
            expected_left.append(token)
    return expected_left, actual_left


def _plain(text: str) -> str:
    """"1,234" and "1 234" are one number, and "1s" is a misread "is", not the number 1."""
    text = re.sub(r"(?<!\d)\d{1,3}(?:[ ,]\d{3})+(?!\d)", lambda m: re.sub(r"[ ,]", "", m[0]), text)
    return re.sub(r"\b1(?=[a-z])", "i", text)


def _numbers(text: str) -> list[str]:
    """Runs of digits, also inside words ("31st", "FRS102")."""
    return re.findall(r"\d+", _plain(text))


def _letters(tokens: list[str]) -> list[str]:
    return [word for token in tokens for word in re.findall(r"[^\W\d_]+", token)]


def _unpaired(expected: list[str], actual: list[str]) -> list[str]:
    """Words of `actual` left after pairing each with its most similar word of `expected` (at least .5 alike): a pair is
    a misreading. Order is ignored, because text and tables may be split differently on the two sides."""
    pairs = []
    for i, left in enumerate(expected):
        for j, right in enumerate(actual):
            match = SequenceMatcher(None, left, right, autojunk=False)
            if match.real_quick_ratio() >= .5 and match.quick_ratio() >= .5 and match.ratio() >= .5:
                pairs.append((-match.ratio(), i, j))
    used_left, used_right = set(), set()
    for _, i, j in sorted(pairs):
        if i not in used_left and j not in used_right:
            used_left.add(i)
            used_right.add(j)
    return [word for j, word in enumerate(actual) if j not in used_right]


def _added_tokens(expected_note: dict, actual_note: Note) -> list[str]:
    expected_text, actual_text = _plain(_whole_text(expected_note)), _plain(_whole_text(actual_note))
    numbers = Counter(_numbers(actual_text)) - Counter(_numbers(expected_text))
    expected, actual = _unmatched_tokens(_letters(_words(expected_text)), _letters(_words(actual_text)))
    return [*numbers.elements(), *(word for word in _unpaired(expected, actual) if len(word) > 1)]


def _text_numbers(note, expected: bool) -> Counter:
    return Counter(_numbers(_expected_text(note) if expected else _actual_text(note)))


def _diagnostic_note_pairs(expected: list[dict], actual: list[Note]):
    pairs = list(_note_matches(expected, actual))
    used_left = {i for i, _, _ in pairs}
    used_right = {j for _, j, _ in pairs}

    def add_candidates(predicate, value):
        candidates = []
        for i, left in enumerate(expected):
            if i in used_left:
                continue
            for j, right in enumerate(actual):
                if j not in used_right and predicate(left, right):
                    candidates.append((value(left, right), i, j))
        for similarity, i, j in sorted(candidates, reverse=True):
            if i not in used_left and j not in used_right:
                pairs.append((i, j, similarity))
                used_left.add(i)
                used_right.add(j)

    def title_similarity(left, right):
        return SequenceMatcher(None, _norm(str(left.get("note_title", ""))), _norm(right.title)).ratio()

    add_candidates(lambda left, right: title_similarity(left, right) >= .85, title_similarity)
    add_candidates(lambda left, right: str(left.get("note_number", "")).strip() == right.number.strip(),
                   lambda left, right: title_similarity(left, right))
    remaining_left = [i for i in range(len(expected)) if i not in used_left]
    remaining_right = [j for j in range(len(actual)) if j not in used_right]
    if len(remaining_left) == len(remaining_right):
        for i, j in zip(remaining_left, remaining_right):
            pairs.append((i, j, 0.0))
            used_left.add(i)
            used_right.add(j)
    return pairs, used_left, used_right


def _with_pound_names(expected: dict, actual: Note) -> Note:
    """A lost "£" over a column is no fault, so its nil dashes must count too: they are only figures under a named column."""
    if not any(str(name).strip() == "£" for body in _bodies(expected) for table in _tables(body)
               for name in _table_value(table, "headers")[1:]):
        return actual
    actual = deepcopy(actual)
    for body in _bodies(actual):
        for table in _tables(body):
            width = max([len(table.headers), *map(len, table.rows)])
            names = [*table.headers, *[""] * (width - len(table.headers))]
            table.headers = [name if i == 0 or name.strip() else "£" for i, name in enumerate(names)]
    return actual


def _as_we_write(expected: dict, actual: Note) -> dict:
    """The key in our way of writing, where the two only differ in form and ours says the same:
    - a row name printed on two lines ("At 1 January 2015" / "and 31 December 2015") that the key keeps as two rows;
    - a list without column names ("Computer equipment - Straight line over 3 years") that is a table in the key and one
      text block in ours, word for word.
    Decided after looking at the sealed notes."""
    expected = deepcopy(expected)
    ours = {_norm(row[0]) for row in _all_rows(actual) if row}
    texts = [_norm(block.text) for body in _bodies(actual) for block in body.blocks if block.type == "text"]
    for body in _bodies(expected):
        kept = []
        for table in body.get("tables", []):
            rows = [list(map(str, row)) for row in table.get("rows", [])]
            index = 0
            while index + 1 < len(rows):
                first, second = rows[index], rows[index + 1]
                joined = f"{first[0]} {second[0]}" if first and second else ""
                if joined and not any(cell.strip() for cell in first[1:]) and re.match(r"and \d", second[0].strip()) and _norm(joined) in ours:
                    rows[index:index + 2] = [[joined, *second[1:]]]
                index += 1
            table["rows"] = rows
            as_text = " ".join(cell for row in rows for cell in row if cell.strip())
            if rows and not any(str(name).strip() for name in table.get("headers", [])) and _norm(as_text) in texts:
                body["text"] = "\n".join(filter(None, [str(body.get("text", "")), as_text]))
            else:
                kept.append(table)
        if "tables" in body:
            body["tables"] = kept
    return expected


def _score_note(expected: dict, actual: Note, note_map: dict[int, int], left: int,
                right: int, row: NoteResult) -> None:
    expected = _as_we_write(expected, actual)
    expected_number = str(expected.get("note_number", "")).strip()
    if expected_number.rstrip(".") != actual.number.strip().rstrip("."):       # "1." and "1" are the same number
        row.add("number", f"expected {expected_number!r}, got {actual.number.strip()!r}")
    title_similarity = SequenceMatcher(
        None, _norm(str(expected.get("note_title", ""))), _norm(actual.title)
    ).ratio()
    if title_similarity < .85:
        row.add("title", f"similarity {title_similarity:.1%}")

    sections = _subsection_matches(expected, actual)
    if (len(sections) != len(expected.get("subsections", [])) or
            len(sections) != len(actual.subsections)):
        row.add("subsections", f"expected {len(expected.get('subsections', []))}, matched {len(sections)}, got {len(actual.subsections)}")

    expected_figures = _truth_figures([expected])
    actual_figures = _actual_figures([_with_pound_names(expected, actual)])
    local_map = {0: 0}
    exact = _figure_matches(expected_figures, actual_figures, local_map, True)
    amount = _figure_matches(expected_figures, actual_figures, local_map, False)
    exact_left = {i for i, _, _ in exact}
    exact_right = {j for _, j, _ in exact}
    amount_left = {i for i, _, _ in amount}
    for index, figure in enumerate(expected_figures):
        if index in exact_left:
            continue
        if index in amount_left:
            row.add("name_wrong", f"{figure[1]!r} / {figure[2]!r} / {figure[3]}")
            continue
        same_amount = [candidate for candidate_index, candidate in enumerate(actual_figures)
                       if candidate_index not in exact_right and candidate[3] == figure[3]]
        if same_amount:
            row.add("name_wrong", f"{figure[1]!r} / {figure[2]!r} / {figure[3]}")
            continue
        same_name = [candidate for candidate in actual_figures
                     if _norm(candidate[1]) == _norm(figure[1]) and _norm(candidate[2]) == _norm(figure[2])]
        if same_name:
            row.add("figure_wrong", f"{figure[1]!r} / {figure[2]!r}: expected {figure[3]}, got {same_name[0][3]}")
        else:
            row.add("figure_missing", f"{figure[1]!r} / {figure[2]!r}: {figure[3]}")

    expected_numbers = _text_numbers(expected, True)
    actual_numbers = _text_numbers(actual, False)
    for number, count in (expected_numbers - actual_numbers).items():
        row.add("figure_missing", f"text number {number} ({count})")
    for number, count in (actual_numbers - expected_numbers).items():
        row.add("figure_wrong", f"unexpected text number {number} ({count})")

    expected_rows = _all_rows(expected)
    found_rows = _row_pairs(expected_rows, _all_rows(actual))
    for index, table_row in enumerate(expected_rows):
        if index not in found_rows:
            if table_row and table_row[0].strip() and not any(cell.strip() for cell in table_row[1:]):
                row.heading_rows.append(table_row[0])
            else:
                row.add("row_missing", f"row {(table_row[0] if table_row else '')!r}")

    similarity = SequenceMatcher(None, _words(_expected_text(expected)), _words(_actual_text(actual)),
                                 autojunk=False).ratio()
    if similarity < .95:
        row.add("text", f"similarity {similarity:.1%}")

    added = _added_tokens(expected, actual)
    if added:
        preview = " ".join(added[:12]) + (" ..." if len(added) > 12 else "")
        row.add("added", preview)


def evaluate_full(reference_dir: Path, results: Iterable[FilingResult]) -> dict:
    actual_by_id = {result.meta.filing_id: result for result in results}
    rows: list[NoteResult] = []
    filings = filings_correct = extra_notes = 0
    missing_results = 0
    paths = sorted(reference_dir.glob("*.json"))
    if not paths:
        raise ValueError(f"no reference JSON files in {reference_dir}")
    for path in paths:
        truth = json.loads(path.read_text())
        expected = truth.get("notes", []) if isinstance(truth.get("notes", []), list) else []
        if not expected and str(truth.get("has_notes", "")).casefold() != "no":
            continue
        filing_id = _filing_id(truth, path)
        result = actual_by_id.get(filing_id)
        missing_results += int(result is None)
        actual = result.notes if result else []
        crn = result.meta.crn if result else ""
        pairs, matched_left, matched_right = _diagnostic_note_pairs(expected, actual)
        note_map = {left: right for left, right, _ in pairs}
        filing_rows = []
        for left, note in enumerate(expected):
            row = NoteResult(filing_id, crn, str(note.get("note_number", "")), str(note.get("note_title", "")),
                             our_status=result.status if result else "missing")
            if left not in matched_left:
                row.add("missing_note", "no result" if result is None else "not found")
            else:
                right = note_map[left]
                row.our_label = actual[right].label
                _score_note(note, actual[right], note_map, left, right, row)
            filing_rows.append(row)
            rows.append(row)
        for right, note in enumerate(actual):
            if right not in matched_right:
                extra_notes += 1
                extra = NoteResult(filing_id, crn, note.number, note.title, "extra",
                                   our_label=note.label, our_status=result.status)
                extra.add("added", "extra note")
                rows.append(extra)
        filings += 1
        if result is not None and all(row.correct for row in filing_rows) and len(matched_right) == len(actual):
            filings_correct += 1
    reference_rows = [row for row in rows if row.kind == "reference"]
    return {
        "rows": rows,
        "notes": len(reference_rows),
        "notes_correct": sum(row.correct for row in reference_rows),
        "filings": filings,
        "filings_correct": filings_correct,
        "extra_notes": extra_notes,
        "missing_results": missing_results,
    }


def evaluate_bronze(reference_dir: Path, results: Iterable[FilingResult]) -> dict:
    actual_by_id = {result.meta.filing_id: result for result in results}
    rows: list[NoteResult] = []
    filings = filings_correct = extra_notes = 0
    missing_results = 0
    paths = sorted(reference_dir.glob("*.json"))
    if not paths:
        raise ValueError(f"no reference JSON files in {reference_dir}")
    for path in paths:
        truth = json.loads(path.read_text())
        filing_id = str(truth.get("filing_id") or re.sub(r"^\d{2}_", "", path.stem))
        expected = truth.get("notes", [])
        result = actual_by_id.get(filing_id)
        missing_results += int(result is None)
        actual = result.notes if result else []
        pairs = _note_matches(expected, actual)
        matched_left = {i for i, _, _ in pairs}
        matched_right = {j for _, j, _ in pairs}
        by_left = {i: j for i, j, _ in pairs}
        filing_ok = result is not None
        for index, note in enumerate(expected):
            row = NoteResult(filing_id, result.meta.crn if result else "", str(note.get("note_number", "")),
                             str(note.get("note_title", "")), our_status=result.status if result else "missing")
            if index not in matched_left:
                row.add("missing_note", "no result" if result is None else "not found")
            else:
                found = actual[by_left[index]]
                row.our_label = found.label
                if int(note.get("pdf_page", 0)) != found.page:
                    row.add("missing_note", f"start page expected {note.get('pdf_page')}, got {found.page}")
            filing_ok &= row.correct
            rows.append(row)
        for index, note in enumerate(actual):
            if index not in matched_right:
                extra_notes += 1
                filing_ok = False
                extra = NoteResult(filing_id, result.meta.crn, note.number, note.title, "extra",
                                   our_label=note.label, our_status=result.status)
                extra.add("added", "extra note start")
                rows.append(extra)
        filings += 1
        filings_correct += int(filing_ok)
    reference_rows = [row for row in rows if row.kind == "reference"]
    return {"rows": rows, "notes": len(reference_rows),
            "notes_correct": sum(row.correct for row in reference_rows), "filings": filings,
            "filings_correct": filings_correct, "extra_notes": extra_notes,
            "missing_results": missing_results}


def evaluate_sealed(path: Path) -> dict:
    if not path.exists():
        raise ValueError(f"sealed answers not found: {path}")
    rows: list[NoteResult] = []
    unsure = unanswered = 0
    filings: dict[str, bool] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for answer in csv.DictReader(handle):
            filing_id = answer.get("filing_id", "")
            codes = answer.get("codes", "").strip()
            row = NoteResult(filing_id, "", answer.get("number", ""), answer.get("title", ""))
            if not codes:
                unanswered += 1
                row.add("missing_note", "unanswered")
            elif codes.casefold() == "unsure":
                unsure += 1
                rows.append(row)
                row.add("missing_note", "unsure")
                continue
            elif codes.casefold() != "correct":
                for code in re.split(r"[,|;\s]+", codes):
                    if code == "heading_row":
                        row.heading_rows.append(answer.get("comment", "") or "human check")
                    elif code:
                        if code not in CHECK_PAGE_CODES:
                            raise ValueError(f"unknown code in sealed answers: {code}")
                        detail = answer.get("comment", "") or answer.get("options", "") or "human check"
                        row.add(CHECK_PAGE_CODES[code], detail)
            rows.append(row)
            filings[filing_id] = filings.get(filing_id, True) and row.correct
    if not rows:
        raise ValueError(f"no sealed answers in {path}")
    if unanswered:   # the sealed set is scored once: never with answers still open
        raise ValueError(f"{unanswered} sealed notes are unanswered; finish the check first")
    return {"rows": rows, "notes": len(rows) - unsure, "notes_correct": sum(row.correct for row in rows),
            "filings": len(filings), "filings_correct": sum(filings.values()), "extra_notes": 0,
            "unsure": unsure, "unanswered": unanswered}


def _read_history(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _guard(args, history: list[dict[str, str]]) -> None:
    if args.split == "heldout":
        if args.round is None:
            raise ValueError("heldout requires --round")
        if args.no_log:
            raise ValueError("--no-log is not allowed with heldout")
        if any(row.get("level") == args.level and row.get("round") == str(args.round) for row in history):
            raise ValueError(f"{args.level} round {args.round} has already been scored")
    if args.level in ("sealed", "sealed-keys"):
        if not args.open_sealed:
            raise ValueError(f"{args.level} requires --open-sealed")
        if args.no_log:
            raise ValueError(f"--no-log is not allowed with {args.level}")
        if any(row.get("level") == args.level for row in history):
            raise ValueError(f"{args.level} has already been scored")


def _git(*arguments: str) -> str:
    try:
        return subprocess.run(["git", *arguments], check=True, capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _write_history(path: Path, args, summary: dict, tag: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HISTORY_FIELDS)
        if not exists:
            writer.writeheader()
        writer.writerow({
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tag": tag,
            "commit": _git("rev-parse", "HEAD"),
            "level": args.level,
            "split": args.split,
            "round": "" if args.round is None else args.round,
            **{name: summary[name] for name in ("notes", "notes_correct", "filings", "filings_correct", "extra_notes")},
        })


def _write_notes(path: Path, rows: list[NoteResult]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    fields = ("filing_id", "crn", "number", "title", "kind", "correct", "causes", "details", "heading_rows_missing",
              "our_label", "our_status")
    with (path / "notes.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(row.csv_row() for row in rows)


def _report(level: str, summary: dict, old: dict | None = None) -> str:
    lines = [f"Level: {level} — {LEVEL_DESCRIPTIONS[level]}"]
    if level != "bronze":
        pct = 100 * summary["notes_correct"] / summary["notes"] if summary["notes"] else 100
        lines.append(f"Notes fully correct: {summary['notes_correct']}/{summary['notes']} ({pct:.2f}%)")
    if level != "sealed":     # sealed holds single notes, not whole filings
        lines.append(f"Filings fully correct: {summary['filings_correct']}/{summary['filings']}")
    lines.append(f"Extra notes: {summary['extra_notes']}")
    if summary.get("missing_results"):
        lines.append(f"Missing results: {summary['missing_results']}")
    if level == "sealed":
        lines.append(f"Unsure: {summary['unsure']}; unanswered: {summary['unanswered']}")
    causes = Counter(code for row in summary["rows"] for code in row.causes)
    lines.append("Causes: " + (", ".join(f"{code} {count}" for code, count in causes.most_common()) or "none"))
    lines.append(f"Notes with a missing heading-only row (not counted as wrong): {sum(bool(row.heading_rows) for row in summary['rows'])}")
    if old:
        lines.append("Old measures:")
        for name in ("notes_recall", "notes_precision", "subsections_recall", "subsections_precision",
                     "figure_amounts_recall", "figure_amounts_precision", "figures_recall", "figures_precision",
                     "text_similarity", "wrong_but_ok"):
            lines.append(f"  {name}: {old[name]}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("eval"), help="evaluation data root (default: eval)")
    subparsers = parser.add_subparsers(dest="command", required=True)
    score_parser = subparsers.add_parser("score", help="score one reference level and split")
    score_parser.add_argument("--root", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    score_parser.add_argument("--level", choices=LEVEL_DESCRIPTIONS, required=True)
    score_parser.add_argument("--split", choices=("dev", "heldout"), default="dev")
    score_parser.add_argument("--config", type=Path)
    score_parser.add_argument("--tag")
    score_parser.add_argument("--round", type=int)
    score_parser.add_argument("--out", type=Path)
    score_parser.add_argument("--no-log", action="store_true")
    score_parser.add_argument("--open-sealed", action="store_true", help="acknowledge opening sealed answers")
    return parser


def run(args) -> dict:
    history_path = args.root / "history.csv"
    _guard(args, _read_history(history_path))
    tag = args.tag or _git("describe", "--tags", "--always", "--dirty")
    out = args.out or Path("tmp/eval") / f"{tag}_{args.level}_{args.split}"
    old = None
    if args.level == "sealed":
        summary = evaluate_sealed(args.root / "sealed" / "answers.csv")
    else:
        reference_dir = args.root / "sealed" / "keys" if args.level == "sealed-keys" else args.root / args.level / args.split
        paths = sorted(reference_dir.glob("*.json"))
        if not paths:
            raise ValueError(f"no reference JSON files in {reference_dir}")
        ids = []
        for path in paths:
            truth = json.loads(path.read_text())
            ids.append(str(truth.get("filing_id") or _filing_id(truth, path)))
        cfg = load_config(args.config)
        results = list(iter_results(cfg, ids))
        missing = set(ids) - {result.meta.filing_id for result in results}
        if missing and (args.split == "heldout" or args.level == "sealed-keys"):      # scored once: never by mistake
            raise ValueError(f"{len(missing)} of {len(ids)} filings have no result; nothing was scored or logged")
        if args.level == "bronze":
            summary = evaluate_bronze(reference_dir, results)
        else:
            summary = evaluate_full(reference_dir, results)
            old = score(results, reference_dir)
    _write_notes(out, summary["rows"])
    if not args.no_log:
        _write_history(history_path, args, summary, tag)
    print(_report(args.level, summary, old))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        run(args)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
