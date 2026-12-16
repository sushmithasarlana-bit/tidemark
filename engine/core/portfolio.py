from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.agents.analyst import PortfolioContext
from engine.core import clock
from engine.db.models import Trade


def open_trades(session: Session) -> list[Trade]:
    return list(session.execute(select(Trade).where(Trade.status == "open").order_by(Trade.opened_at)).scalars())


def build_context(session: Session, broker) -> PortfolioContext:
    equity, cash = broker.get_equity_and_cash()
    prices = {p.symbol: p for p in broker.get_positions()}
    rows = []
    for t in open_trades(session):
        px = prices.get(t.symbol)
        mv = (px.market_value if px and px.market_value else t.qty * t.entry_price)
        rows.append({"symbol": t.symbol, "qty": t.qty, "weight_pct": 100 * mv / equity if equity else 0.0,
                     "deadline_at": clock.fmt_display(t.deadline_at, "America/New_York", "%a %d %b %H:%M")})
    return PortfolioContext(equity=equity, cash=cash, positions=rows)
