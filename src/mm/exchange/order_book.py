"""Price-time-priority limit order book.

Data-structure choice: per side a dict ``price -> deque[RestingOrder]`` (FIFO queue = time
priority) plus a sorted list of active prices maintained with ``bisect``. In a single-instrument
book the number of active levels is small (tens), so ``insort``/``remove`` on the price list is
effectively O(levels) with tiny constants, and best-price lookup is O(1). Per-level aggregate qty is
kept incrementally so depth snapshots never walk individual orders.
"""
from __future__ import annotations

from bisect import insort
from collections import deque
from typing import Iterator

from mm.core.types import RestingOrder, Side


class OrderBook:
    __slots__ = ("_levels", "_prices", "_level_qty", "_orders")

    def __init__(self) -> None:
        self._levels: dict[Side, dict[int, deque[RestingOrder]]] = {Side.BUY: {}, Side.SELL: {}}
        self._prices: dict[Side, list[int]] = {Side.BUY: [], Side.SELL: []}     # ascending
        self._level_qty: dict[Side, dict[int, int]] = {Side.BUY: {}, Side.SELL: {}}
        self._orders: dict[int, RestingOrder] = {}

    # ------------------------------------------------------------------ queries
    def best(self, side: Side) -> int | None:
        prices = self._prices[side]
        if not prices:
            return None
        return prices[-1] if side is Side.BUY else prices[0]

    def best_bid(self) -> int | None:
        return self.best(Side.BUY)

    def best_ask(self) -> int | None:
        return self.best(Side.SELL)

    def mid(self) -> float | None:
        b, a = self.best_bid(), self.best_ask()
        if b is None or a is None:
            return None
        return (b + a) / 2.0

    def depth(self, side: Side, n: int) -> tuple[tuple[int, int], ...]:
        prices = self._prices[side]
        qty = self._level_qty[side]
        seq = reversed(prices) if side is Side.BUY else iter(prices)
        out = []
        for p in seq:
            out.append((p, qty[p]))
            if len(out) >= n:
                break
        return tuple(out)

    def get(self, oid: int) -> RestingOrder | None:
        return self._orders.get(oid)

    def __len__(self) -> int:
        return len(self._orders)

    def orders(self) -> Iterator[RestingOrder]:
        return iter(self._orders.values())

    def would_cross(self, side: Side, price: int) -> bool:
        opp = self.best(side.opposite)
        if opp is None:
            return False
        return price >= opp if side is Side.BUY else price <= opp

    # ------------------------------------------------------------------ mutation
    def add(self, order: RestingOrder) -> None:
        if order.oid in self._orders:
            raise ValueError(f"duplicate oid {order.oid}")
        if order.remaining <= 0:
            raise ValueError("cannot rest an order with no remaining qty")
        levels = self._levels[order.side]
        q = levels.get(order.price)
        if q is None:
            q = deque()
            levels[order.price] = q
            insort(self._prices[order.side], order.price)
            self._level_qty[order.side][order.price] = 0
        q.append(order)
        self._level_qty[order.side][order.price] += order.remaining
        self._orders[order.oid] = order

    def remove(self, oid: int) -> RestingOrder | None:
        order = self._orders.pop(oid, None)
        if order is None:
            return None
        q = self._levels[order.side][order.price]
        q.remove(order)
        self._level_qty[order.side][order.price] -= order.remaining
        if not q:
            self._drop_level(order.side, order.price)
        return order

    def front(self, side: Side) -> RestingOrder | None:
        """Oldest order at the best price of ``side``."""
        p = self.best(side)
        if p is None:
            return None
        return self._levels[side][p][0]

    def reduce_front(self, side: Side, qty: int) -> RestingOrder:
        """Fill ``qty`` from the front order of ``side``; pops it when exhausted."""
        p = self.best(side)
        assert p is not None
        q = self._levels[side][p]
        order = q[0]
        if qty <= 0 or qty > order.remaining:
            raise ValueError("invalid fill qty")
        order.remaining -= qty
        self._level_qty[side][p] -= qty
        if order.remaining == 0:
            q.popleft()
            del self._orders[order.oid]
            if not q:
                self._drop_level(side, p)
        return order

    def _drop_level(self, side: Side, price: int) -> None:
        del self._levels[side][price]
        del self._level_qty[side][price]
        self._prices[side].remove(price)

    # ------------------------------------------------------------------ integrity
    def check_integrity(self) -> None:
        """Raise AssertionError if any structural invariant is broken."""
        b, a = self.best_bid(), self.best_ask()
        assert b is None or a is None or b < a, f"crossed book {b} >= {a}"
        n = 0
        for side in (Side.BUY, Side.SELL):
            assert self._prices[side] == sorted(self._levels[side].keys())
            for p, q in self._levels[side].items():
                assert q, "empty level kept"
                total = 0
                for o in q:
                    assert o.price == p and o.side is side and o.remaining > 0
                    assert o.remaining <= o.qty
                    assert self._orders[o.oid] is o
                    total += o.remaining
                    n += 1
                assert total == self._level_qty[side][p], "level qty out of sync"
        assert n == len(self._orders)
