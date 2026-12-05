"""Trend follower: chases signed trade flow. It amplifies informed moves (creating one-sided
cascades) and is the flow a naive maker mistakes for noise.
"""
from __future__ import annotations

from mm.core.types import BookSnapshot, Side, TimeInForce
from mm.sim.traders.base import TrackedTrader


class MomentumTrader(TrackedTrader):
    def __init__(self, name, rng, decay: float = 0.8, threshold: float = 6.0,
                 size_mean: float = 2.0, cooldown_us: int = 500_000, prob: float = 0.5,
                 max_position: int = 100) -> None:
        super().__init__(name, rng)
        self.decay = decay
        self.threshold = threshold
        self.size_mean = size_mean
        self.cooldown_us = cooldown_us
        self.prob = prob
        self.max_position = max_position
        self.flow = 0.0
        self.last_trade_ts = -10**12

    def on_event(self, ev):
        self.track(ev)
        if not isinstance(ev, BookSnapshot) or not ev.trades:
            return []
        for t in ev.trades:
            self.flow = self.decay * self.flow + int(t.aggressor) * t.qty
        if abs(self.flow) < self.threshold or ev.ts - self.last_trade_ts < self.cooldown_us:
            return []
        if self.rng.random() > self.prob or ev.best_bid is None or ev.best_ask is None:
            return []
        side = Side.BUY if self.flow > 0 else Side.SELL
        qty = self.geometric_size(self.size_mean)
        if abs(self.position + int(side) * qty) > self.max_position:
            return []
        self.last_trade_ts = ev.ts
        limit = ev.best_ask + 1 if side is Side.BUY else ev.best_bid - 1
        return [self.place(side, limit, qty, TimeInForce.IOC)]
