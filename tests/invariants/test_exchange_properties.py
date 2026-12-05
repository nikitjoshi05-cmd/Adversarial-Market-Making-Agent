"""Property-based: arbitrary interleavings of orders/cancels from several owners can never
create cash or inventory, overfill an order, double-apply a fill, or leave the book crossed."""
from collections import defaultdict

from hypothesis import given, settings, strategies as st

from mm.core.types import CancelOrder, FillReport, PlaceOrder, Side, TimeInForce
from mm.exchange.exchange import Exchange

owners = st.sampled_from(["a", "b", "c"])
place = st.tuples(st.just("place"), owners, st.sampled_from([Side.BUY, Side.SELL]),
                  st.integers(95, 105), st.integers(1, 12),
                  st.sampled_from([TimeInForce.GTC, TimeInForce.IOC]), st.booleans())
cancel = st.tuples(st.just("cancel"), owners, st.integers(1, 60))


@settings(max_examples=300, deadline=None)
@given(ops=st.lists(st.one_of(place, place, cancel), min_size=1, max_size=120),
       maker_fee=st.integers(-100, 50), taker_fee=st.integers(0, 300))
def test_exchange_invariants_under_random_flow(ops, maker_fee, taker_fee):
    ex = Exchange(maker_fee, taker_fee)
    next_id = defaultdict(int)
    order_qty: dict[tuple[str, int], int] = {}
    filled: dict[tuple[str, int], int] = defaultdict(int)
    seen_fill_ids: dict[int, int] = defaultdict(int)
    for t, op in enumerate(ops):
        if op[0] == "place":
            _, owner, side, price, qty, tif, post = op
            next_id[owner] += 1
            cl = next_id[owner]
            order_qty[(owner, cl)] = qty
            reports = ex.submit(t, owner, PlaceOrder(cl, side, price, qty, tif, post))
        else:
            _, owner, cl = op
            reports = ex.cancel(t, owner, CancelOrder(cl))
        for owner, ev in reports:
            if isinstance(ev, FillReport):
                filled[(owner, ev.cl_id)] += ev.qty
                seen_fill_ids[ev.fill_id] += 1
                assert ev.leaves == order_qty[(owner, ev.cl_id)] - filled[(owner, ev.cl_id)]
        ex.check_conservation()                         # zero-sum + book integrity + index sync
    for key, q in filled.items():
        assert q <= order_qty[key], f"overfill on {key}"
    assert all(n == 2 for n in seen_fill_ids.values())  # exactly one maker + one taker report
    assert len(seen_fill_ids) == len(ex.executions)
