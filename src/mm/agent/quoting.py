"""Optimal quote distances.

Model (Avellaneda-Stoikov 2008; closed-form infinite-horizon approximation of Gueant, Lehalle &
Fernandez-Tapia 2013): fills arrive at a quote placed delta ticks from fair value with Poisson
intensity lambda(delta) = A exp(-k delta); the maker maximises CARA utility with risk aversion
gamma under mid volatility sigma. With inventory q measured in quote-size units:

    c1 = (1/gamma) ln(1 + gamma/k)
    c2 = sqrt( gamma / (2 A k) * (1 + gamma/k)^(1 + k/gamma) )
    delta_bid(q) = c1 + (2q + 1)/2 * c2 * sigma
    delta_ask(q) = c1 - (2q - 1)/2 * c2 * sigma

c1 is the pure spread-capture term; the c2 * sigma term is the inventory skew (long -> lower both
quotes, sell more eagerly). A and k are *not* hand-set: ``IntensityEstimator`` fits them online
from our own quote exposure and fills, shrunk toward a prior while data is thin.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


def glft_half_spreads(q: float, sigma: float, gamma: float, A: float, k: float) -> tuple[float, float]:
    if gamma <= 0 or A <= 0 or k <= 0:
        raise ValueError("gamma, A, k must be positive")
    ratio = gamma / k
    c1 = math.log1p(ratio) / gamma
    # (1 + g/k)^(1 + k/g) computed in log space for stability when k/g is large
    c2 = math.sqrt(gamma / (2.0 * A * k) * math.exp((1.0 + 1.0 / ratio) * math.log1p(ratio)))
    d_bid = c1 + (2.0 * q + 1.0) / 2.0 * c2 * sigma
    d_ask = c1 - (2.0 * q - 1.0) / 2.0 * c2 * sigma
    return d_bid, d_ask


@dataclass
class IntensityConfig:
    max_distance: int = 8          # ticks; buckets 0..max_distance
    prior_A: float = 1.0           # fills / second at distance 0
    prior_k: float = 0.8           # 1 / tick
    prior_weight: float = 30.0     # pseudo-fills of confidence in the prior
    refit_every_fills: int = 10
    k_bounds: tuple[float, float] = (0.1, 5.0)
    A_bounds: tuple[float, float] = (0.01, 50.0)


class IntensityEstimator:
    """Poisson MLE per distance bucket (fills / exposure-seconds), then weighted log-linear fit
    log(lambda_d) = log A - k d, then Bayesian-style shrinkage toward the prior."""

    def __init__(self, cfg: IntensityConfig | None = None) -> None:
        self.cfg = cfg or IntensityConfig()
        n = self.cfg.max_distance + 1
        self.exposure = np.zeros(n)        # seconds a quote sat at distance d
        self.fills = np.zeros(n)
        self.A = self.cfg.prior_A
        self.k = self.cfg.prior_k
        self._n = 0

    def bucket(self, distance: float) -> int:
        return int(min(self.cfg.max_distance, max(0, round(distance))))

    def add_exposure(self, distance: float, seconds: float) -> None:
        if seconds > 0:
            self.exposure[self.bucket(distance)] += seconds

    def add_fill(self, distance: float) -> None:
        self.fills[self.bucket(distance)] += 1
        self._n += 1
        if self._n % max(1, self.cfg.refit_every_fills) == 0:
            self.refit()

    def refit(self) -> None:
        c = self.cfg
        mask = (self.fills > 0) & (self.exposure > 1.0)
        total = float(self.fills.sum())
        if mask.sum() >= 2:
            d = np.arange(len(self.fills))[mask]
            y = np.log(self.fills[mask] / self.exposure[mask])
            w = self.fills[mask]
            W = w.sum()
            dm, ym = (w * d).sum() / W, (w * y).sum() / W
            var = (w * (d - dm) ** 2).sum()
            if var > 1e-9:
                slope = (w * (d - dm) * (y - ym)).sum() / var
                k_hat = -slope
                logA_hat = ym - slope * dm
                lam = total / (total + c.prior_weight)
                k_new = lam * k_hat + (1 - lam) * c.prior_k
                logA = lam * logA_hat + (1 - lam) * math.log(c.prior_A)
                self.k = float(np.clip(k_new, *c.k_bounds))
                self.A = float(np.clip(math.exp(logA), *c.A_bounds))
