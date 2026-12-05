"""Latent fundamental value: regime-switching jump-diffusion (in ticks).

    dV = sigma_r dW + J dN_r ,   N_r ~ Poisson(jump_rate_r),  J ~ N(0, jump_sigma_r^2)

Regime r follows a continuous-time Markov chain (exponential holding times, uniform jump to another
regime). Each regime also scales informed-trader intensity, which is how "toxic" periods are
produced. Nobody but privileged participants (informed traders, snipers) observes V directly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from mm.core.types import US_PER_SEC


@dataclass(frozen=True)
class Regime:
    name: str
    sigma: float            # ticks / sqrt(second)
    jump_rate: float        # jumps / second
    jump_sigma: float       # ticks
    informed_mult: float    # multiplier on informed-trader arrival intensity
    mean_duration_s: float  # expected holding time


class FundamentalProcess:
    def __init__(self, rng: np.random.Generator, v0: float, regimes: list[Regime],
                 start_regime: int = 0) -> None:
        if not regimes:
            raise ValueError("need at least one regime")
        self.rng = rng
        self.value = float(v0)
        self.regimes = regimes
        self.idx = start_regime
        self._time_in_regime_left = self._draw_holding()
        self.jumps = 0

    @property
    def regime(self) -> Regime:
        return self.regimes[self.idx]

    def _draw_holding(self) -> float:
        return float(self.rng.exponential(self.regime.mean_duration_s))

    def step(self, dt_us: int) -> float:
        dt = dt_us / US_PER_SEC
        # regime switching
        self._time_in_regime_left -= dt
        if self._time_in_regime_left <= 0 and len(self.regimes) > 1:
            choices = [i for i in range(len(self.regimes)) if i != self.idx]
            self.idx = choices[int(self.rng.integers(len(choices)))]
            self._time_in_regime_left = self._draw_holding()
        r = self.regime
        dv = r.sigma * math.sqrt(dt) * float(self.rng.standard_normal())
        if r.jump_rate > 0 and self.rng.random() < 1.0 - math.exp(-r.jump_rate * dt):
            dv += r.jump_sigma * float(self.rng.standard_normal())
            self.jumps += 1
        # keep the value strictly positive in ticks (reflect at a floor far below normal levels)
        self.value = max(10.0, self.value + dv)
        return self.value
