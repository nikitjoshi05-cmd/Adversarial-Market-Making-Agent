import pytest

from mm.agent.order_manager import IllegalTransition, OrderManager, OrderState, OverfillError
from mm.core.types import (
    CASH_SCALE, CancelAck, CancelReject, FillReport, OrderAck, OrderReject, RejectReason, Side,
)


def fill(fid, cl, side, price, qty, leaves, fee=0):
    return FillReport(0, fid, cl, side, price, qty, leaves, True, fee)


def test_lifecycle_and_ledger():
    oms = OrderManager()
    m = oms.new_order(0, Side.BUY, 100, 5)
    assert oms.open_qty(Side.BUY) == 5                    # in-flight counts toward exposure
    oms.on_event(OrderAck(1, m.cl_id))
    oms.on_event(fill(1, m.cl_id, Side.BUY, 100, 2, 3, fee=-20))
    assert oms.position == 2 and oms.open_qty(Side.BUY) == 3
    assert oms.cash == -(100 * 2 * CASH_SCALE) + 20
    oms.on_event(fill(2, m.cl_id, Side.BUY, 100, 3, 0))
    assert m.cl_id not in oms.orders and oms.closed[m.cl_id].state is OrderState.FILLED
    assert oms.open_qty(Side.BUY) == 0 and oms.position == 5


def test_duplicate_fill_is_ignored_and_overfill_raises():
    oms = OrderManager()
    m = oms.new_order(0, Side.SELL, 101, 3)
    oms.on_event(OrderAck(1, m.cl_id))
    assert oms.on_event(fill(7, m.cl_id, Side.SELL, 101, 1, 2)) is not None
    assert oms.on_event(fill(7, m.cl_id, Side.SELL, 101, 1, 2)) is None    # replayed
    assert oms.position == -1 and oms.anomalies
    with pytest.raises(OverfillError):
        oms.on_event(fill(8, m.cl_id, Side.SELL, 101, 5, 0))


def test_cancel_races():
    oms = OrderManager()
    # cancel before ack, then the venue rejects the original order (post-only would cross)
    a = oms.new_order(0, Side.BUY, 100, 1)
    oms.cancel(a.cl_id)
    oms.on_event(OrderReject(1, a.cl_id, RejectReason.POST_ONLY_WOULD_CROSS))
    assert oms.closed[a.cl_id].state is OrderState.REJECTED
    oms.on_event(CancelReject(2, a.cl_id, RejectReason.UNKNOWN_ORDER))       # late: benign
    # fill wins the race against our cancel
    b = oms.new_order(0, Side.SELL, 101, 2)
    oms.on_event(OrderAck(1, b.cl_id))
    oms.cancel(b.cl_id)
    assert oms.open_qty(Side.SELL) == 2                    # pending cancel still counts
    oms.on_event(fill(3, b.cl_id, Side.SELL, 101, 2, 0))
    oms.on_event(CancelReject(4, b.cl_id, RejectReason.UNKNOWN_ORDER))
    assert oms.closed[b.cl_id].state is OrderState.FILLED
    # normal cancel
    c = oms.new_order(0, Side.BUY, 99, 1)
    oms.on_event(OrderAck(1, c.cl_id))
    oms.cancel(c.cl_id)
    oms.on_event(CancelAck(2, c.cl_id, 1))
    assert oms.closed[c.cl_id].state is OrderState.CANCELLED
    assert not oms.anomalies


def test_illegal_transitions_raise():
    oms = OrderManager()
    a = oms.new_order(0, Side.BUY, 100, 1)
    oms.on_event(OrderAck(1, a.cl_id))
    oms.on_event(fill(1, a.cl_id, Side.BUY, 100, 1, 0))
    with pytest.raises(IllegalTransition):                 # fill on a FILLED order
        oms.on_event(fill(2, a.cl_id, Side.BUY, 100, 1, 0))
    assert oms.cancel(a.cl_id) is None                     # cannot cancel a terminal order


def test_unknown_report_is_flagged_not_crashing():
    oms = OrderManager()
    oms.on_event(OrderAck(0, 12345))
    assert oms.anomalies
