"""The reusable pieces every job composes: harvest -> score -> enter -> exit -> reconcile."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.agents.analyst import score_cluster
from engine.agents.exit_manager import run_exit_checks
from engine.agents.reconcile_core import reconcile_trades, take_snapshot
from engine.core import clock, rules
from engine.core.pacing import PacingPlan, compute_pacing, log_if_widened
from engine.core.portfolio import build_context
from engine.core.reasons import RejectReason
from engine.core.risk import RiskStatus, evaluate_monitors
from engine.db.models import KV, Candidate, NewsCluster, NewsItem, Trade
from engine.jobs.common import Ctx

log = logging.getLogger("tidemark.pipeline")


def harvest(ctx: Ctx, session: Session, plan: PacingPlan, ruleset, run_id: int | None, lookback_hours: float | None = None) -> dict:
    since = clock.now() - timedelta(hours=lookback_hours or plan.lookback_hours)
    raws, errors = [], []
    with ctx.ingest_lock:
        for src in ctx.sources:
            try:
                raws += src.fetch(since, plan.news_limit)
            except Exception as e:  # noqa: BLE001  one dead source must not stop the cycle
                errors.append(f"{getattr(src, 'name', type(src).__name__)}: {type(e).__name__}: {str(e)[:120]}")
                log.warning("source %s failed: %s", src, e)
        res = ctx.harvester.ingest(session, raws, ruleset, run_id)
    return {"fetched": len(raws), "new_items": len(res.new_items), "new_clusters": len(res.new_clusters),
            "dropped": res.dropped, "source_errors": errors}


def score_pending_clusters(ctx: Ctx, session: Session, ruleset, plan: PacingPlan, run_id: int | None, lookback_hours: float | None = None) -> dict:
    cutoff = clock.now() - timedelta(hours=lookback_hours or plan.lookback_hours)
    clusters = session.execute(
        select(NewsCluster).where(NewsCluster.last_scored_at.is_(None), NewsCluster.first_seen_at >= cutoff)
        .order_by(NewsCluster.corroboration_count.desc(), NewsCluster.first_seen_at.desc()).limit(plan.max_clusters_scored)).scalars().all()
    pctx = build_context(session, ctx.broker)
    out = {"scored": 0, "pending": 0}
    for cl in clusters:
        px = ctx.broker.get_price(cl.symbol)
        cand = score_cluster(session, cl, ctx.llm, ruleset, pctx, plan, run_id, px.price if px else None)
        out["scored"] += 1
        out["pending"] += cand.status == "pending"
    return out


def expire_stale(session: Session, max_age_hours: float = 30.0) -> int:
    cutoff = clock.now() - timedelta(hours=max_age_hours)
    n = 0
    for c in session.execute(select(Candidate).where(Candidate.status == "pending", Candidate.created_at < cutoff)).scalars():
        c.status, c.reject_reason = "expired", RejectReason.EXPIRED.value
        n += 1
    return n


def enter_candidates(ctx: Ctx, session: Session, ruleset, risk: RiskStatus, run_id: int | None, max_new: int = 4,
                     only_ids: list[int] | None = None) -> dict:
    q = select(Candidate).where(Candidate.status == "pending", Candidate.direction == "long").order_by(Candidate.conviction.desc())
    pending = [c for c in session.execute(q).scalars() if only_ids is None or c.id in only_ids]
    res = {"considered": 0, "filled": 0, "blocked": 0, "unfilled": 0, "broker_rejected": 0}
    for cand in pending:
        if res["filled"] >= max_new:
            break
        if risk.halted:  # halted: leave candidates pending; they are NOT rejected for a transient halt
            res["halted"] = True
            break
        equity, cash = ctx.broker.get_equity_and_cash()
        open_syms = [t.symbol for t in session.execute(select(Trade).where(Trade.status == "open")).scalars()]
        adv = ctx.broker.avg_dollar_volume(cand.symbol)
        r = ctx.executor.execute(session, cand, ruleset, risk, equity, cash, open_syms, adv, run_id)
        res["considered"] += 1
        key = r.status if r.status in res else "blocked"
        res[key] += 1
        session.commit()  # each decision is durable before the next
    return res


def manage_exits(ctx: Ctx, session: Session, ruleset, run_id: int | None, allow_thesis: bool = True) -> dict:
    pctx = build_context(session, ctx.broker)
    actions = run_exit_checks(session, ctx.broker, ctx.cal, ruleset, ctx.llm, pctx, run_id=run_id, allow_thesis_rescore=allow_thesis)
    return {"exit_actions": [{"trade": a.trade_id, "symbol": a.symbol, "reason": a.reason, "closed": a.closed} for a in actions]}


def cycle_prologue(ctx: Ctx, session: Session):
    ruleset = rules.get_active_ruleset(session, fresh=True)  # rules are read fresh at the start of every cycle
    equity, _ = ctx.broker.get_equity_and_cash()
    risk = evaluate_monitors(session, ruleset, equity, ctx.cal)
    plan = compute_pacing(session, ruleset, ctx.cal)
    log_if_widened(session, plan)
    return ruleset, risk, plan
