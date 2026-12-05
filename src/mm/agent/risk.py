"""Pre-trade risk gate. Every outbound message passes through here; the gate can only *shrink*
or *drop* what the quoting logic wants, never enlarge it.

Hard limits:
  * worst-case inventory: position + all open buys (incl. in-flight & pending-cancel) <= max_pos,
    and symmetrically for sells -- holds even if every resting order fills at once
  * message rate: <= max_msgs_per_sec in any rolling 1-second window (cancels count too)
  * price band: never quote further than ``price_band_ticks`` from fair value (fat-finger guard)
  * kill switch (latched): mark-to-market drawdown from peak > max_drawdown, or PnL < -max_loss
    -> REDUCE_ONLY: cancel everything, only orders that shrink |position| are allowed
  * stale data: no market data for ``stale_after_us`` -> cancel all, quote nothing
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum

from mm.core.types import CASH_SCALE, Side, US_PER_SEC


class RiskMode(Enum):
    NORMAL = "NORMAL"
    REDUCE_ONLY = "REDUCE_ONLY"


@dataclass
class RiskConfig:
    max_position: int = 50
    max_msgs_per_sec: int = 50
    price_band_ticks: int = 20
    max_drawdown_ticks: float = 2_000.0      # in tick*lots of PnL
    max_loss_ticks: float = 3_000.0
    stale_after_us: int = 2_000_000


class RiskManager:
    def __init__(self, cfg: RiskConfig | None = None) -> None:
        self.cfg = cfg or RiskConfig()
        self.mode = RiskMode.NORMAL
        self._msg_ts: deque[int] = deque()
        self.sent_log: list[int] = []
        self.peak_pnl = 0.0
        self.pnl = 0.0
        self.kill_reason: str | None = None
        self.kill_ts: int | None = None
        self.blocked = {"exposure": 0, "rate": 0, "band": 0, "reduce_only": 0}

    # ------------------------------------------------------------------ PnL / kill switch
    def mark(self, cash: int, position: int, mid: float, ts: int = 0) -> None:
        self.pnl = cash / CASH_SCALE + position * mid
        self.peak_pnl = max(self.peak_pnl, self.pnl)
        if self.mode is RiskMode.NORMAL:
            if self.peak_pnl - self.pnl > self.cfg.max_drawdown_ticks:
                self._kill(ts, f"drawdown {self.peak_pnl - self.pnl:.0f} > {self.cfg.max_drawdown_ticks}")
            elif self.pnl < -self.cfg.max_loss_ticks:
                self._kill(ts, f"loss {self.pnl:.0f} < -{self.cfg.max_loss_ticks}")

    def _kill(self, ts: int, reason: str) -> None:
        self.mode = RiskMode.REDUCE_ONLY
        self.kill_reason = reason
        self.kill_ts = ts

    # ------------------------------------------------------------------ message rate
    def _prune(self, now: int) -> None:
        while self._msg_ts and self._msg_ts[0] <= now - US_PER_SEC:
            self._msg_ts.popleft()

    def budget(self, now: int) -> int:
        self._prune(now)
        return max(0, self.cfg.max_msgs_per_sec - len(self._msg_ts))

    def consume(self, now: int, n: int = 1) -> bool:
        if self.budget(now) < n:
            self.blocked["rate"] += 1
            return False
        self._msg_ts.extend([now] * n)
        self.sent_log.extend([now] * n)     # full audit trail for invariant tests
        return True

    # ------------------------------------------------------------------ order sizing
    def allowed_qty(self, side: Side, qty: int, price: int, fair_value: float, position: int,
                    open_buy: int, open_sell: int) -> int:
        """Largest qty <= ``qty`` that keeps every hard limit; 0 means do not send."""
        if qty <= 0:
            return 0
        if abs(price - fair_value) > self.cfg.price_band_ticks:
            self.blocked["band"] += 1
            return 0
        if side is Side.BUY:
            room = self.cfg.max_position - (position + open_buy)
        else:
            room = self.cfg.max_position + (position - open_sell)
        if self.mode is RiskMode.REDUCE_ONLY:
            # only orders that move position toward zero, never past it (counting open orders)
            if side is Side.BUY:
                room = min(room, -position - open_buy)
            else:
                room = min(room, position - open_sell)
            if room <= 0:
                self.blocked["reduce_only"] += 1
        allowed = max(0, min(qty, room))
        if allowed < qty and self.mode is RiskMode.NORMAL:
            self.blocked["exposure"] += 1
        return allowed

    def is_stale(self, now: int, last_md_ts: int | None) -> bool:
        return last_md_ts is None or now - last_md_ts > self.cfg.stale_after_us
