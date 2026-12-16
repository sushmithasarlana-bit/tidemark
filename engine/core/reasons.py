"""Named reject reasons. 'Rejected because of rule X' is a feature: stored on the candidate and
shown in the dashboard's no-trade ledger."""
from __future__ import annotations

from enum import Enum


class RejectReason(str, Enum):
    # pre-trade / sizing
    NO_NEWS_LINK = "R1_no_news_link"
    BAD_DEADLINE = "R2_deadline_outside_window"
    PRICE_BELOW_MIN = "price_below_min"
    ILLIQUID = "illiquid_below_dollar_volume_floor"
    NO_VOLUME_DATA = "no_volume_data"
    NO_PRICE = "no_price_available"
    EXCEEDS_POSITION_CAP = "R3_exceeds_position_cap"
    BREACHES_CASH_FLOOR = "R4_breaches_cash_floor"
    NOT_LONG_ONLY = "R4_not_long_only"
    MAX_POSITIONS = "max_position_count_reached"
    ALREADY_HELD = "already_held_no_pyramiding"
    QTY_ZERO = "qty_below_one_share"
    # judgement / gating
    BELOW_MIN_CONVICTION = "below_min_conviction"
    NO_DIRECTION = "analyst_no_long_thesis"
    DISQUALIFIED = "analyst_disqualified"
    SYMBOL_NOT_IN_ARTICLE = "symbol_not_in_article"
    TRADING_HALTED = "trading_halted"
    DRAWDOWN_HALT = "daily_drawdown_halt"
    MARKET_CLOSED = "market_closed"
    STALE_NEWS = "stale_news"
    PRICE_MOVED = "price_already_ran_since_scoring"
    LOWER_RANK = "lower_ranked_than_available_capacity"
    BROKER_REJECTED = "broker_rejected"
    UNFILLED = "order_not_filled_in_time"
    EXPIRED = "expired_before_execution"
