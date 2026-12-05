"""Deterministic discrete-event simulation kernel.

Every message travels through a single min-heap keyed by ``(timestamp_us, seq)``; the global
sequence number breaks ties in insertion order, so a run is a pure function of (config, seed).

Latency model (per participant):
  * order entry / private reports: ``order_latency_us`` each way
  * public market data: ``md_latency_us`` with *conflation*: a slow consumer receives the book
    state exactly ``md_latency_us`` old plus every trade print it missed, never a queue of stale
    snapshots. This is what lets fast snipers pick off quotes that a slower maker has not yet
    repriced, the core mechanism of adverse selection.
  * fundamental feed (privileged participants only): ``fundamental_latency_us``
"""
from __future__ import annotations

import heapq
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from mm.core.types import (
    BookSnapshot, CancelOrder, FundamentalTick, PlaceOrder, RequestSnapshot, SetTimer, Side, Timer,
)
from mm.exchange.exchange import Exchange
from mm.gateway.interface import Strategy
from mm.sim.price_process import FundamentalProcess

K_ARRIVE, K_DELIVER, K_MD, K_FUND, K_QUERY = 0, 1, 2, 3, 4


@dataclass
class ParticipantSpec:
    strategy: Strategy
    order_latency_us: int = 1_000
    md_latency_us: int | None = 1_000           # None = no public feed
    fundamental_latency_us: int | None = None    # None = no private fundamental feed


@dataclass
class _SubState:
    last_idx: int = -1
    pending: bool = False


@dataclass
class MarketSample:
    ts: int
    mid: float | None
    fundamental: float
    regime: str


@dataclass
class SimStats:
    events: int = 0
    md_deliveries: int = 0
    messages: int = 0
    exec_context: list[tuple[float | None, float]] = field(default_factory=list)  # (pre-mid, V)


class Simulation:
    def __init__(self, exchange: Exchange, process: FundamentalProcess, horizon_us: int,
                 fundamental_dt_us: int = 100_000, depth: int = 5,
                 sample_dt_us: int = 1_000_000) -> None:
        self.exchange = exchange
        self.process = process
        self.horizon_us = int(horizon_us)
        self.fund_dt = int(fundamental_dt_us)
        self.depth = depth
        self.sample_dt = int(sample_dt_us)
        self.now = 0
        self.participants: dict[str, ParticipantSpec] = {}
        self.samples: list[MarketSample] = []
        self.stats = SimStats()
        self.monitors: list[Callable[["Simulation"], None]] = []
        self._heap: list[tuple] = []
        self._seq = 0
        self._snaps: deque[tuple[int, int, tuple, tuple, tuple]] = deque()  # idx, ts, bids, asks, prints
        self._snap_idx = -1
        self._subs: dict[str, _SubState] = {}
        self._next_sample = 0
        self._draining = False

    # ------------------------------------------------------------------ setup
    def add(self, spec: ParticipantSpec) -> None:
        name = spec.strategy.name
        if name in self.participants:
            raise ValueError(f"duplicate participant {name}")
        self.participants[name] = spec
        if spec.md_latency_us is not None:
            self._subs[name] = _SubState()

    def _push(self, ts: int, kind: int, a=None, b=None) -> None:
        self._seq += 1
        heapq.heappush(self._heap, (ts, self._seq, kind, a, b))

    # ------------------------------------------------------------------ run loop
    def run(self) -> "Simulation":
        for name, spec in self.participants.items():
            self._dispatch_actions(name, spec.strategy.on_start(0))
        self._push(0, K_FUND)
        heap = self._heap
        while heap:
            if heap[0][0] > self.horizon_us:
                break
            ts, _, kind, a, b = heapq.heappop(heap)
            self.now = ts
            self.stats.events += 1
            if kind == K_ARRIVE:
                self._on_arrive(a, b)
            elif kind == K_DELIVER:
                self._deliver(a, b)
            elif kind == K_MD:
                self._on_md(a)
            elif kind == K_QUERY:
                self._on_query(a)
            else:
                self._on_fundamental()
        self._drain()
        return self

    def _drain(self) -> None:
        """Market closed: deliver private reports already in flight (so every participant's
        ledger reconciles with the venue), but accept no new orders and publish no more data."""
        self._draining = True
        while self._heap:
            ts, _, kind, a, b = heapq.heappop(self._heap)
            if kind == K_DELIVER and not isinstance(b, (Timer, FundamentalTick)):
                self.now = ts
                self._deliver(a, b)

    def _deliver(self, owner: str, event) -> None:
        actions = self.participants[owner].strategy.on_event(event)
        if actions:
            self._dispatch_actions(owner, actions)

    def _dispatch_actions(self, owner: str, actions) -> None:
        if self._draining:
            return
        lat = self.participants[owner].order_latency_us
        for act in actions:
            if isinstance(act, SetTimer):
                self._push(self.now + max(1, act.delay_us), K_DELIVER, owner,
                           Timer(self.now + max(1, act.delay_us), act.tag))
            elif isinstance(act, (PlaceOrder, CancelOrder)):
                self.stats.messages += 1
                self._push(self.now + lat, K_ARRIVE, owner, act)
            elif isinstance(act, RequestSnapshot):
                self._push(self.now + lat, K_QUERY, owner, act)
            else:
                raise TypeError(f"unknown action {act!r}")

    def _on_arrive(self, owner: str, msg) -> None:
        ex = self.exchange
        n_exec = len(ex.executions)
        pre_mid = ex.book.mid()
        reports = ex.submit(self.now, owner, msg) if isinstance(msg, PlaceOrder) \
            else ex.cancel(self.now, owner, msg)
        for _ in range(len(ex.executions) - n_exec):
            self.stats.exec_context.append((pre_mid, self.process.value))
        for dest, ev in reports:
            self._push(self.now + self.participants[dest].order_latency_us, K_DELIVER, dest, ev)
        self._snapshot()
        for mon in self.monitors:
            mon(self)

    # ------------------------------------------------------------------ market data
    def _snapshot(self) -> None:
        ex = self.exchange
        if not self._subs:
            ex.drain_prints()
            return
        self._snap_idx += 1
        self._snaps.append((self._snap_idx, self.now, ex.book.depth(Side.BUY, self.depth),
                            ex.book.depth(Side.SELL, self.depth), ex.drain_prints()))
        for name, st in self._subs.items():
            if not st.pending:
                st.pending = True
                self._push(self.now + self.participants[name].md_latency_us, K_MD, name)

    def _on_md(self, name: str) -> None:
        st = self._subs[name]
        lat = self.participants[name].md_latency_us
        cutoff = self.now - lat
        target = None
        # a subscriber's backlog is bounded by its latency window, so this scan is short
        for snap in reversed(self._snaps):
            if snap[0] <= st.last_idx:
                break
            if snap[1] <= cutoff:
                target = snap
                break
        st.pending = False
        if target is None:          # pragma: no cover - cannot happen by construction
            return
        # snapshots are contiguous by index: position of snapshot i is i - first_idx
        first = self._snaps[0][0]
        chunks = []
        for i in range(target[0], st.last_idx, -1):
            p = self._snaps[i - first][4]
            if p:
                chunks.append(p)
        prints = tuple(t for chunk in reversed(chunks) for t in chunk)
        st.last_idx = target[0]
        if self._snap_idx > target[0]:
            nxt = self._snaps[target[0] + 1 - first]
            st.pending = True
            self._push(nxt[1] + lat, K_MD, name)
        self.stats.md_deliveries += 1
        if self.stats.md_deliveries % 64 == 0:
            self._prune()
        self._deliver(name, BookSnapshot(target[1], target[2], target[3], prints))

    def _on_query(self, owner: str) -> None:
        """Book query reached the venue: snapshot now, answer after the return hop. Carries no
        trade prints (those are only on the streaming feed)."""
        ex = self.exchange
        snap = BookSnapshot(self.now, ex.book.depth(Side.BUY, self.depth),
                            ex.book.depth(Side.SELL, self.depth), ())
        self._push(self.now + self.participants[owner].order_latency_us, K_DELIVER, owner, snap)

    def _prune(self) -> None:
        floor = min(st.last_idx for st in self._subs.values())
        while self._snaps and self._snaps[0][0] <= floor and len(self._snaps) > 1:
            self._snaps.popleft()

    # ------------------------------------------------------------------ fundamental
    def _on_fundamental(self) -> None:
        v = self.process.step(self.fund_dt) if self.now > 0 else self.process.value
        for name, spec in self.participants.items():
            if spec.fundamental_latency_us is not None:
                self._push(self.now + spec.fundamental_latency_us, K_DELIVER, name,
                           FundamentalTick(self.now + spec.fundamental_latency_us, v))
        if self.now >= self._next_sample:
            self.samples.append(MarketSample(self.now, self.exchange.book.mid(), v,
                                             self.process.regime.name))
            self._next_sample += self.sample_dt
        self._push(self.now + self.fund_dt, K_FUND)
