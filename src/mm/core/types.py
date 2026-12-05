"""Domain types shared by the exchange, the simulator and the strategies.

Units (all integers, so accounting is exact):
  * time   : microseconds since simulation start
  * price  : ticks
  * qty    : lots
  * cash   : milli-ticks x lots  (price * qty * CASH_SCALE); fees are integer milli-ticks per lot
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum

CASH_SCALE = 1_000          # milli-ticks per tick
US_PER_SEC = 1_000_000


class Side(IntEnum):
    BUY = 1
    SELL = -1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class TimeInForce(Enum):
    GTC = "GTC"     # rest on the book
    IOC = "IOC"     # match what is possible, cancel the remainder


class RejectReason(Enum):
    POST_ONLY_WOULD_CROSS = "post_only_would_cross"
    INVALID = "invalid"
    UNKNOWN_ORDER = "unknown_order"
    SELF_TRADE = "self_trade"


# ----------------------------------------------------------------------------- actions
@dataclass(frozen=True, slots=True)
class PlaceOrder:
    cl_id: int
    side: Side
    price: int
    qty: int
    tif: TimeInForce = TimeInForce.GTC
    post_only: bool = False


@dataclass(frozen=True, slots=True)
class CancelOrder:
    cl_id: int


@dataclass(frozen=True, slots=True)
class SetTimer:
    delay_us: int
    tag: str = ""


@dataclass(frozen=True, slots=True)
class RequestSnapshot:
    """Pull-style book query (like a REST depth request): the venue answers with a
    ``BookSnapshot`` taken one network hop later and delivered after a second hop. Used by
    participants that only need the book when they decide to act, instead of a streaming feed."""
    tag: str = ""


Action = PlaceOrder | CancelOrder | SetTimer | RequestSnapshot


# ----------------------------------------------------------------------------- events
@dataclass(frozen=True, slots=True)
class BookSnapshot:
    """Top-of-book depth as seen by a participant (already delayed by its feed latency)."""
    ts: int                                 # exchange time the snapshot was taken
    bids: tuple[tuple[int, int], ...]       # (price, qty) best first
    asks: tuple[tuple[int, int], ...]
    trades: tuple["TradePrint", ...] = ()   # public trades since the previous snapshot

    @property
    def best_bid(self) -> int | None:
        return self.bids[0][0] if self.bids else None

    @property
    def best_ask(self) -> int | None:
        return self.asks[0][0] if self.asks else None


@dataclass(frozen=True, slots=True)
class TradePrint:
    ts: int
    price: int
    qty: int
    aggressor: Side


@dataclass(frozen=True, slots=True)
class OrderAck:
    ts: int
    cl_id: int


@dataclass(frozen=True, slots=True)
class OrderReject:
    ts: int
    cl_id: int
    reason: RejectReason


@dataclass(frozen=True, slots=True)
class CancelAck:
    ts: int
    cl_id: int
    remaining: int          # qty that was still resting and is now removed


@dataclass(frozen=True, slots=True)
class CancelReject:
    ts: int
    cl_id: int
    reason: RejectReason


@dataclass(frozen=True, slots=True)
class FillReport:
    """Private execution report sent to one side of a trade."""
    ts: int
    fill_id: int
    cl_id: int
    side: Side
    price: int
    qty: int
    leaves: int             # remaining open qty of the order after this fill
    is_maker: bool
    fee: int                # milli-ticks charged (negative = rebate)


@dataclass(frozen=True, slots=True)
class Timer:
    ts: int
    tag: str = ""


@dataclass(frozen=True, slots=True)
class FundamentalTick:
    """Private signal: only participants entitled to it (informed / snipers) receive it."""
    ts: int
    value: float


Event = (BookSnapshot | OrderAck | OrderReject | CancelAck | CancelReject
         | FillReport | Timer | FundamentalTick)


# ----------------------------------------------------------------------------- exchange-internal
@dataclass(slots=True)
class RestingOrder:
    oid: int
    owner: str
    cl_id: int
    side: Side
    price: int
    qty: int
    remaining: int
    ts: int


@dataclass(frozen=True, slots=True)
class Execution:
    """Public record of one match (ground truth used by analytics / invariant checks)."""
    fill_id: int
    ts: int
    price: int
    qty: int
    aggressor: Side
    maker: str
    taker: str
    maker_cl_id: int
    taker_cl_id: int
    maker_fee: int
    taker_fee: int


@dataclass(slots=True)
class Account:
    cash: int = 0           # milli-ticks
    position: int = 0       # lots
    fees: int = 0           # milli-ticks paid (negative = net rebates)
    volume: int = 0
    fills: int = 0
    extra: dict = field(default_factory=dict)
