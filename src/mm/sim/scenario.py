"""Scenario construction: YAML config + seed + strategy -> wired ``Simulation``.

Randomness: one ``SeedSequence(seed)`` is spawned into independent child streams in a fixed role
order. Background traders' streams do not depend on which strategy is under test, so strategies
are compared on common random numbers (paired comparison, much lower variance).
"""
from __future__ import annotations

import copy
from typing import Any

import numpy as np

from mm.agent.baselines import make_strategy
from mm.agent.market_maker import MarketMaker
from mm.core.types import Side, US_PER_SEC
from mm.exchange.exchange import Exchange
from mm.sim.engine import ParticipantSpec, Simulation
from mm.sim.price_process import FundamentalProcess, Regime
from mm.sim.traders.informed import InformedTrader
from mm.sim.traders.liquidity import LiquidityProvider, RivalMarketMaker
from mm.sim.traders.momentum import MomentumTrader
from mm.sim.traders.noise import NoiseTrader
from mm.sim.traders.sniper import Sniper
from mm.sim.traders.spoofer import Spoofer

AGENT = "agent"

# role -> (class, needs fundamental-process env, default latencies)
ROLES: dict[str, tuple[type, bool]] = {
    "lp": (LiquidityProvider, False),
    "noise": (NoiseTrader, False),
    "informed": (InformedTrader, True),
    "sniper": (Sniper, False),
    "momentum": (MomentumTrader, False),
    "spoofer": (Spoofer, False),
    "rival": (RivalMarketMaker, False),
}
ROLE_ORDER = list(ROLES)          # fixed order => stable seed assignment


def deep_merge(base: dict, override: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def build_simulation(cfg: dict[str, Any], seed: int, strategy: str,
                     strict: bool = False) -> tuple[Simulation, MarketMaker]:
    m = cfg["market"]
    ss = np.random.SeedSequence(int(seed))
    n_streams = 1 + sum(int(cfg["population"].get(r, {}).get("count", 0)) for r in ROLE_ORDER)
    streams = iter(ss.spawn(n_streams))

    regimes = [Regime(**r) for r in m["regimes"]]
    process = FundamentalProcess(np.random.default_rng(next(streams)), float(m["v0"]), regimes)
    exchange = Exchange(int(m.get("maker_fee", 0)), int(m.get("taker_fee", 0)))
    sim = Simulation(exchange, process,
                     horizon_us=int(float(cfg["run"]["horizon_s"]) * US_PER_SEC),
                     fundamental_dt_us=int(m.get("fundamental_dt_ms", 100) * 1000),
                     depth=int(m.get("depth", 5)),
                     sample_dt_us=int(m.get("sample_dt_ms", 100) * 1000))

    for role in ROLE_ORDER:
        spec = cfg["population"].get(role)
        if not spec:
            continue
        cls, needs_env = ROLES[role]
        for i in range(int(spec.get("count", 0))):
            rng = np.random.default_rng(next(streams))
            params = dict(spec.get("params", {}))
            trader = (cls(f"{role}{i}", rng, process, **params) if needs_env
                      else cls(f"{role}{i}", rng, **params))
            sim.add(ParticipantSpec(
                trader,
                order_latency_us=int(spec.get("order_latency_us", 1000)),
                md_latency_us=spec.get("md_latency_us", 1000),
                fundamental_latency_us=spec.get("fundamental_latency_us"),
            ))

    a = cfg["agent"]
    agent_params = deep_merge(a.get("params", {}), a.get("modes", {}).get(strategy, {}))
    agent = make_strategy(strategy, AGENT, agent_params)
    sim.add(ParticipantSpec(agent, order_latency_us=int(a.get("order_latency_us", 1000)),
                            md_latency_us=int(a.get("md_latency_us", 1000))))
    sim.monitors.append(InvariantMonitor(agent, strict=strict,
                                         conservation_every=1 if strict else 250))
    return sim, agent


class InvariantMonitor:
    """Ground-truth checks evaluated against the *exchange* state after every message.

    Never trusts the agent's own bookkeeping: positions and resting orders are read from the
    venue. Violations are counted (and raised immediately in ``strict`` mode, used by tests).
    """

    def __init__(self, agent: MarketMaker, strict: bool = False, conservation_every: int = 1) -> None:
        self.agent = agent
        self.strict = strict
        self.every = max(1, conservation_every)
        self.violations: list[str] = []
        self.checks = 0
        self.max_abs_worst_case = 0

    def _fail(self, msg: str) -> None:
        self.violations.append(msg)
        if self.strict:
            raise AssertionError(msg)

    def __call__(self, sim: Simulation) -> None:
        self.checks += 1
        ex = sim.exchange
        name = self.agent.name
        pos = ex.accounts[name].position
        open_buy = open_sell = 0
        best_own_bid, best_own_ask = None, None
        for o in ex.book.orders():
            if o.owner != name:
                continue
            if o.side is Side.BUY:
                open_buy += o.remaining
                best_own_bid = o.price if best_own_bid is None else max(best_own_bid, o.price)
            else:
                open_sell += o.remaining
                best_own_ask = o.price if best_own_ask is None else min(best_own_ask, o.price)
        lim = self.agent.cfg.risk.max_position
        worst = max(pos + open_buy, -(pos - open_sell))
        self.max_abs_worst_case = max(self.max_abs_worst_case, worst)
        if pos + open_buy > lim or pos - open_sell < -lim:
            self._fail(f"exposure ceiling breached at {sim.now}: pos={pos} buy={open_buy} "
                       f"sell={open_sell} lim={lim}")
        if best_own_bid is not None and best_own_ask is not None and best_own_bid >= best_own_ask:
            self._fail(f"own quotes crossed at {sim.now}: {best_own_bid} >= {best_own_ask}")
        if self.checks % self.every == 0:
            try:
                ex.check_conservation()
            except AssertionError as e:      # pragma: no cover - would indicate an engine bug
                self._fail(f"conservation: {e}")
