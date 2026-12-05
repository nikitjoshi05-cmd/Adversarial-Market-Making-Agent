"""Spoofer / layering adversary.

Episode: post a large non-bona-fide order one or two levels behind the touch on side S (creating a
fake depth imbalance that pulls naive fair-value estimates toward S), then hit the *opposite* side
with a real IOC order while makers are skewed, then pull the spoof. A maker whose fair value
trusts deep, fleeting size gets picked off; a robust one discounts it.
"""
from __future__ import annotations

from mm.core.types import SetTimer, Side, TimeInForce, Timer
from mm.sim.traders.base import TrackedTrader


class Spoofer(TrackedTrader):
    def __init__(self, name, rng, rate: float = 0.2, spoof_size: int = 60, levels_behind: int = 1,
                 hold_us: int = 400_000, trade_size: int = 4) -> None:
        super().__init__(name, rng)
        self.rate = rate
        self.spoof_size = spoof_size
        self.levels_behind = levels_behind
        self.hold_us = hold_us
        self.trade_size = trade_size
        self.spoof_id: int | None = None
        self.spoof_side: Side | None = None
        self.episodes = 0

    def on_start(self, ts):
        return [self.poisson_timer(self.rate, "start")]

    def on_event(self, ev):
        self.track(ev)
        if not isinstance(ev, Timer):
            return []
        b = self.book
        if ev.tag == "start":
            acts = [self.poisson_timer(self.rate, "start")]
            if self.spoof_id is not None or b is None or b.best_bid is None or b.best_ask is None:
                return acts
            self.episodes += 1
            self.spoof_side = Side.BUY if self.rng.random() < 0.5 else Side.SELL
            px = (b.best_bid - self.levels_behind if self.spoof_side is Side.BUY
                  else b.best_ask + self.levels_behind)
            order = self.place(self.spoof_side, px, self.spoof_size, post_only=True)
            self.spoof_id = order.cl_id
            return acts + [order, SetTimer(self.hold_us // 2, "trade"),
                           SetTimer(self.hold_us, "pull")]
        if ev.tag == "trade" and self.spoof_side is not None and b is not None:
            side = self.spoof_side.opposite
            if side is Side.BUY and b.best_ask is not None:
                return [self.place(Side.BUY, b.best_ask, self.trade_size, TimeInForce.IOC)]
            if side is Side.SELL and b.best_bid is not None:
                return [self.place(Side.SELL, b.best_bid, self.trade_size, TimeInForce.IOC)]
            return []
        if ev.tag == "pull" and self.spoof_id is not None:
            sid, self.spoof_id, self.spoof_side = self.spoof_id, None, None
            if sid in self.open:
                return [self.cancel(sid)]
        return []
