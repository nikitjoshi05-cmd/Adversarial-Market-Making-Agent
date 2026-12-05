"""Fair value = outlier-capped microprice + learned short-horizon drift.

    FV_t = micro_t + clip( beta_t . x_t , +- max_adj )
    x_t  = [OFI_norm, flow, imbalance]
    y    = mid_{t+h} - micro_t        (realised once the horizon has elapsed)

beta is fitted online by exponentially-weighted recursive least squares (forgetting factor lam),
starting from beta = 0, i.e. the model *starts* as pure microprice and only trusts a signal once
it has empirically predicted future mid moves. If a signal is being gamed (e.g. spoofed imbalance
that mean-reverts), its coefficient decays toward zero or flips sign on its own.
Samples are taken at most every ``h / samples_per_horizon`` to limit autocorrelation.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from mm.core.types import US_PER_SEC


@dataclass
class FairValueConfig:
    horizon_s: float = 1.0
    samples_per_horizon: int = 4
    forgetting: float = 0.995
    ridge: float = 10.0               # initial P = I / ridge  (prior strength toward beta = 0)
    max_adj_ticks: float = 2.0
    use_alpha: bool = True


class RecursiveLeastSquares:
    def __init__(self, n: int, lam: float, ridge: float) -> None:
        self.lam = lam
        self.beta = np.zeros(n)
        self.P = np.eye(n) / ridge
        self.n_updates = 0

    def predict(self, x: np.ndarray) -> float:
        return float(self.beta @ x)

    def update(self, x: np.ndarray, y: float) -> None:
        Px = self.P @ x
        denom = self.lam + float(x @ Px)
        k = Px / denom
        err = y - float(self.beta @ x)
        self.beta = self.beta + k * err
        self.P = (self.P - np.outer(k, Px)) / self.lam
        # numerical hygiene: keep P symmetric and bounded
        self.P = 0.5 * (self.P + self.P.T)
        np.clip(self.P, -1e6, 1e6, out=self.P)
        self.n_updates += 1


class FairValueModel:
    def __init__(self, cfg: FairValueConfig | None = None) -> None:
        self.cfg = cfg or FairValueConfig()
        self.rls = RecursiveLeastSquares(3, self.cfg.forgetting, self.cfg.ridge)
        self._pending: deque[tuple[int, np.ndarray, float]] = deque()
        self._last_sample_ts = -10**15
        self.value: float | None = None
        self.adj = 0.0

    def update(self, ts: int, micro: float, mid: float, ofi_norm: float, flow: float,
               imbalance: float) -> float:
        c = self.cfg
        h_us = int(c.horizon_s * US_PER_SEC)
        # realise matured samples
        while self._pending and self._pending[0][0] + h_us <= ts:
            _, x0, micro0 = self._pending.popleft()
            self.rls.update(x0, mid - micro0)
        x = np.array([np.tanh(ofi_norm / 3.0), flow, imbalance])
        if ts - self._last_sample_ts >= h_us // max(1, c.samples_per_horizon):
            self._pending.append((ts, x, micro))
            self._last_sample_ts = ts
        self.adj = 0.0
        if c.use_alpha:
            self.adj = max(-c.max_adj_ticks, min(c.max_adj_ticks, self.rls.predict(x)))
        self.value = micro + self.adj
        return self.value
