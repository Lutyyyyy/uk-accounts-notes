from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _overlay(base: dict, extra: dict) -> dict:
    """Keys of `extra` replace those of `base`; nested sections are merged key by key."""
    for key, value in extra.items():
        base[key] = _overlay(base.get(key, {}), value) if isinstance(value, dict) and isinstance(base.get(key), dict) else value
    return base


def load_config(path: str | Path | None = None) -> dict:
    """Load settings. A `--config` file only needs what differs from pipeline/config.yaml (for a big run: the paths).
    `cfg["paths"]` values are returned as absolute Paths."""
    cfg = yaml.safe_load(Path(__file__).with_name("config.yaml").read_text())
    if path:
        cfg = _overlay(cfg, yaml.safe_load(Path(path).read_text()) or {})
    profile_path = Path(__file__).with_name("profiles") / cfg.get("profile", "uk_notes") / "profile.yaml"
    profile = yaml.safe_load(profile_path.read_text())
    cfg["structure"] = profile["structure"]    # the profile owns these thresholds; config.yaml has none
    cfg.setdefault("checks", {}).update(profile.get("checks", {}))
    cfg["paths"] = {k: (ROOT / v).resolve() for k, v in cfg["paths"].items()}
    return cfg
