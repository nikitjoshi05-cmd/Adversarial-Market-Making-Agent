from mm.agent.risk import RiskConfig, RiskManager, RiskMode
from mm.core.types import CASH_SCALE, Side, US_PER_SEC


def rm(**kw):
    return RiskManager(RiskConfig(**kw))


def test_worst_case_exposure_clips_size():
    r = rm(max_position=10)
    # long 6 with 3 more resting bids: only 1 lot of room left on the bid
    assert r.allowed_qty(Side.BUY, 5, 100, 100.0, 6, 3, 0) == 1
    assert r.allowed_qty(Side.BUY, 5, 100, 100.0, 6, 4, 0) == 0
    # sell side room = max + position - open sells
    assert r.allowed_qty(Side.SELL, 50, 100, 100.0, 6, 0, 2) == 14


def test_price_band_blocks_fat_finger():
    r = rm(price_band_ticks=5)
    assert r.allowed_qty(Side.BUY, 1, 90, 100.0, 0, 0, 0) == 0
    assert r.blocked["band"] == 1


def test_rate_limit_rolling_window():
    r = rm(max_msgs_per_sec=3)
    assert all(r.consume(0) for _ in range(3))
    assert not r.consume(10)
    assert r.consume(US_PER_SEC + 1)                       # window rolled


def test_kill_switch_latches_reduce_only():
    r = rm(max_drawdown_ticks=100, max_loss_ticks=10_000)
    r.mark(0, 10, 100.0, ts=1)                              # pnl = 1000 (from cash 0 + 10*100)
    r.mark(0, 10, 85.0, ts=2)                               # drawdown 150
    assert r.mode is RiskMode.REDUCE_ONLY and r.kill_ts == 2
    r.mark(0, 10, 200.0, ts=3)                              # recovery does not unlatch
    assert r.mode is RiskMode.REDUCE_ONLY
    # reduce-only: long 10 -> may sell at most 10 (net of open sells), never buy
    assert r.allowed_qty(Side.BUY, 1, 100, 100.0, 10, 0, 0) == 0
    assert r.allowed_qty(Side.SELL, 50, 100, 100.0, 10, 0, 4) == 6


def test_loss_limit():
    r = rm(max_loss_ticks=50, max_drawdown_ticks=1e9)
    r.mark(-60 * CASH_SCALE, 0, 100.0)
    assert r.mode is RiskMode.REDUCE_ONLY and "loss" in r.kill_reason


def test_stale_data():
    r = rm(stale_after_us=1000)
    assert r.is_stale(5000, None)
    assert r.is_stale(5000, 3000)
    assert not r.is_stale(5000, 4500)
