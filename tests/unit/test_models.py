import math

import numpy as np
import pytest

from mm.agent.fair_value import RecursiveLeastSquares
from mm.agent.features import FeatureConfig, MarketFeatures
from mm.agent.quoting import IntensityConfig, IntensityEstimator, glft_half_spreads
from mm.agent.toxicity import ToxicityModel
from mm.core.types import BookSnapshot, Side, TradePrint, US_PER_SEC


# ----------------------------------------------------------------------------- GLFT
def test_glft_symmetric_when_flat_and_skews_with_inventory():
    db, da = glft_half_spreads(0.0, 1.0, 0.1, 1.0, 1.0)
    assert db == pytest.approx(da)
    c1 = math.log(1.1) / 0.1
    assert db > c1                                          # c1 + c2*sigma/2
    lb, la = glft_half_spreads(2.0, 1.0, 0.1, 1.0, 1.0)    # long -> bid further, ask closer
    assert lb > db and la < da
    sb, sa = glft_half_spreads(-2.0, 1.0, 0.1, 1.0, 1.0)
    assert sb == pytest.approx(la) and sa == pytest.approx(lb)   # mirror symmetry
    hb, _ = glft_half_spreads(2.0, 2.0, 0.1, 1.0, 1.0)     # more vol -> more skew
    assert hb > lb


def test_glft_rejects_bad_params():
    with pytest.raises(ValueError):
        glft_half_spreads(0, 1, 0.0, 1, 1)


def test_glft_stable_for_tiny_gamma():
    db, da = glft_half_spreads(0.0, 1.0, 1e-6, 1.0, 1.0)
    assert math.isfinite(db) and db == pytest.approx(1.0 + 0.5 * math.sqrt(math.e / 2 * 1e-6), rel=1e-2)


def test_intensity_estimator_recovers_known_curve():
    rng = np.random.default_rng(7)
    est = IntensityEstimator(IntensityConfig(prior_A=1.0, prior_k=0.3, prior_weight=30,
                                             refit_every_fills=10**9))
    A, k = 2.0, 0.7
    for d in range(7):
        est.add_exposure(d, 1500.0)
        for _ in range(rng.poisson(A * math.exp(-k * d) * 1500.0)):
            est.add_fill(d)
    est.refit()
    assert est.k == pytest.approx(k, abs=0.06)
    assert est.A == pytest.approx(A, rel=0.12)


# ----------------------------------------------------------------------------- features
def snap(ts, bids, asks, trades=()):
    return BookSnapshot(ts, tuple(bids), tuple(asks), tuple(trades))


def test_microprice_ex_own_and_spoof_cap():
    f = MarketFeatures()
    assert f.update(snap(0, [(100, 10)], [(102, 30)]))
    assert f.microprice == pytest.approx(100.5)             # heavy ask pulls toward bid
    g = MarketFeatures()
    g.update(snap(0, [(100, 10), (99, 5)], [(102, 30)]), own={(Side.BUY, 100): 10})
    assert g.best_bid == 99                                 # our own quote is excluded
    h = MarketFeatures(FeatureConfig(size_cap_mult=3.0))
    for t in range(50):
        h.update(snap(t * 100_000, [(100, 5)], [(101, 5)]))
    h.update(snap(5_100_000, [(100, 500)], [(101, 5)]))    # spoof-sized bid
    cap = 3.0 * h.depth_ewma                                # capped at 3x typical depth
    assert h.imbalance == pytest.approx((cap - 5) / (cap + 5))
    assert h.imbalance < 0.7 < (500 - 5) / 505              # uncapped would read 0.98
    assert h.microprice == pytest.approx((100 * 5 + 101 * cap) / (cap + 5))


def test_ofi_vpin_flow_and_jump():
    f = MarketFeatures(FeatureConfig(vpin_bucket=10))
    f.update(snap(0, [(100, 5)], [(101, 5)]))
    f.update(snap(100_000, [(100, 9)], [(101, 5)], [TradePrint(1, 101, 10, Side.BUY)]))
    assert f.ofi > 0
    assert f.vpin == pytest.approx(1.0) and f.flow == pytest.approx(1.0)
    f.update(snap(200_000, [(120, 5)], [(121, 5)]))         # 20-tick gap in 100 ms
    assert f.last_jump_ts == 200_000


def test_one_sided_book_reports_not_ok():
    f = MarketFeatures()
    assert not f.update(snap(0, [(100, 5)], []))


# ----------------------------------------------------------------------------- fair value
def test_rls_recovers_coefficients_and_tracks_change():
    rng = np.random.default_rng(1)
    rls = RecursiveLeastSquares(3, lam=0.995, ridge=1.0)
    true = np.array([0.8, -0.3, 0.0])
    for _ in range(3000):
        x = rng.normal(size=3)
        rls.update(x, float(true @ x + 0.05 * rng.normal()))
    assert np.allclose(rls.beta, true, atol=0.03)
    flipped = -true                                         # e.g. a gamed signal flips sign
    for _ in range(2000):
        x = rng.normal(size=3)
        rls.update(x, float(flipped @ x + 0.05 * rng.normal()))
    assert np.allclose(rls.beta, flipped, atol=0.05)


# ----------------------------------------------------------------------------- toxicity
def test_toxicity_learns_per_side_and_bursts_on_jumps():
    tox = ToxicityModel()
    ts, mid = 0, 100.0
    for i in range(30):                       # our bids keep getting hit before the price drops
        tox.on_fill(ts, Side.BUY, 1, mid)
        ts += US_PER_SEC + 1
        mid -= 2.0
        tox.update(ts, mid, sigma=1.0, vpin=0.0, flow=0.0, last_jump_ts=-10**12)
    assert tox.score[Side.BUY] > 0.6
    assert tox.score[Side.SELL] == pytest.approx(0.0)       # no excess toxicity on the ask
    assert tox.widen[Side.BUY] > 1.0
    tox.update(ts, mid, sigma=1.0, vpin=0.0, flow=0.0, last_jump_ts=ts)
    assert tox.score[Side.SELL] == pytest.approx(1.0)       # jump burst hits both sides


def test_directional_flow_endangers_opposite_quote():
    tox = ToxicityModel()
    tox.update(0, 100.0, sigma=1.0, vpin=0.0, flow=0.9, last_jump_ts=-10**12)  # buy pressure
    assert tox.score[Side.SELL] > tox.score[Side.BUY] == pytest.approx(0.0)
