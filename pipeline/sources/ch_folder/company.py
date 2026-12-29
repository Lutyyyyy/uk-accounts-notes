"""Extract company names from the opening pages of filings."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from ...model import Document


_NAME_LINE = re.compile(
    r"^(?P<name>.*\b(?:LIMITED|LTD\.?|PLC|P\.L\.C\.?|LLP|LIMITED LIABILITY PARTNERSHIP))"
    r"(?:\s*\([^)]*\))*\s*$",
    re.IGNORECASE,
)
_ONLY_SUFFIX = re.compile(
    r"^(?:(?:private|public)?\s*company\s+)?(?:limited|ltd\.?)$", re.IGNORECASE
)
_LEADING_LABEL = re.compile(
    r"^(?:(?:for|of|accountants|to\s+the\s+members\s+of)\b[\s:,+-]*)+", re.IGNORECASE
)
_NEGATIVE = re.compile(
    r"\b(?:accountants?|auditors?|chartered|registered\s+office\s+address)\b",
    re.IGNORECASE,
)
_CRN = re.compile(r"^(?:[A-Z]{1,2})?\d{6,8}$", re.IGNORECASE)


@dataclass
class _Evidence:
    names: list[tuple[str, float, bool]] = field(default_factory=list)
    pages: set[int] = field(default_factory=set)
    header_pages: set[int] = field(default_factory=set)
    crn_pages: set[int] = field(default_factory=set)
    negative: float = 0.0
    on_cover: bool = False

    @property
    def score(self) -> float:
        confidence = max((item[1] for item in self.names), default=0.0) / 100
        repeated = min(max(len(self.pages) - 1, 0), 3)
        return (
            confidence + 2.5 * bool(self.crn_pages) + repeated
            + 0.5 * bool(self.header_pages) + 0.2 * self.on_cover
            - self.negative - (0.75 if len(self.pages) == 1 and not self.crn_pages else 0)
        )

    @property
    def strength(self) -> float:
        return 1.0 if self.crn_pages or len(self.pages) > 1 else 0.5

    @property
    def name(self) -> str:
        return max(self.names, key=lambda item: (item[2], item[1]))[0]


def _clean(text: str) -> str:
    text = " ".join(text.split()).strip(" |:-")
    return _LEADING_LABEL.sub("", text).strip(" |:-")


def _key(text: str) -> str:
    key = re.sub(r"[^A-Z0-9]", "", text.upper())
    if key.endswith("LTD"):
        key = key[:-3] + "LIMITED"
    return key


def _filing_crn(filing_id: str) -> str:
    parts = filing_id.split("_")
    for i, part in enumerate(parts[:-1]):
        if _CRN.fullmatch(part) and re.fullmatch(r"\d{4}|<NA>", parts[i + 1]):
            return part.upper()
    return ""


def _evidence(doc: Document) -> dict[str, _Evidence]:
    found: dict[str, _Evidence] = defaultdict(_Evidence)
    crn = _filing_crn(doc.filing_id)
    for page_index, page in enumerate(doc.pages):
        lines = page.lines[:40] if page_index == 0 else page.lines[:12]
        texts = [" ".join(line.text.split()).strip(" |:-") for line in lines]
        for line_index, raw_text in enumerate(texts):
            match = _NAME_LINE.fullmatch(raw_text) if raw_text else None
            if not match:
                continue
            words = lines[line_index].words
            combined = match.group("name")
            if _ONLY_SUFFIX.fullmatch(combined):
                if line_index == 0 or not texts[line_index - 1] or len(texts[line_index - 1]) > 120:
                    continue
                combined = f"{texts[line_index - 1]} {combined}"
                words = [*lines[line_index - 1].words, *words]
            elif (
                line_index <= 2 and line_index > 0 and len(combined.split()) <= 5
                and "FORMERLY" in texts[line_index - 1].upper()
            ):
                combined = f"{texts[line_index - 1]} {combined}"
                words = [*lines[line_index - 1].words, *words]
            name = _clean(combined)
            if not name or len(name) > 160 or len(_key(name)) < 5:
                continue
            mean_conf = sum(word.conf for word in words) / len(words)
            nearby = " ".join(texts[max(0, line_index - 2):line_index + 3])
            crn_context = " ".join(texts[max(0, line_index - 5):line_index + 6])
            near_crn = bool(crn and crn in crn_context.upper())
            key = _key(name)
            item = found[key]
            item.names.append((name, mean_conf, near_crn))
            item.pages.add(page.number)
            if line_index <= 2:
                item.header_pages.add(page.number)
            if near_crn:
                item.crn_pages.add(page.number)
            penalty = 2.0 if _NEGATIVE.search(combined) else (0.5 if _NEGATIVE.search(nearby) else 0)
            item.negative = max(item.negative, penalty)
            item.on_cover = item.on_cover or page_index == 0
    return found


def _best(doc: Document) -> tuple[str, float, float] | None:
    ranked = sorted(_evidence(doc).values(), key=lambda item: item.score, reverse=True)
    if not ranked or ranked[0].score < 0.9:
        return None
    if len(ranked) > 1 and ranked[0].score - ranked[1].score < 0.4:
        return None
    winner = ranked[0]
    return winner.name, winner.strength, winner.score


def find_company(docs: list[Document]) -> tuple[str, float]:
    """Return the best evidenced company name and its document agreement share."""
    if not docs:
        return "", 0.0
    votes: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
    for doc in docs:
        best = _best(doc)
        if best:
            votes[_key(best[0])].append(best)
    if not votes:
        return "", 0.0
    items = max(
        votes.values(),
        key=lambda group: (sum(item[1] for item in group), sum(item[2] for item in group)),
    )
    share = sum(item[1] for item in items) / len(docs)
    return max(items, key=lambda item: item[2])[0], share


def company_for(doc: Document, others: list[Document]) -> tuple[str, float]:
    """Prefer clear evidence in this filing, otherwise use the company's other filings."""
    own = _best(doc)
    if own and own[1] == 1.0:
        return own[0], own[1]
    return find_company([doc, *others])
