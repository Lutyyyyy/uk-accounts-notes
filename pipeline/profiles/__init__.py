"""Document-profile selection."""
from __future__ import annotations

from importlib import import_module


def load_profile(cfg: dict):
    """Return the configured document profile module."""
    name = cfg.get("profile", "uk_notes")
    return import_module(f".{name}", __name__)
