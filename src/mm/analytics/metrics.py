"""Per-run metrics record (one JSON-serialisable dict per (scenario, strategy, seed))."""
from __future__ import annotations

import math

import numpy as np

from mm.agent.market_maker import MarketMaker
from mm.analytics.pnl import MidSeries, agent_fills, attribute, markouts, pnl_path
from mm.sim.engine import Simulation
from mm.sim.scenario import InvariantMonitor

MARKOUT_HORIZONS_S = [0.1, 0.5, 1.0, 5.0, 10.0, 30.0]
ADVERSARIES = ("informed", "sniper", "spoofer", "momentum")
SHARPE_BUCKET_S = 10          # PnL increments are measured over 10 s buckets...
SHARPE_SCALE = math.sqrt(360)  # ...and scaled to a 1-hour horizon (360 buckets)


def compute_run_metrics(sim: Simulation, agent: MarketMaker, wall_s: float,
                        keep_path: bool = False) -> dict:
    name = agent.name
    acc = sim.exchange.accounts[name]
    mids = MidSeries(sim)
    fills = agent_fills(sim, name)
    final_mid = mids.mid[-1] if mids.mid else float(sim.process.value)
    final_v = float(sim.process.value)

    attr = attribute(fills, final_mid)
    ts, pnl, inv = pnl_path(fills, mids)
    step = max(1, int(SHARPE_BUCKET_S * 1_000_000 / sim.sample_dt))
    buckets = pnl[::step]
    incr = np.diff(buckets) if len(buckets) > 1 else np.zeros(1)
    sd = float(incr.std(ddof=1)) if len(incr) > 1 else 0.0
    sharpe = float(incr.mean() / sd * SHARPE_SCALE) if sd > 1e-12 else 0.0
    peak = np.maximum.accumulate(pnl) if len(pnl) else np.zeros(1)
    max_dd = float((peak - pnl).max()) if len(pnl) else 0.0

    vol = sum(f.qty for f in fills)
    adv_vol = sum(f.qty for f in fills if f.counterparty.startswith(ADVERSARIES))
    maker_vol = sum(f.qty for f in fills if f.is_maker)
    lat = np.array(agent.latencies_ns, dtype=np.float64) / 1_000.0 if agent.latencies_ns else np.zeros(1)
    monitor = next((m for m in sim.monitors if isinstance(m, InvariantMonitor)), None)

    out = {
        "pnl": float(acc.cash / 1000 + acc.position * final_mid),
        "pnl_vs_fundamental": float(acc.cash / 1000 + acc.position * final_v),
        "attribution": {
            "spread_capture": attr.spread_capture, "fees": attr.fees,
            "inventory": attr.inventory, "residual": attr.residual,
        },
        "sharpe_1h": sharpe,
        "max_drawdown": max_dd,
        "volume": int(vol),
        "fills": len(fills),
        "maker_share": maker_vol / vol if vol else 0.0,
        "adversary_volume_share": adv_vol / vol if vol else 0.0,
        "final_position": int(acc.position),
        "mean_abs_inventory": float(np.abs(inv).mean()) if len(inv) else 0.0,
        "max_abs_inventory": float(np.abs(inv).max()) if len(inv) else 0.0,
        "markouts": markouts(fills, mids, MARKOUT_HORIZONS_S),
        "kill_switch": agent.risk.kill_reason,
        "risk_blocks": dict(agent.risk.blocked),
        "invariant_violations": len(monitor.violations) if monitor else None,
        "max_worst_case_exposure": monitor.max_abs_worst_case if monitor else None,
        "oms_reconciled": bool(agent.oms.position == acc.position and agent.oms.cash == acc.cash),
        "oms_anomalies": len(agent.oms.anomalies),
        "messages": int(sim.stats.messages),
        "learned": {"A": agent.intensity.A, "k": agent.intensity.k,
                    "sigma": agent.features.sigma, "fv_beta": [float(b) for b in agent.fv.rls.beta]},
        # non-deterministic (wall-clock) fields are grouped so they can be excluded from hashes
        "perf": {
            "wall_s": wall_s,
            "events": int(sim.stats.events),
            "events_per_s": sim.stats.events / wall_s if wall_s > 0 else 0.0,
            "decision_us_p50": float(np.percentile(lat, 50)),
            "decision_us_p99": float(np.percentile(lat, 99)),
            "decision_us_p999": float(np.percentile(lat, 99.9)),
            "decisions": len(agent.latencies_ns),
        },
    }
    if keep_path:
        sec = max(1, int(1_000_000 / sim.sample_dt))
        out["path"] = {"t_s": (ts[::sec] / 1e6).tolist(), "pnl": pnl[::sec].tolist(),
                       "inventory": inv[::sec].tolist()}
    return out
