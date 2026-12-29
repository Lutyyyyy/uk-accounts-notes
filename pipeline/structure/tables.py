"""Printed lines -> paragraphs and tables. Knows nothing about notes, so any section of the accounts can use it.

body_blocks(lines, cfg)   text and table blocks of one stretch of lines, in printed order
share_headers(bodies)     tables without column headers take those of the table above with as many columns
"""
from __future__ import annotations

import re
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from itertools import combinations
from statistics import median

from ..model import Block, Word
from .lines import UNIT, BodyLine, join_words, settings
from .tidy import merge_split_columns, tidy_blocks, tidy_headings


_SECTION_LABELS = {
    "cost", "depreciation", "amortisation", "accumulated depreciation",
    "net book value", "net book values", "valuation", "equity shares", "cost or valuation",
    "depreciation and impairment", "carrying amount", "amounts written off", "debt",
    "current tax", "deferred tax", "effects of", "geographical segment",
    "amortisation and impairment",
    "loan maturity analysis", "wholly repayable within five years",
    "not wholly repayable within five years other than by instalments",
}
_CELL = re.compile(
    r"^(?:[£$€]|£?000|no|[.:_~—–-]|\(?\s*[£$€]?\s*[\dIl|\]][\dIl|\],.]*(?:\.\d+)?%?\s*\)?|nil)$",
    re.I,
)
_ParsedLine = tuple[str, list[str], BodyLine, bool]

_ROW_DATE = re.compile(
    r"^(At\s*)3[lLIitk|!\]]\s+"
    r"(January|March|May|July|August|October|December)\s+"
    r"((?:19|20)\d{2}|201!|20l1)$",
)


def _split_segments(line: BodyLine, cfg: dict) -> list[list[Word]]:
    if not line.words:
        return []
    threshold = line.page_width * float(settings(cfg).get("table_gap_ratio", 0.026))
    soft = line.page_width * float(settings(cfg).get("table_soft_gap_ratio", 0.010))
    right = line.page_width * float(settings(cfg).get("table_right_ratio", 0.43))
    segments: list[list[Word]] = [[line.words[0]]]
    for word in line.words[1:]:
        gap = word.x0 - segments[-1][-1].x1
        amount_split = (
            _is_cell(word.text) and (
                (_is_cell(_segment_text(segments[-1])) and (gap > soft or word.x0 > right))
                or (gap > soft and word.x0 > right)
            )
        )
        so_far = _segment_text(segments[-1])
        in_brackets = so_far.count("(") > so_far.count(")") and re.search(r"\((?:19|20)\d{2}\b[^()]*$", so_far)
        if gap > threshold or amount_split and not in_brackets:
            segments.append([word])
        else:
            segments[-1].append(word)
    return segments


def _join_cell(parts: list[str]) -> str:
    """"9," and "036" are one amount."""
    return re.sub(r"^(\(?\d{1,3},) (\d{3}\)?)$", r"\1\2", join_words(parts))


def _segment_text(segment: list[Word]) -> str:
    return _join_cell([word.text for word in segment])


def _is_cell(text: str) -> bool:
    compact = text.strip().replace(" ", "")
    if not compact:
        return False
    if _CELL.fullmatch(compact) or UNIT.fullmatch(compact):
        return True
    if not any(char.isdigit() for char in compact):
        return False
    letters = [char for char in compact if char.isalpha()]
    if any(char not in "IlOo" for char in letters):
        return False
    return not re.search(r"[!?]", compact)


def _line_features(line: BodyLine, cfg: dict) -> tuple[list[list[Word]], int | None]:
    segments = _split_segments(line, cfg)
    right_ratio = float(settings(cfg).get("table_right_ratio", 0.43))
    first_cell: int | None = None
    for index, segment in enumerate(segments):
        if segment[0].x0 >= line.page_width * right_ratio and _is_cell(_segment_text(segment)):
            first_cell = index
            break
    return segments, first_cell


def _rate_row(segments: list[list[Word]]) -> bool:
    if len(segments) < 2:
        return False
    right = _segment_text(segments[-1])
    return bool(re.match(
        r"^(?:[-–—=]\s*)?\d+(?:\.\d+)?(?:\s*%|\s+years?)(?:\s|$)",
        right,
        re.I,
    ))


def _header_cell(text: str) -> bool:
    compact = text.strip().replace(" ", "")
    if not compact:
        return True
    if " " in text.strip():
        return all(_header_cell(part) for part in text.split())
    if UNIT.fullmatch(compact) or compact.casefold() in {"no", "number"}:
        return True
    if re.fullmatch(r"(?:19|20)\d{2}", compact):
        return True
    if _clean_header_date(text) is not None:
        return True
    day, month, year = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|1[0-2])", r"(?:(?:19|20)?\d{2})"
    if re.fullmatch(rf"{day}[./-]{month}[./-]{year}", compact):
        return True
    if re.fullmatch(rf"(?:2[89]|3[01]){month}{year}", compact):      # "311211", the end of a month
        return True
    # one separator lost ("31.1213"); "25.102" and "401910" are amounts
    return len(re.sub(r"\D", "", compact)) >= 6 and bool(re.fullmatch(rf"{day}(?:[./-]{month}|{month}[./-]){year}", compact))


def _clean_header_date(text: str) -> str | None:
    """Return an unambiguous OCR date in a consistent form; reject amount look-alikes."""
    raw = text.strip()
    compact = raw.strip("|").replace(" ", "").replace("]", "1")
    day = r"(?:0?[1-9]|[12]\d|3[01])"
    month = r"(?:0?[1-9]|1[0-2])"
    year = r"(?:19|20)?\d{2}"
    match = re.fullmatch(rf"({day})[.,/-]({month})[.,/-]({year})", compact)
    if match is None:
        if len(re.sub(r"\D", "", compact)) < 6:
            return None
        match = re.fullmatch(rf"({day})(?:[.,/-]({month})|({month})[.,/-])({year})", compact)
        if match is not None:
            parts = (match.group(1), match.group(2) or match.group(3), match.group(4))
        elif re.fullmatch(r"(?:2[89]|3[01])\d{2} ?\d{2}", raw.strip("| ").replace("]", "1")):      # "3112 11", not "300 300"
            parts = (compact[:2], compact[2:4], compact[4:])
            if not re.fullmatch(month, parts[1]) or not 5 <= int(parts[2]) <= 40:
                return None
        else:
            return None
    else:
        parts = match.groups()
        if not any(char in raw for char in ",] |"):
            return raw
    return ".".join(str(int(part)) if index < 2 else part for index, part in enumerate(parts))


def _date_header_phrases(line: BodyLine, cfg: dict) -> list[list[Word]]:
    """Return two or more complete dates assembled from the figure-column words."""
    segments, first_cell = _line_features(line, cfg)
    if first_cell is None:
        return []
    words = [word for segment in segments[first_cell:] for word in segment]
    phrases = _phrases(words)
    dates: list[list[Word]] = []
    index = 0
    while index < len(phrases):
        phrase = phrases[index]
        if _clean_header_date(_segment_text(phrase)) is not None:
            dates.append(phrase)
            index += 1
            continue
        near = index + 1 < len(phrases) and phrases[index + 1][0].x0 - phrase[-1].x1 < 1.5 * (phrase[-1].y1 - phrase[-1].y0)
        combined = phrase + phrases[index + 1] if near else []
        if combined and _clean_header_date(_segment_text(combined)) is not None:
            dates.append(combined)
            index += 2
            continue
        if any(char.isdigit() for word in phrase for char in word.text):
            return []
        index += 1
    return dates if len(dates) >= 2 else []


def _date_header_line(line: BodyLine, cfg: dict) -> bool:
    return bool(_date_header_phrases(line, cfg))


def _line_is_data(line: BodyLine, cfg: dict) -> bool:
    segments, first_cell = _line_features(line, cfg)
    if _rate_row(segments):
        return True
    if first_cell is None:
        return _section_row(line.text, line)
    if _date_header_line(line, cfg):
        return False
    values = [_segment_text(segment) for segment in segments[first_cell:]]
    split_date = any(re.fullmatch(r"(?:0?[1-9]|[12]\d|3[01])[./-](?:0?[1-9]|1[0-2])", value.strip()) for value in values)
    return any(
        _is_cell(value) and not _header_cell(value)
        and not (split_date and re.fullmatch(r"\d{2}", value.strip()))
        for value in values
    )


def _section_row(text: str, line: BodyLine) -> bool:
    clean = re.sub(r"^[1Il|]\s+", "", text).lower().rstrip(":")
    if clean in _SECTION_LABELS:
        return True
    letters = [char for char in text if char.isalpha()]
    return bool(
        letters and len(text.split()) <= 3
        and all(char.isupper() for char in letters)
        and line.words and line.words[0].x0 < line.page_width * 0.40
    )


def _table_caption(text: str) -> bool:
    return bool(re.match(
        r"^(?:auditors?[’']?s? remuneration|amounts falling due\b|"
        r"(?:authorised|allotted|allocated|called up).*(?:share capital|fully paid))",
        text,
        re.I,
    ))


def _lead_sentence(text: str) -> bool:
    """A sentence that introduces a table ("Operating loss is stated after charging")."""
    return len(text.split()) >= 5 and bool(re.search(
        r"\b(?:stated after (?:charging|crediting)(?:\W+crediting)?|(?:given|shown|set out|analysed|explained) below|as follows)\W*$",
        text,
        re.I,
    ))


def _lead_sentences_first(lines: list[BodyLine]) -> list[BodyLine]:
    """Years printed above the introducing sentence belong to the table below it, so the sentence moves above them."""
    result: list[BodyLine] = []
    for line in lines:
        position = len(result)
        if _lead_sentence(line.text):
            while (
                position and result[position - 1].page == line.page
                and result[position - 1].words[0].x0 > line.page_width * 0.40
                and all(_header_cell(w.text) or w.text.isalpha() for w in result[position - 1].words)
            ):
                position -= 1
        result.insert(position, line)
    return result


def _without_specks(lines: list[BodyLine], cfg: dict) -> list[BodyLine]:
    """Drop lone marks (".", ":", "|") that stand under no column of figures: dirt on the scan, not a nil dash."""
    edges: dict[int, list[float]] = {}
    dash = lambda w: replace(w, text="—") if re.fullmatch(r"[—–_-]{2,4}", w.text) and re.search("[—–]", w.text) and w.x0 > right else w
    right = lines[0].page_width * 0.40 if lines else 0
    lines = [replace(line, words=[dash(w) for w in line.words]) for line in lines]
    for line in lines:
        for word in line.words:
            if word.x0 > line.page_width * 0.40 and re.search(r"\d|^[£$€]$|^[-–—]$", word.text):
                edges.setdefault(line.page, []).append(word.x1)
    result = []
    for line in lines:
        keep: list[Word] = []
        for word in line.words:
            alone = not keep or word.x0 - keep[-1].x1 > line.page_width * 0.02
            speck = re.fullmatch(r"[.:,']", word.text) or (word.conf < 50 and word.text in {"|", "i"})
            in_column = any(abs(word.x1 - edge) < line.page_width * 0.03 for edge in edges.get(line.page, []))
            after_figure = word.text in {"|", "i"} and keep and re.search(r"\d\)?$", keep[-1].text)
            if not (alone and speck and (after_figure or not in_column) and word.x0 > line.page_width * 0.30):
                keep.append(word)
        if keep:
            result.append(line if len(keep) == len(line.words) else replace(line, words=keep))
    return result


def _table_seed(line: BodyLine, cfg: dict) -> bool:
    segments, first_cell = _line_features(line, cfg)
    if first_cell is not None:
        label_words = sum(len(segment) for segment in segments[:first_cell])
        label = join_words([_segment_text(segment) for segment in segments[:first_cell]])
        if label_words > 18:
            return False
        cells = [s for s in segments[first_cell:] if re.search(r"\d", _segment_text(s)) and _is_cell(_segment_text(s))]
        before = segments[first_cell - 1][-1].x1 if first_cell else 0
        if len(cells) >= 2 and segments[first_cell][0].x0 - before > line.page_width * 0.026:
            return True
        if label_words > 6 and re.search(
            r"\b(?:is|are|was|were|includes?|represents?|amounted|payable|operates?)\b",
            label,
            re.I,
        ):
            return False
        return True
    return _rate_row(segments)


def _seed_regions(lines: list[BodyLine], cfg: dict) -> list[tuple[int, int]]:
    seeds = [index for index, line in enumerate(lines) if _table_seed(line, cfg)]
    regions: list[tuple[int, int]] = []
    start = previous = seeds[0]
    for seed in seeds[1:]:
        between = lines[previous + 1:seed]
        page_break = lines[seed].page - lines[previous].page
        short_bridge = (
            len(between) <= 3
            and sum(len(line.text.split()) for line in between) <= 18
            and not any(len(line.text.split()) > 12 for line in between)
            and not any(
                re.search(r"\b(?:is|are|was|were|includes?|represents?|amounted|payable|operates?)\b", line.text, re.I)
                for line in between
            )
        )
        if page_break <= 1 and short_bridge:
            previous = seed
            continue
        regions.append((start, previous + 1))
        start = previous = seed
    regions.append((start, previous + 1))
    return regions


def _expand_region(
    lines: list[BodyLine], cfg: dict, start: int, end: int, lower_bound: int
) -> tuple[int, int]:
    while start > lower_bound:
        prior = lines[start - 1]
        if prior.page != lines[start].page or len(prior.text.split()) > 12:
            break
        segments = _split_segments(prior, cfg)
        high = prior.words and prior.words[0].x0 > prior.page_width * 0.42
        column_header = (
            len(segments) >= 2 and len(prior.words) <= 12
            and any(segment[0].x0 > prior.page_width * 0.40 for segment in segments[1:])
        )
        wrapped_rate = (
            not re.search(r"[.!?;:]$", prior.text)
            and not re.match(r"^[a-z]", prior.text)
            and _rate_row(_split_segments(lines[start], cfg))
        )
        height = max(1.0, prior.y1 - prior.y0)
        wrapped_label = (
            prior.words and lines[start].words
            and prior.words[0].x0 < prior.page_width * 0.40
            and abs(prior.words[0].x0 - lines[start].words[0].x0) < prior.page_width * 0.04
            and lines[start].y0 - prior.y1 < height
            and not re.search(r"[.!?;:]$", prior.text)
            and not re.search(r"\b(?:is|are|was|were|has|have)\b", prior.text, re.I)
            and _line_is_data(lines[start], cfg)
        )
        if not (
            high or column_header or wrapped_rate or wrapped_label or _section_row(prior.text, prior)
            or _table_caption(prior.text)
        ):
            break
        start -= 1
    while end < len(lines):
        nxt = lines[end]
        if nxt.page != lines[end - 1].page or len(nxt.text.split()) > 12:
            break
        short_label = (
            nxt.words and nxt.words[0].x0 < nxt.page_width * 0.40
            and not re.search(r"[.!?;:]$", nxt.text)
            and not re.search(r"\b(?:is|are|was|were|has|have)\b", nxt.text, re.I)
        )
        if not (_section_row(nxt.text, nxt) or short_label):
            break
        end += 1
    return start, end


def _column_titles(lines: list[BodyLine], index: int, cfg: dict) -> bool:
    """Titles of two or more columns with nothing to their left, and units ("No.", "£") close below: a new table begins."""
    line = lines[index]
    if line.words[0].x0 < line.page_width * 0.40 or len(_split_segments(line, cfg)) < 2:
        return False
    return any(
        below.page == line.page and below.words[0].x0 > line.page_width * 0.40 and len(below.words) >= 2
        and all(UNIT.fullmatch(w.text) or w.text.casefold().strip(".") in {"no", "number"} for w in below.words)
        for below in lines[index + 1:index + 4]
    )


def _right_title_before_outer_table(lines: list[BodyLine], index: int, cfg: dict) -> bool:
    """A wrapped title at the right followed by a left label and right-side units starts a new table."""
    line = lines[index]
    if not line.words or line.words[0].x0 < line.page_width * 0.40 or _line_is_data(line, cfg):
        return False
    return any(
        below.page == line.page
        and below.words
        and below.words[0].x0 < below.page_width * 0.40
        and any(
            word.x0 > below.page_width * 0.40 and UNIT.fullmatch(word.text.replace(" ", ""))
            for word in below.words
        )
        for below in lines[index + 1:index + 5]
    )


def _share_total_before_period(
    lines: list[BodyLine], index: int, start: int, end: int,
) -> bool:
    """The total closes one period's share table; the next period starts a new one."""
    period = re.compile(r"^(?:previous|current)\s+period\b", re.I)
    if not re.match(r"^total\s+share\s+capital\b", lines[index].text, re.I):
        return False
    if index + 2 >= end or not period.match(lines[index + 1].text):
        return False
    columns = lines[index + 2].text
    if not (
        re.match(r"^class\b", columns, re.I)
        and re.search(r"\bnumber\s+of\s+shares\b", columns, re.I)
        and re.search(r"\bnominal\s+value\s+per\s+share\b", columns, re.I)
    ):
        return False
    return any(period.match(line.text) for line in lines[start:index])


def _split_region(lines: list[BodyLine], cfg: dict, start: int, end: int) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    current_start = start
    data_seen = False
    for index in range(start, end - 1):
        segments, first_cell = _line_features(lines[index], cfg)
        new_page_header = (
            data_seen and index > current_start
            and lines[index].page != lines[index - 1].page
            and lines[index].words[0].x0 > lines[index].page_width * 0.40
            and not _line_is_data(lines[index], cfg)       # a total carried over to the next page stays in its table
        )
        if data_seen and (new_page_header or _right_title_before_outer_table(lines, index, cfg)):
            result.append((current_start, index))
            current_start = index
            data_seen = False
        if (
            data_seen and first_cell is not None and not _line_is_data(lines[index], cfg)
            and lines[index - 1].page == lines[index].page
        ):
            result.append((current_start, index))
            current_start = index
            data_seen = False
        if data_seen and first_cell is None and _column_titles(lines, index, cfg):
            result.append((current_start, index))
            current_start = index
            data_seen = False
        if _line_is_data(lines[index], cfg):
            data_seen = True
        next_segments, next_cell = _line_features(lines[index + 1], cfg)
        caption = (
            first_cell is None and len(lines[index].text.split()) <= 8
            and bool(re.match(r"^[A-Z]", lines[index].text))
            and not _share_total_before_period(lines, index, current_start, end)
        )
        header_next = next_cell is not None and not _line_is_data(lines[index + 1], cfg)
        section = lines[index].text.lower().rstrip(":") in _SECTION_LABELS
        if data_seen and caption and header_next and not section:
            result.append((current_start, index))
            current_start = index
            data_seen = False
    result.append((current_start, end))
    return result


def _table_regions(lines: list[BodyLine], cfg: dict) -> list[tuple[int, int]]:
    if not any(_table_seed(line, cfg) for line in lines):
        return []
    expanded: list[tuple[int, int]] = []
    for start, end in _seed_regions(lines, cfg):
        lower_bound = expanded[-1][1] if expanded else 0
        expanded.append(_expand_region(lines, cfg, start, end, lower_bound))
    split = [piece for start, end in expanded for piece in _split_region(lines, cfg, start, end)]
    result = []
    for start, end in split:
        while start < end and _lead_sentence(lines[start].text):
            start += 1
        if start < end:
            result.append((start, end))
    return result


def _cluster_anchors(lines: list[BodyLine], cfg: dict) -> list[float]:
    points: list[float] = []
    fallback: list[float] = []
    width = lines[0].page_width
    for line in lines:
        segments, first_cell = _line_features(line, cfg)
        if _rate_row(segments):
            points.extend(max(word.x1 for word in segment) for segment in segments[1:])
            continue
        date_phrases = _date_header_phrases(line, cfg)
        if date_phrases:
            points.extend(max(word.x1 for word in phrase) for phrase in date_phrases)
            continue
        if first_cell is None:
            continue
        if not segments[:first_cell]:
            numeric = [segment for segment in segments if _is_cell(_segment_text(segment))]
            if len(numeric) >= 2:
                fallback.extend(
                    max(word.x1 for word in segment)
                    for segment in numeric if not UNIT.fullmatch(_segment_text(segment).replace(" ", ""))
                )
            continue
        for segment in segments[first_cell:]:
            if _is_cell(_segment_text(segment)) and not _spurious_dash(segment, cfg):
                points.append(max(word.x1 for word in segment))
    first_numeric = min(points, default=width)
    for line in lines:
        segments = _split_segments(line, cfg)
        if len(segments) < 3 or _line_is_data(line, cfg):
            continue
        for segment in segments[1:]:
            right = max(word.x1 for word in segment)
            if line.page_width * 0.24 < right < first_numeric - line.page_width * 0.04:
                points.append(right)
    if not points:
        points = fallback
    tolerance = width * float(settings(cfg).get("column_tolerance_ratio", 0.035))
    clusters: list[list[float]] = []
    for point in sorted(points):
        if clusters and point - median(clusters[-1]) <= tolerance:
            clusters[-1].append(point)
        else:
            clusters.append([point])
    anchors = [median(cluster) for cluster in clusters]
    edges = _header_edges(lines, cfg)
    if len(edges) > len(anchors):
        anchors = sorted(anchors + [
            edge for edge in edges if all(abs(edge - anchor) > width * 0.05 for anchor in anchors)
        ])
    return anchors[-6:]


def _header_edges(lines: list[BodyLine], cfg: dict) -> list[float]:
    """Right edges of the years (or units) above the figures: a column exists even if all its dashes were read badly."""
    best: list[float] = []
    for line in lines[:4]:
        if _line_is_data(line, cfg):
            break
        for pattern in (r"(?:19|20)\d{2}", r"[£$€]"):
            edges = [w.x1 for w in line.words if w.x0 > line.page_width * 0.40 and re.fullmatch(pattern, w.text)]
            if len(edges) > len(best):
                best = edges
    return best if len(best) >= 2 else []


def _text_columns(lines: list[BodyLine], cfg: dict, anchors: list[float]) -> list[tuple[float, int]]:
    """Left edge and column of headers such as "Class", whose cells are words."""
    result = []
    for line in lines:
        segments = _split_segments(line, cfg)
        if len(segments) < 3 or _line_is_data(line, cfg):
            continue
        for segment in segments[1:]:
            column = _nearest_column(segment, anchors)
            if abs(anchors[column] - segment[-1].x1) < line.page_width * 0.02 and not _header_cell(_segment_text(segment)):
                result.append((segment[0].x0, column))
        if result:
            break
    return result


def _nearest_column(segment: list[Word], anchors: list[float]) -> int:
    right = max(word.x1 for word in segment)
    return min(range(len(anchors)), key=lambda i: abs(anchors[i] - right))


def _nearest_header_column(segment: list[Word], anchors: list[float]) -> int:
    center = (min(word.x0 for word in segment) + max(word.x1 for word in segment)) / 2
    return min(range(len(anchors)), key=lambda i: abs(anchors[i] - center))


def _phrases(words: list[Word]) -> list[list[Word]]:
    """Words printed with a normal space between them belong together."""
    phrases: list[list[Word]] = []
    for word in words:
        if phrases and (
            word.x0 - phrases[-1][-1].x1 < 0.8 * max(1.0, word.y1 - word.y0)
            and not re.fullmatch(r"(?:19|20)\d{2}|[£$€]", word.text)
            and not re.fullmatch(r"(?:19|20)\d{2}|[£$€]", phrases[-1][-1].text)
            or phrases[-1][0].text.startswith("=")
        ):
            phrases[-1].append(word)
        else:
            phrases.append([word])
    return phrases


def _place_phrase(phrase: list[Word], anchors: list[float], years: list[str]) -> list[tuple[list[Word], int]]:
    """The columns of one header phrase: one column, one title over several columns, or several titles printed close together."""
    center = lambda words: (words[0].x0 + words[-1].x1) / 2
    covered = sorted({_nearest_header_column([word], anchors) for word in phrase})
    inside = [c for c in covered if phrase[0].x0 <= anchors[c] <= phrase[-1].x1]
    linking = {"and", "of", "for", "to", "in", "the", "&"}
    one_year_only = re.search(r"\b(?:restated|audited|unaudited)\b", _segment_text(phrase), re.I)
    if years and len(phrase) > 1 and phrase[0].text[:1].isupper() and phrase[-1].text not in linking and not one_year_only and not any(
        char.isdigit() for word in phrase for char in word.text
    ):
        for a, b in zip(range(len(years)), range(1, len(years))):
            position = (center(phrase) - anchors[a]) / max(1.0, anchors[b] - anchors[a])
            if years[a] != years[b] and 0.3 < position < 0.7:
                return [(phrase, a), (phrase, b)]
    if len(phrase) == 1 or len(inside) < 2:
        return [(phrase, _nearest_header_column(phrase, anchors))]
    half = len(phrase) // 2
    repeated = [w.text for w in phrase[:half]] == [w.text for w in phrase[half:]]
    if len(inside) == 2 and not repeated and any(word.text in {"and", "of"} for word in phrase) and not any(
        char.isdigit() for word in phrase for char in word.text
    ):
        return [(phrase, column) for column in inside]
    def cost(split):
        broken = sum(part[0].text in linking for part in split[1:])
        return sum(abs(center(part) - anchors[c]) for part, c in zip(split, inside)) + broken * (phrase[-1].x1 - phrase[0].x0)
    def parts(cuts):
        edges = (0, *cuts, len(phrase))
        return [phrase[a:b] for a, b in zip(edges, edges[1:])]
    best = min(
        (parts(cuts) for cuts in combinations(range(1, len(phrase)), len(inside) - 1)),
        key=cost,
    )
    return list(zip(best, inside))


def _spurious_dash(segment: list[Word], cfg: dict) -> bool:
    text = _segment_text(segment).strip()
    maximum = float(settings(cfg).get("ocr_dash_max_conf", 50))
    return text in {"-", "–", "—"} and min(word.conf for word in segment) < maximum


def _zero_marker(text: str) -> str | None:
    text = text.strip()
    if text == "0":
        return "0"
    if text in {"-", "–", "—"}:
        return "-"
    return None


def _total_contradicts_zero(
    parsed: list[_ParsedLine], first_data: int, candidate: int, column: int, candidate_label: str,
) -> bool:
    """Reject nil when a following explicit total needs a non-zero missing value."""
    number = re.compile(r"^\(?[£$€]?\s*([\d,]+(?:\.\d+)?)\)?$")
    start = first_data
    for index in range(first_data, candidate):
        label, _, line, _ = parsed[index]
        if _section_row(label, line):
            start = index + 1
    if re.fullmatch(r"(?:at\b.+|closing balance)", candidate_label, re.I):
        values = []
        for label, cells, line, _ in parsed[start:candidate]:
            if not label.strip() or _section_row(label, line):
                continue
            value = cells[column].strip() if column < len(cells) else ""
            match = number.fullmatch(value)
            if not value or match is None:
                break
            amount = float(match.group(1).replace(",", ""))
            values.append(-amount if value.startswith("(") and value.endswith(")") else amount)
        else:
            if values and abs(sum(values)) > 0.005:
                return True

    start = first_data
    for index in range(first_data, len(parsed)):
        label, cells, line, _ = parsed[index]
        if _section_row(label, line):
            start = index + 1
        is_total = (
            not label.strip()
            or re.fullmatch(r"(?:sub)?total", label.strip(), re.I)
            or re.fullmatch(r"(?:at\b.+|closing balance)", label.strip(), re.I)
        )
        if not (start <= candidate < index) or not is_total:
            continue
        total_match = number.fullmatch(cells[column].strip()) if column < len(cells) else None
        if total_match is None:
            continue
        values: list[float] = []
        complete = True
        for row_index, (row_label, row_cells, row_line, _) in enumerate(parsed[start:index], start):
            if not row_label.strip() or column >= len(row_cells):
                continue
            value = row_cells[column].strip()
            if not value:
                if row_index == candidate or _section_row(row_label, row_line):
                    continue
                complete = False
                break
            match = number.fullmatch(value)
            if match is None:
                complete = False
                break
            amount = float(match.group(1).replace(",", ""))
            values.append(-amount if value.startswith("(") and value.endswith(")") else amount)
        if complete and values:
            total = float(total_match.group(1).replace(",", ""))
            if cells[column].strip().startswith("(") and cells[column].strip().endswith(")"):
                total = -total
            if abs(sum(values) - total) > 0.005:
                return True
        start = index + 1
    return False


def _repair_lost_values(
    parsed: list[_ParsedLine], first_data: int, anchors: list[float], cfg: dict,
) -> None:
    """Move a lone closing OCR sign from a row name back to its visibly aligned figure column."""
    candidates: list[tuple[int, str, int, str | None, bool]] = []
    for index in range(first_data, len(parsed)):
        label, cells, line, _ = parsed[index]
        if any(cell.strip() for cell in cells):
            continue
        segments = _split_segments(line, cfg)
        if len(segments) < 2 or len(segments[-1]) != 1 or _segment_text(segments[-1]) not in {")", "]", "}"}:
            continue
        column = _nearest_column(segments[-1], anchors)
        if abs(segments[-1][-1].x1 - anchors[column]) >= line.page_width * 0.02:
            continue
        clean = join_words([_segment_text(segment) for segment in segments[:-1]])
        if not clean or _section_row(clean, line):
            continue
        following = parsed[index + 1] if index + 1 < len(parsed) else None
        if following and (
            (not following[0] and any(cell.strip() for cell in following[1]))
            or _row_name_continues(clean, following[0])
        ):
            continue
        alternate_text = segments[-1][0].alt.strip()
        alternate = _zero_marker(alternate_text)
        candidates.append((index, clean, column, alternate, bool(alternate_text) and alternate is None))

    for index, clean, column, alternate, alternate_conflicts in candidates:
        peers = [
            marker
            for other_index, (_, cells, _, _) in enumerate(parsed[first_data:], first_data)
            if other_index != index and column < len(cells)
            if (marker := _zero_marker(cells[column])) is not None
        ]
        section_start = first_data
        section_end = len(parsed)
        for other_index, (label, _, line, _) in enumerate(parsed[first_data:], first_data):
            if not _section_row(label, line):
                continue
            if other_index < index:
                section_start = other_index + 1
            elif other_index > index:
                section_end = other_index
                break
        section_peers = [
            marker
            for other_index, (_, cells, _, _) in enumerate(parsed[section_start:section_end], section_start)
            if other_index != index and column < len(cells)
            if (marker := _zero_marker(cells[column])) is not None
        ]
        ambiguous_nil = any(
            cells[column].strip() in {":", ".", "_", "~"}
            for other_index, (_, cells, _, _) in enumerate(parsed[section_start:section_end], section_start)
            if other_index != index and column < len(cells)
        )
        neighbours = [
            _zero_marker(parsed[other][1][column])
            for other in (index - 1, index + 1)
            if section_start <= other < section_end and column < len(parsed[other][1])
        ]
        adjacent = neighbours[0] if len(neighbours) == 2 and neighbours[0] == neighbours[1] else None
        consistent = next(iter(set(section_peers)), None) if len(set(section_peers)) == 1 else None
        inferred = "" if ambiguous_nil else adjacent or (
            consistent if consistent and peers.count(consistent) >= 2 else ""
        )
        value = "" if alternate_conflicts else alternate or inferred
        if value and _total_contradicts_zero(parsed, first_data, index, column, clean):
            value = ""
        label, cells, line, is_data = parsed[index]
        cells[column] = value
        parsed[index] = (clean, cells, line, is_data or bool(value))


def _parse_table_lines(
    lines: list[BodyLine], cfg: dict, anchors: list[float]
) -> tuple[list[_ParsedLine], int]:
    parsed: list[_ParsedLine] = []
    first_data = len(lines)
    text_columns = _text_columns(lines, cfg, anchors)
    in_column = lambda segment, line: any(abs(segment[-1].x1 - a) < line.page_width * 0.02 for a in anchors)
    for index, line in enumerate(lines):
        segments, first_cell = _line_features(line, cfg)
        cells = [""] * len(anchors)
        label_segments = segments
        rate = _rate_row(segments)
        is_data = _line_is_data(line, cfg)
        if rate:
            label_segments = segments[:1]
            for segment in segments[1:]:
                col = _nearest_column(segment, anchors)
                cells[col] = _join_cell([cells[col], _segment_text(segment)])
        elif first_cell is not None:
            label_segments = segments[:first_cell]
            for segment in segments[first_cell:]:
                if _spurious_dash(segment, cfg) and not in_column(segment, line):
                    label_segments.append(segment)
                    continue
                if _is_cell(_segment_text(segment)):
                    col = _nearest_column(segment, anchors)
                    value = _segment_text(segment)
                    cells[col] = _join_cell([cells[col], value])
                elif anchors:
                    col = _nearest_column(segment, anchors)
                    if abs(max(word.x1 for word in segment) - anchors[col]) < line.page_width * 0.06:
                        cells[col] = _join_cell([cells[col], _segment_text(segment)])
                    else:
                        label_segments.append(segment)
        if is_data and text_columns and len(label_segments) > 1:
            kept = label_segments[:1]
            for segment in label_segments[1:]:
                column = next((c for x, c in text_columns if abs(segment[0].x0 - x) < line.page_width * 0.03), None)
                if column is None or cells[column]:
                    kept.append(segment)
                else:
                    cells[column] = _segment_text(segment)
            label_segments = kept
        label = join_words([_segment_text(segment) for segment in label_segments])
        parsed.append((label, cells, line, is_data))
        is_section = _section_row(label, line)
        if is_data and first_data == len(lines):
            first_data = index
    if first_data == len(lines):
        first_data = next((i for i, item in enumerate(parsed) if item[3]), len(lines))
    unit_after = next(
        (
            index for index in range(first_data + 1, min(len(parsed), first_data + 4))
            if UNIT.search(parsed[index][2].text)
            and parsed[index][2].words[0].x0 > parsed[index][2].page_width * 0.40
        ),
        None,
    )
    if unit_after is not None:
        for index in range(first_data, unit_after + 1):
            item = parsed[index]
            parsed[index] = (item[0], item[1], item[2], False)
        first_data = next(
            (index for index in range(unit_after + 1, len(parsed)) if parsed[index][3]),
            len(parsed),
        )
    if 0 < first_data < len(parsed):
        label, cells, _, _ = parsed[first_data - 1]
        year_cells = [cell for cell in cells if re.fullmatch(r"(?:19|20)\d{2}", cell.strip())]
        earlier_header = any(
            UNIT.search(item[2].text) or re.search(r"\b(?:19|20)\d{2}\b", item[2].text)
            for item in parsed[:first_data - 1]
        )
        if (
            label and year_cells and earlier_header
            and not re.fullmatch(r"(?:group|company|parent|notes?)", label, re.I)
        ):
            item = parsed[first_data - 1]
            parsed[first_data - 1] = (item[0], item[1], item[2], True)
            first_data -= 1
    parsed, first_data = _rows_of_words(parsed, first_data, cfg, anchors)
    _repair_lost_values(parsed, first_data, anchors, cfg)
    return parsed, first_data


def _rows_of_words(
    parsed: list[_ParsedLine], first_data: int, cfg: dict, anchors: list[float]
) -> tuple[list[_ParsedLine], int]:
    """Below the line with the years, a line with a label and something in every column is a row, even if its cells are words."""
    years = next((
        i for i, item in enumerate(parsed[:first_data])
        if sum(bool(re.fullmatch(r"(?:19|20)\d{2}", w.text)) for w in item[2].words) >= 2
        and item[2].words[0].x0 > item[2].page_width * 0.40
    ), None)
    if years is None or len(anchors) < 2:
        return parsed, first_data
    above: list[str] = [""] * len(anchors)
    for index in range(years + 1, first_data):
        line = parsed[index][2]
        segments = [s for s in _split_segments(line, cfg) if re.search(r"\w", _segment_text(s))]
        high = [s for s in segments if s[0].x0 > line.page_width * 0.40]
        if any(UNIT.search(w.text) for w in line.words):
            above = [""] * len(anchors)
            continue
        cells = [""] * len(anchors)
        for segment in high:
            column = _nearest_column(segment, anchors)
            cells[column] = join_words([cells[column], _segment_text(segment)])
        if len(high) < len(anchors):
            return parsed, first_data
        if len(high) == len(segments):
            above = cells
            continue
        label = join_words([_segment_text(s) for s in segments if s not in high])
        parsed[index] = (label, [join_words([a, c]) for a, c in zip(above, cells)], line, True)
        start = index - 1 if any(above) else index
        if start < index:
            parsed.pop(start)
        return parsed, start
    return parsed, first_data


def _row_name_continues(first: str, second: str) -> bool:
    if not first or not second or _separate_row_name(first, second):
        return False
    return bool(
        re.match(r"^[a-z]", second)
        or re.search(r"\b(?:of|the|and|for|in|by|to|which|with)$", re.sub(r"\W+$", "", first), re.I)
    )


def _separate_row_name(first: str, second: str) -> bool:
    if re.search(r":\W*$", first) or re.match(r"\W*(?:\w{1,2}[.)]\s|continued\b)", second, re.I):      # "d) Intangible assets"
        return True
    if re.search(r"\bcompanies act\b", second, re.I):      # small print under the table
        return True
    if second and re.match(r"\W*(?:as )?(?:at|balance)\b.*\b(?:19|20)\d\d\W*$", first, re.I) and not re.match(r"(?:and|to|as)\b", second, re.I):      # "At 31 March 2013" is complete
        return True
    if re.match(r"at\b", second) and re.search(r"\band$", first, re.I):      # "Provided for the period and" "at 31 March 2010"
        return False
    return bool(
        re.match(r"^(?:(?:on |eliminated on |less )?(?:additions|disposals?|transfers|revaluations?|impairments?)\b|charge\b|provided\b|at(?:\b|\d))", second, re.I)
    )


def _header_lines(
    parsed: list[_ParsedLine], first_data: int, cfg: dict
) -> tuple[list[_ParsedLine], str, int]:
    header_lines = parsed[:first_data]
    row_prefix = ""
    if first_data and first_data < len(parsed):
        prior_label, prior_cells, prior_line, _ = parsed[first_data - 1]
        current_line = parsed[first_data][2]
        height = max(1.0, prior_line.y1 - prior_line.y0)
        close = current_line.page == prior_line.page and current_line.y0 - prior_line.y1 < 1.2 * height
        if (
            prior_label and not any(prior_cells) and close
            and prior_label.lower().rstrip(":") not in _SECTION_LABELS
            and not _table_caption(prior_label)
            and not re.search(r"[.!?;:]$", prior_label)
            and all(segment[0].x0 < prior_line.page_width * 0.40 for segment in _split_segments(prior_line, cfg))
        ):
            current_label = parsed[first_data][0]
            indent = current_line.words[0].x0 - prior_line.words[0].x0
            continues = bool(
                not _separate_row_name(prior_label, current_label)
                and (
                    _row_name_continues(prior_label, current_label)
                    or (
                        indent > prior_line.page_width * 0.02
                        and not re.match(r"^[-–—•]", current_label)
                    )
                )
            )
            if continues:
                row_prefix = prior_label
                header_lines = parsed[:first_data - 1]
            else:
                item = parsed[first_data - 1]
                parsed[first_data - 1] = (item[0], item[1], item[2], True)
                first_data -= 1
                header_lines = parsed[:first_data]
    return header_lines, row_prefix, first_data


def _table_metadata(
    header_lines: list[_ParsedLine], anchors: list[float], cfg: dict
) -> tuple[str, str, list[str]]:
    headers = [""] + [""] * len(anchors)
    label = ""
    unit = ""
    unit_centers = sorted(
        (word.x0 + word.x1) / 2
        for _, _, line, _ in header_lines
        for word in line.words
        if UNIT.fullmatch(word.text.replace(" ", ""))
    )
    year_words = max((
        [w for w in line.words if re.fullmatch(r"(?:19|20)\d{2}", w.text)] for _, _, line, _ in header_lines
    ), key=len, default=[])
    years = [w.text for w in year_words] if len(year_words) == len(anchors) else []
    if len(unit_centers) == len(anchors):
        header_anchors = unit_centers
    elif years:
        header_anchors = [(w.x0 + w.x1) / 2 for w in year_words]
    else:
        header_anchors = anchors
    for header_label, cells, line, _ in header_lines:
        if _table_caption(line.text):
            label = join_words([label, line.text])
            continue
        segments = _split_segments(line, cfg)
        edge_ratio = float(settings(cfg).get("header_edge_ratio", 0.40))
        header_edge = min(anchors[0] - line.page_width * 0.08, line.page_width * edge_ratio)
        has_high = any(max(word.x1 for word in segment) >= header_edge for segment in segments)
        left_text = join_words([word.text for word in line.words if word.x1 < header_edge])
        if left_text and line.words[0].x0 < line.page_width * 0.40:
            if has_high:
                headers[0] = join_words([headers[0], left_text])
            else:
                label = join_words([label, left_text])
        high_words = [word for word in line.words if word.x1 >= header_edge]
        date_phrases = _date_header_phrases(line, cfg)
        date_words = {id(word) for phrase in date_phrases for word in phrase}
        phrases = [
            phrase for phrase in _phrases(high_words)
            if not any(id(word) in date_words for word in phrase)
        ] + date_phrases
        placed = [
            item for phrase in sorted(phrases, key=lambda phrase: phrase[0].x0)
            for item in _place_phrase(phrase, header_anchors, years)
        ]
        for segment, col in placed:
            text = _segment_text(segment)
            if not text:
                continue
            if text == "|" and date_phrases:
                continue
            text = _clean_header_date(text) or text
            headers[col + 1] = join_words([headers[col + 1], text])
            if UNIT.fullmatch(text.replace(" ", "")):
                unit = text.replace(" ", "")
    year = ""
    for column in range(1, len(headers)):
        found = re.search(r"\b(?:19|20)\d{2}\b", headers[column])
        if found:
            year = found.group()
        elif year and UNIT.fullmatch(headers[column].replace(" ", "")):
            headers[column] = f"{year} {headers[column]}"
    if all(not header for header in headers[1:]):
        headers = [headers[0]] + [unit if index == len(anchors) - 1 else "" for index in range(len(anchors))]
    return label, unit, headers


def _table_rows(
    parsed: list[_ParsedLine], first_data: int, row_prefix: str,
    anchors: list[float], cfg: dict,
) -> list[list[str]]:
    rows: list[list[str]] = []
    pending = row_prefix
    body = parsed[first_data:]
    for row_index, (row_label, cells, line, is_data) in enumerate(body):
        if not is_data and not (row_label and any(cells)):
            if line.words and line.words[0].x0 > line.page_width * 0.40 and rows:
                for segment in _split_segments(line, cfg):
                    column = _nearest_column(segment, anchors) + 1
                    rows[-1][column] = join_words([rows[-1][column], _segment_text(segment)])
                continue
            previous_wrap = bool(
                rows and "%" not in row_label and _row_name_continues(rows[-1][0], row_label)
            )
            group_heading = bool(
                row_label.endswith(":")
                or (
                    re.match(r"^At\s+\d", row_label, re.I)
                    and not (
                        row_index + 1 < len(body)
                        and re.match(r"^and\b", body[row_index + 1][0], re.I)
                    )
                )
                or re.match(
                    r"^(?:auditors?[\u2019']?s? remuneration|amounts falling due\b|called up,?.*fully paid)",
                    row_label,
                    re.I,
                )
            )
            following = body[row_index + 1] if row_index + 1 < len(body) else None
            if previous_wrap and not any(rows[-1][1:]) and following and following[3] and _row_name_continues(row_label, following[0]):
                pending = join_words([rows.pop()[0], row_label])      # a name on three lines, the figures beside the last
            elif previous_wrap:
                rows[-1][0] = join_words([rows[-1][0], row_label])
            elif _section_row(row_label, line) or group_heading:
                if pending:
                    rows.append([pending] + [""] * len(anchors))
                    pending = ""
                rows.append([row_label] + [""] * len(anchors))
            else:
                next_item = body[row_index + 1] if row_index + 1 < len(body) else None
                continues = False
                if next_item and next_item[3] and line.words and next_item[2].words:
                    next_label = next_item[0]
                    indent = next_item[2].words[0].x0 - line.words[0].x0
                    continues = bool(
                        not _separate_row_name(row_label, next_label)
                        and (
                            _row_name_continues(row_label, next_label)
                            or (
                                indent > line.page_width * 0.02
                                and not re.match(r"^[-–—•]", next_label)
                            )
                        )
                    )
                if continues:
                    pending = join_words([pending, row_label])
                else:
                    if pending:
                        rows.append([pending] + [""] * len(anchors))
                        pending = ""
                    rows.append([row_label] + [""] * len(anchors))
            continue
        row_label = join_words([pending, row_label])
        pending = ""
        rows.append([row_label] + cells)
    if pending:
        rows.append([pending] + [""] * len(anchors))
    return rows


def _repair_row_dates(headers: list[str], rows: list[list[str]]) -> None:
    """Repair a narrowly recognisable OCR error in a table's row names."""
    printed_years = {
        match.group()
        for cell in [*headers, *(row[0] for row in rows)]
        for match in re.finditer(r"\b(?:19|20)\d{2}\b", cell)
    }
    for row in rows:
        found = _ROW_DATE.fullmatch(row[0])
        if not found:
            continue
        prefix, month, year = found.groups()
        if year == "201!":
            year = "2011"
        elif year.lower() == "20l1":
            year = "2011"
        if year not in printed_years:
            year = found.group(3)
        row[0] = f"{prefix}31 {month} {year}"


def _header_kind(header: str) -> str | None:
    """The two kinds which a year commonly spans in share tables."""
    if re.search(r"\bnominal value\b", header, re.I):
        return None
    kinds = set()
    if re.search(r"\b(?:no\.?|number)\b", header, re.I):
        kinds.add("number")
    if re.search(r"[£$€]", header):
        kinds.add("money")
    return kinds.pop() if len(kinds) == 1 else None


def _repair_spanning_years(
    headers: list[str], rows: list[list[str]], header_lines: list[_ParsedLine], anchors: list[float]
) -> None:
    """Copy a visibly spanning year to both names, without moving or adding columns."""
    year_re = re.compile(r"\b((?:19|20)\d{2})\b")
    words = [
        word for _, _, line, _ in header_lines for word in line.words
        if year_re.fullmatch(word.text)
    ]
    for left in range(1, len(headers) - 1):
        matches = [year_re.search(headers[index]) for index in (left, left + 1)]
        if bool(matches[0]) == bool(matches[1]):
            continue
        year = next(match.group(1) for match in matches if match)
        kinds = tuple(_header_kind(year_re.sub("", headers[index])) for index in (left, left + 1))
        if None in kinds or kinds[0] == kinds[1]:
            continue
        peers = [
            other for other in range(1, len(headers) - 1)
            if other != left
            and (_header_kind(year_re.sub("", headers[other])), _header_kind(year_re.sub("", headers[other + 1]))) == kinds
            and (first := year_re.search(headers[other])) is not None
            and (second := year_re.search(headers[other + 1])) is not None
            and first.group(1) == second.group(1) != year
        ]
        matching = [word for word in words if word.text == year]
        between = any(anchors[left - 1] < (word.x0 + word.x1) / 2 < anchors[left] for word in matching)
        empty = lambda column: all(len(row) <= column or not row[column].strip() for row in rows)
        extra_peer = next((
            other for other in peers
            if left + 2 < len(headers) and other + 2 < len(headers)
            and empty(other + 1) and not empty(other + 2)
            and empty(left + 1) and not empty(left + 2)
        ), None)
        extra = (
            not between and left > 1 and not matches[0]
            and headers[left - 1].strip() == year
            and extra_peer is not None
            and matching and header_lines
            and any(anchors[left - 2] < (word.x0 + word.x1) / 2 < anchors[left - 1] for word in matching)
        )
        if not peers or not (between or extra):
            continue
        headers[left] = f"{year} {year_re.sub('', headers[left]).strip()}"
        headers[left + 1] = f"{year} {year_re.sub('', headers[left + 1]).strip()}"


def _drop_false_year_column(headers: list[str], rows: list[list[str]]) -> None:
    """"2015 No. | 2015 £ | 2014 | 2014 No. | 2014 £" with "2015 £" empty: the year over the next pair is no column.

    Its figures are printed under "2015 £", a little to the right of the pound sign.
    """
    for column in range(2, len(headers) - 3):
        year = headers[column + 1].strip()
        if not re.fullmatch(r"(?:19|20)\d{2}", year):
            continue
        pairs = [headers[column - 1], headers[column], headers[column + 2], headers[column + 3]]
        if [_header_kind(name) for name in pairs] != ["number", "money", "number", "money"]:
            continue
        if year in pairs[0] or year in pairs[1] or year not in pairs[3]:
            continue
        if any(row[column].strip() for row in rows) or not any(row[column + 1].strip() for row in rows):
            continue
        for row in rows:
            row[column] = row.pop(column + 1)
        del headers[column + 1]
        return


def _repair_spanning_full_dates(headers: list[str], rows: list[list[str]]) -> None:
    """Copy a full date across its number/money pair, conservatively."""
    months = (
        r"January|February|March|April|May|June|July|August|September|"
        r"October|November|December"
    )
    full_re = re.compile(rf"^(\d{{1,2}}\s+(?:{months})\s+((?:19|20)\d{{2}}))\b", re.I)
    torn_re = re.compile(rf"^(\d{{1,2}}\s+(?:{months}))$", re.I)
    year_re = re.compile(r"^((?:19|20)\d{2})\b")

    prefixes = {
        match.group(1)[:-len(match.group(2))].strip().lower()
        for header in headers
        if (match := full_re.match(header.strip()))
    }
    prefixes.update(
        match.group(1).lower()
        for header in headers
        if (match := torn_re.match(header.strip()))
    )
    if len(prefixes) != 1:
        return

    def pair(left: int) -> tuple[re.Match[str], re.Match[str]] | None:
        if left + 1 >= len(headers):
            return None
        if [_header_kind(headers[left]), _header_kind(headers[left + 1])] != ["number", "money"]:
            return None
        years = [year_re.match(headers[index].strip()) for index in (left, left + 1)]
        if None in years or years[0].group(1) != years[1].group(1):
            return None
        return years[0], years[1]

    for column in range(1, len(headers) - 2):
        torn = torn_re.match(headers[column].strip())
        adjacent = pair(column + 1) if torn else None
        filled = any(column < len(row) and row[column].strip() for row in rows)
        shifted = (
            column > 2
            and full_re.match(headers[column - 2].strip())
            and [_header_kind(headers[column - 2]), _header_kind(headers[column - 1])] == ["number", "money"]
            and all(len(row) <= column - 1 or not row[column - 1].strip() for row in rows)
            and filled
        )
        if torn and adjacent and filled and not shifted:
            return

    column = 1
    while column < len(headers) - 1:
        left_full = full_re.match(headers[column].strip())
        right_full = full_re.match(headers[column + 1].strip())
        kinds = [_header_kind(headers[column]), _header_kind(headers[column + 1])]
        if kinds == ["number", "money"] and bool(left_full) != bool(right_full):
            full = left_full or right_full
            other = column + bool(left_full)
            year = year_re.match(headers[other].strip())
            if year and year.group(1) == full.group(2):
                headers[other] = full.group(1) + headers[other].strip()[len(year.group(1)):]
            column += 2
            continue

        torn = torn_re.match(headers[column].strip())
        adjacent = pair(column + 1) if torn else None
        empty = all(len(row) <= column or not row[column].strip() for row in rows)
        shifted = (
            torn and adjacent and column > 2
            and full_re.match(headers[column - 2].strip())
            and [_header_kind(headers[column - 2]), _header_kind(headers[column - 1])] == ["number", "money"]
            and all(len(row) <= column - 1 or not row[column - 1].strip() for row in rows)
            and any(column < len(row) and row[column].strip() for row in rows)
        )
        if torn and adjacent and (empty or shifted):
            date = f"{torn.group(1)} {adjacent[0].group(1)}"
            del headers[column]
            for row in rows:
                if column < len(row):
                    if shifted:
                        row[column - 1] = row[column]
                    del row[column]
            for index in (column, column + 1):
                year = year_re.match(headers[index].strip())
                headers[index] = date + headers[index].strip()[len(year.group(1)):]
            column += 2
            continue
        column += 1


def _money_columns(
    rows: list[list[str]], headers: list[str], unit: str, cfg: dict
) -> None:
    if not rows:
        return
    minimum = int(settings(cfg).get("ocr_money_normalize_min_peers", 1))
    width = max(len(row) for row in rows)
    excluded = re.compile(
        r"\b(?:rate|price|per share|share value|pence|percentage)\b|%", re.I
    )
    whole = re.compile(r"^\(?-?(?:\d{4,}|\d{1,3}(?:,\d{3})+)\)?$")
    dotted = re.compile(r"^(\(?-?\d{1,3}(?:\.\d{3})+\)?)$")
    for column in range(1, width):
        values = [row[column].strip() for row in rows if column < len(row)]
        peers = sum(bool(whole.fullmatch(value.replace("£", ""))) for value in values)
        has_dash = any(value in {"-", "–", "—"} for value in values)
        column_is_money = not excluded.search(
            " ".join([unit, headers[column] if column < len(headers) else ""])
        )
        for row in rows:
            if column >= len(row) or not column_is_money or excluded.search(row[0]):
                continue
            value = row[column].strip()
            if dotted.fullmatch(value) and peers >= minimum:
                row[column] = value.replace(".", ",")
        if column_is_money and (has_dash or peers >= minimum):
            for row in rows:
                if (
                    column < len(row)
                    and not excluded.search(row[0])
                    and row[column].strip() in {":", ".", "_", "~"}
                ):
                    row[column] = "-"


def _without_wide_bars(lines: list[BodyLine]) -> list[BodyLine]:
    """A lone "|" that is wider than high is a ruled line or a guess, never a printed 1."""
    wide = lambda w: w.text in {"|", "]", "[", "l", "I"} and w.x1 - w.x0 > w.y1 - w.y0
    return [replace(line, words=[w for w in line.words if not wide(w)] or line.words) for line in lines]


def _without_low_rules(lines: list[BodyLine]) -> list[BodyLine]:
    """Drop a flat rule printed below a row, not a dash printed within it."""
    result: list[BodyLine] = []
    for line in lines:
        references = [word for word in line.words if re.search(r"[A-Za-z0-9]", word.text)]
        if not references:
            result.append(line)
            continue
        height = median(word.y1 - word.y0 for word in references)
        lower_edge = median(word.y1 for word in references)
        ruled = lambda word: (
            re.fullmatch(r"[_\-–—]+", word.text)
            and word.x1 - word.x0 > height * 1.5
            and word.y1 - word.y0 < height * 0.3
            and (word.y0 + word.y1) / 2 >= lower_edge
        )
        result.append(replace(line, words=[word for word in line.words if not ruled(word)]))
    return result


def _decimal_amount(text: str) -> Decimal | None:
    compact = text.strip()
    negative = compact.startswith("(") and compact.endswith(")")
    if negative:
        compact = compact[1:-1].strip()
    compact = compact.lstrip("£$€").strip()
    if compact.count(",") == 1 and "." not in compact and len(compact.rsplit(",", 1)[1]) == 2:
        compact = compact.replace(",", ".")
    else:
        compact = compact.replace(",", "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", compact):
        return None
    try:
        value = Decimal(compact)
    except InvalidOperation:
        return None
    return -value if negative else value


def _repair_share_period_table(table: Block, lines: list[BodyLine]) -> None:
    """Repair the two-period share-capital template, leaving near matches alone."""
    if not table.headers or not re.match(
        r"^(?:previous|current)\s+period\s+class\b", table.headers[0], re.I,
    ):
        return
    lowered = [header.casefold() for header in table.headers]
    try:
        number = next(i for i, header in enumerate(lowered) if "number of shares" in header)
        nominal = next(i for i, header in enumerate(lowered) if "nominal value per share" in header)
    except StopIteration:
        return
    total_column = len(table.headers) - 1
    if number == nominal or nominal == total_column:
        return

    raw_rows = [line for line in lines if re.search(r"\bshares?:", line.text, re.I)]
    share_rows = [row for row in table.rows if re.search(r"\bshares?\b", row[0], re.I)]
    header_line = next((line for line in lines if re.match(r"^class\b", line.text, re.I)), None)
    number_word = next(
        (word for word in header_line.words if word.text.casefold() == "number"), None,
    ) if header_line else None
    nominal_word = next(
        (word for word in header_line.words if word.text.casefold() == "nominal"), None,
    ) if header_line else None

    for row, raw_line in zip(share_rows, raw_rows):
        symbol = row[number]
        if not symbol and number_word and nominal_word:
            candidates = [
                word.text for word in raw_line.words
                if word.text in {"|", "l", "I"}
                and number_word.x0 - raw_line.page_width * 0.02 <= word.x0 < nominal_word.x0
            ]
            symbol = candidates[0] if len(candidates) == 1 else ""
        if symbol not in {"|", "l", "I"}:
            continue
        nominal_value = _decimal_amount(row[nominal])
        total_value = _decimal_amount(row[total_column])
        if nominal_value is not None and nominal_value == total_value:
            row[number] = "1"

    total_line = next(
        (line for line in lines if re.match(r"^total\s+share\s+capital\b", line.text, re.I)),
        None,
    )
    total_row = next(
        (row for row in table.rows if re.match(r"^total\s+share\s+capital\b", row[0], re.I)),
        None,
    )
    if total_line is None or total_row is None:
        return

    label = re.match(r"^total\s+share\s+capital:?", total_line.text, re.I)
    if label is None:
        return
    total_row[0] = label.group()
    suffix = [word for word in total_line.words if word.x0 > total_line.page_width * 0.70]
    printed = next(
        (
            reading
            for word in suffix
            for reading in (word.text.strip(), word.alt.strip())
            if _decimal_amount(reading) is not None
        ),
        "",
    )
    if not printed and len(suffix) == 1:
        damaged = re.fullmatch(
            r"(?:[!°-](\d+(?:[,.]\d+)?)|(\d+(?:[,.]\d+)?)[!°-])",
            suffix[0].text.strip(),
        )
        candidate = next((group for group in damaged.groups() if group), "") if damaged else ""
        amounts = [_decimal_amount(row[total_column]) for row in table.rows if row is not total_row]
        if candidate and amounts and all(amount is not None for amount in amounts):
            value = _decimal_amount(candidate)
            if value is not None and value == sum(amounts, Decimal(0)):
                printed = candidate
    total_row[total_column] = printed


def _build_table(lines: list[BodyLine], cfg: dict) -> Block:
    confs = [word.conf for line in lines for word in line.words]
    raw_lines = lines
    lines = _without_wide_bars(lines)
    anchors = _cluster_anchors(lines, cfg) or [lines[0].page_width * 0.85]
    lines = _without_low_rules(lines)
    parsed, first_data = _parse_table_lines(lines, cfg, anchors)
    header_lines, row_prefix, first_data = _header_lines(parsed, first_data, cfg)
    label, unit, headers = _table_metadata(header_lines, anchors, cfg)
    rows = _table_rows(parsed, first_data, row_prefix, anchors, cfg)
    _repair_row_dates(headers, rows)
    _repair_spanning_years(headers, rows, header_lines, anchors)
    _drop_false_year_column(headers, rows)
    _repair_spanning_full_dates(headers, rows)
    _money_columns(rows, headers, unit, cfg)
    table = Block(
        "table", lines[0].page, label=label, unit=unit, headers=headers,
        rows=rows, min_conf=min(confs, default=100.0),
    )
    _repair_share_period_table(table, raw_lines)
    return table


def _line_break(previous: BodyLine, current: BodyLine, cfg: dict) -> bool:
    if previous.page != current.page:
        return False
    height = max(1.0, median([previous.y1 - previous.y0, current.y1 - current.y0]))
    gap = current.y0 - previous.y1
    return gap > height * float(settings(cfg).get("paragraph_gap_ratio", 1.15))


def _paragraph(lines: list[BodyLine]) -> Block:
    parts: list[str] = []
    for line in lines:
        text = line.text
        if parts and re.search(r"[A-Za-z]{2,}-$", parts[-1]) and re.match(r"^[a-z]", text):
            prefix = parts[-1].rsplit(" ", 1)[-1][:-1].lower()
            if prefix not in {"non", "pre", "post", "co", "re", "self"}:
                parts[-1] = parts[-1][:-1] + text
                continue
        parts.append(text)
    return Block("text", lines[0].page, text=join_words(parts), min_conf=min(line.min_conf for line in lines))


def _join_row_names_split_from_tables(blocks: list[Block]) -> list[Block]:
    result: list[Block] = []
    for block in blocks:
        previous = result[-1] if result else None
        if (
            previous and previous.type == "text" and block.type == "table"
            and not block.label and block.rows and any(block.rows[0][1:])
            and len(previous.text.split()) <= 18
            and not re.match(r"(?:the|a|an|in|during|at|on|there|included)\b|\d+(?:\.\d+)?%", previous.text, re.I)      # a sentence or a policy
            and not re.search(r"\b(?:is|are|was|were|has|have|had)\b", previous.text, re.I)
            and _row_name_continues(previous.text, block.rows[0][0])
        ):
            block.rows[0][0] = join_words([previous.text, block.rows[0][0]])
            result.pop()
        result.append(block)
    return result


def _restore_share_totals(blocks: list[Block]) -> None:
    """Tidy must not turn a period's empty total row into the next table's label."""
    period = re.compile(r"^(?:previous|current)\s+period\s+class\b", re.I)
    for above, below in zip(blocks, blocks[1:]):
        if not (
            above.type == below.type == "table"
            and above.headers and below.headers
            and period.match(above.headers[0]) and period.match(below.headers[0])
            and re.fullmatch(r"total\s+share\s+capital:?", below.label.strip(), re.I)
            and not any(re.match(r"^total\s+share\s+capital\b", row[0], re.I) for row in above.rows)
        ):
            continue
        above.rows.append([below.label] + [""] * (len(above.headers) - 1))
        below.label = ""


def body_blocks(lines: list[BodyLine], cfg: dict) -> list[Block]:
    if not lines:
        return []
    lines = _lead_sentences_first(_without_specks(lines, cfg))
    regions = _table_regions(lines, cfg)
    starts = {start: end for start, end in regions}
    blocks: list[Block] = []
    text_lines: list[BodyLine] = []
    inherited: dict[int, tuple[list[str], str]] = {}
    pending: dict[int, tuple[list[str], str, Block]] = {}

    def flush_text() -> None:
        nonlocal text_lines
        if text_lines:
            blocks.append(_paragraph(text_lines))
            text_lines = []

    index = 0
    while index < len(lines):
        if index in starts:
            flush_text()
            end = starts[index]
            table = _build_table(lines[index:end], cfg)
            width = len(table.headers)
            header_rows = bool(table.rows) and all(
                not row[0] and all(_header_cell(cell) for cell in row[1:])
                for row in table.rows
            )
            if header_rows:
                headers = [""] * width
                for row in table.rows:
                    for column in range(1, width):
                        headers[column] = join_words([headers[column], row[column]])
                previous = pending.get(width)
                if previous:
                    headers = [
                        join_words([previous[0][column], headers[column]])
                        for column in range(width)
                    ]
                    previous[2].headers = list(headers)
                    pending[width] = (headers, table.unit or previous[1], previous[2])
                else:
                    pending[width] = (headers, table.unit, table)
            else:
                source = pending.pop(width, None) or inherited.get(width)
                if source and all(not value for value in table.headers[1:]):
                    table.headers = list(source[0])
                    table.unit = table.unit or source[1]
                if any(table.headers[1:]):
                    inherited[width] = (list(table.headers), table.unit)
                blocks.append(table)
            index = end
            continue
        if text_lines and _line_break(text_lines[-1], lines[index], cfg):
            flush_text()
        text_lines.append(lines[index])
        index += 1
    flush_text()
    for _, _, table in pending.values():
        blocks.append(table)
    result: list[Block] = []
    for block in blocks:
        if block.type == "table" and not block.rows:
            text = join_words([block.label, *block.headers])
            if text:
                result.append(Block("text", block.page, text=text, min_conf=block.min_conf))
        else:
            result.append(block)
    result = tidy_blocks(result) if settings(cfg).get("tidy", True) else result
    _restore_share_totals(result)
    return _join_row_names_split_from_tables(result)


def share_headers(bodies: list[list[Block]]) -> None:
    tidy_headings(bodies)
    inherited: dict[int, tuple[list[str], str]] = {}
    for blocks in bodies:
        for table in (block for block in blocks if block.type == "table"):
            width = len(table.headers)
            previous = inherited.get(width)
            if previous and all(not value for value in table.headers[1:]):
                table.headers = list(previous[0])
                table.unit = table.unit or previous[1]
            if any(table.headers[1:]):
                inherited[width] = (list(table.headers), table.unit)
    for table in (block for blocks in bodies for block in blocks if block.type == "table"):
        merge_split_columns(table)
