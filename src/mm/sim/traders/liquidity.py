"""Background liquidity.

``LiquidityProvider`` – slow institutional ladder: observes the fundamental with a large lag and
keeps ``levels`` passive orders per side around it. Its staleness after jumps is what snipers feed
on, and it anchors the book so the market never goes empty.

``RivalMarketMaker`` – a fast, naive competitor that penny-jumps the touch (improves the best quote
by one tick when the spread allows) to steal queue priority from our agent.
"""
from __future__ import annotations

import math

from mm.core.types import BookSnapshot, CancelAck, CancelReject, FundamentalTick, Side
from mm.sim.traders.base import TrackedTrader


class _QuotingTrader(TrackedTrader):
    def __init__(self, name, rng):
        super().__init__(name, rng)
        self.pending_cancel: set[int] = set()

    def track(self, ev) -> None:
        super().track(ev)
        if isinstance(ev, (CancelAck, CancelReject)):
            self.pending_cancel.discard(ev.cl_id)

    def sync(self, desired: dict[tuple[Side, int], int], min_fill_ratio: float = 0.5):
        """Diff open orders against ``desired`` {(side, price): qty}; emit cancels/places."""
        acts = []
        have: dict[tuple[Side, int], int] = {}
        for cl_id, (side, price, remaining, _acked) in list(self.open.items()):
            if cl_id in self.pending_cancel:
                continue
            key = (side, price)
            if key in desired and key not in have:
                have[key] = cl_id
            else:
                self.pending_cancel.add(cl_id)
                acts.append(self.cancel(cl_id))
        for key, qty in desired.items():
            if key in have:
                if self.open[have[key]][2] < qty * min_fill_ratio:
                    self.pending_cancel.add(have[key])
                    acts.append(self.cancel(have[key]))
                    acts.append(self.place(key[0], key[1], qty, post_only=True))
                continue
            acts.append(self.place(key[0], key[1], qty, post_only=True))
        return acts


class LiquidityProvider(_QuotingTrader):
    def __init__(self, name, rng, levels: int = 5, half_spread: float = 1.0, size: int = 5,
                 skew_per_lot: float = 0.02, max_position: int = 400) -> None:
        super().__init__(name, rng)
        self.levels = levels
        self.half_spread = half_spread
        self.size = size
        self.skew = skew_per_lot
        self.max_position = max_position
        self._last_key = None

    def on_event(self, ev):
        self.track(ev)
        if not isinstance(ev, FundamentalTick):
            return []
        c = ev.value - self.skew * self.position
        top_bid = math.floor(c - self.half_spread)
        top_ask = math.ceil(c + self.half_spread)
        desired: dict[tuple[Side, int], int] = {}
        for i in range(self.levels):
            if self.position < self.max_position:
                desired[(Side.BUY, top_bid - i)] = self.size
            if self.position > -self.max_position:
                desired[(Side.SELL, top_ask + i)] = self.size
        return self.sync(desired)


class RivalMarketMaker(_QuotingTrader):
    def __init__(self, name, rng, size: int = 2, max_position: int = 30,
                 throttle_us: int = 200_000) -> None:
        super().__init__(name, rng)
        self.size = size
        self.max_position = max_position
        self.throttle_us = throttle_us
        self._last = -10**12

    def on_event(self, ev):
        self.track(ev)
        if not isinstance(ev, BookSnapshot) or ev.ts - self._last < self.throttle_us:
            return []
        if ev.best_bid is None or ev.best_ask is None:
            return []
        self._last = ev.ts
        own = {(s, p) for s, p, _, _ in self.open.values()}
        bb, ba = ev.best_bid, ev.best_ask
        # do not penny-jump ourselves
        bid = bb if (Side.BUY, bb) in own else bb + 1
        ask = ba if (Side.SELL, ba) in own else ba - 1
        if bid >= ask:
            bid, ask = bb, ba
        if self.position > 0:
            bid -= 1
        elif self.position < 0:
            ask += 1
        desired: dict[tuple[Side, int], int] = {}
        if self.position < self.max_position and bid < ba:
            desired[(Side.BUY, bid)] = self.size
        if self.position > -self.max_position and ask > bb:
            desired[(Side.SELL, ask)] = self.size
        return self.sync(desired)
