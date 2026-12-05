"""Order management system: lifecycle state machine, fill reconciliation and exposure.

States and legal transitions (anything else raises ``IllegalTransition``):

    PENDING_NEW ──ack──▶ LIVE ──fill(leaves=0)──▶ FILLED
        │  │               │ ╲
        │  └─cancel req─┐  │  cancel req
        │               ▼  ▼
        │          PENDING_CANCEL ──cancel ack──▶ CANCELLED
        │               │ ├──fill(leaves=0) / cancel-reject──▶ FILLED
        │               │ └──reject (cancel raced a rejected new order)──▶ REJECTED
        └──reject──▶ REJECTED          (LIVE ──unsolicited cancel (IOC/STP)──▶ CANCELLED)

Exposure counts every non-terminal order *including* PENDING_NEW (in flight to the venue) and
PENDING_CANCEL (may still fill until the venue confirms). This is what makes the inventory ceiling
hold under latency: we never assume a cancel succeeded before it is acknowledged.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from enum import Enum

from mm.core.types import (
    CASH_SCALE, CancelAck, CancelOrder, CancelReject, FillReport, OrderAck, OrderReject,
    PlaceOrder, Side, TimeInForce,
)


class OrderState(Enum):
    PENDING_NEW = "PENDING_NEW"
    LIVE = "LIVE"
    PENDING_CANCEL = "PENDING_CANCEL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


TERMINAL = {OrderState.FILLED, OrderState.CANCELLED, OrderState.REJECTED}
LEGAL: dict[OrderState, set[OrderState]] = {
    OrderState.PENDING_NEW: {OrderState.LIVE, OrderState.REJECTED, OrderState.PENDING_CANCEL,
                             OrderState.FILLED, OrderState.CANCELLED},
    OrderState.LIVE: {OrderState.PENDING_CANCEL, OrderState.FILLED, OrderState.CANCELLED},
    # REJECTED: the cancel raced an order the venue then rejected (e.g. post-only would cross)
    OrderState.PENDING_CANCEL: {OrderState.CANCELLED, OrderState.FILLED, OrderState.REJECTED},
    OrderState.FILLED: set(),
    OrderState.CANCELLED: set(),
    OrderState.REJECTED: set(),
}


class IllegalTransition(RuntimeError):
    pass


class OverfillError(RuntimeError):
    pass


@dataclass
class ManagedOrder:
    cl_id: int
    side: Side
    price: int
    qty: int
    tif: TimeInForce
    sent_ts: int
    filled: int = 0
    state: OrderState = OrderState.PENDING_NEW

    @property
    def open_qty(self) -> int:
        return 0 if self.state in TERMINAL else self.qty - self.filled

    @property
    def working(self) -> bool:
        """Counts as a resting quote we may keep (not being cancelled)."""
        return self.state in (OrderState.PENDING_NEW, OrderState.LIVE)


class OrderManager:
    CLOSED_MEMORY = 4096

    def __init__(self) -> None:
        self._next = 0
        self.orders: dict[int, ManagedOrder] = {}
        self.closed: OrderedDict[int, ManagedOrder] = OrderedDict()
        self.position = 0
        self.cash = 0                    # milli-ticks, includes fees
        self.fees = 0
        self.seen_fills: set[int] = set()
        self.anomalies: list[str] = []
        self.transitions = 0

    # ------------------------------------------------------------------ outbound
    def new_order(self, ts: int, side: Side, price: int, qty: int,
                  tif: TimeInForce = TimeInForce.GTC, post_only: bool = True) -> PlaceOrder:
        self._next += 1
        o = ManagedOrder(self._next, side, int(price), int(qty), tif, ts)
        self.orders[o.cl_id] = o
        return PlaceOrder(o.cl_id, side, o.price, o.qty, tif, post_only)

    def cancel(self, cl_id: int) -> CancelOrder | None:
        o = self.orders.get(cl_id)
        if o is None or not o.working:
            return None
        self._move(o, OrderState.PENDING_CANCEL)
        return CancelOrder(cl_id)

    # ------------------------------------------------------------------ inbound
    def on_event(self, ev) -> FillReport | None:
        """Apply a venue report. Returns the FillReport if it was a new (non-duplicate) fill."""
        if isinstance(ev, FillReport) and ev.fill_id in self.seen_fills:
            self.anomalies.append(f"duplicate fill {ev.fill_id}")
            return None
        cl_id = getattr(ev, "cl_id", -1)
        o = self.orders.get(cl_id)
        if o is None:
            done = self.closed.get(cl_id)
            if done is None:
                self.anomalies.append(f"report for unknown order {ev!r}")
            elif isinstance(ev, FillReport):
                raise IllegalTransition(f"fill on terminal order {cl_id} ({done.state.value})")
            # late ack / cancel-ack / cancel-reject for a completed order: benign race, ignore
            return None
        if isinstance(ev, OrderAck):
            if o.state is OrderState.PENDING_NEW:
                self._move(o, OrderState.LIVE)
        elif isinstance(ev, OrderReject):
            self._move(o, OrderState.REJECTED)
        elif isinstance(ev, CancelAck):
            if o.state not in TERMINAL:
                self._move(o, OrderState.CANCELLED)
        elif isinstance(ev, CancelReject):
            # venue no longer knows the order: it must have completed; fills precede this report
            if o.state is OrderState.PENDING_CANCEL:
                if o.filled == o.qty:
                    self._move(o, OrderState.FILLED)
                else:
                    self.anomalies.append(f"cancel reject with open qty on {o.cl_id}")
                    self._move(o, OrderState.CANCELLED)
        elif isinstance(ev, FillReport):
            return self._on_fill(o, ev)
        return None

    def _on_fill(self, o: ManagedOrder, f: FillReport) -> FillReport | None:
        if o.state in TERMINAL:
            raise IllegalTransition(f"fill on terminal order {o.cl_id} ({o.state})")
        if o.filled + f.qty > o.qty:
            raise OverfillError(f"order {o.cl_id}: {o.filled}+{f.qty} > {o.qty}")
        self.seen_fills.add(f.fill_id)
        o.filled += f.qty
        self.position += int(f.side) * f.qty
        self.cash += -int(f.side) * f.price * f.qty * CASH_SCALE - f.fee
        self.fees += f.fee
        if o.filled == o.qty:
            self._move(o, OrderState.FILLED)
        return f

    def _move(self, o: ManagedOrder, new: OrderState) -> None:
        if new not in LEGAL[o.state]:
            raise IllegalTransition(f"order {o.cl_id}: {o.state.value} -> {new.value}")
        o.state = new
        self.transitions += 1
        if new in TERMINAL:
            # move out of the working set; remember it briefly so late reports are recognised
            self.orders.pop(o.cl_id, None)
            self.closed[o.cl_id] = o
            if len(self.closed) > self.CLOSED_MEMORY:
                self.closed.popitem(last=False)

    # ------------------------------------------------------------------ views
    def open_qty(self, side: Side) -> int:
        return sum(o.open_qty for o in self.orders.values() if o.side is side)

    def working(self, side: Side) -> list[ManagedOrder]:
        return [o for o in self.orders.values() if o.side is side and o.working]

    def resting_by_price(self) -> dict[tuple[Side, int], int]:
        out: dict[tuple[Side, int], int] = {}
        for o in self.orders.values():
            if o.state in (OrderState.LIVE, OrderState.PENDING_CANCEL) and o.tif is TimeInForce.GTC:
                key = (o.side, o.price)
                out[key] = out.get(key, 0) + o.qty - o.filled
        return out

    def worst_case_position(self) -> tuple[int, int]:
        """Position if every open buy (resp. sell) order filled."""
        return self.position + self.open_qty(Side.BUY), self.position - self.open_qty(Side.SELL)
