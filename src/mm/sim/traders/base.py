"""Shared helpers for simulated traders."""
from __future__ import annotations

import numpy as np

from mm.core.types import (
    BookSnapshot, CancelAck, CancelOrder, FillReport, OrderAck, OrderReject, PlaceOrder, SetTimer,
    Side, TimeInForce, US_PER_SEC,
)
from mm.gateway.interface import BaseTrader


class TrackedTrader(BaseTrader):
    """Keeps the latest public book and a local view of its own open orders."""

    def __init__(self, name: str, rng: np.random.Generator) -> None:
        super().__init__(name)
        self.rng = rng
        self.book: BookSnapshot | None = None
        self.open: dict[int, list] = {}       # cl_id -> [side, price, remaining, acked]
        self.cash = 0

    def track(self, ev) -> None:
        if isinstance(ev, BookSnapshot):
            self.book = ev
        elif isinstance(ev, FillReport):
            self.position += int(ev.side) * ev.qty
            self.cash -= int(ev.side) * ev.price * ev.qty
            o = self.open.get(ev.cl_id)
            if o is not None:
                o[2] = ev.leaves
                if ev.leaves == 0:
                    del self.open[ev.cl_id]
        elif isinstance(ev, (CancelAck, OrderReject)):
            self.open.pop(ev.cl_id, None)
        elif isinstance(ev, OrderAck):
            o = self.open.get(ev.cl_id)
            if o is not None:
                o[3] = True

    def place(self, side: Side, price: int, qty: int, tif=TimeInForce.GTC,
              post_only: bool = False) -> PlaceOrder:
        oid = self.next_id()
        if tif is TimeInForce.GTC:
            self.open[oid] = [side, price, qty, False]
        return PlaceOrder(oid, side, max(1, int(price)), int(qty), tif, post_only)

    def cancel(self, cl_id: int) -> CancelOrder:
        return CancelOrder(cl_id)

    def poisson_timer(self, rate_per_s: float, tag: str = "arrive") -> SetTimer:
        rate = max(rate_per_s, 1e-9)
        return SetTimer(max(1, int(self.rng.exponential(1.0 / rate) * US_PER_SEC)), tag)

    def geometric_size(self, mean: float) -> int:
        return int(self.rng.geometric(1.0 / max(mean, 1.0)))
