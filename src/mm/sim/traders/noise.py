"""Uninformed liquidity takers: Poisson arrivals, random side, geometric size.

This is the benign flow a market maker earns the spread from.
"""
from __future__ import annotations

from mm.core.types import BookSnapshot, RequestSnapshot, Side, TimeInForce, Timer
from mm.sim.traders.base import TrackedTrader


class NoiseTrader(TrackedTrader):
    def __init__(self, name, rng, rate: float = 2.0, size_mean: float = 2.0,
                 max_slippage: int = 3) -> None:
        super().__init__(name, rng)
        self.rate = rate
        self.size_mean = size_mean
        self.max_slippage = max_slippage
        self._awaiting = 0

    def on_start(self, ts):
        return [self.poisson_timer(self.rate)]

    def on_event(self, ev):
        self.track(ev)
        if isinstance(ev, Timer):
            # decide to trade -> query the book (no streaming feed needed)
            self._awaiting += 1
            return [self.poisson_timer(self.rate), RequestSnapshot("trade")]
        if not isinstance(ev, BookSnapshot) or self._awaiting == 0:
            return []
        self._awaiting -= 1
        b = ev
        if b.best_bid is None or b.best_ask is None:
            return []
        side = Side.BUY if self.rng.random() < 0.5 else Side.SELL
        qty = self.geometric_size(self.size_mean)
        limit = b.best_ask + self.max_slippage if side is Side.BUY else b.best_bid - self.max_slippage
        return [self.place(side, limit, qty, TimeInForce.IOC)]
