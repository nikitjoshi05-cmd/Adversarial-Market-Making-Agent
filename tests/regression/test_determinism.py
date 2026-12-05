import copy
import time

from conftest import BASE_CFG, make_scenario
from mm.runner import determinism_digest, run_single, run_suite


def _strip(r):
    return {k: v for k, v in r.items() if k != "perf"}


def test_same_seed_same_result_different_seed_different():
    cfg = make_scenario("toxic", horizon_s=40.0)
    a = run_single(cfg, "toxic", "full", seed=5)
    b = run_single(cfg, "toxic", "full", seed=5)
    c = run_single(cfg, "toxic", "full", seed=6)
    assert _strip(a) == _strip(b)
    assert _strip(a) != _strip(c)


def test_parallel_execution_does_not_change_results():
    cfg = copy.deepcopy(BASE_CFG)
    cfg["run"]["horizon_s"] = 15.0
    cfg["suite"] = {"strategies": ["fixed", "full"], "scenarios": ["toxic", "jumpy"],
                    "seeds": {"start": 0, "count": 2}}
    serial = run_suite(cfg, workers=1, progress=False)
    parallel = run_suite(cfg, workers=2, progress=False)
    assert determinism_digest(serial) == determinism_digest(parallel)


def test_single_run_fits_the_time_budget():
    """make run executes ~90 x 300 s runs in parallel; one run must stay well under 15 s."""
    cfg = make_scenario("stress", horizon_s=300.0)
    t0 = time.perf_counter()
    run_single(cfg, "stress", "as", seed=0)
    assert time.perf_counter() - t0 < 15.0
