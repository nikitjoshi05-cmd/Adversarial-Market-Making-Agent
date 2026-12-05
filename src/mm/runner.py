"""Suite execution: (scenario x strategy x seed) grid, run in parallel processes.

Each task is independent and fully seeded, so parallelism never changes results: tasks are
sorted by key before reporting and the determinism digest excludes wall-clock fields.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from typing import Any

from mm.analytics.metrics import compute_run_metrics
from mm.config import scenario_config
from mm.sim.scenario import build_simulation

PATH_SCENARIO = "stress"     # sample paths kept for charting (seed 0 of this scenario)


def run_single(cfg: dict[str, Any], scenario: str, strategy: str, seed: int,
               strict: bool = False, keep_path: bool = False) -> dict:
    # accept either a suite config (with a ``scenarios`` table) or an already-resolved scenario
    sc = scenario_config(cfg, scenario) if "scenarios" in cfg else cfg
    sim, agent = build_simulation(sc, seed, strategy, strict=strict)
    t0 = time.perf_counter()
    sim.run()
    wall = time.perf_counter() - t0
    metrics = compute_run_metrics(sim, agent, wall, keep_path=keep_path)
    return {"scenario": scenario, "strategy": strategy, "seed": seed, **metrics}


def _task(args) -> dict:
    cfg, scenario, strategy, seed, keep_path = args
    return run_single(cfg, scenario, strategy, seed, keep_path=keep_path)


def suite_tasks(cfg: dict[str, Any]) -> list[tuple[str, str, int]]:
    s = cfg["suite"]
    seeds = range(int(s["seeds"]["start"]), int(s["seeds"]["start"]) + int(s["seeds"]["count"]))
    return [(sc, st, sd) for sc in s["scenarios"] for st in s["strategies"] for sd in seeds]


def resolve_workers(requested: Any) -> int:
    if requested in (None, "auto", 0):
        return max(1, min(8, os.cpu_count() or 1))
    return max(1, int(requested))


def run_suite(cfg: dict[str, Any], workers: Any = "auto", progress: bool = True) -> list[dict]:
    tasks = suite_tasks(cfg)
    first_seed = int(cfg["suite"]["seeds"]["start"])
    path_sc = PATH_SCENARIO if PATH_SCENARIO in cfg["suite"]["scenarios"] else cfg["suite"]["scenarios"][0]
    args = [(cfg, sc, st, sd, sc == path_sc and sd == first_seed) for sc, st, sd in tasks]
    n = resolve_workers(workers)
    results: list[dict] = []
    t0 = time.perf_counter()
    if n == 1:
        for i, a in enumerate(args):
            results.append(_task(a))
            if progress:
                print(f"  [{i + 1}/{len(args)}] {a[1]}/{a[2]}/seed{a[3]}", flush=True)
    else:
        with ProcessPoolExecutor(max_workers=n) as pool:
            for i, r in enumerate(pool.map(_task, args, chunksize=1)):
                results.append(r)
                if progress and (i + 1) % max(1, len(args) // 10) == 0:
                    print(f"  {i + 1}/{len(args)} runs done ({time.perf_counter() - t0:.1f}s)",
                          flush=True)
    results.sort(key=lambda r: (r["scenario"], r["strategy"], r["seed"]))
    return results


def determinism_digest(results: list[dict]) -> str:
    """SHA-256 over every result field except wall-clock performance numbers."""
    stripped = [{k: v for k, v in r.items() if k not in ("perf",)} for r in results]
    blob = json.dumps(stripped, sort_keys=True, default=_round)
    return hashlib.sha256(blob.encode()).hexdigest()


def _round(x):  # pragma: no cover - json fallback
    return round(float(x), 9)
