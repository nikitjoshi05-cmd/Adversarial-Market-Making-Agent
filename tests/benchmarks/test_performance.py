"""Latency / throughput benchmarks with deliberately loose bounds (CI machines vary).
Run with ``-s`` to see the measured numbers."""
import time

import numpy as np

from conftest import make_scenario
from mm.core.types import PlaceOrder, Side, TimeInForce
from mm.exchange.exchange import Exchange
from mm.sim.scenario import build_simulation


def test_agent_decision_latency():
    sim, agent = build_simulation(make_scenario("stress", horizon_s=120.0), 0, "full")
    sim.run()
    lat = np.array(agent.latencies_ns) / 1000.0
    p50, p99, p999 = np.percentile(lat, [50, 99, 99.9])
    print(f"\nagent decision latency over {len(lat)} events: "
          f"p50={p50:.1f}us p99={p99:.1f}us p99.9={p999:.1f}us")
    assert p50 < 250 and p99 < 2_500


def test_matching_engine_throughput():
    rng = np.random.default_rng(0)
    n = 50_000
    sides = rng.integers(0, 2, n)
    prices = rng.integers(95, 106, n)
    qtys = rng.integers(1, 10, n)
    iocs = rng.random(n) < 0.3
    ex = Exchange(-50, 150)
    t0 = time.perf_counter()
    for i in range(n):
        ex.submit(i, f"p{i % 7}", PlaceOrder(i, Side.BUY if sides[i] else Side.SELL,
                                             int(prices[i]), int(qtys[i]),
                                             TimeInForce.IOC if iocs[i] else TimeInForce.GTC))
    dt = time.perf_counter() - t0
    print(f"\nmatching engine: {n / dt:,.0f} orders/s, {len(ex.executions):,} executions, "
          f"{len(ex.book)} resting")
    ex.check_conservation()
    assert n / dt > 10_000
