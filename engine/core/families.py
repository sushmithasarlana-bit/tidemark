"""Client ledger. 12 client accounts hold UNITS of ONE pooled portfolio. No client has its own positions: every client
sees the same trades, scaled. NAV per unit = equity / total units."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.config import get_settings
from engine.db.models import Family, PortfolioSnap, Trade


def total_units(session: Session) -> int:
    return int(session.execute(select(func.sum(Family.units))).scalar() or 0)


def latest_equity(session: Session) -> float | None:
    snap = session.execute(select(PortfolioSnap).order_by(PortfolioSnap.ts.desc()).limit(1)).scalar()
    return snap.equity if snap else None


def inception_nav() -> float:
    return 1.0  # $1.00 per unit at inception: 100,000 units against $100,000


def nav_per_unit(session: Session, equity: float | None = None) -> float | None:
    eq = equity if equity is not None else latest_equity(session)
    tu = total_units(session)
    return eq / tu if (eq is not None and tu) else None


def family_value(session: Session, family_id: int, equity: float | None = None) -> float | None:
    nav = nav_per_unit(session, equity)
    f = session.get(Family, family_id)
    return None if nav is None or f is None else f.units * nav


def family_pnl(session: Session, family_id: int, equity: float | None = None) -> float | None:
    v = family_value(session, family_id, equity)
    f = session.get(Family, family_id)
    return None if v is None else v - f.units * inception_nav()


def family_share_of_trade(session: Session, family_id: int, trade: Trade) -> float | None:
    f = session.get(Family, family_id)
    tu = total_units(session)
    if f is None or not tu or trade.pnl is None:
        return None
    return trade.pnl * f.units / tu


def family_share_fraction(session: Session, family_id: int) -> float:
    f = session.get(Family, family_id)
    tu = total_units(session)
    return f.units / tu if f and tu else 0.0
