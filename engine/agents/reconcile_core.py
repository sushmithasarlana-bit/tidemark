"""Finalising trades and reconciling against the broker. The reconciler is the only source of truth on fills."""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.adapters.types import OrderInfo
from engine.core import clock
from engine.db.models import Order, PortfolioSnap, RiskEvent, Trade

log = logging.getLogger("tidemark.reconcile")


def record_order(session: Session, o: OrderInfo, *, decision_id: int | None, trade_id: int | None, role: str) -> Order:
    existing = session.execute(select(Order).where(Order.client_order_id == o.client_order_id)).scalar() if o.client_order_id else None
    row = existing or Order(symbol=o.symbol, side=o.side, qty=o.qty, type=o.type, submitted_at=o.submitted_at or clock.now(), status=o.status)
    row.decision_id, row.trade_id, row.role = decision_id, trade_id, role
    row.alpaca_order_id, row.client_order_id = o.id, o.client_order_id
    row.status, row.filled_qty, row.filled_avg_price = o.status, o.filled_qty, o.filled_avg_price
    row.raw = {k: v for k, v in (o.raw or {}).items() if k != "legs"}
    if existing is None:
        session.add(row)
    session.flush()
    return row


def finalize_trade(session: Session, trade: Trade, exit_price: float, closed_at: datetime, reason: str, exit_order_row: Order | None = None) -> Trade:
    trade.exit_price = exit_price
    trade.closed_at = clock.ensure_utc(closed_at)
    trade.exit_reason = reason
    trade.pnl = round((exit_price - trade.entry_price) * trade.qty, 2)
    trade.pnl_pct = round(exit_price / trade.entry_price - 1, 5) if trade.entry_price else 0.0
    trade.status = "closed"
    if exit_order_row is not None:
        trade.exit_order_id = exit_order_row.id
    session.flush()
    log.info("trade %s %s closed: %s pnl $%.2f (%.2f%%)", trade.id, trade.symbol, reason, trade.pnl, trade.pnl_pct * 100)
    return trade


def reconcile_trades(session: Session, broker, now: datetime | None = None) -> dict:
    """Close out trades whose exit actually filled at the broker (OCO leg or our own forced close)."""
    now = now or clock.now()
    summary = {"closed": 0, "still_open": 0, "orphans": 0}
    positions = {p.symbol: p for p in broker.get_positions()}
    for t in session.execute(select(Trade).where(Trade.status == "open")).scalars().all():
        done = False
        # 1. broker-side OCO exit
        if t.oco_order_id:
            oco = session.get(Order, t.oco_order_id)
            try:
                o = broker.get_order(oco.alpaca_order_id)
            except Exception as e:  # noqa: BLE001
                log.warning("cannot read OCO %s: %s", oco.alpaca_order_id, e)
                o = None
            if o is not None:
                record_order(session, o, decision_id=oco.decision_id, trade_id=t.id, role="exit_oco")
                if o.is_filled and o.filled_avg_price:
                    finalize_trade(session, t, o.filled_avg_price, o.filled_at or now, "target", oco)
                    done = True
                else:
                    leg = next((l for l in o.legs if l.is_filled and l.filled_avg_price), None)
                    if leg:
                        finalize_trade(session, t, leg.filled_avg_price, leg.filled_at or now, "stop", oco)
                        done = True
        # 2. our own forced close
        if not done and t.exit_order_id is None:
            row = session.execute(select(Order).where(Order.trade_id == t.id, Order.role == "exit_close").order_by(Order.id.desc())).scalars().first()
        else:
            row = None
        if not done and row is not None:
            try:
                o = broker.get_order(row.alpaca_order_id)
                record_order(session, o, decision_id=row.decision_id, trade_id=t.id, role="exit_close")
                if o.is_filled and o.filled_avg_price:
                    finalize_trade(session, t, o.filled_avg_price, o.filled_at or now, t.exit_reason or "time", row)
                    done = True
            except Exception as e:  # noqa: BLE001
                log.warning("cannot read close order %s: %s", row.alpaca_order_id, e)
        # 3. position vanished with no fill evidence we could read: use the activity feed rather than guess
        if not done and t.symbol not in positions and t.opened_at < now:
            fills = [a for a in broker.get_activities("FILL", t.opened_at) if a.get("symbol") == t.symbol and a.get("side") == "sell"]
            if fills:
                f = fills[-1]
                finalize_trade(session, t, float(f["price"]), clock.parse_ts(f["transaction_time"]), t.exit_reason or "rule")
                done = True
            else:
                session.add(RiskEvent(ts=now, type="position_missing", detail={"trade_id": t.id, "symbol": t.symbol},
                                      action_taken="no position at broker and no sell fill found; left open for manual review"))
        summary["closed" if done else "still_open"] += 1
    tracked = {t.symbol for t in session.execute(select(Trade).where(Trade.status == "open")).scalars()}
    for sym in positions:
        if sym not in tracked:
            summary["orphans"] += 1
            session.add(RiskEvent(ts=now, type="orphan_position", detail={"symbol": sym, "qty": positions[sym].qty},
                                  action_taken="held at broker with no open trade row; flagged (flattened at close)"))
    session.flush()
    return summary


def take_snapshot(session: Session, broker, now: datetime | None = None) -> PortfolioSnap:
    now = now or clock.now()
    equity, cash = broker.get_equity_and_cash()
    spy = None
    try:
        p = broker.get_price("SPY")
        spy = p.price if p else None
    except Exception as e:  # noqa: BLE001
        log.warning("SPY price unavailable: %s", e)
    snap = PortfolioSnap(ts=now, equity=equity, cash=cash, benchmark_spy=spy,
                         positions=[{"symbol": p.symbol, "qty": p.qty, "avg": p.avg_entry_price, "price": p.current_price, "value": p.market_value}
                                    for p in broker.get_positions()])
    session.add(snap)
    session.flush()
    return snap
