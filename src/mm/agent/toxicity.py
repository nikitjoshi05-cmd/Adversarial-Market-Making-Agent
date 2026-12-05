"""Toxicity: how likely is the next fill on each side to be adversely selected, and how much
would it cost?

Signals (each in [0, 1]):
  p_side   Bayesian posterior that a fill on this side is toxic. Every own fill is graded once its
           markout horizon has elapsed: adverse = -side * (mid_{t+H} - mid_t); toxic if adverse
           exceeds ``toxic_threshold_ticks``. Beta(a, b) per side with exponential forgetting, so
           the posterior tracks regime changes (Glosten-Milgrom style learning from own fills).
  vpin     volume-synchronised order-flow imbalance (symmetric: raises both sides)
  flow     directional pressure: strong buy flow endangers our *ask* (and vice-versa)
  burst    1 right after a detected jump, decaying linearly over ``jump_cooldown_s``

The Bayesian term enters as *excess* over the prior base rate, (p - p0) / (1 - p0), so a maker in
benign flow pays no constant "toxicity tax" (the base rate is already priced via fill intensity).
Combined by noisy-OR:  tox = 1 - prod(1 - w_i * s_i)  -> stays in [0, 1], monotone in each signal.
Expected adverse move per side (EWMA of graded adverse markouts, floored at sigma*sqrt(H)) turns the
probability into a price: widen_side = tox_side * E[adverse_side].
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from mm.core.types import Side, US_PER_SEC


@dataclass
class ToxicityConfig:
    markout_horizon_s: float = 1.0
    toxic_threshold_ticks: float = 1.0
    prior_a: float = 1.0
    prior_b: float = 4.0
    forgetting: float = 0.97          # per graded fill
    w_bayes: float = 1.0
    w_vpin: float = 0.4
    w_flow: float = 0.6
    vpin_floor: float = 0.3           # VPIN below this is treated as normal
    flow_floor: float = 0.3           # |flow| below this is treated as normal
    jump_cooldown_s: float = 1.5
    adverse_ewma: float = 0.1


@dataclass
class SideToxicity:
    a: float
    b: float
    adverse_ewma: float = 1.0
    graded: int = 0

    @property
    def p(self) -> float:
        return self.a / (self.a + self.b)


class ToxicityModel:
    def __init__(self, cfg: ToxicityConfig | None = None) -> None:
        self.cfg = cfg or ToxicityConfig()
        c = self.cfg
        self.sides = {s: SideToxicity(c.prior_a, c.prior_b) for s in (Side.BUY, Side.SELL)}
        self._ungraded: deque[tuple[int, Side, float, int]] = deque()   # ts, side, mid, qty
        self.score = {Side.BUY: 0.0, Side.SELL: 0.0}
        self.widen = {Side.BUY: 0.0, Side.SELL: 0.0}
        self.markouts: list[tuple[int, int, float]] = []   # (side, qty, adverse) audit trail

    def on_fill(self, ts: int, side: Side, qty: int, mid: float | None) -> None:
        if mid is not None:
            self._ungraded.append((ts, side, mid, qty))

    def update(self, ts: int, mid: float, sigma: float, vpin: float, flow: float,
               last_jump_ts: int) -> None:
        c = self.cfg
        h_us = int(c.markout_horizon_s * US_PER_SEC)
        while self._ungraded and self._ungraded[0][0] + h_us <= ts:
            _, side, mid0, qty = self._ungraded.popleft()
            adverse = -int(side) * (mid - mid0)
            st = self.sides[side]
            toxic = 1.0 if adverse > c.toxic_threshold_ticks else 0.0
            # forget toward the prior, then add the new observation
            st.a = c.prior_a + c.forgetting * (st.a - c.prior_a) + toxic
            st.b = c.prior_b + c.forgetting * (st.b - c.prior_b) + (1.0 - toxic)
            st.adverse_ewma += c.adverse_ewma * (max(adverse, 0.0) - st.adverse_ewma)
            st.graded += 1
            self.markouts.append((int(side), qty, adverse))

        vpin_sig = max(0.0, (vpin - c.vpin_floor) / (1.0 - c.vpin_floor))
        flow_sig = max(0.0, (abs(flow) - c.flow_floor) / (1.0 - c.flow_floor))
        since_jump = (ts - last_jump_ts) / US_PER_SEC
        burst = max(0.0, 1.0 - since_jump / c.jump_cooldown_s) if since_jump >= 0 else 0.0
        h = math.sqrt(c.markout_horizon_s)
        p0 = c.prior_a / (c.prior_a + c.prior_b)
        for side in (Side.BUY, Side.SELL):
            st = self.sides[side]
            # only toxicity *in excess of* the prior base rate counts: the base rate of adverse
            # fills is already priced into the GLFT spread via the fitted fill intensity
            p_excess = max(0.0, (st.p - p0) / (1.0 - p0))
            # buy pressure (flow > 0) endangers our ask (SELL); sell pressure endangers our bid
            directional = flow_sig if (flow > 0) == (side is Side.SELL) else 0.0
            tox = 1.0 - ((1.0 - c.w_bayes * p_excess) * (1.0 - c.w_vpin * vpin_sig)
                         * (1.0 - c.w_flow * directional) * (1.0 - burst))
            tox = min(1.0, max(0.0, tox))
            self.score[side] = tox
            self.widen[side] = tox * max(st.adverse_ewma, sigma * h)
