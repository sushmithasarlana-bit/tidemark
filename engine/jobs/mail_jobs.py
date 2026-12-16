from __future__ import annotations

import logging

from engine.adapters.mailer import get_mailer
from engine.agents.inbox import InboxHandler
from engine.agents.reporter import send_daily_report
from engine.config import get_settings
from engine.core import clock, rules
from engine.db.session import session_scope
from engine.jobs.common import get_ctx, run_job

log = logging.getLogger("tidemark.mailjobs")


def _mail_ready() -> bool:
    s = get_settings()
    return bool(s.smtp_user and s.smtp_pass)


def daily_report_body(ctx, mailer, run_id: int, final: bool = False) -> dict:
    """19:15 IST every day of the pilot, trades or not. A day with no email looks like a dead system."""
    s = get_settings()
    today = clock.to_display(clock.now(), s.tz_display).date().isoformat()
    if not final and not (s.pilot_start <= today <= "2026-12-19"):
        return {"skipped": f"outside pilot window ({today})"}
    with session_scope() as sess:
        if final and clock.et_date(clock.now()) != clock.et_date(rules.get_active_ruleset(sess, fresh=True).flatten_all_by):
            return {"skipped": "not the flatten day"}
        row = send_daily_report(sess, mailer, ctx.broker, ctx.cal, ctx.llm)
        return {"status": row.status, "subject": row.subject, "error": row.error}


def daily_report():
    if not _mail_ready():
        return run_job("daily_report", lambda rid: {"skipped": "SMTP not configured"})
    ctx = get_ctx()
    return run_job("daily_report", lambda rid: daily_report_body(ctx, get_mailer(), rid))


def final_report():
    if not _mail_ready():
        return run_job("final_report", lambda rid: {"skipped": "SMTP not configured"}, quiet=True)
    ctx = get_ctx()
    return run_job("final_report", lambda rid: daily_report_body(ctx, get_mailer(), rid, final=True))


def inbox_poll_body(ctx, mailer, run_id: int) -> dict:
    with session_scope() as sess:
        outcomes = InboxHandler(mailer, ctx.llm, ctx.broker, ctx.cal).poll(sess)
        return {"processed": len(outcomes), "kinds": [o.kind for o in outcomes], "applied": [o.version for o in outcomes if o.applied]}


def inbox_poll():
    if not _mail_ready():
        return run_job("inbox_poll", lambda rid: {"skipped": "SMTP/IMAP not configured"}, quiet=True)
    ctx = get_ctx()
    return run_job("inbox_poll", lambda rid: inbox_poll_body(ctx, get_mailer(), rid), quiet=True)
