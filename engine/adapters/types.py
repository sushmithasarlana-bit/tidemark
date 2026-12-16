"""Broker-neutral value types so nothing outside adapters/ touches alpaca-py models."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

_NS = uuid.UUID("6f1d3a52-2b6c-4a8e-9a53-0d1a6c0a7a11")  # Tidemark namespace for uuid5


def client_order_id_for(decision_id: int, suffix: str = "entry") -> str:
    """Deterministic idempotency key. Retrying a submission can never double-fill.

    The entry order is uuid5(decision_id) exactly as the brief specifies; protective exits and
    forced closes derive from the same decision with a suffix so they never collide with it.
    """
    name = f"decision:{decision_id}" if suffix == "entry" else f"decision:{decision_id}:{suffix}"
    return str(uuid.uuid5(_NS, name))


@dataclass
class AccountInfo:
    equity: float
    cash: float
    buying_power: float = 0.0
    status: str = "ACTIVE"
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionInfo:
    symbol: str
    qty: float
    avg_entry_price: float
    current_price: float | None = None
    market_value: float | None = None
    unrealized_pl: float | None = None


@dataclass
class OrderInfo:
    id: str
    client_order_id: str | None
    symbol: str
    side: str
    qty: float
    type: str
    status: str  # new|accepted|partially_filled|filled|canceled|expired|rejected|pending_new ...
    filled_qty: float = 0.0
    filled_avg_price: float | None = None
    submitted_at: datetime | None = None
    filled_at: datetime | None = None
    order_class: str | None = None
    legs: list["OrderInfo"] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_filled(self) -> bool:
        return self.status == "filled"

    @property
    def is_terminal(self) -> bool:
        return self.status in ("filled", "canceled", "expired", "rejected", "done_for_day", "replaced")


@dataclass
class Bar:
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class PriceInfo:
    price: float
    ts: datetime | None
    source: str  # trade|minute_bar


@dataclass
class AssetInfo:
    symbol: str
    name: str
    exchange: str
    tradable: bool
    fractionable: bool
    status: str = "active"


class Broker(Protocol):
    def get_account(self) -> AccountInfo: ...
    def get_positions(self) -> list[PositionInfo]: ...
    def get_equity_and_cash(self) -> tuple[float, float]: ...
    def get_price(self, symbol: str) -> PriceInfo | None: ...
    def get_latest_trade(self, symbol: str) -> float | None: ...
    def get_latest_prices(self, symbols: list[str]) -> dict[str, PriceInfo]: ...
    def get_bars(self, symbols: list[str], timeframe: str, start: datetime, end: datetime | None = None) -> dict[str, list[Bar]]: ...
    def avg_dollar_volume(self, symbol: str, days: int = 20) -> float | None: ...
    def submit_market_order(self, symbol: str, qty: int, side: str, client_order_id: str) -> OrderInfo: ...
    def submit_bracket_order(self, symbol: str, qty: int, take_profit_pct: float, stop_loss_pct: float, client_order_id: str, ref_price: float) -> OrderInfo: ...
    def submit_oco_exit(self, symbol: str, qty: int, stop_price: float, target_price: float, client_order_id: str) -> OrderInfo: ...
    def cancel_open_orders(self, symbol: str | None = None) -> int: ...
    def close_position(self, symbol: str, client_order_id: str | None = None) -> OrderInfo | None: ...
    def close_all_positions(self) -> list[OrderInfo]: ...
    def get_order(self, order_id: str) -> OrderInfo: ...
    def get_order_by_client_id(self, client_order_id: str) -> OrderInfo | None: ...
    def get_orders(self, status: str = "all", after: datetime | None = None) -> list[OrderInfo]: ...
    def get_activities(self, activity_type: str = "FILL", after: datetime | None = None) -> list[dict[str, Any]]: ...
    def get_assets(self) -> list[AssetInfo]: ...
    def calendar_provider(self): ...
