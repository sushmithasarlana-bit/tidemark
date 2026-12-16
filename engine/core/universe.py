"""Tradable universe: US common stock on a real exchange, tradable + fractionable on Alpaca,
and above the price / dollar-volume floors in the CURRENT ruleset (read at call time)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from engine.core import clock
from engine.core.rules import RuleSet

log = logging.getLogger("tidemark.universe")
US_EXCHANGES = {"nyse", "nasdaq", "amex", "arca", "bats"}  # no OTC


@dataclass
class Liquidity:
    price: float | None
    adv: float | None
    ts: float


class Universe:
    def __init__(self, broker, asset_ttl: float = 6 * 3600, liq_ttl: float = 4 * 3600):
        self.broker, self.asset_ttl, self.liq_ttl = broker, asset_ttl, liq_ttl
        self._assets: set[str] = set()
        self._assets_at = 0.0
        self._liq: dict[str, Liquidity] = {}

    def tradable_symbols(self) -> set[str]:
        if not self._assets or time.monotonic() - self._assets_at > self.asset_ttl:
            self._assets = {a.symbol for a in self.broker.get_assets()
                            if a.tradable and a.fractionable and a.exchange in US_EXCHANGES and "." not in a.symbol}
            self._assets_at = time.monotonic()
            log.info("universe refreshed: %d tradable symbols", len(self._assets))
        return self._assets

    def is_tradable(self, symbol: str) -> bool:
        return symbol in self.tradable_symbols()

    def liquidity(self, symbols: list[str]) -> dict[str, Liquidity]:
        """Batch lookup (one bars call for all stale symbols) to respect the rate limit."""
        t = time.monotonic()
        stale = [s for s in symbols if s not in self._liq or t - self._liq[s].ts > self.liq_ttl]
        if stale:
            bars = self.broker.get_bars(stale, "1Day", clock.now() - timedelta(days=45))
            for s in stale:
                rows = bars.get(s, [])[-20:]
                if len(rows) >= 5:
                    self._liq[s] = Liquidity(rows[-1].close, sum(b.close * b.volume for b in rows) / len(rows), t)
                else:
                    self._liq[s] = Liquidity(rows[-1].close if rows else None, None, t)
        return {s: self._liq[s] for s in symbols if s in self._liq}

    def passes_floors(self, symbol: str, ruleset: RuleSet, liq: dict[str, Liquidity] | None = None) -> bool:
        l = (liq or self.liquidity([symbol])).get(symbol)
        if not l or l.price is None or l.adv is None:
            return False
        return l.price >= ruleset.universe_min_price and l.adv >= ruleset.universe_min_dollar_vol
