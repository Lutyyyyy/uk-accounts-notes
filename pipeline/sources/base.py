"""Interface supplied by a filing source. A source fills the catalog (pipeline/catalog.py); every step reads the catalog."""
from __future__ import annotations

from typing import Protocol

from ..model import Document


class Source(Protocol):
    def build_index(self, cfg: dict) -> dict: ...

    def company_for(self, doc: Document, others: list[Document]): ...
