"""Latency-arbitrage sniper: lowest latency in the market, sees the fundamental first and lifts any
resting quote that has gone stale by at least ``edge`` ticks. This is the purest form of adverse
selection a market maker faces: every fill it gets from a sniper is a loss by construction.
"""
from __future__ import annotations

import math

from mm.core.types import (
    BookSnapshot, CancelAck, FillReport, FundamentalTick, OrderReject, Side, TimeInForce,
)
from mm.sim.traders.base import TrackedTrader


class Sniper(TrackedTrader):
    def __init__(self, name, rng, edge: float = 1.5, max_clip: int = 10,
                 max_position: int = 300) -> None:
        super().__init__(name, rng)
        self.edge = edge
        self.max_clip = max_clip
        self.max_position = max_position
        self.value: float | None = None
        self.inflight = 0

    def on_event(self, ev):
        self.track(ev)
        if isinstance(ev, FundamentalTick):
            self.value = ev.value
        elif isinstance(ev, (CancelAck, OrderReject)) or (
                isinstance(ev, FillReport) and ev.leaves == 0):
            self.inflight = max(0, self.inflight - 1)
            return []
        elif not isinstance(ev, BookSnapshot):
            return []
        return self._try_snipe()

    def _try_snipe(self):
        b, v = self.book, self.value
        if self.inflight or b is None or v is None:
            return []
        if b.asks and b.asks[0][0] <= v - self.edge:
            limit = math.floor(v - self.edge)
            avail = sum(q for p, q in b.asks if p <= limit)
            qty = min(self.max_clip, avail, self.max_position - self.position)
            if qty > 0:
                self.inflight += 1
                return [self.place(Side.BUY, limit, qty, TimeInForce.IOC)]
        if b.bids and b.bids[0][0] >= v + self.edge:
            limit = math.ceil(v + self.edge)
            avail = sum(q for p, q in b.bids if p >= limit)
            qty = min(self.max_clip, avail, self.max_position + self.position)
            if qty > 0:
                self.inflight += 1
                return [self.place(Side.SELL, limit, qty, TimeInForce.IOC)]
        return []
