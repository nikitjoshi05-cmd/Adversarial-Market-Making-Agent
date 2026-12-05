"""Informed takers (toxic flow): they observe the latent fundamental and trade only when the
visible quote is mispriced by more than ``edge`` ticks. Their intensity scales with the regime's
``informed_mult``, so toxic regimes produce bursts of one-sided, adversely-selecting flow.
"""
from __future__ import annotations

import math

from mm.core.types import BookSnapshot, FundamentalTick, RequestSnapshot, Side, TimeInForce, Timer
from mm.sim.price_process import FundamentalProcess
from mm.sim.traders.base import TrackedTrader


class InformedTrader(TrackedTrader):
    def __init__(self, name, rng, env: FundamentalProcess, rate: float = 0.5,
                 edge: float = 1.0, size_mean: float = 3.0, max_position: int = 200) -> None:
        super().__init__(name, rng)
        self.env = env
        self.rate = rate
        self.edge = edge
        self.size_mean = size_mean
        self.max_position = max_position
        self.value: float | None = None
        self._awaiting = 0

    def _rate(self) -> float:
        return self.rate * self.env.regime.informed_mult

    def on_start(self, ts):
        return [self.poisson_timer(self._rate())]

    def on_event(self, ev):
        self.track(ev)
        if isinstance(ev, FundamentalTick):
            self.value = ev.value
            return []
        if isinstance(ev, Timer):
            self._awaiting += 1
            return [self.poisson_timer(self._rate()), RequestSnapshot("trade")]
        if not isinstance(ev, BookSnapshot) or self._awaiting == 0:
            return []
        self._awaiting -= 1
        b, v = ev, self.value
        if v is None or b.best_bid is None or b.best_ask is None:
            return []
        qty = self.geometric_size(self.size_mean)
        if b.best_ask <= v - self.edge and self.position + qty <= self.max_position:
            return [self.place(Side.BUY, math.floor(v - self.edge), qty, TimeInForce.IOC)]
        if b.best_bid >= v + self.edge and self.position - qty >= -self.max_position:
            return [self.place(Side.SELL, math.ceil(v + self.edge), qty, TimeInForce.IOC)]
        return []
