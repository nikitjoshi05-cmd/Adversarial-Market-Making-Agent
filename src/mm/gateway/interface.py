"""The single contract between a trading strategy and whatever venue drives it.

A strategy is a reactive object: the venue (simulator, replay tape, or a tournament adapter) pushes
events in timestamp order and the strategy answers with a list of actions. Strategies never read
venue state directly, so the market maker is venue-agnostic: plugging it into the live tournament
only requires a new gateway that translates that venue's messages into these events/actions.
"""
from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

from mm.core.types import Action, Event, FillReport, PlaceOrder, Side, TimeInForce


@runtime_checkable
class Strategy(Protocol):
    name: str

    def on_start(self, ts: int) -> Sequence[Action]: ...

    def on_event(self, event: Event) -> Sequence[Action]: ...


class BaseTrader:
    """Convenience base: client-id generation and fill-driven position tracking."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._cl = 0
        self.position = 0

    def next_id(self) -> int:
        self._cl += 1
        return self._cl

    def on_start(self, ts: int) -> Sequence[Action]:
        return []

    def on_event(self, event: Event) -> Sequence[Action]:
        if isinstance(event, FillReport):
            self.position += int(event.side) * event.qty
        return []

    def market(self, side: Side, qty: int, limit: int) -> PlaceOrder:
        """Marketable IOC order bounded by ``limit`` (protects against sweeping an empty book)."""
        return PlaceOrder(self.next_id(), side, max(1, limit), qty, TimeInForce.IOC)
