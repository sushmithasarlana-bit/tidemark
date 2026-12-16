"""The risk guardian: a deterministic gate every order passes through, plus portfolio monitors.

Nothing here calls a model. Every failure has a NAME (RejectReason) and every monitor trigger writes
a risk_events row the dashboard reads directly.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.core import clock
from engine.core.calendar import TradingCalendar
from engine.core.deadlines import FORCE_CLOSE_MARGIN, effective_deadline
from engine.core.reasons import RejectReason
from engine.core.rules import RuleSet
from engine.core.sizing import position_size
from engine.db.models import KV, RiskEvent, Trade

log = logging.getLogger("tidemark.risk")


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""
    reason: str | None = None


@dataclass
class RiskStatus:
    halted: bool = False
    halt_reasons: list[str] = field(default_factory=list)
    effective_min_conviction: float = 0.62
    drawdown_pct: float = 0.0
    loss_streak: int = 0
    session_open_equity: float | None = None


@dataclass
class GateResult:
    passed: bool
    checks: list[Check]
    reason: RejectReason | None
    qty: int = 0
    deadline_at: datetime | None = None

    def as_json(self) -> list[dict]:
        return [asdict(c) for c in self.checks]


def pre_trade_checks(*, symbol: str, news_item_id: int | None, conviction: float, price: float | None, equity: float, cash: float,
                     ruleset: RuleSet, risk: RiskStatus, cal: TradingCalendar, now: datetime, open_symbols: list[str],
                     avg_dollar_vol: float | None, side: str = "buy", requested_qty: int | None = None) -> GateResult:
    """Runs EVERY check (so the audit drawer shows all marks) and reports the first failure in the brief's order."""
    checks: list[Check] = []

    def add(name: str, ok: bool, detail: str, reason: RejectReason):
        checks.append(Check(name, ok, detail, None if ok else reason.value))

    qty, size_reason = position_size(symbol, price, equity, cash, ruleset, open_symbols, avg_dollar_vol, requested_qty)
    notional = (requested_qty if requested_qty is not None else qty) * (price or 0)

    add("R1 linked to a news item", news_item_id is not None, f"news_item_id={news_item_id}", RejectReason.NO_NEWS_LINK)

    opened_for_deadline = now
    try:
        base_hold = cal.deadline_for(opened_for_deadline, ruleset.max_hold_trading_days)
        deadline, kind = effective_deadline(opened_for_deadline, ruleset, cal)
        ok_day = cal.is_trading_day(clock.et_date(deadline)) or kind == "flatten"
        ok_time = deadline - FORCE_CLOSE_MARGIN > now + FORCE_CLOSE_MARGIN
        add("R2 deadline is a trading day inside the window", ok_day and ok_time,
            f"deadline {deadline.isoformat()} ({kind}); hold-based {base_hold.isoformat()}", RejectReason.BAD_DEADLINE)
    except RuntimeError as e:
        deadline = None
        add("R2 deadline is a trading day inside the window", False, str(e), RejectReason.BAD_DEADLINE)

    cap = ruleset.max_position_pct * equity
    add("R3 position <= max_position_pct of equity", notional <= cap + 1e-9,
        f"${notional:,.0f} vs cap ${cap:,.0f} ({ruleset.max_position_pct:.1%})", RejectReason.EXCEEDS_POSITION_CAP)
    floor = ruleset.cash_floor_pct * equity
    add("R4 cash floor kept; long-only", side == "buy" and cash - notional >= floor - 1e-9,
        f"cash after ${cash - notional:,.0f} vs floor ${floor:,.0f}; side={side}",
        RejectReason.NOT_LONG_ONLY if side != "buy" else RejectReason.BREACHES_CASH_FLOOR)
    add("R5 conviction >= min_conviction", conviction >= risk.effective_min_conviction,
        f"{conviction:.3f} vs {risk.effective_min_conviction:.3f}", RejectReason.BELOW_MIN_CONVICTION)
    add("R6 trading not halted", not risk.halted, "; ".join(risk.halt_reasons) or "running",
        RejectReason.TRADING_HALTED if "kill_switch" in " ".join(risk.halt_reasons) else RejectReason.DRAWDOWN_HALT)
    liq_ok = price is not None and avg_dollar_vol is not None and price >= ruleset.universe_min_price and avg_dollar_vol >= ruleset.universe_min_dollar_vol
    liq_reason = (RejectReason.NO_PRICE if price is None else RejectReason.PRICE_BELOW_MIN if price < ruleset.universe_min_price
                  else RejectReason.NO_VOLUME_DATA if avg_dollar_vol is None else RejectReason.ILLIQUID)
    add("R7 liquidity floors", liq_ok, f"price {price}, 20d avg $vol {avg_dollar_vol}", liq_reason)
    add("position count / no pyramiding / whole shares", size_reason is None or size_reason not in
        (RejectReason.MAX_POSITIONS, RejectReason.ALREADY_HELD, RejectReason.QTY_ZERO),
        size_reason.value if size_reason else f"{qty} shares", size_reason or RejectReason.QTY_ZERO)

    failed = next((c for c in checks if not c.passed), None)
    return GateResult(passed=failed is None, checks=checks, reason=RejectReason(failed.reason) if failed else None,
                      qty=qty if failed is None else 0, deadline_at=deadline)


# ---------------------------------------------------------------- monitors
def _event_today(session: Session, etype: str, now: datetime) -> bool:
    start = clock.ensure_utc(datetime.combine(clock.et_date(now), datetime.min.time(), tzinfo=clock.ET))
    return session.execute(select(RiskEvent.id).where(RiskEvent.type == etype, RiskEvent.ts >= start).limit(1)).first() is not None


def session_open_equity(session: Session, equity: float, cal: TradingCalendar, now: datetime) -> float | None:
    """Equity at (the first reading at/after) the 09:30 ET open. Stored once per session in kv_state."""
    d = clock.et_date(now)
    if not cal.is_trading_day(d) or now < cal.session_open(d):
        return None
    key = f"session_open_equity:{d}"
    row = session.get(KV, key)
    if row is None:
        row = KV(key=key, value=equity, updated_at=now)
        session.add(row)
        session.flush()
    return float(row.value)


def evaluate_monitors(session: Session, ruleset: RuleSet, equity: float, cal: TradingCalendar, now: datetime | None = None) -> RiskStatus:
    now = now or clock.now()
    st = RiskStatus(effective_min_conviction=ruleset.min_conviction)

    # kill switch (rules key; settable by email or POST /admin/halt)
    prev = session.get(KV, "kill_switch_state")
    if ruleset.trading_halted:
        st.halted = True
        st.halt_reasons.append("kill_switch")
    if bool(prev.value if prev else False) != bool(ruleset.trading_halted):
        session.add(RiskEvent(ts=now, type="kill_switch", detail={"halted": bool(ruleset.trading_halted), "rules_version": ruleset.version},
                              action_taken="opens nothing, keeps managing exits" if ruleset.trading_halted else "trading resumed"))
        if prev:
            prev.value, prev.updated_at = bool(ruleset.trading_halted), now
        else:
            session.add(KV(key="kill_switch_state", value=bool(ruleset.trading_halted), updated_at=now))

    # daily drawdown vs the open
    open_eq = session_open_equity(session, equity, cal, now)
    st.session_open_equity = open_eq
    if open_eq:
        st.drawdown_pct = equity / open_eq - 1
        if st.drawdown_pct <= -ruleset.max_daily_loss_pct:
            st.halted = True
            st.halt_reasons.append("daily_drawdown")
            if not _event_today(session, "daily_drawdown_halt", now):
                session.add(RiskEvent(ts=now, type="daily_drawdown_halt", detail={"equity": equity, "session_open_equity": open_eq,
                            "drawdown_pct": round(st.drawdown_pct, 4), "limit_pct": ruleset.max_daily_loss_pct},
                            action_taken="new entries halted for the rest of the session; exits continue"))

    # consecutive losses -> raise the conviction bar for the rest of the session
    d = clock.et_date(now)
    if cal.is_trading_day(d):
        since = cal.session_open(d)
        closes = session.execute(select(Trade).where(Trade.status == "closed", Trade.closed_at >= since).order_by(Trade.closed_at.desc()).limit(10)).scalars().all()
        streak = 0
        for t in closes:
            if (t.pnl or 0) < 0:
                streak += 1
            else:
                break
        st.loss_streak = streak
        if streak >= ruleset.consecutive_loss_trigger:
            st.effective_min_conviction = round(ruleset.min_conviction + ruleset.consecutive_loss_conviction_bump, 4)
            key = f"loss_streak_logged:{d}:{streak}"
            if session.get(KV, key) is None:
                session.add(KV(key=key, value=True, updated_at=now))
                session.add(RiskEvent(ts=now, type="consecutive_losses", detail={"streak": streak, "min_conviction_from": ruleset.min_conviction,
                            "min_conviction_to": st.effective_min_conviction}, action_taken="conviction bar raised for the rest of the session"))
    session.flush()
    return st
