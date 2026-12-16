"""Alpaca adapter (PAPER ONLY). Wraps alpaca-py behind the broker-neutral `Broker` protocol.

Guarantees:
  * boot guard: refuses to construct if the base URL is not a paper-api endpoint
  * idempotency: a duplicate client_order_id returns the existing order, never a second one
  * rate limiting: separate token buckets (150/min) for trading and market data
  * retry: exponential backoff with jitter on 429/5xx/connection errors, max 5 attempts
  * IEX-only data: latest trade falls back to the last minute bar; if neither exists -> None
"""
from __future__ import annotations

import logging
import random
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Callable, TypeVar

import httpx

from engine.adapters.types import (
    AccountInfo, AssetInfo, Bar, OrderInfo, PositionInfo, PriceInfo,
)
from engine.config import get_settings
from engine.core import clock
from engine.core.guards import assert_paper

log = logging.getLogger("tidemark.alpaca")
T = TypeVar("T")

RETRY_STATUS = {429, 500, 502, 503, 504}


class TokenBucket:
    """Refilling token bucket. acquire() blocks until a token is available."""

    def __init__(self, per_minute: int = 150, now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0
        self.tokens = float(per_minute)
        self._now, self._sleep = now, sleep
        self.last = now()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self.lock:
                t = self._now()
                self.tokens = min(self.capacity, self.tokens + (t - self.last) * self.rate)
                self.last = t
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            self._sleep(wait)


def _status_of(exc: Exception) -> int | None:
    sc = getattr(exc, "status_code", None)
    if sc is None:
        resp = getattr(exc, "response", None)
        sc = getattr(resp, "status_code", None)
    return sc


def call_with_retry(fn: Callable[[], T], bucket: TokenBucket | None = None, max_attempts: int = 5,
                    sleep: Callable[[float], None] = time.sleep, base: float = 0.5) -> T:
    last: Exception | None = None
    for attempt in range(max_attempts):
        if bucket:
            bucket.acquire()
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            sc = _status_of(e)
            transient = sc in RETRY_STATUS or isinstance(e, (httpx.TransportError, ConnectionError, TimeoutError))
            if not transient or attempt == max_attempts - 1:
                raise
            delay = base * (2 ** attempt) * (0.5 + random.random())  # exponential + jitter
            log.warning("alpaca transient error (%s) attempt %d/%d, retrying in %.1fs", sc or type(e).__name__, attempt + 1, max_attempts, delay)
            sleep(delay)
    raise last  # pragma: no cover


def _f(x: Any) -> float | None:
    return float(x) if x is not None else None


def _enum(x: Any) -> str:
    return str(getattr(x, "value", x)).lower()


def _order_info(o: Any) -> OrderInfo:
    legs = [_order_info(l) for l in (getattr(o, "legs", None) or [])]
    try:
        raw = o.model_dump(mode="json") if hasattr(o, "model_dump") else dict(o)
    except Exception:  # noqa: BLE001
        raw = {}
    return OrderInfo(
        id=str(o.id), client_order_id=getattr(o, "client_order_id", None), symbol=o.symbol,
        side=_enum(o.side), qty=float(o.qty or 0), type=_enum(getattr(o, "order_type", None) or getattr(o, "type", "")),
        status=_enum(o.status), filled_qty=float(o.filled_qty or 0), filled_avg_price=_f(o.filled_avg_price),
        submitted_at=clock.ensure_utc(o.submitted_at) if getattr(o, "submitted_at", None) else None,
        filled_at=clock.ensure_utc(o.filled_at) if getattr(o, "filled_at", None) else None,
        order_class=_enum(o.order_class) if getattr(o, "order_class", None) else None, legs=legs, raw=raw,
    )


class AlpacaBroker:
    def __init__(self, key_id: str | None = None, secret: str | None = None, base_url: str | None = None):
        s = get_settings()
        self.base_url = (base_url or s.alpaca_base_url).rstrip("/")
        if self.base_url.endswith("/v2"):  # the dashboard shows the endpoint with /v2; the SDK adds it itself
            self.base_url = self.base_url[:-3]
        assert_paper(self.base_url)  # the guard: live trading is forbidden
        self.key_id, self.secret = key_id or s.alpaca_key_id, secret or s.alpaca_secret_key
        self.data_url = s.alpaca_data_url
        if not (self.key_id and self.secret):
            raise RuntimeError("ALPACA_KEY_ID / ALPACA_SECRET_KEY are not set")
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.trading.client import TradingClient

        default = "https://paper-api.alpaca.markets"
        self.trading = TradingClient(self.key_id, self.secret, paper=True,
                                     url_override=None if self.base_url.rstrip("/") == default else self.base_url.rstrip("/"))
        self.data = StockHistoricalDataClient(self.key_id, self.secret)
        self.trade_bucket, self.data_bucket = TokenBucket(150), TokenBucket(150)
        self.stats: Counter[str] = Counter()
        self._price_cache: dict[str, tuple[float, PriceInfo | None]] = {}
        self._http = httpx.Client(timeout=20, headers={"APCA-API-KEY-ID": self.key_id, "APCA-API-SECRET-KEY": self.secret})

    # -------------------------------------------------------------- plumbing
    def _t(self, name: str, fn: Callable[[], T]) -> T:
        self.stats[f"trading.{name}"] += 1
        return call_with_retry(fn, self.trade_bucket)

    def _d(self, name: str, fn: Callable[[], T]) -> T:
        self.stats[f"data.{name}"] += 1
        return call_with_retry(fn, self.data_bucket)

    def data_rest(self, path: str, params: dict | None = None) -> Any:
        """Raw GET against the market-data host (used for the news endpoint)."""
        def go():
            r = self._http.get(f"{self.data_url}{path}", params=params)
            r.raise_for_status()
            return r.json()
        return self._d(f"rest{path}", go)

    def calendar_provider(self):
        from engine.core.calendar import AlpacaCalendarProvider
        return AlpacaCalendarProvider(self.trading)

    # -------------------------------------------------------------- account
    def get_account(self) -> AccountInfo:
        a = self._t("get_account", self.trading.get_account)
        return AccountInfo(equity=float(a.equity), cash=float(a.cash), buying_power=float(a.buying_power or 0),
                           status=_enum(a.status), raw={"account_number": getattr(a, "account_number", None)})

    def get_equity_and_cash(self) -> tuple[float, float]:
        a = self.get_account()
        return a.equity, a.cash

    def is_market_open(self) -> bool:
        return bool(self._t("get_clock", self.trading.get_clock).is_open)

    def get_positions(self) -> list[PositionInfo]:
        rows = self._t("get_positions", self.trading.get_all_positions)
        return [PositionInfo(r.symbol, float(r.qty), float(r.avg_entry_price), _f(r.current_price), _f(r.market_value), _f(r.unrealized_pl)) for r in rows]

    # -------------------------------------------------------------- market data (IEX)
    def get_latest_prices(self, symbols: list[str]) -> dict[str, PriceInfo]:
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockBarsRequest, StockLatestTradeRequest
        from alpaca.data.timeframe import TimeFrame

        out: dict[str, PriceInfo] = {}
        now_m = time.monotonic()
        need = []
        for sym in symbols:
            cached = self._price_cache.get(sym)
            if cached and now_m - cached[0] < 15 and cached[1]:  # 15s quote cache; batch lookups
                out[sym] = cached[1]
            else:
                need.append(sym)
        if need:
            trades = self._d("latest_trade", lambda: self.data.get_stock_latest_trade(
                StockLatestTradeRequest(symbol_or_symbols=need, feed=DataFeed.IEX)))
            for sym, tr in (trades or {}).items():
                out[sym] = PriceInfo(float(tr.price), clock.ensure_utc(tr.timestamp), "trade")
            missing = [s for s in need if s not in out]
            if missing:  # fallback: most recent minute bar
                bars = self._d("minute_bars", lambda: self.data.get_stock_bars(StockBarsRequest(
                    symbol_or_symbols=missing, timeframe=TimeFrame.Minute, start=clock.now() - timedelta(days=5),
                    end=clock.now(), feed=DataFeed.IEX, limit=10000)))
                for sym in missing:
                    rows = (bars.data.get(sym) if bars else None) or []
                    if rows:
                        out[sym] = PriceInfo(float(rows[-1].close), clock.ensure_utc(rows[-1].timestamp), "minute_bar")
            for sym in need:
                self._price_cache[sym] = (now_m, out.get(sym))
        return out  # a symbol with neither trade nor bar is simply absent: callers skip it

    def get_price(self, symbol: str) -> PriceInfo | None:
        return self.get_latest_prices([symbol]).get(symbol)

    def get_latest_trade(self, symbol: str) -> float | None:
        p = self.get_price(symbol)
        return p.price if p else None

    def get_bars(self, symbols: list[str], timeframe: str, start: datetime, end: datetime | None = None) -> dict[str, list[Bar]]:
        from alpaca.data.enums import DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        tf = {"1Min": TimeFrame.Minute, "1Day": TimeFrame.Day, "1Hour": TimeFrame.Hour}[timeframe]
        res = self._d("bars", lambda: self.data.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=symbols, timeframe=tf, start=start, end=end or clock.now(), feed=DataFeed.IEX)))
        out: dict[str, list[Bar]] = {}
        for sym in symbols:
            out[sym] = [Bar(clock.ensure_utc(b.timestamp), float(b.open), float(b.high), float(b.low), float(b.close), float(b.volume))
                        for b in ((res.data.get(sym) if res else None) or [])]
        return out

    def avg_dollar_volume(self, symbol: str, days: int = 20) -> float | None:
        """20-day mean of close*volume on IEX daily bars. Understates consolidated volume (see DECISIONS)."""
        bars = self.get_bars([symbol], "1Day", clock.now() - timedelta(days=days * 2 + 6)).get(symbol, [])[-days:]
        if len(bars) < 5:
            return None
        return sum(b.close * b.volume for b in bars) / len(bars)

    # -------------------------------------------------------------- orders
    def submit_market_order(self, symbol: str, qty: int, side: str, client_order_id: str) -> OrderInfo:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        req = MarketOrderRequest(symbol=symbol, qty=qty, side=OrderSide(side), time_in_force=TimeInForce.DAY, client_order_id=client_order_id)
        return self._submit(req)

    def submit_bracket_order(self, symbol: str, qty: int, take_profit_pct: float, stop_loss_pct: float,
                             client_order_id: str, ref_price: float) -> OrderInfo:
        from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest, StopLossRequest, TakeProfitRequest

        req = MarketOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.BUY, time_in_force=TimeInForce.DAY, order_class=OrderClass.BRACKET,
            take_profit=TakeProfitRequest(limit_price=round(ref_price * (1 + take_profit_pct), 2)),
            stop_loss=StopLossRequest(stop_price=round(ref_price * (1 - stop_loss_pct), 2)), client_order_id=client_order_id)
        return self._submit(req)

    def submit_oco_exit(self, symbol: str, qty: int, stop_price: float, target_price: float, client_order_id: str) -> OrderInfo:
        """Broker-side one-cancels-other sell. GTC so protection survives the overnight and a dead worker."""
        from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest, StopLossRequest, TakeProfitRequest

        req = LimitOrderRequest(
            symbol=symbol, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.GTC, order_class=OrderClass.OCO,
            limit_price=round(target_price, 2), take_profit=TakeProfitRequest(limit_price=round(target_price, 2)),
            stop_loss=StopLossRequest(stop_price=round(stop_price, 2)), client_order_id=client_order_id)
        return self._submit(req)

    def _submit(self, req) -> OrderInfo:
        from alpaca.common.exceptions import APIError

        try:
            o = self._t("submit_order", lambda: self.trading.submit_order(req))
            return _order_info(o)
        except APIError as e:
            # Duplicate client_order_id => the first submission landed. Return it; never place a second.
            if "client_order_id" in str(e).lower() and ("unique" in str(e).lower() or "duplicate" in str(e).lower()):
                existing = self.get_order_by_client_id(req.client_order_id)
                if existing:
                    log.warning("duplicate client_order_id %s: returning existing order %s", req.client_order_id, existing.id)
                    return existing
            raise

    def cancel_open_orders(self, symbol: str | None = None) -> int:
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        req = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[symbol] if symbol else None, nested=False)
        n = 0
        for o in self._t("get_orders", lambda: self.trading.get_orders(req)):
            try:
                self._t("cancel_order", lambda o=o: self.trading.cancel_order_by_id(o.id))
                n += 1
            except Exception as e:  # noqa: BLE001  (already filled/cancelled races are fine)
                log.warning("cancel %s failed: %s", o.id, e)
        if n:  # let the broker release the held shares before a close
            for _ in range(8):
                if not self._t("get_orders", lambda: self.trading.get_orders(req)):
                    break
                time.sleep(0.4)
        return n

    def close_position(self, symbol: str, client_order_id: str | None = None) -> OrderInfo | None:
        from alpaca.common.exceptions import APIError

        self.cancel_open_orders(symbol)  # the OCO exit holds the shares; release first
        try:
            o = self._t("close_position", lambda: self.trading.close_position(symbol))
        except APIError as e:
            if _status_of(e) == 404:
                return None
            raise
        return _order_info(o)

    def close_all_positions(self) -> list[OrderInfo]:
        self.cancel_open_orders(None)
        res = self._t("close_all", lambda: self.trading.close_all_positions(cancel_orders=True))
        out = []
        for r in res or []:
            body = getattr(r, "body", None)
            if body is not None and hasattr(body, "id"):
                out.append(_order_info(body))
        return out

    def get_order(self, order_id: str) -> OrderInfo:
        from alpaca.trading.requests import GetOrderByIdRequest

        return _order_info(self._t("get_order", lambda: self.trading.get_order_by_id(order_id, GetOrderByIdRequest(nested=True))))

    def get_order_by_client_id(self, client_order_id: str) -> OrderInfo | None:
        from alpaca.common.exceptions import APIError

        try:
            return _order_info(self._t("get_order_cid", lambda: self.trading.get_order_by_client_id(client_order_id)))
        except APIError as e:
            if _status_of(e) == 404:
                return None
            raise

    def get_orders(self, status: str = "all", after: datetime | None = None) -> list[OrderInfo]:
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        req = GetOrdersRequest(status=QueryOrderStatus(status), after=after, limit=500, nested=True)
        return [_order_info(o) for o in self._t("get_orders", lambda: self.trading.get_orders(req))]

    def get_activities(self, activity_type: str = "FILL", after: datetime | None = None) -> list[dict[str, Any]]:
        params = {"after": after.isoformat()} if after else None
        return list(self._t("activities", lambda: self.trading.get(f"/account/activities/{activity_type}", params)) or [])

    def get_assets(self) -> list[AssetInfo]:
        from alpaca.trading.enums import AssetClass, AssetStatus
        from alpaca.trading.requests import GetAssetsRequest

        rows = self._t("get_assets", lambda: self.trading.get_all_assets(GetAssetsRequest(status=AssetStatus.ACTIVE, asset_class=AssetClass.US_EQUITY)))
        return [AssetInfo(r.symbol, r.name or "", _enum(r.exchange), bool(r.tradable), bool(r.fractionable), _enum(r.status)) for r in rows]


# ---------------------------------------------------------------- factory
_broker: Any = None


def get_broker():
    """DRY_RUN -> SimBroker (real prices if keys exist, simulated fills, no orders ever leave the box).
    Otherwise the paper AlpacaBroker."""
    global _broker
    if _broker is None:
        s = get_settings()
        assert_paper(s.alpaca_base_url)
        have_keys = bool(s.alpaca_key_id and s.alpaca_secret_key)
        if s.dry_run:
            from engine.adapters.sim import SimBroker

            _broker = SimBroker(data=AlpacaBroker() if have_keys else None)
            log.warning("DRY_RUN=true: using SimBroker; no orders will be sent to Alpaca")
        else:
            _broker = AlpacaBroker()
    return _broker


def set_broker(b: Any) -> None:
    global _broker
    _broker = b
