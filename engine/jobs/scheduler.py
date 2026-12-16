"""APScheduler. ALL cron is UTC (comments show IST and ET). December = EST (UTC-5), IST = UTC+5:30.

  UTC    IST    ET     job
  12:30  18:00  07:30  premarket_sweep   harvest, cluster, score
  13:45  19:15  08:45  daily_report      email the Operator
  14:25  19:55  09:25  final_sweep       refresh candidates, freeze the entry plan
  14:35  20:05  09:35  open_entries      execute the plan (5 min after the open: skip the opening auction)
  */20 14:30-20:30     intraday_cycle    harvest, score, enter, manage exits
  20:45  02:15  15:45  preclose          deadline exits; 18 Dec global flatten
  21:15  02:45  16:15  reconcile         fills, P&L, source scoring, snapshot
  21:30  03:00  16:30  final_report      post-close summary, sent on the flatten day only
  */10 24h             inbox_poll
  */5  24h             heartbeat; safety_sweep every 5 min inside the session

Jobs are gated on the Alpaca calendar inside the job (holidays/weekends are 'skipped'), not on cron weekday strings.
misfire_grace_time=300 and coalesce=True so a restart does not replay a storm of missed jobs.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from engine.core.clock import ET, IST

log = logging.getLogger("tidemark.scheduler")


def _jobs():
    from engine.jobs import close, heartbeat, intraday, premarket

    jobs = [
        ("premarket_sweep", premarket.premarket_sweep, dict(hour=12, minute=30)),
        ("final_sweep", premarket.final_sweep, dict(hour=14, minute=25)),
        ("open_entries", premarket.open_entries, dict(hour=14, minute=35)),
        ("intraday_cycle", intraday.intraday_cycle, dict(hour="14-20", minute="0,20,40")),
        ("safety_sweep", intraday.safety_sweep, dict(hour="14-21", minute="*/5")),
        ("preclose", close.preclose, dict(hour=20, minute=45)),
        ("reconcile", close.reconcile, dict(hour=21, minute=15)),
        ("heartbeat", heartbeat.heartbeat, dict(minute="*/5")),
    ]
    try:
        from engine.jobs import mail_jobs

        jobs += [("daily_report", mail_jobs.daily_report, dict(hour=13, minute=45)),
                 ("final_report", mail_jobs.final_report, dict(hour=21, minute=30)),
                 ("inbox_poll", mail_jobs.inbox_poll, dict(minute="*/10"))]
    except ImportError:
        log.warning("mail jobs not installed yet")
    return jobs


def build_scheduler() -> BackgroundScheduler:
    sched = BackgroundScheduler(timezone=timezone.utc, job_defaults={"misfire_grace_time": 300, "coalesce": True, "max_instances": 1})
    for name, fn, cron in _jobs():
        sched.add_job(fn, CronTrigger(timezone=timezone.utc, **cron), id=name, name=name, replace_existing=True)
    return sched


def log_next_fire_times(sched, n: int = 5) -> list[dict]:
    """Boot-time proof that timezone handling is right: next fire times in UTC, IST and ET."""
    rows = []
    for job in sorted(sched.get_jobs(), key=lambda j: j.next_run_time or datetime.max.replace(tzinfo=timezone.utc))[:n]:
        t = job.next_run_time
        rows.append({"job": job.id, "utc": t.astimezone(timezone.utc).strftime("%a %d %b %H:%M"),
                     "ist": t.astimezone(IST).strftime("%a %d %b %H:%M"), "et": t.astimezone(ET).strftime("%a %d %b %H:%M")})
        log.info("next fire: %-16s UTC %s | IST %s | ET %s", job.id, rows[-1]["utc"], rows[-1]["ist"], rows[-1]["et"])
    return rows
