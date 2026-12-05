"""YAML config loading with single inheritance (``extends: other.yaml``) and scenario overlays."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from mm.sim.scenario import deep_merge


def load_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    with path.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    parent = cfg.pop("extends", None)
    if parent:
        base = load_config(path.parent / parent)
        # scenario/suite lists are replaced, nested dicts merged
        cfg = deep_merge(base, cfg)
    return cfg


def scenario_config(cfg: dict[str, Any], scenario: str) -> dict[str, Any]:
    scenarios = cfg.get("scenarios", {})
    if scenario not in scenarios:
        raise KeyError(f"unknown scenario {scenario!r}; have {sorted(scenarios)}")
    merged = deep_merge(cfg, scenarios[scenario] or {})
    merged.pop("scenarios", None)
    return merged
