"""Filing-source selection."""
from __future__ import annotations

from importlib import import_module


def load_source(cfg: dict):
    """Return the configured filing source module."""
    name = cfg.get("source", "ch_folder")
    return import_module(f".{name}", __name__)
