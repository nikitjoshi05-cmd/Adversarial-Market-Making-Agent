"""Property-based end-to-end invariants: any seed, any scenario, any strategy, any limits.

The InvariantMonitor runs in strict mode (raises on the first breach) after *every* venue
message, checking ground truth from the exchange, not from the agent's own bookkeeping.
"""
import pytest
from hypothesis import given, settings, strategies as st

from conftest import make_scenario, max_in_window
from mm.analytics.pnl import MidSeries, agent_fills, attribute
from mm.core.types import US_PER_SEC
from mm.sim.scenario import AGENT, build_simulation

SCENARIOS = ["regime_switching", "toxic", "jumpy", "spoofing", "stress"]


@settings(max_examples=15, deadline=None)
@given(seed=st.integers(0, 2**31 - 1), scenario=st.sampled_from(SCENARIOS),
       strategy=st.sampled_from(["fixed", "as", "full"]),
       max_position=st.integers(3, 60), quote_size=st.integers(1, 8),
       max_msgs=st.integers(5, 60))
def test_end_to_end_invariants(seed, scenario, strategy, max_position, quote_size, max_msgs):
    cfg = make_scenario(scenario, horizon_s=30.0,
                        agent={"params": {"quote_size": quote_size,
                                          "risk": {"max_position": max_position,
                                                   "max_msgs_per_sec": max_msgs}}})
    sim, agent = build_simulation(cfg, seed, strategy, strict=True)
    sim.run()
    acc = sim.exchange.accounts[AGENT]
    mon = sim.monitors[0]

    # 1. exposure ceiling (worst case: every resting order fills) never exceeded
    assert mon.max_abs_worst_case <= max_position
    assert abs(acc.position) <= max_position
    # 2. agent ledger reconciles exactly with the venue: no lost or double-counted fills
    assert agent.oms.position == acc.position
    assert agent.oms.cash == acc.cash
    assert not agent.oms.anomalies
    # 3. zero-sum clearing across all participants
    sim.exchange.check_conservation()
    # 4. PnL attribution identity holds to floating-point precision
    mids = MidSeries(sim)
    attr = attribute(agent_fills(sim, AGENT), mids.mid[-1])
    assert abs(attr.residual) < 1e-6 * max(1.0, abs(attr.total))
    assert attr.total == pytest.approx(acc.cash / 1000 + acc.position * mids.mid[-1])
    # 5. every quote is on the integer tick grid and never self-crossed
    for _, bid, ask in agent.quote_log:
        assert bid is None or isinstance(bid, int)
        assert ask is None or isinstance(ask, int)
        if bid is not None and ask is not None:
            assert bid < ask
    # 6. message-rate limit never exceeded in ANY rolling 1-second window
    assert max_in_window(agent.risk.sent_log, US_PER_SEC) <= max_msgs
