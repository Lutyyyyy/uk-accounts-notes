from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from ...model import Document, Line, Mark
from .on_balance_sheet import find_on_balance_sheet


_SECTION_HEADER = re.compile(
    r"\bnotes?\s+(?:to|10|forming\s+part\s+of)\b|^notes?\s*(?:\(continued\))?$",
    re.I,
)
_END_HEADER = re.compile(
    r"^(?:detailed\s+)?(?:profit\s+and\s+loss|income)\s+(?:account|statement)"
    r"|^(?:trading|manufacturing)\s+account|^schedule(?:s|\s+of)\b"
    r"|^management\s+information\b"
    r"|^the following pages do not form part\b"
    r"|^notice\s+of\s+(?:the\s+)?annual\s+general\s+meeting\b|^shareholder\s+(?:information$|investment\s+and\s+returns)",
    re.I,
)
_END_TITLES = (
    "detailed trading and profit and loss account",
    "schedule to the detailed accounts",
    "schedule of the detailed accounts",
    "management information",
    "management accounts",
)
_ACCOUNTANTS_REPORT = re.compile(r"^(?:chartered\s+)?accountants?[’']?\s+report\b", re.I)
# The whole line is the heading; it may be centred, and "to the directors of" may go on in the next line.
_REPORT_HEADING = re.compile(
    r"^(?:report\s+of\s+the\s+(?:chartered\s+)?accountants?"
    r"|(?:(?:chartered(?:\s+certified)?|certified)\s+)?accountant[’']?s?[’']?\s+report)"
    r"(?:\s+to(?:\s+the(?:\s+board(?:\s+of(?:\s+directors?)?)?|\s+directors?)?(?:\s+(?:of|on)\b.*)?)?)?$"
    r"|^report\s+to\s+the\s+(?:board\s+of\s+)?directors?\s+on\s+the\s+preparation\b.*$",
    re.I,
)
_CONTINUED = re.compile(r"\(?\s*continued\s*\)?\s*$", re.I)
_FURNITURE_HEADING = re.compile(
    r"^(?:footnotes?\s+to\s+the\s+financial\s+statements|notes?\s+to\s*the\s+accounts|"
    r"page\s+[\dIl|&]+|docu\s*sign\s+envelope\s+id)",
    re.I,
)
_PUNCTUATED = re.compile(r"[.!?:;]\s*$")
_MONTH = (
    r"January|February|March|April|May|June|July|August|September|October|November|December"
)
_TABLE_SECTION = {
    "cost", "depreciation", "amortisation", "accumulated depreciation",
    "net book value", "net book values", "fixed assets", "current assets",
    "capital and reserves", "creditors", "debtors",
}
_UNNUMBERED_TABLE_SECTION = {
    "cost", "depreciation", "amortisation", "accumulated depreciation",
    "net book value", "net book values", "valuation", "equity shares",
    "capital and reserves", "current assets",
}
_COMMON_NOTE = re.compile(
    r"^(?:(?:fixed|tangible|intangible) assets?|(?:called up )?share capital|debtors?|"
    r"creditors?(?::.*)?|related party(?: transactions| disclosures)?|controlling party|"
    r"(?:average number of )?employees?|turnover|taxation|operating (?:profit|loss)|"
    r"general information|statement of compliance|going concern|investments?)$",
    re.I,
)
_ADDRESS = re.compile(
    r"\b(?:road|street|avenue|lane|drive|close|court|crescent|terrace|place|way|"
    r"boulevard|gardens?|square)\b|\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b",
    re.I,
)


def _is_section_header(text: str) -> bool:
    stripped = text.strip()
    if _SECTION_HEADER.search(stripped):
        return True
    return bool(re.search(
        r"^no(?:te|le)s?\s+(?:to|lo)\s+(?:the|thf|lhe)\s+"
        r"(?:(?:abbreviat|abbrevial)ed\s+)?accoun(?:ts|ils)",
        stripped,
        re.I,
    ))


@dataclass(frozen=True)
class _Candidate:
    page: int
    line: int
    number: str
    value: int
    title: str
    heading_words: list[int] | None
    score: float


def _settings(cfg: dict) -> dict:
    return cfg.get("structure", cfg)


def _normal_number(token: str) -> tuple[str, int] | None:
    raw = token.strip().strip("|")
    raw = re.sub(r"[.,)]$|[~=«»'‘’`]+$", "", raw)
    if not raw:
        return None
    folded = raw.upper().replace("O", "0").replace("]", "1").replace("§", "5")
    if folded == "41":
        folded = "1"
    if folded in {"I", "L"}:
        folded = "1"
    if folded == "S":
        folded = "5"
    if not folded.isdigit() or len(folded) > 2:
        return None
    value = int(folded)
    if not 1 <= value <= 40:
        return None
    printed = raw
    if printed.upper() in {"I", "L", "]"} or printed == "41":
        printed = "1"
    elif printed.upper() == "S" or printed == "§":
        printed = "5"
    elif "O" in printed.upper():
        printed = str(value)
    return printed, value


def _split_number(words: list[str]) -> tuple[str, int, int] | None:
    if not words:
        return None
    offset = 0
    if words[0].lower().rstrip(".:") == "note" and len(words) > 1:
        offset = 1
    parsed = _normal_number(words[offset])
    if parsed is None:
        return None
    used = offset + 1
    if len(words) > used and words[used] in {".", ")", ","}:
        used += 1
    return parsed[0], parsed[1], used


def _decimal_heading(text: str) -> tuple[str, str] | None:
    match = re.match(r"^\s*(\d{1,2}\.\d{1,2})(?:\.)?\s+(.+?)\s*$", text)
    if not match:
        return None
    return match.group(1), match.group(2)


def _lettered_policy_heading(text: str, parent: str, note_title: str) -> str | None:
    """Keep headings such as ``1a. Basis of accounting`` inside policy note 1."""
    if "accounting polic" not in note_title.casefold():
        return None
    match = re.match(rf"^\s*{re.escape(parent)}[a-z][.)]?\s+(.+?)\s*$", text, re.I)
    if not match or not _is_title(match.group(1), 10):
        return None
    return text.strip()


def _is_title(text: str, max_words: int) -> bool:
    words = text.split()
    if not 1 <= len(words) <= max_words or _PUNCTUATED.search(text.rstrip(":")):
        return False
    if re.search(r"[£$€]", text):
        return False
    if sum(c.isalpha() for c in text) < 3:
        return False
    if re.match(r"^(?:for|as)\s+(?:the\s+)?(?:year|period)\b", text, re.I):
        return False
    if re.search(r"\b(?:limited|ltd|plc|llp|company number|registered number)\b", text, re.I):
        return False
    if re.search(r"docu\s*sign\s+envelope\s+id|^amended accounts$", text, re.I):
        return False
    if _FURNITURE_HEADING.search(text):
        return False
    return True


def _repair_certain_title(text: str) -> str:
    """Repair a terminal OCR ``!`` only when it produces a known note title."""
    repaired = re.sub(r"(?<=[A-Za-z])!$", "l", text)
    if repaired != text and _COMMON_NOTE.fullmatch(repaired):
        return repaired
    return text


def _is_address(text: str) -> bool:
    return bool(_ADDRESS.search(text))


def _inside_sentence(page, index: int) -> bool:
    """A wrapped sentence can start a line with "balance sheet date." or "profit and loss account because ...": not a heading."""
    text = page.lines[index].text.strip()
    if text[:1].islower() or (text.endswith(".") and len(text.split()) > 2):
        return True
    if index == 0:
        return False
    before, line = page.lines[index - 1], page.lines[index]
    return bool(
        line.y0 - before.y1 < 0.9 * (before.y1 - before.y0)
        and before.x1 > page.width * 0.75
        and re.search(r"[a-z,]$", before.text.strip())
        and not line.text.isupper()
    )


def _is_end_header(text: str) -> bool:
    if _END_HEADER.search(text):
        return True
    normalized = re.sub(r"[^a-z]+", " ", text.casefold()).strip()
    if not normalized or len(normalized.split()) > 10:
        return False
    return any(SequenceMatcher(None, normalized, title).ratio() >= 0.78 for title in _END_TITLES)


def _usual_numbered_note_after(doc: Document, page_number: int, index: int) -> bool:
    """A report before or between recognisable notes is not the end of the notes."""
    for page in doc.pages[page_number - 1:]:
        start = index + 1 if page.number == page_number else 0
        for line in page.lines[start:]:
            parsed = _split_number([word.text for word in line.words])
            if not parsed or parsed[2] >= len(line.words):
                continue
            title = " ".join(word.text for word in line.words[parsed[2]:]).strip().rstrip(":")
            if _COMMON_NOTE.fullmatch(title) or re.fullmatch(r"accounting polic(?:y|ies)", title, re.I):
                return True
    return False


def _accountants_report_end(doc: Document, page_number: int, index: int) -> Mark | None:
    page = doc.pages[page_number - 1]
    if not _REPORT_HEADING.fullmatch(page.lines[index].text.strip()):
        return None
    if _usual_numbered_note_after(doc, page_number, index):
        return None
    if index == 0 and page_number > 1:
        for line in reversed(doc.pages[page_number - 2].lines):
            text = line.text.strip()
            if not text or re.fullmatch(r"(?:page\s+)?\d+", text, re.I):
                continue
            prose = len(text.split()) >= 5 and len(re.findall(r"\b[a-z]{2,}\b", text)) >= 3
            if prose or (text[:1].islower() and not _PUNCTUATED.search(text)):
                return None
            break
    if index and _repeated_page_heading(doc, page_number, index - 1, allow_low=True):
        index -= 1
    return Mark("end", page_number, index)


def _leading_title_words(line: Line, used: int, page_width: float) -> tuple[list[str], int]:
    words = line.words
    chosen: list[str] = []
    count = used
    body_verbs = {
        "are", "comprises", "consists", "include", "includes", "is", "represent",
        "represents", "relates", "were", "was",
    }
    for word_index in range(used, len(words)):
        word = words[word_index]
        prior = words[word_index - 1] if word_index else word
        if chosen and word.text.casefold().strip(".,:") in body_verbs:
            break
        if chosen and word.x0 - prior.x1 > page_width * 0.045:
            break
        chosen.append(word.text)
        count = word_index + 1
    return chosen, count


def _next_title_lines(page, index: int, used: int, max_words: int) -> tuple[str, list[int]]:
    line = page.lines[index]
    title_words, count = _leading_title_words(line, used, page.width)
    heading_words = [count]
    title = " ".join(title_words).strip().lstrip("~=«» ")
    title = _repair_certain_title(title)
    if not title or not _is_title(title, max_words):
        if index + 1 >= len(page.lines):
            return "", heading_words
        nxt = page.lines[index + 1]
        continuation = nxt.text.strip()
        if nxt.x0 > line.x0 and _is_title(continuation, max_words):
            heading_words.append(len(nxt.words))
            return continuation, heading_words
        return "", heading_words
    body_on_line = False
    if count < len(line.words):
        body_word = line.words[count].text.casefold().strip(".,:;")
        sentence_words = len(line.words) - count
        known_title = bool(_COMMON_NOTE.fullmatch(title)) or bool(re.search(
            r"^(?:fixed asset investments?|tangible fixed assets?|intangible fixed assets?)$",
            title,
            re.I,
        ))
        next_continues = (
            index + 1 < len(page.lines)
            and page.lines[index + 1].text.strip()[:1].islower()
        )
        if body_word in {"is", "are", "was", "were", "represents", "represent", "comprises", "includes"} and (
            known_title or sentence_words >= 4 or next_continues
        ):
            heading_words[0] = used
            body_on_line = True
    if index + 1 < len(page.lines):
        nxt = page.lines[index + 1]
        next_words, next_count = _leading_title_words(nxt, 0, page.width)
        continuation = " ".join(next_words).strip()
        hanging = (
            nxt.x0 - line.x0 > page.width * 0.025
            and nxt.x0 - line.x0 < page.width * 0.18
            and continuation[:1].islower()
            and len(continuation.split()) <= 8
        )
        wraps = not body_on_line and (
            (title.endswith(":") and next_count == len(nxt.words))
            or title.lower().endswith((" due", " after", " more than", " falling"))
            or hanging
        )
        if continuation and _is_title(continuation, max_words) and wraps:
            title = f"{title} {continuation}"
            heading_words.append(next_count)
    return title, heading_words


def _looks_like_numbered_table_row(page, index: int, used: int, heading_words: list[int]) -> bool:
    """A separated row label followed by figures aligned with the row above is not a heading."""
    if index == 0 or len(heading_words) != 1:
        return False
    line = page.lines[index]
    finish = heading_words[0]
    if finish >= len(line.words) or line.words[used].x0 - line.words[used - 1].x1 < page.width * 0.05:
        return False
    cells = line.words[finish:]
    if sum(bool(re.search(r"\d", word.text)) for word in cells) < 2:
        return False
    above = page.lines[index - 1]
    return sum(
        any(abs(word.x0 - prior.x0) < page.width * 0.025 for prior in above.words)
        for word in cells
    ) >= 2


def _title_above_number(page, index: int, used: int, max_words: int) -> tuple[str, list[int]] | None:
    """Return a title whose lower edge overlaps a lone, left-offset note number."""
    if index == 0 or used != len(page.lines[index].words):
        return None
    line = page.lines[index]
    title = page.lines[index - 1]
    height = max(1.0, title.y1 - title.y0, line.y1 - line.y0)
    text = title.text.strip()
    if not (
        line.x0 < title.x0
        and title.x0 - line.x0 < page.width * 0.08
        and line.y0 <= title.y1 + height * 0.25
        and _is_title(text, max_words)
        and text.casefold().rstrip(":") not in _UNNUMBERED_TABLE_SECTION
    ):
        return None
    return text, [len(title.words), used]


def _title_around_number(page, index: int, used: int, max_words: int) -> tuple[str, list[int]] | None:
    """A title over two lines with its number printed at half height between them: the number was read with the second line."""
    line = page.lines[index]
    if index == 0 or used >= len(line.words):
        return None
    above, first, number = page.lines[index - 1], line.words[used], line.words[used - 1]
    height = max(1.0, first.y1 - first.y0)
    lifted = ((first.y0 + first.y1) - (number.y0 + number.y1)) / 2 / height
    upper, upper_count = _leading_title_words(above, 0, page.width)
    lower, lower_count = _leading_title_words(line, used, page.width)
    title = " ".join(upper)
    if not (
        0.25 < lifted < 1.2
        and abs(above.x0 - first.x0) < page.width * 0.006
        and -0.2 * height < first.y0 - above.y1 < 1.4 * height
        and title[:1].isupper() and len(upper) <= 10 and not title.endswith(":")
        and not any(char.isdigit() for char in title)
        and not _is_section_header(title) and title.casefold() not in _TABLE_SECTION
        and _is_title(f"{title} {' '.join(lower)}", max_words)
    ):
        return None
    return f"{title} {' '.join(lower)}", [upper_count, lower_count]


def _section_pages(doc: Document, top_ratio: float) -> set[int]:
    pages: set[int] = set()
    for page in doc.pages:
        is_contents = any(
            re.search(r"\bcontents\b", line.text, re.I)
            for line in page.lines[:6]
        )
        if is_contents:
            continue
        for index, line in enumerate(page.lines):
            if not _is_section_header(line.text):
                continue
            nearby_number = any(
                _split_number([word.text for word in candidate.words])
                for candidate in page.lines[index + 1:index + 4]
            )
            if line.y0 <= page.height * top_ratio or nearby_number:
                pages.add(page.number)
                break
    return pages


def _section_family(text: str) -> str:
    lowered = text.casefold()
    if "cash" in lowered and "flow" in lowered:
        return "cash-flow"
    if "financial" in lowered:
        return "financial"
    if "abbrevi" in lowered or "abbrevial" in lowered:
        return "abbreviated"
    return "accounts"


def _candidate_groups(doc: Document, candidates: list[_Candidate]) -> list[list[_Candidate]]:
    starts: list[tuple[tuple[int, int], str]] = []
    last_family = ""
    for page in doc.pages:
        for index, line in enumerate(page.lines):
            if not _is_section_header(line.text) or _CONTINUED.search(line.text):
                continue
            family = _section_family(line.text)
            if family != last_family:
                starts.append(((page.number, index), family))
                last_family = family
    if len(starts) <= 1:
        return [candidates]
    groups: list[list[_Candidate]] = [[] for _ in starts]
    for candidate in candidates:
        group = max(
            (index for index, (position, _) in enumerate(starts)
             if position <= (candidate.page, candidate.line)),
            default=0,
        )
        groups[group].append(candidate)
    return [group for group in groups if group]


def _best_chains(doc: Document, candidates: list[_Candidate]) -> list[_Candidate]:
    chains = [_best_chain(group) for group in _candidate_groups(doc, candidates)]
    return [candidate for chain in chains for candidate in chain]


def _candidates(doc: Document, cfg: dict, section_pages: set[int]) -> list[_Candidate]:
    settings = _settings(cfg)
    max_words = int(settings.get("max_heading_words", 18))
    left_ratio = float(settings.get("heading_left_ratio", 0.24))
    result: list[_Candidate] = []
    seen: set[tuple[int, str]] = set()
    recent_single: tuple[int, int] | None = None
    first_section = min(section_pages, default=len(doc.pages) + 1)
    for page in doc.pages:
        if section_pages and page.number < first_section:
            continue
        for index, line in enumerate(page.lines):
            if line.x0 > page.width * left_ratio:
                continue
            words = [w.text for w in line.words]
            parsed = _split_number(words)
            if parsed is None:
                continue
            number, value, used = parsed
            above = _title_above_number(page, index, used, max_words) or _title_around_number(page, index, used, max_words)
            if above:
                title, heading_words = above
                candidate_line = index - 1
            else:
                title, heading_words = _next_title_lines(page, index, used, max_words)
                candidate_line = index
            continued = bool(_CONTINUED.search(title))
            title = _CONTINUED.sub("", title).strip()
            if not title:
                continue
            if (
                _looks_like_numbered_table_row(page, index, used, heading_words)
                and not any(candidate.value == value - 1 for candidate in result)
            ):
                continue
            if re.search(r"[£$€]|\b20\d{2}\b|\d{1,3},\d{3}|\bordinary shares?\b", title, re.I):
                continue
            if _is_address(title):
                continue
            score = 1.0
            if page.number in section_pages:
                score += 5.0
            elif page.number >= first_section:
                score += 2.0
            if line.x0 < page.width * 0.15:
                score += 1.0
            if value == 1:
                score += 1.5
            if len(title.split()) >= 2:
                score += 0.5
            if continued:
                score -= 4.0
            if value >= 10 and recent_single and value // 10 == recent_single[0] and page.number - recent_single[1] <= 3:
                score -= 6.0
            if re.search(r"\b(?:accounts?|year ended|period ended)\b", title, re.I):
                score -= 2.0
            key = (value, re.sub(r"\W+", " ", title.casefold()).strip())
            if key in seen:
                score -= 3.0
            seen.add(key)
            result.append(_Candidate(page.number, candidate_line, number, value, title, heading_words, score))
            if value < 10:
                recent_single = (value, page.number)
    return result


def _best_chain(candidates: list[_Candidate]) -> list[_Candidate]:
    if not candidates:
        return []
    scores = [c.score for c in candidates]
    previous = [-1] * len(candidates)
    lengths = [1] * len(candidates)
    for i, current in enumerate(candidates):
        for j in range(i):
            prior = candidates[j]
            if (prior.page, prior.line) >= (current.page, current.line):
                continue
            if current.value <= prior.value:
                continue
            gap = current.value - prior.value
            page_gap = current.page - prior.page
            transition = 3.0 - min(gap - 1, 4) * 0.45 - max(page_gap - 3, 0) * 0.25
            candidate_score = scores[j] + current.score + transition
            if candidate_score > scores[i]:
                scores[i] = candidate_score
                previous[i] = j
                lengths[i] = lengths[j] + 1
    end = max(range(len(candidates)), key=lambda i: (scores[i], lengths[i]))
    chain: list[_Candidate] = []
    while end >= 0:
        chain.append(candidates[end])
        end = previous[end]
    chain.reverse()
    if len(chain) == 1 and chain[0].score < 5:
        return []
    return chain


def _line_gap(page, before: int, after: int) -> float:
    if before < 0 or after >= len(page.lines):
        return 0.0
    a, b = page.lines[before], page.lines[after]
    height = max(1.0, min(a.y1 - a.y0, b.y1 - b.y0))
    return (b.y0 - a.y1) / height


def _looks_like_subsection(page, index: int, note_title: str, cfg: dict) -> bool:
    line = page.lines[index]
    text = line.text.strip()
    words = text.split()
    if line.x0 > page.width * 0.55:       # a column title of the next table, not a heading
        return False
    accounting = "accounting polic" in note_title.lower() or "accounting convention" in note_title.lower()
    prefixed = bool(re.match(r"^\(?[a-z]\)[.)]?\s+", text, re.I))
    descriptive = bool(re.match(r"^(?:\(?[a-z]\)\s+)?(?:analysis|factors)\b", text, re.I))
    word_limit = 10 if accounting or prefixed or descriptive else 6
    if not _is_title(text.rstrip(":"), word_limit):
        return False
    table_section = text.lower().rstrip(":") in {
        *_TABLE_SECTION, "cost or valuation", "depreciation and impairment",
        "carrying amount", "amounts written off", "debt", "current tax", "deferred tax",
    }
    if table_section and not accounting:
        return False
    if re.match(
        r"^(?:auditors?[’']?s? remuneration|amounts falling due\b|"
        r"(?:authorised|allotted|allocated|called up).*(?:share capital|fully paid)|"
        r"tax on loss on ordinary activities|current tax charge for the year)",
        text,
        re.I,
    ):
        return False
    if _is_section_header(text) or _CONTINUED.search(text):
        return False
    if text.endswith(":") and re.search(
        r"\b(?:are|was|were|include[sd]?|including|comprises?)\b|"
        r"\bis\s+(?:stated|shown|analysed)\b|\bafter charging\b|^and signed\b|^paid\b",
        text,
        re.I,
    ):
        return False
    if re.search(r"[£$€]|docu\s*sign|electronic communications", text, re.I):
        return False
    if any(char.isdigit() for char in text):
        return False
    if any(re.fullmatch(r"[£$€]?\(?[\d,.-]+\)?%?", w.text) for w in line.words):
        return False
    if text[:1].islower() or text.casefold().startswith(("e ", "the ", "a ", "an ", "in ", "on ", "rentals ", "all ")):
        return False
    if words[-1].casefold().strip(".,:") in {"a", "an", "and", "as", "at", "for", "in", "of", "the", "to", "unless", "with"}:
        return False
    if len(words) >= 6 and re.search(
        r"\b(?:are|is|was|were|has|have|will|can|comprises?|represents?|recognised|provided)\b",
        text,
        re.I,
    ):
        return False
    if index + 1 >= len(page.lines):
        return False
    nxt = page.lines[index + 1].text.strip()
    if not accounting and re.match(r"^[\d,.]+\s.*\bshares? of\b", nxt, re.I):
        return False
    if index > 0:
        prev = page.lines[index - 1].text.strip()
        threshold = 0.4 if accounting or prefixed or descriptive or text.endswith(":") else 0.9
        separated = _line_gap(page, index - 1, index) > threshold
        if not separated and index > 1 and not descriptive:
            return False
        if not accounting and not separated and not _PUNCTUATED.search(prev):
            return False
    if not accounting:
        short_unexplained = (
            len(nxt.split()) < 7
            and not descriptive
            and not prefixed
            and not text.endswith(":")
        )
        right_header_unexplained = (
            page.lines[index + 1].x0 > page.width * 0.45
            and not descriptive
            and not prefixed
            and not text.endswith(":")
        )
        if short_unexplained or right_header_unexplained:
            return False
        if not descriptive and not prefixed and not text.endswith(":") and _is_title(nxt, 10):
            return False
    return True


def _inline_subsection(page, index: int, note_title: str, parent: str) -> tuple[str, str, int] | None:
    """Split a short heading from a new sentence printed on the same OCR line."""
    line = page.lines[index]
    words = [word.text for word in line.words]
    if len(words) < 4:
        return None

    accounting = "accounting polic" in note_title.casefold() or "accounting convention" in note_title.casefold()
    number = ""
    used = 0
    printed_prefix = ""
    decimal = re.fullmatch(r"(\d{1,2}\.\d{1,2})\.?", words[0])
    if decimal:
        major, minor = decimal.group(1).split(".", 1)
        proved = major == parent
        if accounting and not proved:
            for other in page.lines[max(0, index - 10):index + 11]:
                adjacent = re.match(rf"^\s*{re.escape(major)}\.([1-9])\b", other.text)
                if adjacent and abs(int(adjacent.group(1)) - int(minor)) == 1:
                    proved = True
                    break
        if not proved:
            return None
        number = decimal.group(1)
        used = 1
    elif accounting and re.fullmatch(rf"{re.escape(parent)}[a-z][.)]?", words[0], re.I):
        printed_prefix = words[0]
        used = 1
    elif accounting and parent == "1" and re.fullmatch(r"[lItT][a-z][.)]", words[0]):
        printed_prefix = words[0]
        used = 1
    elif index == 0 or _line_gap(page, index - 1, index) <= (0.4 if accounting else 0.9):
        return None

    stopwords = {"and", "for", "of", "on", "the", "to", "with"}
    non_subjects = {"and", "for", "of", "on", "to", "with"}
    body_verbs = {
        "are", "comprises", "consists", "has", "have", "include", "includes", "is",
        "provided", "recognised", "represent", "represents", "was", "were",
    }

    def title_style(tokens: list[str]) -> bool:
        cores = [token.strip(".,:;()") for token in tokens]
        if not cores or not cores[0][:1].isupper():
            return False
        sentence_case = all(not core[:1].isupper() for core in cores[1:])
        title_case = all(core.casefold() in stopwords or core[:1].isupper() for core in cores[1:])
        return sentence_case or title_case

    def valid(count: int) -> bool:
        title_words = words[used:count]
        body_words = words[count:]
        if not body_words:
            return False
        if not title_style(title_words) or title_words[-1].strip(".,:;").casefold() in stopwords:
            return False
        title = " ".join(title_words)
        if any(char.isdigit() for char in title) or not _is_title(title, 10):
            return False
        title_cores = [word.strip(".,:;()").casefold() for word in title_words]
        if not used and (
            title_cores[0] in {"a", "an", "as", "in", "on", "the", "this", "these"}
            or any(
                word in body_verbs | {"can", "charging", "had", "paid", "signed", "stated", "will"}
                for word in title_cores
            )
        ):
            return False
        first = body_words[0].strip(".,:;()")
        if (
            len(body_words) < 3
            or not first[:1].isupper()
            or first.casefold() in non_subjects | body_verbs
        ):
            return False
        if (
            not used
            and first.casefold() not in {"an", "the", "this", "these"}
            and not title.rstrip().endswith(":")
        ):
            return False
        if not first.isupper() and all(word[:1].isupper() for word in body_words[1:3]):      # "Trade Marks Are Written Off"
            return False
        body = " ".join(body_words)
        return bool(re.search(
            r"\b(?:are|is|was|were|has|have|had|will|can|comprises?|consists?|"
            r"includes?|represents?|recognised|provided|prepared|payable)\b",
            body,
            re.I,
        ))

    first_title = words[used].strip(".,:;()")
    if first_title.isupper() and any(char.isalpha() for char in first_title):
        count = used
        while count < len(words):
            core = words[count].strip(".,:;()")
            if not (core.isupper() and any(char.isalpha() for char in core)):
                break
            count += 1
        candidates = [count] if count > used else []
    else:
        candidates = list(range(used + 1, min(len(words) - 2, used + 10) + 1))

    accepted = [count for count in candidates if valid(count)]
    if not accepted:
        return None
    count = accepted[-1]
    title = " ".join(words[used:count])
    if printed_prefix:
        title = f"{printed_prefix} {title}"
    return number, title, count


def _collapsed_subsection(text: str, note_number: str) -> tuple[str, str] | None:
    if re.match(rf"^\s*\d\s*\d\s+(?:{_MONTH})\b", text, re.I):
        return None
    token = text.split(maxsplit=1)[0] if text.split() else ""
    if len(re.sub(r"\D", "", token)) > 3:
        return None
    match = re.match(r"^\s*(\d)(?:4)?([1-9])(?:1)?[.)]?\s+(.+?)\s*$", text)
    if not match or match.group(1) != note_number:
        return None
    title = match.group(3)
    if not _is_title(title, 10):
        return None
    return match.group(1), match.group(2) + " " + title


def _alt_decimal_heading(page, index: int, finish: int, parent: str) -> tuple[str, str] | None:
    """Use alternate OCR only when an adjacent decimal heading proves the sequence."""
    line = page.lines[index]
    if not line.words or not line.words[0].alt:
        return None
    digits = re.sub(r"\D", "", line.words[0].alt)
    if len(digits) != 2 or digits[0] != parent or digits[1] == "0":
        return None
    candidate = f"{digits[0]}.{digits[1]}"
    ordinal = int(digits[1])
    proved = False
    for step, expected in ((-1, ordinal - 1), (1, ordinal + 1)):
        if expected < 1:
            continue
        limit = max(0, index - 10) if step < 0 else min(finish, index + 11)
        for other in range(index + step, limit, step):
            heading = _decimal_heading(page.lines[other].text)
            if heading:
                proved = heading[0] == f"{parent}.{expected}"
                break
        if proved:
            break
    title = " ".join(word.text for word in line.words[1:]).strip()
    if not proved or not _is_title(title, 10):
        return None
    return candidate, title


def _repeated_page_heading(
    doc: Document, page_number: int, index: int, *, allow_low: bool = False,
) -> bool:
    page = doc.pages[page_number - 1]
    line = page.lines[index]
    if not allow_low and line.y0 >= page.height * 0.12:
        return False
    text = re.sub(r"\W+", " ", line.text.casefold()).strip()
    if len(text) < 8:
        return False
    for other in doc.pages:
        if other.number == page_number:
            continue
        for candidate in other.lines:
            if not allow_low and candidate.y0 >= other.height * 0.12:
                continue
            normalized = re.sub(r"\W+", " ", candidate.text.casefold()).strip()
            if SequenceMatcher(None, text, normalized).ratio() >= 0.88:
                return True
    return False


def _subsections(doc: Document, notes: list[Mark], end: Mark | None, cfg: dict) -> list[Mark]:
    result: list[Mark] = []
    boundaries = notes[1:] + ([end] if end else [])
    for note_index, note in enumerate(notes):
        stop = boundaries[note_index] if note_index < len(boundaries) else None
        has_decimal = False
        accepted: tuple[int, int] | None = None
        for page in doc.pages[note.page - 1:(stop.page if stop else len(doc.pages))]:
            start = note.line + 1 if page.number == note.page else 0
            finish = stop.line if stop and page.number == stop.page else len(page.lines)
            for index in range(start, finish):
                line = page.lines[index]
                parent = str(int(re.sub(r"\D", "", note.number) or 0))
                inline = _inline_subsection(page, index, note.title, parent)
                decimal = _decimal_heading(line.text)
                lettered = _lettered_policy_heading(line.text, parent, note.title)
                alt_decimal = _alt_decimal_heading(page, index, finish, parent)
                collapsed = _collapsed_subsection(line.text, note.number)
                if inline:
                    result.append(Mark("subsection", page.number, index, inline[0], inline[1], [inline[2]]))
                    has_decimal = bool(inline[0] and "." in inline[0])
                    accepted = (page.number, index)
                elif decimal and decimal[0].split(".", 1)[0] == parent:
                    result.append(Mark("subsection", page.number, index, decimal[0], decimal[1], None))
                    has_decimal = True
                    accepted = (page.number, index)
                elif lettered:
                    result.append(Mark("subsection", page.number, index, "", lettered, None))
                    accepted = (page.number, index)
                elif alt_decimal:
                    result.append(Mark("subsection", page.number, index, alt_decimal[0], alt_decimal[1], None))
                    has_decimal = True
                    accepted = (page.number, index)
                elif collapsed:
                    result.append(Mark("subsection", page.number, index, collapsed[0], collapsed[1], None))
                    has_decimal = True
                    accepted = (page.number, index)
                elif (
                    accepted != (page.number, index - 1)
                    and not _repeated_page_heading(doc, page.number, index)
                    and _looks_like_subsection(page, index, note.title, cfg)
                ):
                    result.append(Mark("subsection", page.number, index, "", line.text.strip(), None))
                    accepted = (page.number, index)
    return result


def _find_end(doc: Document, after: Mark) -> Mark | None:
    for page in doc.pages[after.page - 1:]:
        start = after.line + 1 if page.number == after.page else 0
        for index in range(start, len(page.lines)):
            line = page.lines[index]
            text = line.text.strip()
            audit_statement = re.match(
                r"^for the year ending\b.*\bentitled to exemption from audit\b",
                text,
                re.I,
            )
            if report_end := _accountants_report_end(doc, page.number, index):
                return report_end
            if line.x0 < page.width * 0.45 and (audit_statement or not _inside_sentence(page, index)) and (
                _is_end_header(text) or _ACCOUNTANTS_REPORT.search(text) or audit_statement
            ):
                return Mark("end", page.number, index)
    return None


def _title_left(doc: Document, mark: Mark) -> float:
    line = doc.pages[mark.page - 1].lines[mark.line]
    parsed = _split_number([word.text for word in line.words])
    if parsed and parsed[2] < len(line.words):
        return line.words[parsed[2]].x0
    return line.x0


def _table_caption(text: str) -> bool:
    """Lines inside a table that look like a title: "Cost", "Allotted, called up and fully paid:", "Nominal Number Amount"."""
    clean = text.strip().casefold().rstrip(":")
    return (
        clean in _UNNUMBERED_TABLE_SECTION or text[:1].islower()
        or bool(re.match(r"(?:authorised|allotted|allocated|called up).*(?:share capital|paid)|nominal\b|number\b|shares issued\b|on disposals?\b", clean))
        and not _COMMON_NOTE.fullmatch(clean)
    )


def _policy_paragraph(page, index: int) -> bool:
    """"Turnover" or "Going concern" under the accounting policies is one of the policies. A real note on turnover
    says what it is attributable to, or gives a table."""
    title = page.lines[index].text.strip().rstrip(":").casefold()
    if title == "going concern":
        return True
    if title != "turnover":
        return False
    below = " ".join(line.text for line in page.lines[index + 1:index + 4])
    first = page.lines[index + 1].text.strip() if index + 1 < len(page.lines) else ""
    return "attributable" not in below.casefold() and (
        bool(re.match(r"(?:the\s+)?[A-Za-z]{3,}", first)) and not re.search(r"\s[£$€]?\d{1,3}(?:,\d{3})+\s*$", first)
    )


def _missing_candidates(
    doc: Document, before: Mark, after: Mark, cfg: dict,
) -> list[Mark]:
    max_words = int(_settings(cfg).get("max_heading_words", 18))
    settings = _settings(cfg)
    tolerance = float(settings.get("missing_heading_left_tolerance_ratio", 0.035))
    gap_ratio = float(settings.get("missing_heading_gap_ratio", 0.65))
    expected_lefts = {
        doc.pages[before.page - 1].lines[before.line].x0,
        doc.pages[after.page - 1].lines[after.line].x0,
        _title_left(doc, before),
        _title_left(doc, after),
    }
    for boundary in (before, after):
        page = doc.pages[boundary.page - 1]
        if boundary.line + 1 < len(page.lines):
            expected_lefts.add(page.lines[boundary.line + 1].x0)
    candidates: list[Mark] = []
    accounting = "accounting polic" in before.title.casefold()
    for page_no in range(before.page, after.page + 1):
        page = doc.pages[page_no - 1]
        start = before.line + 1 if page_no == before.page else 0
        stop = after.line if page_no == after.page else len(page.lines)
        for index in range(start, stop):
            line = page.lines[index]
            text = line.text.strip()
            if min(abs(line.x0 - left) for left in expected_lefts) > page.width * tolerance:
                continue
            if not _is_title(text, min(max_words, 12)) or any(c.isdigit() for c in text):
                continue
            if _is_address(text) or _is_section_header(text) or _CONTINUED.search(text) or _table_caption(text):
                continue
            if index and _line_gap(page, index - 1, index) <= gap_ratio:
                continue
            next_line = page.lines[index + 1] if index + 1 < len(page.lines) else None
            common = bool(_COMMON_NOTE.fullmatch(text.rstrip(":")))
            table_below = bool(next_line and (
                any(word.x0 > page.width * 0.45 for word in next_line.words)
                or re.search(r"[£$€]|\b(?:19|20)\d{2}\b|\d{1,3}[,.]\d{3}", next_line.text)
            ))
            all_caps = text.isupper() and len(text) > 3
            if accounting and page_no == before.page and not (common and table_below):
                continue
            if not (common or table_below or all_caps):
                continue
            candidates.append(Mark("note", page_no, index, "", text, None))
    return candidates


def _certain(candidates: list[Mark], slots: int) -> bool:
    """A lost number is only filled in if the lines fit the gap exactly and every one is a usual note title."""
    return len(candidates) == slots and all(
        _COMMON_NOTE.fullmatch(mark.title.rstrip(":").strip()) or mark.title.isupper() for mark in candidates
    )


def _without_policies(doc: Document, before: Mark, candidates: list[Mark], slots: int) -> list[Mark]:
    """Policies under note 1, the accounting policies, are no notes, unless the lines fit the missing numbers exactly ("2 Turnover").
    Another number may be a misread 1; then the numbers prove nothing and the line stays marked."""
    if before.number != "1" or "accounting polic" not in before.title.casefold() or _certain(candidates, slots):
        return candidates
    return [mark for mark in candidates
            if mark.page != before.page or not _policy_paragraph(doc.pages[mark.page - 1], mark.line)]


def _missing_number_marks(doc: Document, notes: list[Mark], cfg: dict) -> list[Mark]:
    result: list[Mark] = []
    for before, after in zip(notes, notes[1:]):
        if not (before.number.isdigit() and after.number.isdigit()):
            continue
        missing_slots = int(after.number) - int(before.number) - 1
        if missing_slots <= 0:
            continue
        candidates = _without_policies(doc, before, _missing_candidates(doc, before, after, cfg), missing_slots)
        exact = _certain(candidates, missing_slots)
        if not exact:
            candidates = [
                mark for mark in candidates
                if _COMMON_NOTE.fullmatch(mark.title.rstrip(":"))
            ]
        for offset, mark in enumerate(candidates, 1):
            number = str(int(before.number) + offset) if exact else ""
            result.append(Mark(mark.kind, mark.page, mark.line, number, mark.title, mark.heading_words))
    return result


def _balance_sheet_max_reference(doc: Document, before: Mark) -> int | None:
    found: list[int] = []
    for page in doc.pages[:before.page]:
        note_columns = [
            (word.x0 + word.x1) / 2
            for line in page.lines
            for word in line.words
            if word.text.casefold().strip(".:s") == "note"
            and any(re.fullmatch(r"(?:19|20)\d{2}", item.text.strip()) for item in line.words)
        ]
        for column in note_columns:
            for line in page.lines:
                for word in line.words:
                    parsed = _normal_number(word.text)
                    center = (word.x0 + word.x1) / 2
                    if parsed and abs(center - column) <= page.width * 0.045:
                        found.append(parsed[1])
    return max(found, default=None)


def _trailing_missing_marks(
    doc: Document, notes: list[Mark], end: Mark | None, cfg: dict,
) -> list[Mark]:
    numbered = [mark for mark in notes if mark.number.isdigit()]
    if not numbered:
        return []
    last = numbered[-1]
    maximum = _balance_sheet_max_reference(doc, notes[0])
    if maximum is None or maximum <= int(last.number):
        return []
    if end is None:
        page = doc.pages[-1]
        if not page.lines:
            return []
        boundary = Mark("end", page.number, len(page.lines) - 1)
    else:
        boundary = end
    candidates = _missing_candidates(doc, last, boundary, cfg)
    candidates = [
        mark for mark in candidates
        if mark.page == last.page or any(
            _is_section_header(line.text) for line in doc.pages[mark.page - 1].lines[:6]
        )
    ]
    slots = maximum - int(last.number)
    candidates = _without_policies(doc, last, candidates, slots)
    exact = _certain(candidates, slots)
    return [
        Mark(mark.kind, mark.page, mark.line,
             str(int(last.number) + offset) if exact else "", mark.title, mark.heading_words)
        for offset, mark in enumerate(candidates, 1)
    ]


def _unnumbered_page_start(page) -> tuple[int, bool]:
    top_headers = [
        index for index, line in enumerate(page.lines)
        if line.y0 < page.height * 0.22 and (
            _is_section_header(line.text)
            or re.match(r"^(?:for\s+the\s+)?(?:year|period)\s+ended\b", line.text.strip(), re.I)
            or _CONTINUED.search(line.text.strip())
        )
    ]
    continued = any(
        "accounting polic" in page.lines[index].text.lower() and _CONTINUED.search(page.lines[index].text)
        for index in top_headers
    )
    return max(top_headers, default=-1) + 1, continued


def _unnumbered_page(
    page, max_words: int, accounting_page: int | None, left_accounting: bool
) -> tuple[list[Mark], int | None, bool]:
    marks: list[Mark] = []
    first_content, accounting_continued = _unnumbered_page_start(page)
    for index in range(first_content, len(page.lines)):
        line = page.lines[index]
        text = line.text.strip()
        if line.x0 > page.width * 0.28 or not _is_title(text, max_words):
            continue
        if _is_section_header(text) or _CONTINUED.search(text):
            continue
        if text.lower().rstrip(":") in _UNNUMBERED_TABLE_SECTION:
            continue
        clean_title = re.sub(r"^\d{1,2}[.,)]?\s+", "", text)
        numeric_words = [i for i, word in enumerate(line.words) if any(c.isdigit() for c in word.text)]
        if numeric_words and not (numeric_words == [0] and _COMMON_NOTE.fullmatch(clean_title)):
            continue
        letters = [char for char in text if char.isalpha()]
        all_caps = bool(letters) and sum(char.isupper() for char in letters) / len(letters) > 0.85
        next_high = index + 1 < len(page.lines) and page.lines[index + 1].x0 > page.width * 0.52
        at_page_start = index == first_content
        if "accounting polic" in text.lower():
            if accounting_page is None:
                marks.append(Mark("note", page.number, index, "", text, None))
                accounting_page = page.number
            continue
        if accounting_page is None:
            if at_page_start or all_caps or _COMMON_NOTE.fullmatch(clean_title):
                marks.append(Mark("note", page.number, index, "", text, None))
            continue
        common = bool(_COMMON_NOTE.fullmatch(clean_title))
        if not left_accounting:
            new_page = page.number > accounting_page and at_page_start and not accounting_continued
            if new_page or (all_caps and common) or (next_high and common):
                marks.append(Mark("note", page.number, index, "", text, None))
                left_accounting = True
            continue
        if all_caps or common or (next_high and common):
            marks.append(Mark("note", page.number, index, "", clean_title, None))
    return marks, accounting_page, left_accounting


def _unnumbered_notes(doc: Document, section_pages: set[int], cfg: dict) -> list[Mark]:
    if not section_pages:
        return []
    max_words = int(_settings(cfg).get("max_heading_words", 18))
    marks: list[Mark] = []
    accounting_page: int | None = None
    left_accounting = False
    for page_no in sorted(section_pages):
        page = doc.pages[page_no - 1]
        page_marks, accounting_page, left_accounting = _unnumbered_page(
            page, max_words, accounting_page, left_accounting
        )
        marks.extend(page_marks)
    unique: list[Mark] = []
    for mark in marks:
        if not unique or (mark.page, mark.line) != (unique[-1].page, unique[-1].line):
            unique.append(mark)
    return unique


def _figures_only_page(page) -> bool:
    has_year = False
    has_note = False
    has_figure = False
    meaningful = 0
    figure = re.compile(
        r"^(?:[£$€]|nil|[-–—.:_~]|\(?[\dIl|][\dIl|,.]*\)?%?)$", re.I
    )
    for line in page.lines:
        text = line.text.strip()
        if not text or re.fullmatch(r"(?:page\s+)?\d+", text, re.I):
            continue
        tokens = [word.text.strip() for word in line.words if word.text.strip()]
        years = [token for token in tokens if re.fullmatch(r"(?:19|20)\d{2}", token)]
        note_tokens = [token for token in tokens if re.fullmatch(r"notes?", token, re.I)]
        other = [
            token for token in tokens
            if token not in years and token not in note_tokens and not figure.fullmatch(token)
        ]
        if other:
            return False
        meaningful += 1
        has_year = has_year or bool(years)
        has_note = has_note or bool(note_tokens)
        has_figure = has_figure or any(figure.fullmatch(token) for token in tokens)
    return meaningful >= 3 and has_year and has_note and has_figure


def _trim_at_end(doc: Document, notes: list[Mark]) -> tuple[list[Mark], Mark | None]:
    end = None
    first = notes[0]
    for page in doc.pages[first.page - 1:]:
        if page.number > notes[-1].page and _figures_only_page(page):
            end = Mark("end", page.number, 0)
            break
        start = first.line + 1 if page.number == first.page else 0
        for index in range(start, len(page.lines)):
            line = page.lines[index]
            text = line.text.strip()
            strong_header = re.match(
                r"^(?:management\s+information|the following pages do not form part)\b",
                text,
                re.I,
            ) or (
                len(text.split()) <= 5
                and re.match(r"^balance\s+sheet\b", text, re.I)
            )
            audit_statement = re.match(
                r"^for the year ending\b.*\bentitled to exemption from audit\b",
                text,
                re.I,
            )
            if report_end := _accountants_report_end(doc, page.number, index):
                end = report_end
                break
            if line.x0 < page.width * 0.45 and (audit_statement or not _inside_sentence(page, index)) and (
                _ACCOUNTANTS_REPORT.search(text) or _is_end_header(text) or strong_header or audit_statement
            ):
                end = Mark("end", page.number, index)
                break
        if end:
            break
    if end is None:
        end = _find_end(doc, notes[-1])
    if end:
        notes = [note for note in notes if (note.page, note.line) < (end.page, end.line)]
    return notes, end


def _dormant_form(doc: Document) -> bool:
    """Companies House form AA02 for dormant companies: its numbered boxes and printed guidance are not notes."""
    form = [any(re.search(r"dormant company accounts.{0,3}\(DCA\)", line.text, re.I) for line in page.lines) for page in doc.pages]
    return any(form) and not any(_is_section_header(line.text) for page, is_form in zip(doc.pages, form) if not is_form
                                 for line in page.lines[:8])


def _lost_dots(chain: list[_Candidate]) -> set[tuple[int, int]]:
    """"1.1", "1.2" read as "11", "12": they follow note 1 directly and count up from 11."""
    lost: set[tuple[int, int]] = set()
    for position, before in enumerate(chain[:-1]):
        run = []
        for after in chain[position + 1:]:
            if after.value != before.value * 10 + len(run) + 1:
                break
            run.append(after)
        continues_prior_sequence = bool(
            run and position > 0 and run[0].value == chain[position - 1].value + 1
        )
        if (
            run
            and not continues_prior_sequence
            and run[0].value != before.value + 1
            and (len(run) > 1 or "polic" in before.title.casefold())
        ):
            lost.update((c.page, c.line) for c in run)
    return lost


def _far_jumps(chain: list[_Candidate]) -> set[tuple[int, int]]:
    """"26 The Slipway" after note 3: a number far ahead that nothing continues and no usual title supports is an address or a date."""
    jumps: set[tuple[int, int]] = set()
    for position, current in enumerate(chain):
        before = chain[position - 1].value if position else 0
        follower = chain[position + 1].value if position + 1 < len(chain) else 0
        if current.value - before >= 8 and follower - current.value not in {1, 2} and not _COMMON_NOTE.fullmatch(current.title.rstrip(":")):
            jumps.add((current.page, current.line))
    return jumps


def _sequence_interruptions(doc: Document, chain: list[_Candidate]) -> set[tuple[int, int]]:
    """Find indented restarts embedded between consecutive notes at one print position."""
    interruptions: set[tuple[int, int]] = set()
    for before, candidate, after in zip(chain, chain[1:], chain[2:]):
        before_line = doc.pages[before.page - 1].lines[before.line]
        after_line = doc.pages[after.page - 1].lines[after.line]
        width = min(doc.pages[before.page - 1].width, doc.pages[after.page - 1].width)
        if (
            candidate.value <= before.value
            and after.value == before.value + 1
            and abs(before_line.x0 - after_line.x0) <= width * 0.02
        ):
            interruptions.add((candidate.page, candidate.line))
    return interruptions


def find_marks(doc: Document, cfg: dict) -> list[Mark]:
    if _dormant_form(doc):
        return []
    return _marks_in_notes_section(doc, cfg) or find_on_balance_sheet(doc)


def _marks_in_notes_section(doc: Document, cfg: dict) -> list[Mark]:
    settings = _settings(cfg)
    section_pages = _section_pages(doc, float(settings.get("note_header_top_ratio", 0.22)))
    candidates = _candidates(doc, cfg, section_pages)
    chain = _best_chains(doc, candidates)
    if interruptions := _sequence_interruptions(doc, chain):
        candidates = [c for c in candidates if (c.page, c.line) not in interruptions]
        chain = _best_chains(doc, candidates)
    if lost := _lost_dots(chain):
        chain = _best_chains(doc, [c for c in candidates if (c.page, c.line) not in lost])
    while jumps := _far_jumps(chain):
        candidates = [c for c in candidates if (c.page, c.line) not in jumps]
        chain = _best_chains(doc, candidates)
    unnumbered = _unnumbered_notes(doc, section_pages, cfg)
    if not chain or (len(chain) == 1 and chain[0].value > 1 and len(unnumbered) > 1):
        notes = unnumbered
        if not notes:
            return []
        notes, end = _trim_at_end(doc, notes)
        marks = notes + _subsections(doc, notes, end, cfg)
        if end:
            marks.append(end)
        return sorted(marks, key=lambda mark: (mark.page, mark.line, 0 if mark.kind == "note" else 1))
    notes = [Mark("note", c.page, c.line, c.number, c.title, c.heading_words) for c in chain]
    prefix = [
        mark for mark in unnumbered
        if (mark.page, mark.line) < (notes[0].page, notes[0].line)
    ]
    if chain[0].value > 1:
        if len(prefix) == chain[0].value - 1:
            prefix = [
                Mark(mark.kind, mark.page, mark.line, str(index), mark.title, mark.heading_words)
                for index, mark in enumerate(prefix, 1)
            ]
    else:
        prefix = [
            mark for mark in prefix
            if re.fullmatch(r"statutory information", mark.title.strip(), re.I)
        ]
    notes = prefix + notes
    notes = sorted(notes + _missing_number_marks(doc, notes, cfg), key=lambda mark: (mark.page, mark.line))
    notes, end = _trim_at_end(doc, notes)
    notes = sorted(notes + _trailing_missing_marks(doc, notes, end, cfg), key=lambda mark: (mark.page, mark.line))
    marks = notes + _subsections(doc, notes, end, cfg)
    if end:
        marks.append(end)
    return sorted(marks, key=lambda mark: (mark.page, mark.line, 0 if mark.kind == "note" else 1))


def change_notes(doc: Document, marks: list[Mark], cfg: dict, drop: set[tuple[int, int]], add: list[Mark]) -> list[Mark]:
    """The marks after taking away the notes at `drop` (page, line) and adding others; subheadings are found anew."""
    end = next((mark for mark in marks if mark.kind == "end"), None)
    taken = drop | {(mark.page, mark.line) for mark in add}
    notes = [mark for mark in marks if mark.kind == "note" and (mark.page, mark.line) not in taken] + add
    notes.sort(key=lambda mark: (mark.page, mark.line))
    changed = notes + (_subsections(doc, notes, end, cfg) if notes else []) + ([end] if end else [])
    return sorted(changed, key=lambda mark: (mark.page, mark.line, 0 if mark.kind == "note" else 1))
