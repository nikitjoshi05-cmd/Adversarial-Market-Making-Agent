"""Ground-truth PnL accounting and attribution for one participant.

Everything here is computed from the *venue's* execution log, never from the agent's own ledger,
so it doubles as an independent audit of the agent.

Attribution identity (exact, by telescoping). With fills k = 1..K at prices p_k, signed qty
s_k q_k, reference mid m_k just before fill k, position after fill k = Q_k, final mid m_T:

    PnL_T = cash_T + Q_K m_T
          = sum_k s_k q_k (m_k - p_k)          spread capture  (edge vs mid at the moment of fill)
          - sum_k fee_k                        fees (negative = net rebate)
          + sum_k Q_k (m_{k+1} - m_k)          inventory PnL   (m_{K+1} := m_T)
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

import numpy as np

from mm.core.types import CASH_SCALE, Side
from mm.sim.engine import Simulation


@dataclass(frozen=True)
class AgentFill:
    ts: int
    side: int          # +1 bought, -1 sold
    price: int
    qty: int
    fee: float         # ticks (fee milli-ticks / 1000)
    ref_mid: float     # mid just before the fill
    fundamental: float
    is_maker: bool
    counterparty: str


def agent_fills(sim: Simulation, name: str) -> list[AgentFill]:
    out = []
    for ex, (pre_mid, v) in zip(sim.exchange.executions, sim.stats.exec_context):
        if ex.maker == name:
            side, fee, maker, cp = -int(ex.aggressor), ex.maker_fee, True, ex.taker
        elif ex.taker == name:
            side, fee, maker, cp = int(ex.aggressor), ex.taker_fee, False, ex.maker
        else:
            continue
        ref = pre_mid if pre_mid is not None else float(ex.price)
        out.append(AgentFill(ex.ts, side, ex.price, ex.qty, fee / CASH_SCALE, ref, v, maker, cp))
    return out


class MidSeries:
    """Step-function mid price sampled by the simulator (falls back to fundamental if one-sided)."""

    def __init__(self, sim: Simulation) -> None:
        self.ts = [s.ts for s in sim.samples]
        self.mid = [s.mid if s.mid is not None else s.fundamental for s in sim.samples]
        self.fund = [s.fundamental for s in sim.samples]

    def at(self, ts: int) -> float:
        i = bisect_right(self.ts, ts) - 1
        return self.mid[max(0, min(i, len(self.mid) - 1))]


@dataclass
class Attribution:
    total: float
    spread_capture: float
    fees: float
    inventory: float

    @property
    def residual(self) -> float:
        return self.total - (self.spread_capture - self.fees + self.inventory)


def attribute(fills: list[AgentFill], final_mid: float) -> Attribution:
    cash = spread = fees = inv = 0.0
    pos = 0
    for k, f in enumerate(fills):
        cash += -f.side * f.price * f.qty - f.fee
        spread += f.side * f.qty * (f.ref_mid - f.price)
        fees += f.fee
        pos += f.side * f.qty
        nxt = fills[k + 1].ref_mid if k + 1 < len(fills) else final_mid
        inv += pos * (nxt - f.ref_mid)
    total = cash + pos * final_mid
    return Attribution(total, spread, fees, inv)


def pnl_path(fills: list[AgentFill], mids: MidSeries) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mark-to-market PnL and inventory at every sample time."""
    ts = np.array(mids.ts, dtype=np.int64)
    pnl = np.zeros(len(ts))
    inv = np.zeros(len(ts))
    cash, pos, j = 0.0, 0, 0
    for i, t in enumerate(ts):
        while j < len(fills) and fills[j].ts <= t:
            f = fills[j]
            cash += -f.side * f.price * f.qty - f.fee
            pos += f.side * f.qty
            j += 1
        pnl[i] = cash + pos * mids.mid[i]
        inv[i] = pos
    return ts, pnl, inv


def markouts(fills: list[AgentFill], mids: MidSeries, horizons_s: list[float]) -> dict[str, dict]:
    """Per-lot realised edge  s (m_{t+h} - p)  and adverse move  s (m_{t+h} - m_t)  by horizon."""
    vol = sum(f.qty for f in fills)
    out: dict[str, dict] = {}
    for h in horizons_s:
        hu = int(h * 1_000_000)
        if vol == 0:
            out[f"{h:g}s"] = {"edge": 0.0, "adverse": 0.0}
            continue
        edge = sum(f.side * f.qty * (mids.at(f.ts + hu) - f.price) for f in fills) / vol
        adv = sum(f.side * f.qty * (mids.at(f.ts + hu) - f.ref_mid) for f in fills) / vol
        out[f"{h:g}s"] = {"edge": edge, "adverse": adv}
    return out


def side_name(side: int) -> str:
    return Side(side).name
