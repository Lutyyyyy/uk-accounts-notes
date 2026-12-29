"""Conservative repairs for OCR-confused words in running text."""
from __future__ import annotations

import re
from pathlib import Path


_KNOWN_WORDS = frozenset(
    Path(__file__).with_name("known_words.txt").read_text(encoding="utf-8").splitlines()
)
_SHORT_FAULTS = {"1s", "1n", "1t", "1ts", "tn", "tts", "|s", "|n"}
_MIXUPS = (
    ("1", "i"),
    ("l", "i"),
    ("|", "i"),
    ("t", "i"),
    ("1", "l"),
    ("n", "ri"),
    ("c", "e"),
    ("h", "li"),
    ("m", "n"),
    ("m", "in"),
    ("rn", "m"),
)
_WORD = re.compile(r"(?<![A-Za-z0-9@._/:])([a-z1|]+)(?![A-Za-z0-9@._/:])")

_HEADING_WORDS = frozenset({
    "account", "accounting", "assets", "called", "capital", "controlling",
    "creditors", "debtors", "fixed", "intangible", "investments", "loss",
    "party", "policies", "profit", "related", "share", "tangible",
    "taxation", "transactions", "ultimate",
})
_HEADING_MIXUPS = (
    ("t", "i"),
    ("l", "i"),
    ("e", "i"),
    ("1", "i"),
    ("!", "i"),
    ("|", "i"),
    ("g", "c"),
    ("i", "l"),
    ("h", "li"),
    ("c", "e"),
    ("t", "f"),
    ("s", "b"),
)
_HEADING_WORD = re.compile(r"(?<![A-Za-z0-9])([A-Za-z1!|]+)(?![A-Za-z0-9])")


def _candidates(word: str) -> set[str]:
    candidates: set[str] = set()
    for wrong, right in _MIXUPS:
        start = 0
        while (position := word.find(wrong, start)) >= 0:
            candidate = word[:position] + right + word[position + len(wrong):]
            if candidate in _KNOWN_WORDS:
                candidates.add(candidate)
            start = position + 1
    return candidates


def correct_text(text: str) -> str:
    """Repair uniquely identifiable single OCR mix-ups in running text."""

    def replacement(match: re.Match[str]) -> str:
        word = match.group(1)
        if word in _KNOWN_WORDS:
            return word
        if len(word) <= 3 and word not in _SHORT_FAULTS:
            return word
        if "1" in word and word not in {"1s", "1n", "1t", "1ts", "1tems"}:
            return word
        if word == "1s":
            if match.start() == 0 or text[match.start() - 1] in "£$€":
                return word
        candidates = _candidates(word)
        return next(iter(candidates)) if len(candidates) == 1 else word

    return _WORD.sub(replacement, text)


def correct_heading(text: str) -> str:
    """Repair one unambiguous OCR glyph mix-up in a usual heading word."""

    def replacement(match: re.Match[str]) -> str:
        word = match.group(1)
        lower = word.lower()
        if len(word) < 4 or lower in _HEADING_WORDS:
            return word
        candidates: set[str] = set()
        for wrong, right in _HEADING_MIXUPS:
            start = 0
            while (position := lower.find(wrong, start)) >= 0:
                candidate = lower[:position] + right + lower[position + len(wrong):]
                if candidate in _HEADING_WORDS:
                    candidates.add(candidate)
                start = position + 1
        if len(candidates) != 1:
            return word
        candidate = next(iter(candidates))
        if word.isupper():
            return candidate.upper()
        if word.islower():
            return candidate
        if word[0].isupper() and word[1:].islower():
            return candidate.capitalize()
        return word

    return _HEADING_WORD.sub(replacement, text)


_SCRAP = re.compile(r"(?<=[a-z]{2}[.!?]) ([a-z]{1,3})$")


def drop_scrap(text: str) -> str:
    """Dirt read as one to three small letters: after the last sentence, or a text block of one letter. Words stay."""
    if re.fullmatch(r"[a-z]", text):
        return ""
    found = _SCRAP.search(text)
    return text[:found.start()] if found and found.group(1) not in _KNOWN_WORDS | {"etc"} else text
