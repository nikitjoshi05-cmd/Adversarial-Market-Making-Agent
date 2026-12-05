"""Adversarial and edge-condition scenarios."""
import numpy as np
import pytest

from conftest import make_scenario
from mm.agent.market_maker import AgentConfig, MarketMaker
from mm.agent.risk import RiskMode
from mm.analytics.pnl import agent_fills
from mm.core.types import (
    BookSnapshot, CancelOrder, OrderAck, PlaceOrder, Side, Timer, TradePrint, US_PER_SEC,
)
from mm.runner import run_single
from mm.sim.scenario import AGENT, build_simulation


def snap(ts, bids, asks, trades=()):
    return BookSnapshot(ts, tuple(bids), tuple(asks), tuple(trades))


def ack_all(agent, acts, ts):
    for a in acts:
        if isinstance(a, PlaceOrder):
            agent.on_event(OrderAck(ts, a.cl_id))


# ----------------------------------------------------------------------------- kill switch
def test_kill_switch_fires_in_crash_and_never_adds_risk_afterwards():
    cfg = make_scenario("stress", horizon_s=120.0,
                        agent={"params": {"risk": {"max_drawdown_ticks": 60,
                                                   "max_loss_ticks": 10_000}}})
    sim, agent = build_simulation(cfg, seed=3, strategy="fixed", strict=True)
    sim.run()
    assert agent.risk.mode is RiskMode.REDUCE_ONLY and agent.risk.kill_ts is not None
    lat = cfg["agent"]["order_latency_us"]
    cutoff = agent.risk.kill_ts + 2 * lat        # orders sent before the kill may still fill
    pos = 0
    for f in agent_fills(sim, AGENT):
        new = pos + f.side * f.qty
        if f.ts > cutoff:
            assert abs(new) < abs(pos), "post-kill fill increased exposure"
            assert np.sign(new) * np.sign(pos) >= 0, "reduce-only flipped the position"
        pos = new
    # no resting agent orders remain on the book after the kill
    assert not [o for o in sim.exchange.book.orders() if o.owner == AGENT]


# ----------------------------------------------------------------------------- feed problems
def test_stale_feed_pulls_every_quote():
    mm = MarketMaker("mm", AgentConfig(mode="full"))
    mm.on_start(0)
    acts = mm.on_event(snap(0, [(100, 5)], [(103, 5)]))
    placed = [a for a in acts if isinstance(a, PlaceOrder)]
    assert {a.side for a in placed} == {Side.BUY, Side.SELL}
    ack_all(mm, acts, 1000)
    later = mm.on_event(Timer(3 * US_PER_SEC, "hb"))   # 3 s of silence > 2 s threshold
    cancels = {a.cl_id for a in later if isinstance(a, CancelOrder)}
    assert cancels == {a.cl_id for a in placed}
    assert not [a for a in later if isinstance(a, PlaceOrder)]


def test_one_sided_book_quotes_nothing_and_cancels():
    mm = MarketMaker("mm", AgentConfig(mode="full"))
    acts = mm.on_event(snap(0, [(100, 5)], [(103, 5)]))
    ack_all(mm, acts, 1000)
    acts = mm.on_event(snap(2000, [(100, 5)], []))     # asks vanished
    assert acts and all(isinstance(a, CancelOrder) for a in acts)


def test_agent_does_not_price_off_its_own_quotes():
    """If the only liquidity left is ours, the ex-own book is empty -> withdraw, don't anchor."""
    mm = MarketMaker("mm", AgentConfig(mode="as"))
    acts = mm.on_event(snap(0, [(100, 5)], [(104, 5)]))
    ack_all(mm, acts, 1000)
    mine = {(a.side, a.price): a.qty for a in acts if isinstance(a, PlaceOrder)}
    bids = [(p, q) for (s, p), q in mine.items() if s is Side.BUY]
    asks = [(p, q) for (s, p), q in mine.items() if s is Side.SELL]
    acts = mm.on_event(snap(5000, bids, asks))         # everyone else left
    assert all(isinstance(a, CancelOrder) for a in acts) and acts


def test_jump_burst_widens_quotes():
    mm = MarketMaker("mm", AgentConfig(mode="full"))
    ts = 0
    for _ in range(30):
        mm.on_event(snap(ts, [(100, 5)], [(102, 5)]))
        ts += 100_000
    calm = mm.desired_quotes()
    calm_width = calm[Side.SELL][0] - calm[Side.BUY][0]
    mm.on_event(snap(ts, [(130, 5)], [(132, 5)], [TradePrint(ts, 131, 20, Side.BUY)]))
    jumped = mm.desired_quotes()
    widths = [jumped[s][0] for s in (Side.BUY, Side.SELL) if jumped[s] is not None]
    # either a side was pulled entirely, or the spread is wider than in calm conditions
    assert len(widths) < 2 or widths[1] - widths[0] > calm_width


# ----------------------------------------------------------------------------- degenerate markets
def test_empty_market_no_counterparties():
    cfg = make_scenario("regime_switching", horizon_s=20.0)
    for role in cfg["population"]:
        cfg["population"][role]["count"] = 0
    sim, agent = build_simulation(cfg, seed=1, strategy="full", strict=True)
    sim.run()
    assert sim.exchange.accounts[AGENT].position == 0
    assert agent.oms.anomalies == []


def test_quiet_market_only_liquidity_provider():
    cfg = make_scenario("regime_switching", horizon_s=60.0)
    for role in cfg["population"]:
        if role != "lp":
            cfg["population"][role]["count"] = 0
    sim, agent = build_simulation(cfg, seed=2, strategy="full", strict=True)
    sim.run()
    assert abs(sim.exchange.accounts[AGENT].position) <= cfg["agent"]["params"]["risk"]["max_position"]
    assert not sim.monitors[0].violations


@pytest.mark.parametrize("scenario", ["spoofing", "jumpy", "toxic"])
def test_adversarial_scenarios_hold_invariants_for_full_agent(scenario):
    r = run_single(make_scenario(scenario, horizon_s=120.0), scenario, "full", seed=11,
                   strict=True)
    assert r["invariant_violations"] == 0 and r["oms_reconciled"]
    assert abs(r["attribution"]["residual"]) < 1e-6


# ----------------------------------------------------------------------------- economic edge
@pytest.mark.slow
def test_full_agent_beats_naive_maker_under_stress():
    """Paired on seeds (common random numbers): in the crash/toxic regime the toxicity-aware
    agent must lose materially less than the naive fixed-spread maker on every seed."""
    cfg = make_scenario("stress", horizon_s=200.0)
    diffs, dd = [], []
    for seed in (101, 102, 103):
        full = run_single(cfg, "stress", "full", seed)
        naive = run_single(cfg, "stress", "fixed", seed)
        diffs.append(full["pnl"] - naive["pnl"])
        dd.append(full["max_drawdown"] - naive["max_drawdown"])
    assert all(d > 0 for d in diffs), diffs
    assert np.mean(dd) < 0, dd
