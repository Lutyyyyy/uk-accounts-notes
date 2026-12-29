"""Printed lines as the structure rules see them."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..model import Word


UNIT = re.compile(r"^[£$€](?:[’'°7]?000)?$", re.I)


@dataclass
class BodyLine:
    page: int
    index: int
    page_width: float
    words: list[Word]
    y0: float
    y1: float
    borrowed: bool = False

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def min_conf(self) -> float:
        return min((word.conf for word in self.words), default=100.0)


def settings(cfg: dict) -> dict:
    return cfg.get("structure", cfg)


def join_words(parts: list[str]) -> str:
    text = " ".join(part for part in parts if part).strip()
    return re.sub(r"\s+", " ", text)
