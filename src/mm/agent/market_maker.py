"""The market-making agent: orchestrates features -> fair value -> toxicity -> quotes -> risk -> OMS.

One class, three modes, so baselines differ from the full agent *only* in the decision logic and
share the exact same OMS, risk gate and invariants:

  fixed : symmetric fixed half-spread around the mid, no inventory skew (naive baseline)
  as    : GLFT/Avellaneda-Stoikov quotes around the (ex-own, capped) microprice, online A/k
  full  : as + learned drift in fair value + per-side toxicity widening, size shading and pulling
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from time import perf_counter_ns

from mm.agent.fair_value import FairValueConfig, FairValueModel
from mm.agent.features import FeatureConfig, MarketFeatures
from mm.agent.order_manager import OrderManager
from mm.agent.quoting import IntensityConfig, IntensityEstimator, glft_half_spreads
from mm.agent.risk import RiskConfig, RiskManager, RiskMode
from mm.agent.toxicity import ToxicityConfig, ToxicityModel
from mm.core.types import (
    BookSnapshot, CancelAck, FillReport, SetTimer, Side, TimeInForce, Timer, US_PER_SEC,
)

MODES = ("fixed", "as", "full")


@dataclass
class AgentConfig:
    mode: str = "full"
    gamma: float = 0.1                 # CARA risk aversion (1 / tick)
    quote_size: int = 3
    fixed_half_spread: float = 1.0
    min_half_spread: float = 0.5
    pull_threshold: float = 0.85       # toxicity above which a side is withdrawn
    size_tox_power: float = 1.0        # size = base * (1 - tox)^power
    keep_tolerance: float = 0.5        # keep a resting order if remaining >= tol * wanted
    heartbeat_us: int = 100_000
    flatten_clip: int = 6              # max lots per reduce-only IOC
    features: FeatureConfig = field(default_factory=FeatureConfig)
    fair_value: FairValueConfig = field(default_factory=FairValueConfig)
    toxicity: ToxicityConfig = field(default_factory=ToxicityConfig)
    intensity: IntensityConfig = field(default_factory=IntensityConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if self.mode != "full":
            self.fair_value.use_alpha = False

    @classmethod
    def from_dict(cls, d: dict) -> "AgentConfig":
        d = dict(d or {})
        sub = {
            "features": FeatureConfig, "fair_value": FairValueConfig, "toxicity": ToxicityConfig,
            "intensity": IntensityConfig, "risk": RiskConfig,
        }
        kwargs = {k: v for k, v in d.items() if k not in sub}
        for key, typ in sub.items():
            kwargs[key] = typ(**d.get(key, {}))
        return cls(**kwargs)


class MarketMaker:
    def __init__(self, name: str, cfg: AgentConfig | None = None) -> None:
        self.name = name
        self.cfg = cfg or AgentConfig()
        c = self.cfg
        self.features = MarketFeatures(c.features)
        self.fv = FairValueModel(c.fair_value)
        self.tox = ToxicityModel(c.toxicity)
        self.intensity = IntensityEstimator(c.intensity)
        self.risk = RiskManager(c.risk)
        self.oms = OrderManager()
        self.now = 0
        self.last_md_ts: int | None = None
        self._last_accrual: int | None = None
        self.latencies_ns: list[int] = []
        self.quote_log: list[tuple[int, int | None, int | None]] = []  # ts, bid, ask
        self.pulled = {Side.BUY: 0, Side.SELL: 0}
        self.decisions = 0

    # ------------------------------------------------------------------ Strategy protocol
    def on_start(self, ts: int):
        self.now = ts
        return [SetTimer(self.cfg.heartbeat_us, "hb")]

    def on_event(self, ev):
        t0 = perf_counter_ns()
        acts = self._handle(ev)
        self.latencies_ns.append(perf_counter_ns() - t0)
        return acts

    # ------------------------------------------------------------------ event handling
    def _handle(self, ev):
        if isinstance(ev, BookSnapshot):
            self.now = max(self.now, ev.ts)
            self.last_md_ts = ev.ts
            return self._on_book(ev)
        if isinstance(ev, FillReport):
            self.now = max(self.now, ev.ts)
            fill = self.oms.on_event(ev)
            if fill is not None:
                self.tox.on_fill(ev.ts, ev.side, ev.qty, self.features.mid)
                if self.fv.value is not None:
                    self.intensity.add_fill(abs(ev.price - self.fv.value))
                if self.features.mid is not None:
                    self.risk.mark(self.oms.cash, self.oms.position, self.features.mid, self.now)
            return self._requote()
        if isinstance(ev, Timer):
            self.now = max(self.now, ev.ts)
            acts = [SetTimer(self.cfg.heartbeat_us, "hb")]
            if self.risk.is_stale(self.now, self.last_md_ts):
                return acts + self._cancel_all()
            return acts + self._requote()
        self.oms.on_event(ev)
        if isinstance(ev, CancelAck):
            return self._requote()       # freed exposure may allow a full-size replacement
        return []

    def _on_book(self, snap: BookSnapshot):
        f = self.features
        ok = f.update(snap, self.oms.resting_by_price())
        if not ok or f.mid is None:
            return self._cancel_all()
        self._accrue_exposure(snap.ts)
        self.fv.update(snap.ts, f.microprice, f.mid, f.ofi_norm(), f.flow, f.imbalance)
        self.tox.update(snap.ts, f.mid, f.sigma, f.vpin, f.flow, f.last_jump_ts)
        self.risk.mark(self.oms.cash, self.oms.position, f.mid, self.now)
        return self._requote()

    def _accrue_exposure(self, ts: int) -> None:
        if self._last_accrual is not None and self.fv.value is not None:
            dt = (ts - self._last_accrual) / US_PER_SEC
            for side in (Side.BUY, Side.SELL):
                for o in self.oms.working(side):
                    self.intensity.add_exposure(abs(o.price - self.fv.value), dt)
        self._last_accrual = ts

    # ------------------------------------------------------------------ decision
    def fair_value(self) -> float | None:
        f = self.features
        if f.mid is None:
            return None
        if self.cfg.mode == "fixed":
            return f.mid
        if self.cfg.mode == "as":
            return f.microprice
        return self.fv.value if self.fv.value is not None else f.microprice

    def desired_quotes(self) -> dict[Side, tuple[int, int] | None]:
        c, f = self.cfg, self.features
        fv = self.fair_value()
        if fv is None or f.best_bid is None or f.best_ask is None:
            return {Side.BUY: None, Side.SELL: None}
        q_units = self.oms.position / max(1, c.quote_size)
        if c.mode == "fixed":
            d_bid = d_ask = c.fixed_half_spread
        else:
            d_bid, d_ask = glft_half_spreads(q_units, f.sigma, c.gamma, self.intensity.A,
                                             self.intensity.k)
        size = {Side.BUY: c.quote_size, Side.SELL: c.quote_size}
        if c.mode == "full":
            d_bid += self.tox.widen[Side.BUY]
            d_ask += self.tox.widen[Side.SELL]
            for s in (Side.BUY, Side.SELL):
                t = self.tox.score[s]
                if t >= c.pull_threshold:
                    size[s] = 0
                    self.pulled[s] += 1
                else:
                    size[s] = int(math.floor(c.quote_size * (1.0 - t) ** c.size_tox_power + 0.5))
        d_bid = max(d_bid, c.min_half_spread)
        d_ask = max(d_ask, c.min_half_spread)
        bid = math.floor(fv - d_bid)
        ask = math.ceil(fv + d_ask)
        # post-only safety: never cross the (ex-own) touch
        bid = min(bid, f.best_ask - 1)
        ask = max(ask, f.best_bid + 1)
        if bid >= ask:                      # can only happen on a locked ex-own book
            ask = bid + 1
        out: dict[Side, tuple[int, int] | None] = {}
        out[Side.BUY] = (bid, size[Side.BUY]) if size[Side.BUY] > 0 else None
        out[Side.SELL] = (ask, size[Side.SELL]) if size[Side.SELL] > 0 else None
        return out

    def _requote(self):
        if self.features.mid is None:
            return []
        self.decisions += 1
        if self.risk.mode is RiskMode.REDUCE_ONLY:
            return self._reduce_only()
        if self.risk.is_stale(self.now, self.last_md_ts):
            return self._cancel_all()
        desired = self.desired_quotes()
        self.quote_log.append((self.now,
                               desired[Side.BUY][0] if desired[Side.BUY] else None,
                               desired[Side.SELL][0] if desired[Side.SELL] else None))
        return self._reconcile(desired)

    # ------------------------------------------------------------------ order reconciliation
    def _reconcile(self, desired: dict[Side, tuple[int, int] | None]):
        c, oms = self.cfg, self.oms
        to_cancel: list[int] = []
        to_place: list[tuple[Side, int, int]] = []
        for side in (Side.BUY, Side.SELL):
            want = desired.get(side)
            kept = False
            for o in oms.working(side):
                rem = o.qty - o.filled
                if (want is not None and not kept and o.price == want[0]
                        and want[1] * c.keep_tolerance <= rem <= want[1]):
                    kept = True             # preserve queue priority
                    continue
                to_cancel.append(o.cl_id)
            if want is not None and not kept:
                to_place.append((side, want[0], want[1]))

        acts = []
        for cl_id in to_cancel:             # cancels first: they only ever reduce risk
            if not self.risk.consume(self.now):
                break
            msg = oms.cancel(cl_id)
            if msg is not None:
                acts.append(msg)
        fv = self.fair_value()
        for side, price, qty in to_place:
            allowed = self.risk.allowed_qty(side, qty, price, fv, oms.position,
                                            oms.open_qty(Side.BUY), oms.open_qty(Side.SELL))
            if allowed <= 0 or not self.risk.consume(self.now):
                continue
            acts.append(oms.new_order(self.now, side, price, allowed))
        return acts

    def _cancel_all(self):
        acts = []
        for side in (Side.BUY, Side.SELL):
            for o in self.oms.working(side):
                if not self.risk.consume(self.now):
                    return acts
                msg = self.oms.cancel(o.cl_id)
                if msg is not None:
                    acts.append(msg)
        return acts

    def _reduce_only(self):
        acts = self._cancel_all()
        pos, f = self.oms.position, self.features
        if pos == 0 or f.best_bid is None or f.best_ask is None:
            return acts
        side = Side.SELL if pos > 0 else Side.BUY
        if self.oms.open_qty(side) > 0:
            return acts                     # a flattening order is already in flight
        price = f.best_bid - 1 if side is Side.SELL else f.best_ask + 1
        qty = self.risk.allowed_qty(side, min(abs(pos), self.cfg.flatten_clip), price,
                                    self.fair_value(), pos, self.oms.open_qty(Side.BUY),
                                    self.oms.open_qty(Side.SELL))
        if qty > 0 and self.risk.consume(self.now):
            acts.append(self.oms.new_order(self.now, side, price, qty, TimeInForce.IOC,
                                           post_only=False))
        return acts
