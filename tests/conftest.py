from __future__ import annotations

import copy
from pathlib import Path

import pytest

from mm.config import load_config, scenario_config
from mm.sim.scenario import deep_merge

ROOT = Path(__file__).resolve().parents[1]
BASE_CFG = load_config(ROOT / "configs" / "default.yaml")


def make_scenario(name: str = "regime_switching", horizon_s: float = 60.0, **overrides) -> dict:
    """Scenario config with a horizon override and optional deep overrides."""
    cfg = scenario_config(copy.deepcopy(BASE_CFG), name)
    cfg["run"]["horizon_s"] = horizon_s
    return deep_merge(cfg, overrides)


def max_in_window(timestamps: list[int], window_us: int) -> int:
    """Largest number of events inside any half-open window of length ``window_us``."""
    best, lo = 0, 0
    for hi, t in enumerate(timestamps):
        while timestamps[lo] <= t - window_us:
            lo += 1
        best = max(best, hi - lo + 1)
    return best


@pytest.fixture(scope="session")
def base_cfg() -> dict:
    return copy.deepcopy(BASE_CFG)
