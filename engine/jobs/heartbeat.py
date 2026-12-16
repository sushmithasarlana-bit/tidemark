from __future__ import annotations

from engine.core import clock
from engine.db.session import session_scope
from engine.jobs.common import get_ctx, run_job


def heartbeat() -> dict | None:
    def body(run_id: int) -> dict:
        ctx = get_ctx()
        m: dict = {"ts": clock.now().isoformat()}
        try:
            eq, cash = ctx.broker.get_equity_and_cash()
            m.update(equity=eq, cash=cash, market_open=ctx.cal.is_session_open(clock.now()))
        except Exception as e:  # noqa: BLE001
            m["broker_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        try:
            from engine.config import get_settings
            from engine.core.pacing import compute_pacing
            from engine.core.rules import get_active_ruleset

            m["dry_run"] = get_settings().dry_run
            with session_scope() as db:
                plan = compute_pacing(db, get_active_ruleset(db, fresh=True), ctx.cal)
                m.update(opened=plan.opened, target=plan.target, sessions_remaining=plan.sessions_remaining,
                         required_per_session=round(plan.required_per_session, 2), behind_pace=plan.behind)
        except Exception as e:  # noqa: BLE001
            m["pacing_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        if ctx.stream is not None:
            m["news_ws_connects"] = ctx.stream.connects
            m["news_ws_last_message"] = ctx.stream.last_message_at.isoformat() if ctx.stream.last_message_at else None
        return m

    return run_job("heartbeat", body, quiet=True)
