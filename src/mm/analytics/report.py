"""Suite aggregation, statistics and the human-readable report (Markdown + JSON + PNG charts).

Statistics: for every (scenario, strategy) cell we report the mean across seeds with a 95%
percentile-bootstrap CI (fixed bootstrap seed -> reproducible). Strategy comparisons are *paired*
on seed (common random numbers in the background population), reported as mean difference with a
bootstrap CI and a win rate.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

STRATEGIES = ("fixed", "as", "full")
LABELS = {"fixed": "Fixed spread", "as": "Avellaneda-Stoikov", "full": "Full agent"}
# categorical slots 1-3 of the validated reference palette, fixed order (never cycled)
COLORS = {"fixed": "#257de0", "as": "#f47230", "full": "#00b894"}
INK, INK2, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
BOOT_SEED = 20261205
N_BOOT = 2000


def bootstrap_ci(x, n_boot: int = N_BOOT, seed: int = BOOT_SEED) -> tuple[float, float, float]:
    x = np.asarray(x, dtype=float)
    if len(x) == 0:
        return float("nan"), float("nan"), float("nan")
    if len(x) == 1:
        return float(x[0]), float(x[0]), float(x[0])
    rng = np.random.default_rng(seed)
    means = x[rng.integers(0, len(x), size=(n_boot, len(x)))].mean(axis=1)
    return float(x.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def summarise(results: list[dict]) -> dict:
    cells: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in results:
        cells[(r["scenario"], r["strategy"])].append(r)
    scenarios = sorted({r["scenario"] for r in results}, key=_scenario_order(results))
    strategies = [s for s in STRATEGIES if any(r["strategy"] == s for r in results)]

    table = {}
    for (sc, st), rs in cells.items():
        pnl = [r["pnl"] for r in rs]
        m, lo, hi = bootstrap_ci(pnl)
        table[f"{sc}/{st}"] = {
            "scenario": sc, "strategy": st, "n": len(rs),
            "pnl_mean": m, "pnl_ci": [lo, hi],
            "sharpe_1h": float(np.mean([r["sharpe_1h"] for r in rs])),
            "max_drawdown": float(np.mean([r["max_drawdown"] for r in rs])),
            "adverse_1s": float(np.mean([r["markouts"]["1s"]["adverse"] for r in rs])),
            "edge_5s": float(np.mean([r["markouts"]["5s"]["edge"] for r in rs])),
            "spread_capture": float(np.mean([r["attribution"]["spread_capture"] for r in rs])),
            "inventory_pnl": float(np.mean([r["attribution"]["inventory"] for r in rs])),
            "volume": float(np.mean([r["volume"] for r in rs])),
            "adversary_share": float(np.mean([r["adversary_volume_share"] for r in rs])),
            "mean_abs_inventory": float(np.mean([r["mean_abs_inventory"] for r in rs])),
            "kill_switch_runs": sum(1 for r in rs if r["kill_switch"]),
            "invariant_violations": sum(int(r["invariant_violations"] or 0) for r in rs),
            "oms_reconciled": all(r["oms_reconciled"] for r in rs),
        }

    paired = {}
    for sc in scenarios:
        full = {r["seed"]: r for r in cells.get((sc, "full"), [])}
        for base in ("fixed", "as"):
            other = {r["seed"]: r for r in cells.get((sc, base), [])}
            seeds = sorted(set(full) & set(other))
            if not seeds:
                continue
            d_pnl = [full[s]["pnl"] - other[s]["pnl"] for s in seeds]
            d_dd = [full[s]["max_drawdown"] - other[s]["max_drawdown"] for s in seeds]
            m, lo, hi = bootstrap_ci(d_pnl)
            paired[f"{sc}/full-{base}"] = {
                "scenario": sc, "baseline": base, "n": len(seeds),
                "pnl_diff_mean": m, "pnl_diff_ci": [lo, hi],
                "win_rate": float(np.mean([d > 0 for d in d_pnl])),
                "drawdown_diff_mean": float(np.mean(d_dd)),
            }

    all_runs = {}
    for st in strategies:
        rs = [r for r in results if r["strategy"] == st]
        m, lo, hi = bootstrap_ci([r["pnl"] for r in rs])
        all_runs[st] = {
            "n": len(rs), "pnl_mean": m, "pnl_ci": [lo, hi],
            "sharpe_1h": float(np.mean([r["sharpe_1h"] for r in rs])),
            "max_drawdown": float(np.mean([r["max_drawdown"] for r in rs])),
            "adverse_1s": float(np.mean([r["markouts"]["1s"]["adverse"] for r in rs])),
            "invariant_violations": sum(int(r["invariant_violations"] or 0) for r in rs),
        }

    perf = [r["perf"] for r in results]
    perf_summary = {
        "runs": len(results),
        "decision_us_p50": float(np.median([p["decision_us_p50"] for p in perf])),
        "decision_us_p99": float(np.median([p["decision_us_p99"] for p in perf])),
        "decision_us_p999": float(np.median([p["decision_us_p999"] for p in perf])),
        "sim_events_per_s": float(np.median([p["events_per_s"] for p in perf])),
        "total_events": int(sum(p["events"] for p in perf)),
    }
    return {"scenarios": scenarios, "strategies": strategies, "cells": table,
            "paired": paired, "overall": all_runs, "perf": perf_summary}


def _scenario_order(results):
    seen: dict[str, int] = {}
    for r in results:
        seen.setdefault(r["scenario"], len(seen))
    return lambda s: seen[s]


# ----------------------------------------------------------------------------- markdown
def render_markdown(summary: dict, digest: str, meta: dict) -> str:
    L = []
    L.append("# Market-making evaluation report\n")
    L.append(f"Config: `{meta.get('config')}` | runs: {summary['perf']['runs']} | "
             f"horizon: {meta.get('horizon_s')} s simulated per run | seeds: {meta.get('seeds')} | "
             f"wall time: {meta.get('wall_s', 0):.1f} s | workers: {meta.get('workers')}\n")
    L.append(f"Determinism digest (excl. wall-clock fields): `{digest[:16]}`\n")
    L.append("PnL is in ticks x lots, marked to the final mid. CI = 95% bootstrap over seeds. "
             "Adverse@1s = mean per-lot mid move against us 1 s after our fills (negative = we were "
             "picked off). Sharpe = mean/sd of 10 s PnL increments scaled to 1 h.\n")

    L.append("## Overall (all scenarios pooled)\n")
    L.append("| Strategy | n | Mean PnL [95% CI] | Sharpe (1h) | Max DD | Adverse@1s | Invariant violations |")
    L.append("|---|---:|---|---:|---:|---:|---:|")
    for st in summary["strategies"]:
        o = summary["overall"][st]
        L.append(f"| {LABELS[st]} | {o['n']} | {o['pnl_mean']:.0f} [{o['pnl_ci'][0]:.0f}, "
                 f"{o['pnl_ci'][1]:.0f}] | {o['sharpe_1h']:.2f} | {o['max_drawdown']:.0f} | "
                 f"{o['adverse_1s']:+.3f} | {o['invariant_violations']} |")

    L.append("\n## Paired comparison: full agent minus baseline (same seeds)\n")
    L.append("| Scenario | vs | Mean PnL diff [95% CI] | Win rate | Drawdown diff |")
    L.append("|---|---|---|---:|---:|")
    for p in summary["paired"].values():
        L.append(f"| {p['scenario']} | {LABELS[p['baseline']]} | {p['pnl_diff_mean']:+.0f} "
                 f"[{p['pnl_diff_ci'][0]:+.0f}, {p['pnl_diff_ci'][1]:+.0f}] | "
                 f"{p['win_rate']:.0%} | {p['drawdown_diff_mean']:+.0f} |")

    L.append("\n## Per scenario\n")
    L.append("| Scenario | Strategy | Mean PnL [95% CI] | Sharpe | Max DD | Spread capt. | Inventory PnL "
             "| Adverse@1s | Volume | Adversary share | Mean abs inv | Kill-switch runs | Violations |")
    L.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for sc in summary["scenarios"]:
        for st in summary["strategies"]:
            c = summary["cells"].get(f"{sc}/{st}")
            if not c:
                continue
            L.append(f"| {sc} | {LABELS[st]} | {c['pnl_mean']:.0f} [{c['pnl_ci'][0]:.0f}, "
                     f"{c['pnl_ci'][1]:.0f}] | {c['sharpe_1h']:.2f} | {c['max_drawdown']:.0f} | "
                     f"{c['spread_capture']:.0f} | {c['inventory_pnl']:.0f} | {c['adverse_1s']:+.3f} | "
                     f"{c['volume']:.0f} | {c['adversary_share']:.0%} | {c['mean_abs_inventory']:.1f} | "
                     f"{c['kill_switch_runs']} | {c['invariant_violations']} |")

    p = summary["perf"]
    L.append("\n## Performance\n")
    L.append(f"- Agent decision latency (median over runs): p50 {p['decision_us_p50']:.1f} us, "
             f"p99 {p['decision_us_p99']:.1f} us, p99.9 {p['decision_us_p999']:.1f} us")
    L.append(f"- Simulator throughput: {p['sim_events_per_s']:,.0f} events/s per process; "
             f"{p['total_events']:,} events total")
    L.append("\n## Charts\n")
    L.append("![PnL by scenario](pnl_by_scenario.png)\n")
    L.append("![Markout curve](markouts.png)\n")
    L.append("![Sample path](sample_path.png)\n")
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------- charts
def _style(ax) -> None:
    ax.set_facecolor("#ffffff")
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def render_charts(results: list[dict], summary: dict, out: Path) -> list[Path]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    written = []
    strategies = summary["strategies"]
    scenarios = summary["scenarios"]

    # 1. mean PnL by scenario with bootstrap CI whiskers
    fig, ax = plt.subplots(figsize=(10, 4.6), dpi=130)
    _style(ax)
    width = 0.8 / len(strategies)
    x = np.arange(len(scenarios))
    for i, st in enumerate(strategies):
        means = [summary["cells"][f"{sc}/{st}"]["pnl_mean"] for sc in scenarios]
        lo = [summary["cells"][f"{sc}/{st}"]["pnl_ci"][0] for sc in scenarios]
        hi = [summary["cells"][f"{sc}/{st}"]["pnl_ci"][1] for sc in scenarios]
        xs = x + (i - (len(strategies) - 1) / 2) * width
        ax.bar(xs, means, width=width - 0.03, color=COLORS[st], label=LABELS[st],
               edgecolor="#ffffff", linewidth=2)
        ax.errorbar(xs, means, yerr=[np.array(means) - lo, np.array(hi) - means], fmt="none",
                    ecolor=INK2, elinewidth=1, capsize=3)
    ax.axhline(0, color=AXIS, linewidth=1)
    ax.set_xticks(x, scenarios)
    ax.set_ylabel("Mean PnL (ticks x lots)", color=INK2)
    ax.set_title("Mean PnL by scenario, 95% bootstrap CI over seeds", color=INK, loc="left",
                 fontsize=11)
    ax.legend(frameon=False, fontsize=9, ncol=len(strategies), loc="upper left",
              bbox_to_anchor=(0, -0.08))
    fig.tight_layout()
    p = out / "pnl_by_scenario.png"
    fig.savefig(p, facecolor="#ffffff")
    plt.close(fig)
    written.append(p)

    # 2. markout curve: per-lot adverse mid move after our fills, pooled across runs
    horizons = list(results[0]["markouts"].keys()) if results else []
    hx = [float(h.rstrip("s")) for h in horizons]
    fig, ax = plt.subplots(figsize=(8, 4.4), dpi=130)
    _style(ax)
    for st in strategies:
        rs = [r for r in results if r["strategy"] == st and r["volume"] > 0]
        w = np.array([r["volume"] for r in rs], dtype=float)
        ys = [float(np.average([r["markouts"][h]["adverse"] for r in rs], weights=w)) if len(rs)
              else 0.0 for h in horizons]
        ax.plot(hx, ys, color=COLORS[st], linewidth=2, marker="o", markersize=5,
                markeredgecolor="#ffffff", markeredgewidth=1.5, label=LABELS[st])
        ax.annotate(LABELS[st], (hx[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK)
    ax.axhline(0, color=AXIS, linewidth=1)
    ax.set_xscale("log")
    ax.set_xticks(hx, [h for h in horizons])
    ax.set_xlabel("Horizon after fill", color=INK2)
    ax.set_ylabel("Mid move in our favour (ticks per lot)", color=INK2)
    ax.set_title("Markout curve: below zero means our fills were adversely selected",
                 color=INK, loc="left", fontsize=11)
    ax.legend(frameon=False, fontsize=9, loc="lower left")
    fig.tight_layout()
    p = out / "markouts.png"
    fig.savefig(p, facecolor="#ffffff")
    plt.close(fig)
    written.append(p)

    # 3. sample path: PnL and inventory as two stacked panels (shared x, separate y: no dual axis)
    paths = [r for r in results if "path" in r]
    if paths:
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 6), dpi=130, sharex=True,
                                     gridspec_kw={"height_ratios": [3, 2]})
        for ax in (a1, a2):
            _style(ax)
        for r in sorted(paths, key=lambda r: STRATEGIES.index(r["strategy"])):
            st = r["strategy"]
            a1.plot(r["path"]["t_s"], r["path"]["pnl"], color=COLORS[st], linewidth=2,
                    label=LABELS[st])
            a2.plot(r["path"]["t_s"], r["path"]["inventory"], color=COLORS[st], linewidth=1.5)
        a1.axhline(0, color=AXIS, linewidth=1)
        a2.axhline(0, color=AXIS, linewidth=1)
        a1.set_ylabel("PnL (ticks x lots)", color=INK2)
        a2.set_ylabel("Inventory (lots)", color=INK2)
        a2.set_xlabel("Simulated time (s)", color=INK2)
        sc, sd = paths[0]["scenario"], paths[0]["seed"]
        a1.set_title(f"Sample path: scenario '{sc}', seed {sd}", color=INK, loc="left",
                     fontsize=11)
        a1.legend(frameon=False, fontsize=9, loc="upper left")
        fig.tight_layout()
        p = out / "sample_path.png"
        fig.savefig(p, facecolor="#ffffff")
        plt.close(fig)
        written.append(p)
    return written


def write_report(results: list[dict], out_dir: str | Path, digest: str, meta: dict,
                 charts: bool = True) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    summary = summarise(results)
    slim = [{k: v for k, v in r.items() if k != "path"} for r in results]
    (out / "results.json").write_text(json.dumps(slim, indent=1, sort_keys=True))
    (out / "summary.json").write_text(json.dumps({"meta": meta, "digest": digest, **summary},
                                                 indent=1, sort_keys=True))
    (out / "report.md").write_text(render_markdown(summary, digest, meta), encoding="utf-8")
    if charts:
        render_charts(results, summary, out)
    return summary
