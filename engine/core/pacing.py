"""Pacing. We want ~20 round trips, but a trade without a good reason is worse than no trade.

DELIBERATE DESIGN CHOICE (read before editing):
    When behind pace the system WIDENS THE SEARCH. It never LOWERS THE BAR.
    `min_conviction` is read from the ruleset and is NEVER reduced by anything in this module.
    Widening means: a longer news lookback, more clusters scored per cycle, bigger feed pulls,
    more frequent polling, and a small novelty allowance for REGULATOR-tier filings only
    (an 8-K is primary-source news that is often 'already known' to wires within minutes).
    Every widening is written to risk_events as 'pacing_widened' with counts before and after.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.core import clock
from engine.core.calendar import TradingCalendar
from engine.core.rules import RuleSet
from engine.db.models import KV, RiskEvent, Run, Trade


@dataclass
class PacingPlan:
    opened: int
    target: int
    expected_by_now: float
    behind: bool
    sessions_remaining: int
    required_per_session: float
    lookback_hours: float = 4.0
    max_clusters_scored: int = 25
    news_limit: int = 50
    poll_minutes: int = 20
    regulator_novelty_boost: float = 1.0

    def knobs(self) -> dict:
        return {"lookback_hours": self.lookback_hours, "max_clusters_scored": self.max_clusters_scored,
                "news_limit": self.news_limit, "poll_minutes": self.poll_minutes, "regulator_novelty_boost": self.regulator_novelty_boost}


BASE = PacingPlan(0, 0, 0, False, 0, 0)
WIDE = {"lookback_hours": 24.0, "max_clusters_scored": 60, "news_limit": 100, "poll_minutes": 10, "regulator_novelty_boost": 1.10}


def compute_pacing(session: Session, ruleset: RuleSet, cal: TradingCalendar, now: datetime | None = None) -> PacingPlan:
    now = now or clock.now()
    target = int(ruleset.target_trade_count)
    opened = session.execute(select(func.count(Trade.id))).scalar() or 0  # round trips committed (open or closed)
    today = clock.et_date(now)
    last_day = clock.et_date(ruleset.flatten_all_by)
    first_run = session.execute(select(func.min(Run.started_at)).where(Run.job_name.in_(["intraday_cycle", "open_entries"]))).scalar()
    first_day = clock.et_date(first_run) if first_run else today
    try:
        planned_days = max(1, cal.trading_days_between(first_day, last_day) + (1 if cal.is_trading_day(first_day) else 0))
        elapsed = max(0, cal.trading_days_between(first_day, today) - (0 if cal.is_trading_day(today) else 0))
        remaining = max(0, cal.trading_days_between(today, last_day) + (1 if cal.is_trading_day(today) and now < cal.session_close(today) else 0))
        frac = 0.0
        if cal.is_trading_day(today):
            o, c = cal.session_open(today), cal.session_close(today)
            frac = min(1.0, max(0.0, (now - o).total_seconds() / (c - o).total_seconds()))
    except RuntimeError:
        planned_days, elapsed, remaining, frac = 4, 0, 1, 0.0
    pace = target / planned_days
    expected = pace * (elapsed + frac)
    behind = remaining > 0 and opened + 1 < expected
    required = (max(0, target - opened) / remaining) if remaining else float(max(0, target - opened))
    plan = PacingPlan(opened, target, round(expected, 2), behind, remaining, round(required, 2))
    if behind:
        for k, v in WIDE.items():
            setattr(plan, k, v)
    return plan


def log_if_widened(session: Session, plan: PacingPlan, now: datetime | None = None) -> bool:
    """Write a 'pacing_widened' risk event (once per ET hour per opened-count) with counts before and after."""
    if not plan.behind:
        return False
    now = now or clock.now()
    key = f"pacing_logged:{clock.to_et(now):%Y-%m-%d-%H}:{plan.opened}"
    if session.get(KV, key):
        return False
    session.add(KV(key=key, value=True, updated_at=now))
    base = PacingPlan(plan.opened, plan.target, plan.expected_by_now, False, plan.sessions_remaining, plan.required_per_session)
    session.add(RiskEvent(ts=now, type="pacing_widened", detail={
        "opened": plan.opened, "target": plan.target, "expected_by_now": plan.expected_by_now,
        "required_per_session": plan.required_per_session, "before": base.knobs(), "after": plan.knobs(),
        "min_conviction_changed": False}, action_taken="widened search; min_conviction NOT reduced"))
    session.flush()
    return True
