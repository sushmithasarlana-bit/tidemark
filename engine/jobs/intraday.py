from __future__ import annotations

from engine.agents.reconcile_core import reconcile_trades, take_snapshot
from engine.core import clock
from engine.db.session import session_scope
from engine.jobs.common import Ctx, get_ctx, run_job
from engine.jobs import pipeline


def intraday_cycle_body(ctx: Ctx, run_id: int) -> dict:
    now = clock.now()
    if not ctx.cal.is_session_open(now):
        return {"skipped": "market closed"}
    with session_scope() as s:
        ruleset, risk, plan = pipeline.cycle_prologue(ctx, s)
        m: dict = {"rules_version": ruleset.version, "halted": risk.halted, "halt_reasons": risk.halt_reasons,
                   "behind_pace": plan.behind, "effective_min_conviction": risk.effective_min_conviction}
        m["harvest"] = pipeline.harvest(ctx, s, plan, ruleset, run_id)
        s.commit()
        m["score"] = pipeline.score_pending_clusters(ctx, s, ruleset, plan, run_id)
        s.commit()
        m["exits"] = pipeline.manage_exits(ctx, s, ruleset, run_id)
        s.commit()
        m["entries"] = pipeline.enter_candidates(ctx, s, ruleset, risk, run_id)
        m["reconcile"] = reconcile_trades(s, ctx.broker)
        take_snapshot(s, ctx.broker)
        return m


def intraday_cycle() -> dict | None:
    ctx = get_ctx()
    return run_job("intraday_cycle", lambda rid: intraday_cycle_body(ctx, rid))


def safety_sweep_body(ctx: Ctx, run_id: int) -> dict:
    """Exit-only pass between cycles: nothing may pass its deadline, whatever else is happening."""
    if not ctx.cal.is_session_open(clock.now()):
        return {"skipped": "market closed"}
    with session_scope() as s:
        from engine.core import rules

        ruleset = rules.get_active_ruleset(s, fresh=True)
        m = pipeline.manage_exits(ctx, s, ruleset, run_id, allow_thesis=False)
        m["reconcile"] = reconcile_trades(s, ctx.broker)
        return m


def safety_sweep() -> dict | None:
    ctx = get_ctx()
    return run_job("safety_sweep", lambda rid: safety_sweep_body(ctx, rid), quiet=True)
