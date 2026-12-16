"""Executor: turns an approved candidate into an order. Python decides; the model never touches size.

Order of operations (each step is durable before the next):
  1. decision row first (rules_version, every check, rationale)   2. size + submit with a deterministic client_order_id
  3. poll to fill (90s)   4. trade row with deadline_at + the news link   5. broker-side OCO stop/target
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from engine.adapters.types import OrderInfo, client_order_id_for
from engine.agents.harvester import funnel_inc
from engine.agents.reconcile_core import record_order
from engine.core import clock
from engine.core.calendar import TradingCalendar
from engine.core.reasons import RejectReason
from engine.core.risk import GateResult, RiskStatus, pre_trade_checks
from engine.core.rules import RuleSet
from engine.db.models import Candidate, Decision, NewsItem, RiskEvent, Source, Trade

log = logging.getLogger("tidemark.executor")


@dataclass
class ExecResult:
    candidate_id: int
    decision_id: int
    status: str  # filled|blocked|unfilled|broker_rejected
    trade_id: int | None = None
    reason: str | None = None


def build_rationale(cand: Candidate, item: NewsItem, src: Source, qty: int, price: float, stop: float, target: float,
                    deadline: datetime, ruleset: RuleSet) -> str:
    """R7: auditable on its own: what, why, which headline, which URL, which source, which limits."""
    return (
        f"BUY {qty} {cand.symbol} @ ~${price:,.2f} (rules v{ruleset.version}). "
        f"Headline: \"{item.headline}\" - {src.name} ({src.tier}), published {item.published_at.isoformat()}. "
        f"Source URL: {item.url or 'n/a'}. "
        f"Thesis: {cand.thesis} "
        f"Scores: materiality {cand.materiality:.2f}, novelty {cand.novelty:.2f}, source weight {cand.source_weight:.2f}, "
        f"corroboration {cand.corroboration_count}, conviction {cand.conviction:.2f}. "
        f"Protection: stop ${stop:,.2f}, target ${target:,.2f}. Must be sold by {deadline.isoformat()}."
    )


class Executor:
    def __init__(self, broker, cal: TradingCalendar, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic, fill_timeout: float = 90.0, poll_interval: float = 2.0):
        self.broker, self.cal, self.sleep, self.mono = broker, cal, sleep, monotonic
        self.fill_timeout, self.poll_interval = fill_timeout, poll_interval

    def _wait_for_fill(self, order: OrderInfo) -> OrderInfo:
        start = self.mono()
        while not order.is_terminal and self.mono() - start < self.fill_timeout:
            self.sleep(self.poll_interval)
            order = self.broker.get_order(order.id)
        return order

    def execute(self, session: Session, cand: Candidate, ruleset: RuleSet, risk: RiskStatus, equity: float, cash: float,
                open_symbols: list[str], avg_dollar_vol: float | None, run_id: int | None = None, now: datetime | None = None) -> ExecResult:
        now = now or clock.now()
        item = session.get(NewsItem, cand.news_item_id) if cand.news_item_id else None
        src = session.get(Source, cand.source_id) if cand.source_id else None
        pinfo = self.broker.get_price(cand.symbol) if cand.symbol else None
        price = pinfo.price if pinfo else None

        # price drift since scoring: do not chase a move that is already priced in
        drift_fail = None
        if price and cand.price_at_decision and price > cand.price_at_decision * (1 + ruleset.max_entry_drift_pct):
            drift_fail = f"price {price:.2f} is {price / cand.price_at_decision - 1:.1%} above {cand.price_at_decision:.2f} at scoring (limit {ruleset.max_entry_drift_pct:.1%})"

        gate: GateResult = pre_trade_checks(
            symbol=cand.symbol, news_item_id=cand.news_item_id, conviction=cand.conviction, price=price, equity=equity, cash=cash,
            ruleset=ruleset, risk=risk, cal=self.cal, now=now, open_symbols=open_symbols, avg_dollar_vol=avg_dollar_vol)
        checks = gate.as_json()
        checks.append({"name": "entry price has not run away since scoring", "passed": drift_fail is None, "detail": drift_fail or "ok",
                       "reason": RejectReason.PRICE_MOVED.value if drift_fail else None})
        reason = gate.reason or (RejectReason.PRICE_MOVED if drift_fail else None)

        # 1. the decision row comes FIRST, whether or not we trade
        dec = Decision(candidate_id=cand.id, action="enter" if reason is None else "skip", rules_version=ruleset.version, checks=checks,
                       rationale=(build_rationale(cand, item, src, gate.qty, price, price * (1 - ruleset.per_trade_stop_pct),
                                                  price * (1 + ruleset.per_trade_target_pct), gate.deadline_at, ruleset)
                                  if reason is None else f"SKIP {cand.symbol}: {reason.value}. Thesis: {cand.thesis}"),
                       model=cand.model, created_at=now)
        session.add(dec)
        session.flush()

        if reason is not None:
            cand.status, cand.reject_reason = "rejected", reason.value
            dec.outcome = "blocked"
            session.flush()
            return ExecResult(cand.id, dec.id, "blocked", reason=reason.value)

        qty, stop, target = gate.qty, round(price * (1 - ruleset.per_trade_stop_pct), 2), round(price * (1 + ruleset.per_trade_target_pct), 2)

        # 2. submit with the deterministic idempotency key
        cid = client_order_id_for(dec.id)
        try:
            order = self.broker.submit_market_order(cand.symbol, qty, "buy", cid)
        except Exception as e:  # noqa: BLE001  - do NOT retry blindly
            dec.outcome = "broker_rejected"
            dec.rationale += f" | BROKER ERROR: {str(e)[:300]}"
            cand.status, cand.reject_reason = "rejected", RejectReason.BROKER_REJECTED.value
            session.add(RiskEvent(ts=now, type="order_error", detail={"symbol": cand.symbol, "decision_id": dec.id, "error": str(e)[:500]},
                                  action_taken="recorded on the decision; not retried"))
            session.flush()
            return ExecResult(cand.id, dec.id, "broker_rejected", reason=str(e)[:200])
        entry_row = record_order(session, order, decision_id=dec.id, trade_id=None, role="entry")

        # 3. poll to fill, 90s
        order = self._wait_for_fill(order)
        record_order(session, order, decision_id=dec.id, trade_id=None, role="entry")
        if order.status == "rejected":
            dec.outcome = "broker_rejected"
            cand.status, cand.reject_reason = "rejected", RejectReason.BROKER_REJECTED.value
            session.flush()
            return ExecResult(cand.id, dec.id, "broker_rejected", reason="order rejected by broker")
        if order.filled_qty <= 0:
            try:
                self.broker.cancel_open_orders(cand.symbol)
            except Exception as e:  # noqa: BLE001
                log.warning("cancel after timeout failed: %s", e)
            late = self.broker.get_order(order.id)  # it may have filled in the gap: trust the broker, not our timer
            if late.filled_qty <= 0:
                dec.outcome = "unfilled"
                cand.status, cand.reject_reason = "rejected", RejectReason.UNFILLED.value
                session.flush()
                return ExecResult(cand.id, dec.id, "unfilled", reason="no fill within timeout; order cancelled")
            order = late

        # 4. trade row
        fill_px = float(order.filled_avg_price or price)
        fill_qty = int(order.filled_qty)
        stop, target = round(fill_px * (1 - ruleset.per_trade_stop_pct), 2), round(fill_px * (1 + ruleset.per_trade_target_pct), 2)
        trade = Trade(symbol=cand.symbol, status="open", candidate_id=cand.id, decision_id=dec.id, source_id=cand.source_id,
                      entry_order_id=entry_row.id, entry_news_item_id=item.id, qty=fill_qty, entry_price=fill_px,
                      stop_price=stop, target_price=target, opened_at=order.filled_at or now, deadline_at=gate.deadline_at,
                      rationale=build_rationale(cand, item, src, fill_qty, fill_px, stop, target, gate.deadline_at, ruleset),
                      rules_version=ruleset.version)
        session.add(trade)
        session.flush()
        entry_row.trade_id = trade.id
        dec.trade_id, dec.outcome = trade.id, "filled"
        cand.status = "taken"
        funnel_inc(session, "executed")

        # 5. broker-side protection (survives a dead worker); GTC so it holds overnight
        oco_cid = client_order_id_for(dec.id, "oco")
        for attempt in (1, 2):
            try:
                oco = self.broker.submit_oco_exit(cand.symbol, fill_qty, stop, target, oco_cid)
                if oco.status == "rejected":
                    raise RuntimeError("OCO rejected by broker")
                row = record_order(session, oco, decision_id=dec.id, trade_id=trade.id, role="exit_oco")
                trade.oco_order_id = row.id
                break
            except Exception as e:  # noqa: BLE001
                log.error("OCO attempt %d failed for %s: %s", attempt, cand.symbol, e)
                if attempt == 2:
                    session.add(RiskEvent(ts=now, type="oco_failed", detail={"trade_id": trade.id, "symbol": cand.symbol, "error": str(e)[:300]},
                                          action_taken="no broker-side protection; exit manager enforces stop/target in software each cycle"))
                else:
                    self.sleep(1.0)
        session.flush()
        return ExecResult(cand.id, dec.id, "filled", trade_id=trade.id)
