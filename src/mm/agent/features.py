"""Streaming microstructure features, O(1) per book update.

All statistics are time-decayed (exponential kernels with half-lives in seconds) rather than
count-based, so they behave identically whether updates arrive every 100us or every 100ms.

  microprice   L1 size-weighted mid, computed on the book *excluding our own orders* (we must not
               trade off our own shadow) and with outlier-capped sizes (spoof resistance: a single
               level far larger than typical L1 depth is clipped to ``size_cap_mult`` x typical)
  OFI          Cont-Kukanov-Stoikov order-flow imbalance, decayed sum normalised by typical depth
  flow         decayed signed aggressor volume, normalised by decayed total volume -> [-1, 1]
  sigma        EWMA realised volatility of mid changes, ticks / sqrt(second)
  VPIN         |buy - sell| / bucket volume averaged over the last n volume buckets
  jump         last time |d mid| exceeded ``jump_z`` local standard deviations (+1 tick floor)
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from mm.core.types import BookSnapshot, Side, US_PER_SEC


def _decay(dt_us: int, half_life_s: float) -> float:
    if dt_us <= 0:
        return 1.0
    return math.exp(-math.log(2.0) * dt_us / (half_life_s * US_PER_SEC))


@dataclass
class FeatureConfig:
    flow_half_life_s: float = 2.0
    ofi_half_life_s: float = 1.0
    vol_half_life_s: float = 30.0
    depth_half_life_s: float = 20.0
    sigma_prior: float = 1.0          # ticks / sqrt(s), used until enough data
    vpin_bucket: int = 20             # lots per volume bucket
    vpin_buckets: int = 10
    jump_z: float = 4.0
    size_cap_mult: float = 3.0


class MarketFeatures:
    def __init__(self, cfg: FeatureConfig | None = None) -> None:
        self.cfg = cfg or FeatureConfig()
        c = self.cfg
        self.ts: int | None = None
        self.best_bid: int | None = None
        self.best_ask: int | None = None
        self.bid_sz = 0
        self.ask_sz = 0
        self.mid: float | None = None
        self.microprice: float | None = None
        self.imbalance = 0.0
        self.ofi = 0.0
        self.flow = 0.0               # normalised [-1, 1]
        self._flow_signed = 0.0
        self._flow_total = 0.0
        self.var = c.sigma_prior ** 2  # ticks^2 / s
        self._var_weight = 0.0
        self.depth_ewma = 0.0
        self.vpin = 0.0
        self._bucket_buy = 0
        self._bucket_sell = 0
        self._vpin_hist: deque[float] = deque(maxlen=c.vpin_buckets)
        self.last_jump_ts = -10**15
        self.updates = 0

    @property
    def sigma(self) -> float:
        return math.sqrt(max(self.var, 1e-8))

    @property
    def spread(self) -> int | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    # ------------------------------------------------------------------
    def update(self, snap: BookSnapshot, own: dict[tuple[Side, int], int] | None = None) -> bool:
        """Ingest a snapshot. Returns False if the (ex-own) book is one-sided/empty."""
        c = self.cfg
        dt = 0 if self.ts is None else max(0, snap.ts - self.ts)

        bids = _ex_own(snap.bids, Side.BUY, own)
        asks = _ex_own(snap.asks, Side.SELL, own)
        self._ingest_trades(snap, dt)
        if not bids or not asks:
            self.ts = snap.ts
            return False
        bb, bsz = bids[0]
        ba, asz = asks[0]

        # --- OFI (uses previous L1 state)
        if self.best_bid is not None and self.best_ask is not None:
            e = 0.0
            if bb >= self.best_bid:
                e += bsz
            if bb <= self.best_bid:
                e -= self.bid_sz
            if ba <= self.best_ask:
                e -= asz
            if ba >= self.best_ask:
                e += self.ask_sz
            self.ofi = self.ofi * _decay(dt, c.ofi_half_life_s) + e

        # --- typical depth & outlier-capped microprice
        d = _decay(dt, c.depth_half_life_s) if self.updates else 0.0
        self.depth_ewma = d * self.depth_ewma + (1 - d) * 0.5 * (bsz + asz)
        cap = max(1.0, c.size_cap_mult * self.depth_ewma)
        cb, ca = min(bsz, cap), min(asz, cap)
        micro = (bb * ca + ba * cb) / (cb + ca)
        mid = (bb + ba) / 2.0

        # --- realised variance of mid changes (ticks^2 / s)
        if self.mid is not None and dt > 0:
            dm = mid - self.mid
            w = _decay(dt, c.vol_half_life_s)
            inst = dm * dm / (dt / US_PER_SEC)
            # cap a single observation's influence so one jump does not blow up sigma
            inst = min(inst, 100.0 * self.var + 1.0)
            self.var = w * self.var + (1 - w) * inst
            self._var_weight = w * self._var_weight + (1 - w)
            local_sd = self.sigma * math.sqrt(max(dt, 1000) / US_PER_SEC)
            if abs(dm) > c.jump_z * local_sd + 1.0:
                self.last_jump_ts = snap.ts

        self.best_bid, self.best_ask, self.bid_sz, self.ask_sz = bb, ba, bsz, asz
        self.mid, self.microprice = mid, micro
        self.imbalance = (cb - ca) / (cb + ca)
        self.ts = snap.ts
        self.updates += 1
        return True

    def ofi_norm(self) -> float:
        return self.ofi / max(1.0, self.depth_ewma)

    def _ingest_trades(self, snap: BookSnapshot, dt: int) -> None:
        c = self.cfg
        w = _decay(dt, c.flow_half_life_s)
        self._flow_signed *= w
        self._flow_total *= w
        for t in snap.trades:
            self._flow_signed += int(t.aggressor) * t.qty
            self._flow_total += t.qty
            if t.aggressor is Side.BUY:
                self._bucket_buy += t.qty
            else:
                self._bucket_sell += t.qty
            while self._bucket_buy + self._bucket_sell >= c.vpin_bucket:
                tot = self._bucket_buy + self._bucket_sell
                self._vpin_hist.append(abs(self._bucket_buy - self._bucket_sell) / tot)
                self._bucket_buy = self._bucket_sell = 0
        self.flow = self._flow_signed / self._flow_total if self._flow_total > 1e-9 else 0.0
        if self._vpin_hist:
            self.vpin = sum(self._vpin_hist) / len(self._vpin_hist)


def _ex_own(levels, side: Side, own) -> list[tuple[int, int]]:
    if not own:
        return [lv for lv in levels if lv[1] > 0]
    out = []
    for p, q in levels:
        q2 = q - own.get((side, p), 0)
        if q2 > 0:
            out.append((p, q2))
    return out
