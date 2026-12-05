"""Command line entry point.

  python -m mm run    --config configs/default.yaml [configs/oos.yaml ...] --out out
  python -m mm single --config configs/default.yaml --scenario stress --strategy full --seed 0
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from mm.analytics.report import LABELS, write_report
from mm.config import load_config
from mm.runner import determinism_digest, resolve_workers, run_single, run_suite


def _apply_overrides(cfg: dict, args) -> dict:
    if getattr(args, "seeds", None):
        cfg["suite"]["seeds"]["count"] = int(args.seeds)
    if getattr(args, "horizon", None):
        cfg["run"]["horizon_s"] = float(args.horizon)
    if getattr(args, "scenarios", None):
        cfg["suite"]["scenarios"] = args.scenarios
    return cfg


def cmd_run(args) -> int:
    t_all = time.perf_counter()
    exit_code = 0
    for cfg_path in args.config:
        cfg = _apply_overrides(load_config(cfg_path), args)
        name = Path(cfg_path).stem
        out = Path(args.out) / name
        workers = resolve_workers(args.workers or cfg["run"].get("workers", "auto"))
        s = cfg["suite"]
        n = len(s["scenarios"]) * len(s["strategies"]) * int(s["seeds"]["count"])
        print(f"\n=== suite '{name}': {n} runs ({len(s['scenarios'])} scenarios x "
              f"{len(s['strategies'])} strategies x {s['seeds']['count']} seeds), "
              f"{cfg['run']['horizon_s']} s each, {workers} workers", flush=True)
        t0 = time.perf_counter()
        results = run_suite(cfg, workers=workers)
        wall = time.perf_counter() - t0
        digest = determinism_digest(results)
        meta = {"config": str(cfg_path), "horizon_s": cfg["run"]["horizon_s"],
                "seeds": f"{s['seeds']['start']}..{s['seeds']['start'] + s['seeds']['count'] - 1}",
                "wall_s": wall, "workers": workers}
        summary = write_report(results, out, digest, meta, charts=not args.no_charts)
        _print_summary(name, summary, digest, wall, out)
        if any(c["invariant_violations"] for c in summary["cells"].values()):
            print("!! invariant violations detected", file=sys.stderr)
            exit_code = 2
    print(f"\nTotal wall time: {time.perf_counter() - t_all:.1f} s")
    return exit_code


def _print_summary(name: str, summary: dict, digest: str, wall: float, out: Path) -> None:
    print(f"\n--- {name}: overall (mean over all scenarios & seeds) ---")
    print(f"{'strategy':22s} {'PnL':>8s} {'95% CI':>18s} {'Sharpe1h':>9s} {'MaxDD':>7s} "
          f"{'Adv@1s':>7s} {'Viol':>5s}")
    for st in summary["strategies"]:
        o = summary["overall"][st]
        ci = f"[{o['pnl_ci'][0]:.0f}, {o['pnl_ci'][1]:.0f}]"
        print(f"{LABELS[st]:22s} {o['pnl_mean']:8.0f} {ci:>18s} {o['sharpe_1h']:9.2f} "
              f"{o['max_drawdown']:7.0f} {o['adverse_1s']:+7.3f} {o['invariant_violations']:5d}")
    print("\n--- paired: full agent minus baseline, by scenario ---")
    for p in summary["paired"].values():
        print(f"{p['scenario']:18s} vs {p['baseline']:6s} dPnL {p['pnl_diff_mean']:+8.0f} "
              f"[{p['pnl_diff_ci'][0]:+.0f}, {p['pnl_diff_ci'][1]:+.0f}]  win {p['win_rate']:.0%}")
    pf = summary["perf"]
    print(f"\nDecision latency p50/p99/p99.9: {pf['decision_us_p50']:.1f}/"
          f"{pf['decision_us_p99']:.1f}/{pf['decision_us_p999']:.1f} us | "
          f"sim {pf['sim_events_per_s']:,.0f} events/s | wall {wall:.1f} s")
    print(f"Digest {digest[:16]} | report: {out / 'report.md'}")


def cmd_single(args) -> int:
    cfg = _apply_overrides(load_config(args.config), args)
    r = run_single(cfg, args.scenario, args.strategy, args.seed, strict=args.strict)
    print(json.dumps(r, indent=1, sort_keys=True, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mm", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run evaluation suite(s) and write reports")
    r.add_argument("--config", nargs="+", default=["configs/default.yaml"])
    r.add_argument("--out", default="out")
    r.add_argument("--workers", default=None)
    r.add_argument("--seeds", type=int, default=None, help="override seed count")
    r.add_argument("--horizon", type=float, default=None, help="override horizon (s)")
    r.add_argument("--scenarios", nargs="+", default=None)
    r.add_argument("--no-charts", action="store_true")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("single", help="run one simulation and print its metrics")
    s.add_argument("--config", default="configs/default.yaml")
    s.add_argument("--scenario", default="regime_switching")
    s.add_argument("--strategy", default="full", choices=["fixed", "as", "full"])
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--horizon", type=float, default=None)
    s.add_argument("--strict", action="store_true", help="raise on the first invariant breach")
    s.set_defaults(fn=cmd_single)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
