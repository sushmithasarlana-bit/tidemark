"""Cost meter. Every LLM call writes a cost_events row; infra is prorated daily."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.config import get_settings
from engine.core import clock
from engine.db.models import CostEvent, Decision, Trade


def llm_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    prices = get_settings().llm_prices
    pin, pout = prices.get(model, (3.0, 15.0))  # unknown model: assume sonnet-class pricing (conservative)
    return round(input_tokens / 1e6 * pin + output_tokens / 1e6 * pout, 6)


def record_cost(session: Session, *, run_id: int | None, provider: str, model: str, input_tokens: int,
                output_tokens: int, kind: str, usd: float | None = None) -> CostEvent:
    ev = CostEvent(run_id=run_id, provider=provider, model=model, input_tokens=input_tokens, output_tokens=output_tokens,
                   usd=usd if usd is not None else llm_cost_usd(model, input_tokens, output_tokens), kind=kind, created_at=clock.now())
    session.add(ev)
    session.flush()
    return ev


def day_bounds_utc(day: date | None = None, tz: str | None = None) -> tuple[datetime, datetime]:
    z = ZoneInfo(tz or get_settings().tz_display)
    d = day or clock.to_display(clock.now(), z.key).date()
    start = datetime.combine(d, time(0, 0), tzinfo=z)
    return clock.ensure_utc(start), clock.ensure_utc(start + timedelta(days=1))


def _sum(session: Session, start: datetime | None = None, end: datetime | None = None, kinds: tuple[str, ...] | None = None) -> float:
    q = select(func.coalesce(func.sum(CostEvent.usd), 0.0))
    if start:
        q = q.where(CostEvent.created_at >= start)
    if end:
        q = q.where(CostEvent.created_at < end)
    if kinds:
        q = q.where(CostEvent.kind.in_(kinds))
    return float(session.execute(q).scalar() or 0.0)


def llm_spend_today(session: Session) -> float:
    a, b = day_bounds_utc()
    return _sum(session, a, b, ("classify", "analyse", "report", "inbox"))


def daily_infra_usd() -> float:
    s = get_settings()
    return round((s.railway_monthly_usd + s.neon_monthly_usd) / 30.0, 4)


def ensure_infra_line(session: Session, day: date | None = None) -> None:
    """One prorated infra cost row per display-day (idempotent)."""
    a, b = day_bounds_utc(day)
    exists = session.execute(select(func.count(CostEvent.id)).where(CostEvent.kind == "infra", CostEvent.created_at >= a, CostEvent.created_at < b)).scalar()
    if not exists and daily_infra_usd() > 0:
        record_cost(session, run_id=None, provider="infra", model="railway+neon", input_tokens=0, output_tokens=0, kind="infra", usd=daily_infra_usd())


def cost_today(session: Session) -> float:
    ensure_infra_line(session)
    a, b = day_bounds_utc()
    return round(_sum(session, a, b), 4)


def cost_to_date(session: Session) -> float:
    return round(_sum(session), 4)


def cost_per_decision(session: Session) -> float | None:
    n = session.execute(select(func.count(Decision.id))).scalar() or 0
    return round(cost_to_date(session) / n, 4) if n else None


def cost_as_pct_of_pnl(session: Session) -> dict:
    """Cost vs realised gains. If P&L is <= 0 the ratio is meaningless: say so instead of printing nonsense."""
    cost = cost_to_date(session)
    pnl = float(session.execute(select(func.coalesce(func.sum(Trade.pnl), 0.0)).where(Trade.status == "closed")).scalar() or 0.0)
    if pnl <= 0:
        return {"cost": cost, "pnl": pnl, "pct": None, "label": "cost exceeded gains" if cost > 0 else "no gains yet"}
    return {"cost": cost, "pnl": pnl, "pct": round(cost / pnl * 100, 2), "label": f"{cost / pnl * 100:.1f}% of realised gains"}


def spend_by_day_and_kind(session: Session) -> list[dict]:
    rows = session.execute(select(CostEvent.created_at, CostEvent.kind, CostEvent.usd)).all()
    tz = get_settings().tz_display
    out: dict[tuple[str, str], float] = {}
    for ts, kind, usd in rows:
        key = (clock.to_display(ts, tz).date().isoformat(), kind)
        out[key] = out.get(key, 0.0) + usd
    return [{"day": d, "kind": k, "usd": round(v, 4)} for (d, k), v in sorted(out.items())]
