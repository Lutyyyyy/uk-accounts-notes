"""Compare extracted filing results with hand-transcribed benchmark JSON."""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

from ..model import FilingResult, Note


def _norm(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold()))


def _similar(left: str, right: str) -> float:
    a, b = _norm(left), _norm(right)
    return SequenceMatcher(None, a, b).ratio() if a or b else 1.0


def _without_section_number(value: str) -> str:
    return re.sub(r"^\s*(?:(?:\d+(?:\.\d+)*)|(?:\(?[a-z]\)))\s*[.)-]?\s*", "", value, flags=re.I)


def _best_pairs(left: list, right: list, score, threshold: float) -> list[tuple[int, int, float]]:
    candidates = [(score(a, b), i, j) for i, a in enumerate(left) for j, b in enumerate(right)]
    used_left: set[int] = set()
    used_right: set[int] = set()
    matches = []
    for value, i, j in sorted(candidates, reverse=True):
        if value < threshold or i in used_left or j in used_right:
            continue
        used_left.add(i)
        used_right.add(j)
        matches.append((i, j, value))
    return matches


def _filing_id(truth: dict, path: Path) -> str:
    if truth.get("file_name"):
        return re.sub(r"^\d{2}_", "", Path(truth["file_name"]).stem)      # "51_07592365_2013_..." has a list number
    return re.sub(r"^\d{2}_", "", path.stem)


def _year(truth: dict, filing_id: str) -> int | None:
    if isinstance(truth.get("year"), int):
        return truth["year"]
    match = re.search(r"_(20\d{2}|19\d{2})(?:_|$)", filing_id)
    if not match:
        match = re.search(r"\b(20\d{2}|19\d{2})\b", str(truth.get("year_end", "")))
    return int(match.group(1)) if match else None


def _truth_notes(truth: dict) -> list[dict]:
    notes = truth.get("notes", [])
    return notes if isinstance(notes, list) else []


def _number_ok(expected: dict, actual: Note) -> bool:
    return str(expected.get("note_number", "")).strip() == actual.number.strip()


def _note_matches(expected: list[dict], actual: list[Note]) -> list[tuple[int, int, float]]:
    """Pairs by number and title. A note whose number was lost (empty) still pairs by its title, so that its
    figures and text are scored; it does not count as a found note."""
    def value(left, right):
        if right.number.strip() and not _number_ok(left, right):
            return -1.0
        return _similar(str(left.get("note_title", "")), right.title)
    return _best_pairs(expected, actual, value, .85)


def _subsection_matches(expected_note: dict, actual_note: Note) -> list[tuple[int, int, float]]:
    expected = expected_note.get("subsections", [])
    return _best_pairs(expected, actual_note.subsections,
                       lambda a, b: _similar(_without_section_number(str(a.get("heading", ""))),
                                             _without_section_number(b.heading)), .85)


def _amount(value: str) -> Decimal | None:
    text = value.strip().replace(",", "").replace("£", "").replace("$", "").replace("€", "")
    if not text:
        return None
    if text in {"-", "–", "—"}:
        return Decimal(0)
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1].strip()
    if text.endswith("%"):
        text = text[:-1].strip()
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    return -result if negative else result


def _truth_figures(notes: list[dict]) -> list[tuple[int, str, str, Decimal]]:
    figures = []
    for note_index, note in enumerate(notes):
        for body in [note, *note.get("subsections", [])]:
            for table in body.get("tables", []):
                headers = table.get("headers", [])
                for row in table.get("rows", []):
                    line_item = str(row[0]) if row else ""
                    for column in range(1, max(len(headers), len(row))):
                        raw = str(row[column]) if column < len(row) else ""
                        value = _amount(raw)
                        header = str(headers[column]) if column < len(headers) else ""
                        # a dash under no header is a separator ("Equipment - 25%"), not a nil amount
                        if value is not None and (header.strip() or value != 0):
                            figures.append((note_index, line_item, header, value))
    return figures


def _actual_figures(notes: list[Note]) -> list[tuple[int, str, str, Decimal]]:
    figures = []
    for note_index, note in enumerate(notes):
        blocks = list(note.blocks) + [block for section in note.subsections for block in section.blocks]
        for table in (block for block in blocks if block.type == "table"):
            for row in table.rows:
                line_item = row[0] if row else ""
                for column in range(1, max(len(table.headers), len(row))):
                    raw = row[column] if column < len(row) else ""
                    value = _amount(raw)
                    header = table.headers[column] if column < len(table.headers) else ""
                    if value is not None and (header.strip() or value != 0):
                        figures.append((note_index, line_item, header, value))
    return figures


def _figure_matches(expected, actual, note_map: dict[int, int], require_column: bool) -> list[tuple[int, int, float]]:
    def value(left, right):
        if note_map.get(left[0]) != right[0] or left[3] != right[3]:
            return -1.0
        line_score = _similar(left[1], right[1])
        if line_score < .8:
            return -1.0
        if not require_column:
            return line_score
        column_score = _similar(left[2], right[2])
        return min(line_score, column_score) if column_score >= .75 else -1.0
    return _best_pairs(expected, actual, value, .75 if require_column else .8)


def _actual_text(note: Note) -> str:
    parts = [block.text for block in note.blocks if block.type == "text"]
    parts.extend(block.text for section in note.subsections for block in section.blocks if block.type == "text")
    return "\n".join(parts)


def _expected_text(note: dict) -> str:
    return "\n".join([str(note.get("text", "")),
                      *[str(section.get("text", "")) for section in note.get("subsections", [])]])


def _words(value: str) -> list[str]:
    return re.findall(r"\w+", value.casefold())


def _pct(numerator: float, denominator: float) -> float:
    return round(100 * numerator / denominator, 2) if denominator else 100.0


def _totals() -> dict:
    names = ("notes", "subsections", "figure_amounts", "figures")
    result = {f"{name}_{part}": 0 for name in names for part in ("tp", "expected", "actual")}
    result.update(text_sum=0.0, text_notes=0, filings=0, wrong_but_ok=0)
    return result


def _metrics(totals: dict) -> dict:
    result = {"filings": totals["filings"]}
    for name in ("notes", "subsections", "figure_amounts", "figures"):
        result[f"{name}_recall"] = _pct(totals[f"{name}_tp"], totals[f"{name}_expected"])
        result[f"{name}_precision"] = _pct(totals[f"{name}_tp"], totals[f"{name}_actual"])
    result["text_similarity"] = _pct(totals["text_sum"], totals["text_notes"])
    result["wrong_but_ok"] = totals["wrong_but_ok"]
    return result


def score(results: Iterable[FilingResult], truth_dir: str | Path) -> dict:
    actual_by_id = {result.meta.filing_id: result for result in results}
    overall = _totals()
    groups = {"2009-2014": _totals(), "other_years": _totals()}
    misses: list[str] = []
    for path in sorted(Path(truth_dir).glob("*.json")):
        truth = json.loads(path.read_text())
        expected_notes = _truth_notes(truth)
        if not expected_notes and str(truth.get("has_notes", "")).casefold() != "no":
            continue
        filing_id = _filing_id(truth, path)
        result = actual_by_id.get(filing_id)
        actual_notes = result.notes if result else []
        if result is None:
            misses.append(f"{filing_id}: no result")
        group = groups["2009-2014" if (_year(truth, filing_id) or 0) in range(2009, 2015) else "other_years"]
        targets = (overall, group)

        note_pairs = _note_matches(expected_notes, actual_notes)
        note_map = {left: right for left, right, _ in note_pairs}
        subsection_tp = 0
        expected_subsections = sum(len(note.get("subsections", [])) for note in expected_notes)
        actual_subsections = sum(len(note.subsections) for note in actual_notes)
        for left, right, _ in note_pairs:
            section_pairs = _subsection_matches(expected_notes[left], actual_notes[right])
            subsection_tp += len(section_pairs)
            matched_left = {i for i, _, _ in section_pairs}
            matched_right = {j for _, j, _ in section_pairs}
            for i, section in enumerate(expected_notes[left].get("subsections", [])):
                if i not in matched_left:
                    misses.append(f"{filing_id}: missing subsection {expected_notes[left].get('note_number', '')} {section.get('heading', '')}")
            for j, section in enumerate(actual_notes[right].subsections):
                if j not in matched_right:
                    misses.append(f"{filing_id}: unexpected subsection {actual_notes[right].number} {section.heading}")

        expected_figures = _truth_figures(expected_notes)
        actual_figures = _actual_figures(actual_notes)
        amount_pairs = _figure_matches(expected_figures, actual_figures, note_map, False)
        figure_pairs = _figure_matches(expected_figures, actual_figures, note_map, True)
        matched_expected_figures = {i for i, _, _ in figure_pairs}
        matched_actual_figures = {j for _, j, _ in figure_pairs}
        for i, figure in enumerate(expected_figures):
            if i not in matched_expected_figures:
                misses.append(f"{filing_id}: missing figure note {expected_notes[figure[0]].get('note_number', '')}, "
                              f"item {_norm(figure[1])}, column {_norm(figure[2])}, amount {figure[3]}")
        for j, figure in enumerate(actual_figures):
            if j not in matched_actual_figures:
                misses.append(f"{filing_id}: unexpected figure note {actual_notes[figure[0]].number}, "
                              f"item {_norm(figure[1])}, column {_norm(figure[2])}, amount {figure[3]}")

        matched_expected_notes = {i for i, _, _ in note_pairs}
        matched_actual_notes = {j for _, j, _ in note_pairs}
        similarities = []
        for left, right, _ in note_pairs:
            similarity = SequenceMatcher(None, _words(_expected_text(expected_notes[left])),
                                         _words(_actual_text(actual_notes[right]))).ratio()
            similarities.append(similarity)
            if similarity < 1:
                misses.append(f"{filing_id}: note {expected_notes[left].get('note_number', '')} text {similarity:.1%}")
        similarities.extend(0.0 for _ in range(len(expected_notes) - len(note_pairs)))
        found = sum(_number_ok(expected_notes[i], actual_notes[j]) for i, j, _ in note_pairs)
        for i, j, _ in note_pairs:
            if not _number_ok(expected_notes[i], actual_notes[j]):
                misses.append(f"{filing_id}: note number lost {expected_notes[i].get('note_number', '')} {actual_notes[j].title}")
        for i, note in enumerate(expected_notes):
            if i not in matched_expected_notes:
                misses.append(f"{filing_id}: missing note {note.get('note_number', '')} {note.get('note_title', '')}".rstrip())
        for j, note in enumerate(actual_notes):
            if j not in matched_actual_notes:
                misses.append(f"{filing_id}: unexpected note {note.number} {note.title}".rstrip())

        figure_recall = len(figure_pairs) / len(expected_figures) if expected_figures else 1.0
        wrong_ok = bool(result and result.status == "ok" and
                        (found < len(expected_notes) or figure_recall < .95))
        counts = {
            "notes": (found, len(expected_notes), len(actual_notes)),
            "subsections": (subsection_tp, expected_subsections, actual_subsections),
            "figure_amounts": (len(amount_pairs), len(expected_figures), len(actual_figures)),
            "figures": (len(figure_pairs), len(expected_figures), len(actual_figures)),
        }
        for totals in targets:
            totals["filings"] += 1
            for name, (tp, expected, actual) in counts.items():
                totals[f"{name}_tp"] += tp
                totals[f"{name}_expected"] += expected
                totals[f"{name}_actual"] += actual
            totals["text_sum"] += sum(similarities)
            totals["text_notes"] += len(expected_notes)
            totals["wrong_but_ok"] += int(wrong_ok)

    metrics = _metrics(overall)
    grouped = {name: _metrics(values) for name, values in groups.items()}
    lines = ["Quality score", f"Filings: {metrics['filings']}"]
    for name in ("notes", "subsections", "figure_amounts", "figures"):
        lines.append(f"{name.replace('_', ' ').title()} recall/precision: "
                     f"{metrics[f'{name}_recall']:.2f}% / {metrics[f'{name}_precision']:.2f}%")
    lines.extend([f"Word text similarity: {metrics['text_similarity']:.2f}%",
                  f"Wrong but status ok: {metrics['wrong_but_ok']}"])
    for name, values in grouped.items():
        lines.append(f"{name}: {values['filings']} filings, notes {values['notes_recall']:.2f}%, "
                     f"figure amounts {values['figure_amounts_recall']:.2f}%, "
                     f"figures {values['figures_recall']:.2f}%, text {values['text_similarity']:.2f}%")
    lines.append("Misses:")
    lines.extend(f"- {miss}" for miss in misses)
    return {**metrics, "groups": grouped, "misses": misses, "report": "\n".join(lines)}


def _director_text(sections) -> str:
    return "\n".join(
        block.text for section in sections for block in section.blocks if block.type == "text"
    )


def _truth_director_text(sections: list[dict]) -> str:
    return "\n".join(str(section.get("text", "")) for section in sections)


def score_directors(results: Iterable[FilingResult], truth_dir: str | Path) -> dict:
    """Score declarations and reports independently from the notes benchmark."""
    actual_by_id = {result.meta.filing_id: result for result in results}
    totals = {
        "filings": 0,
        "statements_expected": 0, "statements_actual": 0, "statements_tp": 0,
        "report_expected": 0, "report_actual": 0, "report_tp": 0,
        "headings_expected": 0, "headings_actual": 0, "headings_tp": 0,
        "statements_text": 0.0, "statements_text_count": 0,
        "report_text": 0.0, "report_text_count": 0,
    }
    misses: list[str] = []
    for path in sorted(Path(truth_dir).glob("*.json")):
        truth = json.loads(path.read_text())
        filing_id = _filing_id(truth, path)
        result = actual_by_id.get(filing_id)
        expected_statements = list(truth.get("directors_statements", []))
        expected_report = list(truth.get("directors_report", []))
        actual_statements = result.directors_statements if result else []
        actual_report = result.directors_report if result else []
        totals["filings"] += 1
        for name, expected, actual in (
            ("statements", expected_statements, actual_statements),
            ("report", expected_report, actual_report),
        ):
            expected_found, actual_found = bool(expected), bool(actual)
            totals[f"{name}_expected"] += int(expected_found)
            totals[f"{name}_actual"] += int(actual_found)
            totals[f"{name}_tp"] += int(expected_found and actual_found)
            if expected_found:
                similarity = SequenceMatcher(
                    None, _words(_truth_director_text(expected)), _words(_director_text(actual))
                ).ratio()
                totals[f"{name}_text"] += similarity
                totals[f"{name}_text_count"] += 1
                if similarity < 0.95:
                    misses.append(f"{filing_id}: {name} text {similarity:.1%}")
            if expected_found and not actual_found:
                misses.append(f"{filing_id}: missing {name}")
            elif actual_found and not expected_found:
                misses.append(f"{filing_id}: unexpected {name}")

        expected_headings = [str(section.get("heading", "")) for section in expected_report]
        actual_headings = [section.heading for section in actual_report]
        heading_pairs = _best_pairs(expected_headings, actual_headings, _similar, 0.75)
        totals["headings_expected"] += len(expected_headings)
        totals["headings_actual"] += len(actual_headings)
        totals["headings_tp"] += len(heading_pairs)
        if len(heading_pairs) != max(len(expected_headings), len(actual_headings)):
            misses.append(f"{filing_id}: report headings {actual_headings!r}")

    return {
        "filings": totals["filings"],
        "statements_recall": _pct(totals["statements_tp"], totals["statements_expected"]),
        "statements_precision": _pct(totals["statements_tp"], totals["statements_actual"]),
        "report_recall": _pct(totals["report_tp"], totals["report_expected"]),
        "report_precision": _pct(totals["report_tp"], totals["report_actual"]),
        "report_headings_recall": _pct(totals["headings_tp"], totals["headings_expected"]),
        "report_headings_precision": _pct(totals["headings_tp"], totals["headings_actual"]),
        "statements_text_similarity": _pct(totals["statements_text"], totals["statements_text_count"]),
        "report_text_similarity": _pct(totals["report_text"], totals["report_text_count"]),
        "misses": misses,
    }
