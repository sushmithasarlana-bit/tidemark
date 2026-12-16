"""SimBroker: an in-memory paper broker for DRY_RUN and the test suite.

It implements the same `Broker` protocol as AlpacaBroker. Prices are set by the caller or read
through from a real `data` broker (read-only). Market orders fill instantly; OCO exits fill when
`tick()` sees the price cross them. Duplicate client_order_ids return the original order, exactly
as the real adapter does, so idempotency is testable offline.
"""
from __future__ import annotations

import itertools
from datetime import datetime
from typing import Any

from engine.adapters.types import AccountInfo, AssetInfo, Bar, OrderInfo, PositionInfo, PriceInfo
from engine.core import clock

DEFAULT_ASSETS = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AMD", "JPM", "XOM", "PFE", "BA", "NFLX", "INTC", "F"]


class SimBroker:
    def __init__(self, cash: float = 100_000.0, data: Any = None, slippage_bps: float = 0.0):
        self.cash = cash
        self.positions: dict[str, dict[str, float]] = {}
        self.prices: dict[str, float] = {}
        self.adv: dict[str, float] = {}
        self.bars: dict[str, list[Bar]] = {}
        self.assets: list[AssetInfo] | None = None if data is not None else [AssetInfo(s, s, "nasdaq", True, True) for s in DEFAULT_ASSETS]
        self.orders: dict[str, OrderInfo] = {}
        self.by_client: dict[str, str] = {}
        self.fills: list[dict[str, Any]] = []
        self.submit_count = 0
        self.data = data
        self.slip = slippage_bps / 10_000
        self._ids = itertools.count(1)
        self.unfillable: set[str] = set()  # symbols whose market orders never fill (tests the 90s timeout)

    # ---- helpers for tests
    def set_price(self, symbol: str, price: float) -> None:
        self.prices[symbol] = price

    def _px(self, symbol: str) -> float | None:
        if symbol in self.prices:
            return self.prices[symbol]
        if self.data is not None:
            p = self.data.get_price(symbol)
            return p.price if p else None
        return None

    # ---- account
    def get_positions(self) -> list[PositionInfo]:
        out = []
        for s, p in self.positions.items():
            px = self._px(s) or p["avg"]
            out.append(PositionInfo(s, p["qty"], p["avg"], px, px * p["qty"], (px - p["avg"]) * p["qty"]))
        return out

    def get_account(self) -> AccountInfo:
        mv = sum((p.market_value or 0) for p in self.get_positions())
        return AccountInfo(equity=self.cash + mv, cash=self.cash, buying_power=self.cash)

    def get_equity_and_cash(self) -> tuple[float, float]:
        a = self.get_account()
        return a.equity, a.cash

    # ---- data
    def get_price(self, symbol: str) -> PriceInfo | None:
        px = self._px(symbol)
        return PriceInfo(px, clock.now(), "trade") if px else None

    def get_latest_trade(self, symbol: str) -> float | None:
        return self._px(symbol)

    def get_latest_prices(self, symbols: list[str]) -> dict[str, PriceInfo]:
        return {s: p for s in symbols if (p := self.get_price(s))}

    def get_bars(self, symbols: list[str], timeframe: str, start: datetime, end: datetime | None = None) -> dict[str, list[Bar]]:
        if self.bars:
            return {s: [b for b in self.bars.get(s, []) if b.ts >= start and (end is None or b.ts <= end)] for s in symbols}
        if self.data is not None:
            return self.data.get_bars(symbols, timeframe, start, end)
        return {s: [] for s in symbols}

    def avg_dollar_volume(self, symbol: str, days: int = 20) -> float | None:
        if symbol in self.adv:
            return self.adv[symbol]
        if self.data is not None:
            return self.data.avg_dollar_volume(symbol, days)
        return None

    def get_assets(self) -> list[AssetInfo]:
        if self.assets is None and self.data is not None:
            return self.data.get_assets()
        return self.assets or []

    def calendar_provider(self):
        if self.data is not None:
            return self.data.calendar_provider()
        from engine.core.calendar import StaticCalendarProvider
        return StaticCalendarProvider()

    def data_rest(self, path: str, params: dict | None = None) -> Any:
        if self.data is not None:
            return self.data.data_rest(path, params)
        raise RuntimeError("no market-data access configured (dry-run without Alpaca keys)")

    # ---- orders
    def _new(self, symbol: str, side: str, qty: float, typ: str, cid: str | None, status: str, **kw) -> OrderInfo:
        oid = f"sim-{next(self._ids)}"
        o = OrderInfo(id=oid, client_order_id=cid, symbol=symbol, side=side, qty=qty, type=typ, status=status,
                      submitted_at=clock.now(), **kw)
        self.orders[oid] = o
        if cid:
            self.by_client[cid] = oid
        return o

    def _fill(self, o: OrderInfo, px: float) -> None:
        sign = 1 if o.side == "buy" else -1
        o.status, o.filled_qty, o.filled_avg_price, o.filled_at = "filled", o.qty, px, clock.now()
        self.cash -= sign * px * o.qty
        pos = self.positions.get(o.symbol)
        if sign > 0:
            if pos:
                tot = pos["qty"] + o.qty
                pos["avg"] = (pos["avg"] * pos["qty"] + px * o.qty) / tot
                pos["qty"] = tot
            else:
                self.positions[o.symbol] = {"qty": o.qty, "avg": px}
        else:
            if pos:
                pos["qty"] -= o.qty
                if pos["qty"] <= 1e-9:
                    del self.positions[o.symbol]
        self.fills.append({"id": o.id, "symbol": o.symbol, "side": o.side, "qty": o.qty, "price": px, "transaction_time": clock.now().isoformat()})

    def submit_market_order(self, symbol: str, qty: int, side: str, client_order_id: str) -> OrderInfo:
        if client_order_id in self.by_client:
            return self.orders[self.by_client[client_order_id]]
        self.submit_count += 1
        px = self._px(symbol)
        if px is None or symbol in self.unfillable:
            return self._new(symbol, side, qty, "market", client_order_id, "new" if symbol in self.unfillable else "rejected")
        fill_px = round(px * (1 + self.slip * (1 if side == "buy" else -1)), 4)
        if side == "buy" and fill_px * qty > self.cash:
            return self._new(symbol, side, qty, "market", client_order_id, "rejected")
        o = self._new(symbol, side, qty, "market", client_order_id, "new")
        self._fill(o, fill_px)
        return o

    def submit_bracket_order(self, symbol, qty, take_profit_pct, stop_loss_pct, client_order_id, ref_price) -> OrderInfo:
        o = self.submit_market_order(symbol, qty, "buy", client_order_id)
        if o.is_filled:
            self.submit_oco_exit(symbol, qty, ref_price * (1 - stop_loss_pct), ref_price * (1 + take_profit_pct), client_order_id + "-oco")
        return o

    def submit_oco_exit(self, symbol: str, qty: int, stop_price: float, target_price: float, client_order_id: str) -> OrderInfo:
        if client_order_id in self.by_client:
            return self.orders[self.by_client[client_order_id]]
        self.submit_count += 1
        if symbol not in self.positions or self.positions[symbol]["qty"] < qty:
            return self._new(symbol, "sell", qty, "limit", client_order_id, "rejected")
        leg = self._new(symbol, "sell", qty, "stop", None, "new", order_class="oco")
        leg.raw = {"stop_price": round(stop_price, 2)}
        parent = self._new(symbol, "sell", qty, "limit", client_order_id, "new", order_class="oco", legs=[leg])
        parent.raw = {"limit_price": round(target_price, 2)}
        return parent

    def tick(self) -> list[OrderInfo]:
        """Evaluate open OCO exits against current prices. Returns orders filled by this tick."""
        done = []
        for o in list(self.orders.values()):
            if o.order_class != "oco" or o.status != "new" or not o.legs:
                continue
            px = self._px(o.symbol)
            if px is None:
                continue
            stop_leg = o.legs[0]
            if px >= o.raw["limit_price"]:
                self._fill(o, o.raw["limit_price"])
                stop_leg.status = "canceled"
                done.append(o)
            elif px <= stop_leg.raw["stop_price"]:
                self._fill(stop_leg, stop_leg.raw["stop_price"])
                o.status = "canceled"
                done.append(stop_leg)
        return done

    def cancel_open_orders(self, symbol: str | None = None) -> int:
        n = 0
        for o in self.orders.values():
            if o.status == "new" and (symbol is None or o.symbol == symbol):
                o.status = "canceled"
                for l in o.legs:
                    if l.status == "new":
                        l.status = "canceled"
                n += 1
        return n

    def close_position(self, symbol: str, client_order_id: str | None = None) -> OrderInfo | None:
        if client_order_id and client_order_id in self.by_client:
            return self.orders[self.by_client[client_order_id]]
        self.cancel_open_orders(symbol)
        pos = self.positions.get(symbol)
        px = self._px(symbol)
        if not pos or px is None:
            return None
        self.submit_count += 1
        o = self._new(symbol, "sell", pos["qty"], "market", client_order_id, "new")
        self._fill(o, round(px * (1 - self.slip), 4))
        return o

    def close_all_positions(self) -> list[OrderInfo]:
        return [o for s in list(self.positions) if (o := self.close_position(s))]

    def get_order(self, order_id: str) -> OrderInfo:
        return self.orders[order_id]

    def get_order_by_client_id(self, client_order_id: str) -> OrderInfo | None:
        oid = self.by_client.get(client_order_id)
        return self.orders.get(oid) if oid else None

    def get_orders(self, status: str = "all", after: datetime | None = None) -> list[OrderInfo]:
        rows = list(self.orders.values())
        if status == "open":
            rows = [o for o in rows if not o.is_terminal]
        elif status == "closed":
            rows = [o for o in rows if o.is_terminal]
        return rows

    def get_activities(self, activity_type: str = "FILL", after: datetime | None = None) -> list[dict[str, Any]]:
        return list(self.fills)
