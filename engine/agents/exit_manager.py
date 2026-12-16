"""Exit manager. A position exits on the FIRST of:

  * broker-side take-profit / stop (Alpaca handles it; the reconciler books it)
  * its deadline: forced market close from 15:45 ET on the deadline day
  * a rule amendment that invalidates it (shorter max hold, earlier flatten) - deadlines are recomputed
    from the CURRENT ruleset every cycle, so an email takes effect on open positions too
  * thesis invalidation: later news on the same symbol re-scores bearish above the conviction floor
  * the global flatten (R8)
  * the SAFETY SWEEP: anything past deadline_at is closed regardless of any other logic
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.adapters.llm import LLM
from engine.adapters.types import client_order_id_for
from engine.agents.analyst import PortfolioContext, analyse_cluster
from engine.agents.reconcile_core import finalize_trade, record_order
from engine.core import clock
from engine.core.calendar import TradingCalendar
from engine.core.deadlines import effective_deadline, force_close_at
from engine.core.rules import RuleSet
from engine.db.models import KV, NewsCluster, Order, RiskEvent, Trade

log = logging.getLogger("tidemark.exits")


@dataclass
class ExitAction:
    trade_id: int
    symbol: str
    reason: str
    detail: str
    closed: bool


def close_trade(session: Session, broker, trade: Trade, reason: str, detail: str, now: datetime) -> ExitAction:
    """Market-close one position (cancelling its OCO first). Idempotent via a deterministic client_order_id."""
    trade.exit_reason = reason
    cid = client_order_id_for(trade.decision_id or trade.id, "close")
    try:
        o = broker.close_position(trade.symbol, cid)
    except Exception as e:  # noqa: BLE001
        session.add(RiskEvent(ts=now, type="close_failed", detail={"trade_id": trade.id, "symbol": trade.symbol, "error": str(e)[:300]},
                              action_taken="will retry next cycle"))
        log.error("close %s failed: %s", trade.symbol, e)
        return ExitAction(trade.id, trade.symbol, reason, f"close failed: {e}", False)
    if o is None:  # already gone (OCO fired between our check and the cancel); reconcile books it
        return ExitAction(trade.id, trade.symbol, reason, "no position left at broker; reconcile will book the fill", False)
    row = record_order(session, o, decision_id=trade.decision_id, trade_id=trade.id, role="exit_close")
    if o.is_filled and o.filled_avg_price:
        finalize_trade(session, trade, o.filled_avg_price, o.filled_at or now, reason, row)
        return ExitAction(trade.id, trade.symbol, reason, detail, True)
    return ExitAction(trade.id, trade.symbol, reason, detail + " (close order working)", False)


def _oco_live(session: Session, broker, trade: Trade) -> bool:
    if not trade.oco_order_id:
        return False
    row = session.get(Order, trade.oco_order_id)
    try:
        return broker.get_order(row.alpaca_order_id).status in ("new", "accepted", "held", "pending_new", "partially_filled")
    except Exception:  # noqa: BLE001
        return False


def run_exit_checks(session: Session, broker, cal: TradingCalendar, ruleset: RuleSet, llm: LLM | None, ctx: PortfolioContext | None,
                    now: datetime | None = None, run_id: int | None = None, allow_thesis_rescore: bool = True) -> list[ExitAction]:
    now = now or clock.now()
    actions: list[ExitAction] = []
    prices = {}
    open_trades = list(session.execute(select(Trade).where(Trade.status == "open")).scalars())
    if open_trades:
        prices = broker.get_latest_prices(sorted({t.symbol for t in open_trades}))
    for t in open_trades:
        # (a) rules may have changed: recompute the deadline from the current ruleset
        eff, kind = effective_deadline(t.opened_at, ruleset, cal, stored=t.deadline_at)
        if eff < t.deadline_at:
            old = t.deadline_at
            t.deadline_at = eff
            t.deadline_note = f"shortened from {old.isoformat()} to {eff.isoformat()} by rules v{ruleset.version} ({kind})"
            session.add(RiskEvent(ts=now, type="deadline_shortened", detail={"trade_id": t.id, "symbol": t.symbol, "from": old.isoformat(),
                                  "to": eff.isoformat(), "rules_version": ruleset.version}, action_taken="exit moved earlier"))
        deadline_reason = "eod_flat" if (kind == "flatten" or t.deadline_at == ruleset.flatten_all_by) else "time"

        # (b) SAFETY SWEEP: never let a position pass its deadline, whatever else is going on
        if now >= t.deadline_at:
            a = close_trade(session, broker, t, deadline_reason, f"past deadline {t.deadline_at.isoformat()} (safety sweep)", now)
            actions.append(a)
            continue
        # (c) forced close window
        if now >= force_close_at(t.deadline_at):
            actions.append(close_trade(session, broker, t, deadline_reason, f"deadline {t.deadline_at.isoformat()} reached", now))
            continue
        # (d) software backup when broker-side protection is missing
        px = prices.get(t.symbol)
        if px is not None and not _oco_live(session, broker, t):
            if t.stop_price and px.price <= t.stop_price:
                actions.append(close_trade(session, broker, t, "stop", f"price {px.price:.2f} <= stop {t.stop_price:.2f}; no live broker stop", now))
                continue
            if t.target_price and px.price >= t.target_price:
                actions.append(close_trade(session, broker, t, "target", f"price {px.price:.2f} >= target {t.target_price:.2f}; no live broker target", now))
                continue
        # (e) thesis invalidation by later news on the same symbol
        if allow_thesis_rescore and llm is not None and ctx is not None:
            act = _thesis_check(session, broker, t, llm, ruleset, ctx, now, run_id)
            if act:
                actions.append(act)
    session.flush()
    return actions


def _thesis_check(session: Session, broker, t: Trade, llm: LLM, ruleset: RuleSet, ctx: PortfolioContext, now: datetime, run_id: int | None) -> ExitAction | None:
    newer = session.execute(select(NewsCluster).where(NewsCluster.symbol == t.symbol, NewsCluster.first_seen_at > t.opened_at)
                            .order_by(NewsCluster.first_seen_at.desc()).limit(3)).scalars().all()
    for cl in newer:
        if cl.canonical_news_item_id == t.entry_news_item_id:
            continue
        key = f"exitscore:{t.id}:{cl.id}"
        if session.get(KV, key) is not None:
            continue
        session.add(KV(key=key, value=True, updated_at=now))
        a = analyse_cluster(session, cl, llm, ruleset, ctx, None, run_id, now)
        if a.out and a.out.direction == "bearish" and a.conviction >= ruleset.min_conviction:
            return close_trade(session, broker, t, "rule", f"thesis invalidated by newer news (cluster {cl.id}): {a.out.thesis[:200]}", now)
    return None
