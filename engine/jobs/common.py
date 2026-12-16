"""Shared job plumbing: the context object and the run-record wrapper.

A job that raises must not kill the scheduler: run_job catches everything, records status+error.
"""
from __future__ import annotations

import logging
import threading
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.adapters.llm import LLM, get_llm
from engine.adapters.news_sources import AlpacaNews, AlpacaNewsStream, CompanyIR, SecEdgar
from engine.config import get_settings
from engine.core import clock
from engine.core.calendar import TradingCalendar, get_calendar
from engine.core.universe import Universe
from engine.db.models import Run
from engine.db.session import session_scope

log = logging.getLogger("tidemark.jobs")


@dataclass
class Ctx:
    broker: Any
    llm: LLM
    cal: TradingCalendar
    universe: Universe
    harvester: Any
    executor: Any
    sources: list = field(default_factory=list)
    mailer: Any = None
    stream: AlpacaNewsStream | None = None
    ingest_lock: threading.Lock = field(default_factory=threading.Lock)


_ctx: Ctx | None = None


def build_ctx() -> Ctx:
    from engine.adapters.alpaca import get_broker
    from engine.agents.executor import Executor
    from engine.agents.harvester import Harvester

    s = get_settings()
    broker, llm, cal = get_broker(), get_llm(), get_calendar()
    universe = Universe(broker)
    sources: list = []
    sec = None
    have_data = bool(s.alpaca_key_id and s.alpaca_secret_key)
    if have_data:
        sources.append(AlpacaNews(broker))
    try:
        sec = SecEdgar()
        sources.append(sec)
    except Exception as e:  # noqa: BLE001
        log.warning("SEC source unavailable: %s", e)
    sources.append(CompanyIR())
    title_map = None
    if sec is not None:
        try:
            title_map = sec.title_map()
        except Exception as e:  # noqa: BLE001
            log.warning("SEC ticker map unavailable (name matching disabled): %s", e)
    return Ctx(broker=broker, llm=llm, cal=cal, universe=universe, harvester=Harvester(universe, llm, title_map),
               executor=Executor(broker, cal), sources=sources)


def get_ctx() -> Ctx:
    global _ctx
    if _ctx is None:
        _ctx = build_ctx()
    return _ctx


def set_ctx(c: Ctx | None) -> None:
    global _ctx
    _ctx = c


def run_job(name: str, fn: Callable[[int], dict | None], *, quiet: bool = False) -> dict | None:
    """Wrap a job in a runs row. Never raises."""
    with session_scope() as s:
        run = Run(job_name=name, started_at=clock.now(), status="running")
        s.add(run)
        s.flush()
        run_id = run.id
    status, error, metrics = "ok", None, None
    try:
        metrics = fn(run_id)
        if isinstance(metrics, dict) and metrics.get("skipped"):
            status = "skipped"
    except Exception as e:  # noqa: BLE001
        status, error = "error", f"{type(e).__name__}: {e}\n{traceback.format_exc()[-1500:]}"
        log.exception("job %s failed", name)
    with session_scope() as s:
        r = s.get(Run, run_id)
        r.finished_at, r.status, r.error, r.metrics = clock.now(), status, error, metrics
    if not quiet:
        log.info("job %s -> %s %s", name, status, metrics if status != "error" else "")
    return metrics
