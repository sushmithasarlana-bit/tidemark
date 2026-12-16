"""Position sizing. Returns (qty, reject_reason). First failure wins, in the brief's order:

  1 price >= universe_min_price      2 20d avg dollar volume >= floor    3 notional <= max_position_pct*equity
  4 cash after fill >= cash floor    5 open positions < max count        6 symbol not already held
  7 qty >= 1 after flooring
"""
from __future__ import annotations

import math
from typing import Iterable

from engine.adapters.types import PositionInfo
from engine.core.reasons import RejectReason
from engine.core.rules import RuleSet


def intended_qty(price: float, equity: float, ruleset: RuleSet) -> int:
    """Whole shares for the intended position: target_position_pct of equity, never above the cap."""
    pct = min(ruleset.target_position_pct, ruleset.max_position_pct)
    return math.floor(pct * equity / price) if price > 0 else 0


def position_size(
    symbol: str,
    price: float | None,
    equity: float,
    cash: float,
    ruleset: RuleSet,
    open_positions: Iterable[PositionInfo | str],
    avg_dollar_vol: float | None = None,
    requested_qty: int | None = None,
) -> tuple[int, RejectReason | None]:
    held = {p.symbol if hasattr(p, "symbol") else p for p in open_positions}
    if price is None or price <= 0:
        return 0, RejectReason.NO_PRICE
    # 1 price floor
    if price < ruleset.universe_min_price:
        return 0, RejectReason.PRICE_BELOW_MIN
    # 2 liquidity floor (no data = no trade; we do not guess)
    if avg_dollar_vol is None:
        return 0, RejectReason.NO_VOLUME_DATA
    if avg_dollar_vol < ruleset.universe_min_dollar_vol:
        return 0, RejectReason.ILLIQUID
    qty = requested_qty if requested_qty is not None else intended_qty(price, equity, ruleset)
    notional = qty * price
    # 3 position cap (strict; 10.01% is rejected, never trimmed silently)
    if notional > ruleset.max_position_pct * equity + 1e-9:
        return 0, RejectReason.EXCEEDS_POSITION_CAP
    # 4 cash floor
    if cash - notional < ruleset.cash_floor_pct * equity - 1e-9:
        return 0, RejectReason.BREACHES_CASH_FLOOR
    # 5 count
    if len(held) >= ruleset.max_position_count:
        return 0, RejectReason.MAX_POSITIONS
    # 6 no pyramiding
    if symbol in held:
        return 0, RejectReason.ALREADY_HELD
    # 7 whole shares
    if qty < 1:
        return 0, RejectReason.QTY_ZERO
    return int(qty), None
