"""FastAPI app + scheduler bootstrap. One always-on process."""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

import hmac
import threading

from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy import func, select, text

from engine.config import get_settings
from engine.core import clock, rules
from engine.core.guards import assert_paper
from engine.db.models import Run
from engine.db.session import get_engine, session_scope

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tidemark")

STARTED_AT = time.monotonic()
STATE: dict = {"scheduler": None}


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    assert_paper(s.alpaca_base_url)  # refuses to boot on a live URL
    if not s.dry_run and s.sqlalchemy_url.startswith("sqlite"):
        # a container's disk is wiped on every restart: positions and rules would silently vanish
        raise RuntimeError("DRY_RUN=false requires a real DATABASE_URL (Postgres); refusing to run on SQLite")
    if s.run_migrations_on_boot:
        from engine.db.migrate import run_migrations
        from engine.db.seed import seed

        run_migrations()
        with session_scope() as sess:
            seed(sess)
    try:
        from engine.jobs.scheduler import build_scheduler, log_next_fire_times

        sched = build_scheduler()
        sched.start()
        log_next_fire_times(sched, n=5)
        STATE["scheduler"] = sched
    except ImportError:  # scheduler arrives in a later build step
        log.warning("scheduler module not present; running API only")
    try:
        from engine.jobs.common import get_ctx
        from engine.jobs.stream import start_news_stream

        start_news_stream(get_ctx())
    except Exception:  # noqa: BLE001  the REST harvest still runs without the socket
        log.exception("could not start the news websocket")
    log.info("tidemark engine up (dry_run=%s)", s.dry_run)
    yield
    if STATE["scheduler"] is not None:
        STATE["scheduler"].shutdown(wait=False)


app = FastAPI(title="Tidemark engine", lifespan=lifespan)


def health_payload() -> dict:
    s = get_settings()
    out: dict = {
        "status": "ok",
        "uptime_seconds": round(time.monotonic() - STARTED_AT, 1),
        "now_utc": clock.now().isoformat(),
        "dry_run": s.dry_run,
        "db_dialect": "sqlite" if s.sqlalchemy_url.startswith("sqlite") else "postgresql",
        "paper_endpoint": "paper-api" in s.alpaca_base_url.lower(),
        "alpaca_configured": bool(s.alpaca_key_id and s.alpaca_secret_key),
        "llm_configured": s.llm_configured,
        "llm_provider": s.provider,
        "mail_configured": bool(s.smtp_user and s.smtp_pass),
        "mail_send_via": "https_relay" if s.mail_relay_url else "smtp",
    }
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        out["db"] = "ok"
        with session_scope() as sess:
            last = {}
            rows = sess.execute(
                select(Run.job_name, func.max(Run.started_at)).group_by(Run.job_name)
            ).all()
            for job, ts in rows:
                r = sess.execute(
                    select(Run).where(Run.job_name == job, Run.started_at == ts).limit(1)
                ).scalar_one()
                last[job] = {"started_at": ts.isoformat(), "status": r.status, "error": r.error}
            out["last_run_per_job"] = last
            out["rules_version"] = rules.get_active_ruleset(sess).version
            out["trading_halted"] = bool(rules.get_active_ruleset(sess).trading_halted)
    except Exception as e:  # health must never raise
        out["db"] = f"error: {type(e).__name__}"
        out["status"] = "degraded"
    sched = STATE.get("scheduler")
    out["scheduler"] = "running" if sched is not None and getattr(sched, "running", False) else "not_running"
    return out


@app.get("/health")
def health() -> dict:
    return health_payload()


# ------------------------------------------------------------------ admin (bearer token)
def require_admin(authorization: str | None = Header(default=None)) -> None:
    token = get_settings().admin_token
    if not token:
        raise HTTPException(503, "ADMIN_TOKEN is not configured")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "bad token")


@app.post("/admin/halt", dependencies=[Depends(require_admin)])
def admin_halt() -> dict:
    """Kill switch: open nothing, keep managing exits."""
    v = rules.amend({"trading_halted": True}, source="admin:api", note="POST /admin/halt")
    return {"trading_halted": True, "rules_version": v}


@app.post("/admin/resume", dependencies=[Depends(require_admin)])
def admin_resume() -> dict:
    v = rules.amend({"trading_halted": False}, source="admin:api", note="POST /admin/resume")
    return {"trading_halted": False, "rules_version": v}


_PREFLIGHT_LOCK = threading.Lock()


@app.post("/admin/preflight", dependencies=[Depends(require_admin)])
def admin_preflight(live_order: bool = False) -> dict:
    """Run the pre-flight checklist against the real keys in this environment. live_order=true also places ONE paper order on SPY."""
    from engine import preflight

    if not _PREFLIGHT_LOCK.acquire(blocking=False):
        raise HTTPException(409, "a pre-flight run is already in progress")
    try:
        return preflight.run_checks(live_order=live_order)
    finally:
        _PREFLIGHT_LOCK.release()


@app.post("/admin/order-test", dependencies=[Depends(require_admin)])
def admin_order_test() -> dict:
    """ONE share of SPY bought and sold on the paper account. Refuses when the market is closed."""
    from engine import preflight

    if not _PREFLIGHT_LOCK.acquire(blocking=False):
        raise HTTPException(409, "a pre-flight run is already in progress")
    try:
        return preflight.run_order_test()
    finally:
        _PREFLIGHT_LOCK.release()


@app.post("/admin/run/{job}", dependencies=[Depends(require_admin)])
def admin_run(job: str) -> dict:
    """Trigger a scheduled job now (pre-flight / recovery). Runs in the background."""
    from engine.jobs.scheduler import _jobs

    fn = {name: f for name, f, _ in _jobs()}.get(job)
    if fn is None:
        raise HTTPException(404, f"unknown job {job!r}")
    threading.Thread(target=fn, name=f"manual-{job}", daemon=True).start()
    return {"started": job}
