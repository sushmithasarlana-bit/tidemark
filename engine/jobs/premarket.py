from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from engine.core import clock
from engine.db.models import KV, Candidate
from engine.db.session import session_scope
from engine.jobs import pipeline
from engine.jobs.common import Ctx, get_ctx, run_job


def _trading_today(ctx: Ctx) -> bool:
    return ctx.cal.is_trading_day(clock.et_date(clock.now()))


def premarket_sweep_body(ctx: Ctx, run_id: int) -> dict:
    """07:30 ET: harvest overnight news since the last close, cluster, score. No orders."""
    if not _trading_today(ctx):
        return {"skipped": "not a trading day"}
    with session_scope() as s:
        ruleset, risk, plan = pipeline.cycle_prologue(ctx, s)
        hours = max(plan.lookback_hours, 20.0)
        m = {"rules_version": ruleset.version, "harvest": pipeline.harvest(ctx, s, plan, ruleset, run_id, hours)}
        s.commit()
        m["score"] = pipeline.score_pending_clusters(ctx, s, ruleset, plan, run_id, hours)
        m["expired"] = pipeline.expire_stale(s)
        return m


def final_sweep_body(ctx: Ctx, run_id: int) -> dict:
    """09:25 ET: refresh candidates and FREEZE the entry plan the 09:35 job will execute."""
    if not _trading_today(ctx):
        return {"skipped": "not a trading day"}
    with session_scope() as s:
        ruleset, risk, plan = pipeline.cycle_prologue(ctx, s)
        m = {"rules_version": ruleset.version, "harvest": pipeline.harvest(ctx, s, plan, ruleset, run_id, 2.0)}
        s.commit()
        m["score"] = pipeline.score_pending_clusters(ctx, s, ruleset, plan, run_id, 24.0)
        m["expired"] = pipeline.expire_stale(s)
        pending = s.execute(select(Candidate).where(Candidate.status == "pending", Candidate.direction == "long")
                            .order_by(Candidate.conviction.desc())).scalars().all()
        capacity = max(0, ruleset.max_position_count)
        ids = [c.id for c in pending][:capacity]
        key = f"entry_plan:{clock.et_date(clock.now())}"
        row = s.get(KV, key)
        if row:
            row.value, row.updated_at = ids, clock.now()
        else:
            s.add(KV(key=key, value=ids, updated_at=clock.now()))
        m["frozen_plan"] = ids
        return m


def open_entries_body(ctx: Ctx, run_id: int) -> dict:
    """09:35 ET (5 min after the open, to skip the opening auction's spreads): execute the frozen plan."""
    now = clock.now()
    if not ctx.cal.is_session_open(now):
        return {"skipped": "market closed"}
    with session_scope() as s:
        ruleset, risk, plan = pipeline.cycle_prologue(ctx, s)
        row = s.get(KV, f"entry_plan:{clock.et_date(now)}")
        ids = list(row.value) if row else None
        m = {"plan_ids": ids, "halted": risk.halted}
        m["entries"] = pipeline.enter_candidates(ctx, s, ruleset, risk, run_id, max_new=8, only_ids=ids)
        return m


def premarket_sweep():
    ctx = get_ctx()
    return run_job("premarket_sweep", lambda rid: premarket_sweep_body(ctx, rid))


def final_sweep():
    ctx = get_ctx()
    return run_job("final_sweep", lambda rid: final_sweep_body(ctx, rid))


def open_entries():
    ctx = get_ctx()
    return run_job("open_entries", lambda rid: open_entries_body(ctx, rid))
