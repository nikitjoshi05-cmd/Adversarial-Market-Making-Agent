"""Strategy factory. Baselines are the same ``MarketMaker`` with decision features switched off,
so every comparison isolates the decision logic: OMS, risk gate and invariants are identical.

  fixed : naive symmetric quotes at mid +- fixed_half_spread, no skew, no toxicity
  as    : Avellaneda-Stoikov / GLFT around the microprice (inventory-aware, toxicity-blind)
  full  : the production agent
"""
from __future__ import annotations

from mm.agent.market_maker import MODES, AgentConfig, MarketMaker


def make_strategy(mode: str, name: str = "agent", params: dict | None = None) -> MarketMaker:
    if mode not in MODES:
        raise ValueError(f"unknown strategy {mode!r}; choose from {MODES}")
    cfg = AgentConfig.from_dict({**(params or {}), "mode": mode})
    return MarketMaker(name, cfg)
