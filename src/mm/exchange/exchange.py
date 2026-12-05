"""Matching engine + clearing for a single instrument.

The exchange is a pure state machine: ``submit``/``cancel`` take an already-arrived message and
return the private reports to route back (the simulator adds latency). It never consults wall-clock
time or randomness, so given the same message sequence it is fully deterministic.

Policies:
  * price-time priority; trades print at the resting (maker) price
  * post-only orders that would cross are rejected (never silently repriced)
  * IOC remainder is cancelled after matching
  * self-trade prevention = "cancel newest": matching stops at the first resting order of the same
    owner and the incoming remainder is cancelled; the resting order keeps its queue position
  * fees are integer milli-ticks per lot (maker fee may be negative = rebate)
"""
from __future__ import annotations

from collections import defaultdict

from mm.core.types import (
    CASH_SCALE, Account, CancelAck, CancelOrder, CancelReject, Execution, FillReport, OrderAck,
    OrderReject, PlaceOrder, RejectReason, RestingOrder, Side, TimeInForce, TradePrint,
)
from mm.exchange.order_book import OrderBook

Report = tuple[str, object]          # (owner, private event)


class Exchange:
    def __init__(self, maker_fee: int = 0, taker_fee: int = 0) -> None:
        self.book = OrderBook()
        self.maker_fee = int(maker_fee)
        self.taker_fee = int(taker_fee)
        self.accounts: dict[str, Account] = defaultdict(Account)
        self.fee_revenue = 0                       # milli-ticks collected by the venue
        self.executions: list[Execution] = []
        self._live: dict[tuple[str, int], int] = {}  # (owner, cl_id) -> oid
        self._next_oid = 1
        self._next_fill = 1
        self._pending_prints: list[TradePrint] = []
        self.msg_count = 0

    # ------------------------------------------------------------------ public API
    def submit(self, ts: int, owner: str, msg: PlaceOrder) -> list[Report]:
        self.msg_count += 1
        self.accounts[owner]  # materialise the account
        if msg.qty <= 0 or msg.price <= 0 or (owner, msg.cl_id) in self._live:
            return [(owner, OrderReject(ts, msg.cl_id, RejectReason.INVALID))]
        if msg.post_only and self.book.would_cross(msg.side, msg.price):
            return [(owner, OrderReject(ts, msg.cl_id, RejectReason.POST_ONLY_WOULD_CROSS))]

        reports: list[Report] = [(owner, OrderAck(ts, msg.cl_id))]
        remaining = msg.qty
        stp_triggered = False
        opp = msg.side.opposite
        while remaining > 0:
            maker = self.book.front(opp)
            if maker is None:
                break
            if msg.side is Side.BUY and maker.price > msg.price:
                break
            if msg.side is Side.SELL and maker.price < msg.price:
                break
            if maker.owner == owner:
                stp_triggered = True
                break
            qty = min(remaining, maker.remaining)
            remaining -= qty
            self.book.reduce_front(opp, qty)
            reports.extend(self._clear(ts, maker, owner, msg, qty, remaining))

        if remaining > 0 and (msg.tif is TimeInForce.IOC or stp_triggered):
            reports.append((owner, CancelAck(ts, msg.cl_id, remaining)))
        elif remaining > 0:
            oid = self._next_oid
            self._next_oid += 1
            self.book.add(RestingOrder(oid, owner, msg.cl_id, msg.side, msg.price, msg.qty,
                                       remaining, ts))
            self._live[(owner, msg.cl_id)] = oid
        return reports

    def cancel(self, ts: int, owner: str, msg: CancelOrder) -> list[Report]:
        self.msg_count += 1
        oid = self._live.pop((owner, msg.cl_id), None)
        if oid is None:
            return [(owner, CancelReject(ts, msg.cl_id, RejectReason.UNKNOWN_ORDER))]
        order = self.book.remove(oid)
        assert order is not None
        return [(owner, CancelAck(ts, msg.cl_id, order.remaining))]

    def drain_prints(self) -> tuple[TradePrint, ...]:
        prints = tuple(self._pending_prints)
        self._pending_prints.clear()
        return prints

    # ------------------------------------------------------------------ clearing
    def _clear(self, ts: int, maker: RestingOrder, taker: str, msg: PlaceOrder, qty: int,
               taker_leaves: int) -> list[Report]:
        price = maker.price
        notional = price * qty * CASH_SCALE
        m_fee = self.maker_fee * qty
        t_fee = self.taker_fee * qty
        fid = self._next_fill
        self._next_fill += 1

        buyer, seller = (taker, maker.owner) if msg.side is Side.BUY else (maker.owner, taker)
        b_fee, s_fee = (t_fee, m_fee) if msg.side is Side.BUY else (m_fee, t_fee)
        ba, sa = self.accounts[buyer], self.accounts[seller]
        ba.cash -= notional + b_fee
        ba.position += qty
        ba.fees += b_fee
        sa.cash += notional - s_fee
        sa.position -= qty
        sa.fees += s_fee
        for acc in (ba, sa):
            acc.volume += qty
            acc.fills += 1
        self.fee_revenue += m_fee + t_fee

        if maker.remaining == 0:
            self._live.pop((maker.owner, maker.cl_id), None)
        self.executions.append(Execution(fid, ts, price, qty, msg.side, maker.owner, taker,
                                         maker.cl_id, msg.cl_id, m_fee, t_fee))
        self._pending_prints.append(TradePrint(ts, price, qty, msg.side))
        return [
            (maker.owner, FillReport(ts, fid, maker.cl_id, maker.side, price, qty,
                                     maker.remaining, True, m_fee)),
            (taker, FillReport(ts, fid, msg.cl_id, msg.side, price, qty, taker_leaves, False,
                               t_fee)),
        ]

    # ------------------------------------------------------------------ invariants
    def check_conservation(self) -> None:
        """Zero-sum clearing: cash and inventory are only ever transferred, never created."""
        total_cash = sum(a.cash for a in self.accounts.values())
        total_pos = sum(a.position for a in self.accounts.values())
        assert total_cash + self.fee_revenue == 0, "cash not conserved"
        assert total_pos == 0, "inventory not conserved"
        self.book.check_integrity()
        assert len(self._live) == len(self.book), "live-order index out of sync"
