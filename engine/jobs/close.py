from __future__ import annotations

import logging

from sqlalchemy import select

from engine.agents.reconcile_core import reconcile_trades, take_snapshot
from engine.core import clock, rules
from engine.core.deadlines import force_close_at
from engine.db.models import RiskEvent, Trade
from engine.db.session import session_scope
from engine.jobs import pipeline
from engine.jobs.common import Ctx, get_ctx, run_job

log = logging.getLogger("tidemark.close")


def preclose_body(ctx: Ctx, run_id: int) -> dict:
    """15:45 ET: deadline exits; on the flatten day, close_all_positions() (exit_reason 'eod_flat')."""
    now = clock.now()
    if not ctx.cal.is_session_open(now):
        return {"skipped": "market closed"}
    with session_scope() as s:
        ruleset = rules.get_active_ruleset(s, fresh=True)
        m = pipeline.manage_exits(ctx, s, ruleset, run_id, allow_thesis=False)
        s.commit()
        if now >= force_close_at(ruleset.flatten_all_by):
            # global flatten (R8): book what we know, then sweep anything left at the broker
            m["flatten"] = True
            for t in s.execute(select(Trade).where(Trade.status == "open")).scalars():
                from engine.agents.exit_manager import close_trade
                close_trade(s, ctx.broker, t, "eod_flat", "global flatten (R8)", now)
            left = ctx.broker.close_all_positions()
            if left:
                s.add(RiskEvent(ts=now, type="flatten_sweep", detail={"symbols": [o.symbol for o in left]}, action_taken="closed positions not tied to a trade row"))
        m["reconcile"] = reconcile_trades(s, ctx.broker)
        return m


def preclose():
    ctx = get_ctx()
    return run_job("preclose", lambda rid: preclose_body(ctx, rid))


def reconcile_body(ctx: Ctx, run_id: int) -> dict:
    """16:15 ET: fills, realised P&L, source scoring, shadow book, portfolio snapshot, infra cost line."""
    with session_scope() as s:
        m = {"reconcile": reconcile_trades(s, ctx.broker)}
        snap = take_snapshot(s, ctx.broker)
        m["equity"], m["cash"] = snap.equity, snap.cash
        s.commit()
        try:
            from engine.agents.scorer import run_scoring

            m["scoring"] = run_scoring(s, ctx.broker, ctx.cal)
        except ImportError:
            m["scoring"] = "scorer not installed"
        from engine.core import cost

        cost.ensure_infra_line(s)
        return m


def reconcile():
    ctx = get_ctx()
    return run_job("reconcile", lambda rid: reconcile_body(ctx, rid))
