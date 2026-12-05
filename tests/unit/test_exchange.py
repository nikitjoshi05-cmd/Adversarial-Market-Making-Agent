from mm.core.types import (
    CASH_SCALE, CancelAck, CancelOrder, CancelReject, FillReport, OrderAck, OrderReject,
    PlaceOrder, RejectReason, Side, TimeInForce,
)
from mm.exchange.exchange import Exchange
from mm.exchange.order_book import OrderBook
from mm.core.types import RestingOrder


def evs(reports, owner=None, kind=None):
    return [e for o, e in reports if (owner is None or o == owner) and (kind is None or isinstance(e, kind))]


def test_book_price_time_priority_and_depth():
    b = OrderBook()
    b.add(RestingOrder(1, "a", 1, Side.SELL, 101, 5, 5, 0))
    b.add(RestingOrder(2, "b", 1, Side.SELL, 101, 3, 3, 1))
    b.add(RestingOrder(3, "c", 1, Side.SELL, 100, 2, 2, 2))
    b.add(RestingOrder(4, "c", 2, Side.BUY, 98, 4, 4, 3))
    assert b.best_ask() == 100 and b.best_bid() == 98
    assert b.depth(Side.SELL, 5) == ((100, 2), (101, 8))
    b.reduce_front(Side.SELL, 2)               # exhausts level 100
    assert b.best_ask() == 101
    assert b.front(Side.SELL).oid == 1         # time priority within the level
    b.remove(1)
    assert b.depth(Side.SELL, 1) == ((101, 3),)
    b.check_integrity()


def test_match_at_maker_price_with_fees_and_conservation():
    ex = Exchange(maker_fee=-50, taker_fee=150)
    ex.submit(0, "maker", PlaceOrder(1, Side.SELL, 101, 5))
    rep = ex.submit(1, "taker", PlaceOrder(1, Side.BUY, 103, 3, TimeInForce.IOC))
    fills = evs(rep, kind=FillReport)
    assert [(f.price, f.qty) for f in fills] == [(101, 3), (101, 3)]   # maker price, not 103
    mk = evs(rep, "maker", FillReport)[0]
    assert mk.is_maker and mk.leaves == 2 and mk.fee == -150
    assert ex.accounts["taker"].position == 3
    assert ex.accounts["taker"].cash == -(101 * 3 * CASH_SCALE + 450)
    assert ex.accounts["maker"].cash == 101 * 3 * CASH_SCALE + 150      # rebate credited
    assert ex.fee_revenue == 300
    ex.check_conservation()


def test_partial_fill_across_levels_and_queue_order():
    ex = Exchange()
    ex.submit(0, "a", PlaceOrder(1, Side.SELL, 101, 2))
    ex.submit(1, "b", PlaceOrder(1, Side.SELL, 101, 2))
    ex.submit(2, "c", PlaceOrder(1, Side.SELL, 102, 5))
    rep = ex.submit(3, "t", PlaceOrder(1, Side.BUY, 102, 6))
    makers = [(o, e.qty, e.price) for o, e in rep if isinstance(e, FillReport) and e.is_maker]
    assert makers == [("a", 2, 101), ("b", 2, 101), ("c", 2, 102)]
    assert ex.book.best_ask() == 102 and ex.book.depth(Side.SELL, 1) == ((102, 3),)
    ex.check_conservation()


def test_gtc_remainder_rests_and_ioc_remainder_cancels():
    ex = Exchange()
    ex.submit(0, "a", PlaceOrder(1, Side.SELL, 101, 2))
    rep = ex.submit(1, "t", PlaceOrder(1, Side.BUY, 101, 5))
    assert ex.book.best_bid() == 101 and ex.book.depth(Side.BUY, 1) == ((101, 3),)
    assert not evs(rep, kind=CancelAck)
    ex.submit(2, "a", PlaceOrder(2, Side.SELL, 99, 1))   # fills against resting bid
    rep = ex.submit(3, "u", PlaceOrder(1, Side.SELL, 100, 9, TimeInForce.IOC))
    ca = evs(rep, "u", CancelAck)
    assert len(ca) == 1 and ca[0].remaining == 7
    ex.check_conservation()


def test_post_only_rejects_instead_of_crossing():
    ex = Exchange()
    ex.submit(0, "a", PlaceOrder(1, Side.SELL, 101, 2))
    rep = ex.submit(1, "b", PlaceOrder(1, Side.BUY, 101, 1, post_only=True))
    assert evs(rep, kind=OrderReject)[0].reason is RejectReason.POST_ONLY_WOULD_CROSS
    assert ex.book.best_bid() is None
    ok = ex.submit(2, "b", PlaceOrder(2, Side.BUY, 100, 1, post_only=True))
    assert evs(ok, kind=OrderAck)


def test_self_trade_prevention_cancels_incoming():
    ex = Exchange()
    ex.submit(0, "a", PlaceOrder(1, Side.SELL, 101, 2))
    rep = ex.submit(1, "a", PlaceOrder(2, Side.BUY, 101, 1))
    assert not evs(rep, kind=FillReport)
    assert evs(rep, "a", CancelAck)[0].remaining == 1
    assert ex.book.depth(Side.SELL, 1) == ((101, 2),)    # resting order untouched
    assert not ex.executions


def test_cancel_paths_and_invalid_orders():
    ex = Exchange()
    ex.submit(0, "a", PlaceOrder(1, Side.BUY, 100, 2))
    assert evs(ex.cancel(1, "a", CancelOrder(1)), kind=CancelAck)[0].remaining == 2
    assert evs(ex.cancel(2, "a", CancelOrder(1)), kind=CancelReject)       # already gone
    assert evs(ex.cancel(3, "zz", CancelOrder(99)), kind=CancelReject)
    assert evs(ex.submit(4, "a", PlaceOrder(5, Side.BUY, 100, 0)), kind=OrderReject)
    assert evs(ex.submit(5, "a", PlaceOrder(6, Side.BUY, 0, 1)), kind=OrderReject)
    ex.submit(6, "a", PlaceOrder(7, Side.BUY, 100, 1))
    dup = ex.submit(7, "a", PlaceOrder(7, Side.BUY, 99, 1))                # duplicate live id
    assert evs(dup, kind=OrderReject)[0].reason is RejectReason.INVALID
    ex.check_conservation()
