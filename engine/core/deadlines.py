"""Deadline arithmetic shared by the risk gate, executor and exit manager. All UTC."""
from __future__ import annotations

from datetime import datetime, timedelta

from engine.core.calendar import TradingCalendar
from engine.core.rules import RuleSet

# Forced exits begin 15 minutes before the deadline instant (deadline = 16:00 ET close -> 15:45 ET).
FORCE_CLOSE_MARGIN = timedelta(minutes=15)


def effective_deadline(opened_at: datetime, ruleset: RuleSet, cal: TradingCalendar, stored: datetime | None = None) -> tuple[datetime, str]:
    """The earliest of: opened + max_hold trading days (CURRENT rules), the flatten-all instant, and what was stored.
    Returns (deadline, which_one). An amendment that shortens the hold therefore shortens open positions too."""
    options = [("hold", cal.deadline_for(opened_at, ruleset.max_hold_trading_days)), ("flatten", ruleset.flatten_all_by)]
    if stored is not None:
        options.append(("stored", stored))
    kind, eff = min(options, key=lambda x: x[1])
    return eff, kind


def force_close_at(deadline: datetime) -> datetime:
    return deadline - FORCE_CLOSE_MARGIN
