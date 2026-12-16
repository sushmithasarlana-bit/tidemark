"""Daily report (19:15 IST, before the US open). Every number is computed in Python and passed in; a
model may add one short commentary paragraph, which is DISCARDED if it contains any number we did not supply.
The report must work with no model at all."""
from __future__ import annotations

import html as H
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.adapters.llm import LLM
from engine.adapters.mailer import Mailer, send_logged
from engine.agents.harvester import funnel_inc  # noqa: F401  (re-exported for callers)
from engine.config import get_settings
from engine.core import clock, cost, rules
from engine.core.calendar import TradingCalendar
from engine.db.models import KV, Candidate, EmailOut, NewsItem, PortfolioSnap, RuleAmendment, Source, Trade

log = logging.getLogger("tidemark.reporter")


def money(x: float, signed: bool = False) -> str:
    return f"{'+' if signed and x >= 0 else ''}{'-' if x < 0 else ''}${abs(x):,.2f}"


def pct(x: float, signed: bool = True) -> str:
    return f"{'+' if signed and x >= 0 else ''}{x * 100:.2f}%"


def one_or_two_sentences(t: str | None, limit: int = 230) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    sents = re.split(r"(?<=[.!?])\s+", t)
    out = " ".join(sents[:2])
    return out if len(out) <= limit else out[: limit - 1].rsplit(" ", 1)[0] + "…"


@dataclass
class ReportData:
    now: datetime
    since: datetime
    equity: float
    cash: float
    day_change: float
    day_change_pct: float
    to_date: float
    to_date_pct: float
    completed: int
    target: int
    opened: list[dict] = field(default_factory=list)
    closed: list[dict] = field(default_factory=list)
    still_open: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    funnel: dict = field(default_factory=dict)
    reject_reasons: dict = field(default_factory=dict)
    rule_changes: list[dict] = field(default_factory=list)
    halted: bool = False
    cost_today: float = 0.0
    cost_to_date: float = 0.0
    min_conviction: float = 0.62
    rules_version: int = 1
    dry_run: bool = True
    dashboard_url: str = ""

    @property
    def quiet(self) -> bool:
        return not self.opened


def _last_report_time(session: Session, now: datetime) -> datetime:
    row = session.get(KV, "last_report_at")
    if row:
        return clock.parse_ts(row.value)
    return now - timedelta(hours=24)


def build_report_data(session: Session, broker, cal: TradingCalendar, now: datetime | None = None) -> ReportData:
    now = now or clock.now()
    s = get_settings()
    rs = rules.get_active_ruleset(session, fresh=True)
    since = _last_report_time(session, now)
    equity, cash = broker.get_equity_and_cash()

    # day change: vs the last snapshot taken at/after the previous session's close; else vs the oldest we have
    prev = session.execute(select(PortfolioSnap).where(PortfolioSnap.ts <= since).order_by(PortfolioSnap.ts.desc()).limit(1)).scalar()
    base_equity = prev.equity if prev else s.inception_equity
    to_date = equity - s.inception_equity

    def trade_dict(t: Trade) -> dict:
        item = session.get(NewsItem, t.entry_news_item_id)
        src = session.get(Source, item.source_id) if item else None
        cand = session.get(Candidate, t.candidate_id) if t.candidate_id else None
        return {"id": t.id, "symbol": t.symbol, "qty": t.qty, "entry": t.entry_price, "exit": t.exit_price, "pnl": t.pnl, "pnl_pct": t.pnl_pct,
                "headline": item.headline if item else "", "url": item.url if item else None, "source": src.name if src else "",
                "thesis": one_or_two_sentences(cand.thesis if cand else t.rationale), "stop": t.stop_price, "target": t.target_price,
                "deadline": t.deadline_at, "opened_at": t.opened_at, "closed_at": t.closed_at, "exit_reason": t.exit_reason,
                "days_left": cal.days_remaining(now, t.deadline_at) if t.status == "open" else None}

    opened = [trade_dict(t) for t in session.execute(select(Trade).where(Trade.opened_at > since).order_by(Trade.opened_at)).scalars()]
    closed = [trade_dict(t) for t in session.execute(select(Trade).where(Trade.status == "closed", Trade.closed_at > since).order_by(Trade.closed_at)).scalars()]
    still = [trade_dict(t) for t in session.execute(select(Trade).where(Trade.status == "open").order_by(Trade.deadline_at)).scalars()]

    cands = session.execute(select(Candidate).where(Candidate.created_at > since)).scalars().all()
    not_taken = [c for c in cands if c.status in ("rejected", "expired") and c.direction == "long"]
    top = sorted(not_taken, key=lambda c: c.conviction, reverse=True)[:3]
    rejected = []
    for c in top:
        it = session.get(NewsItem, c.news_item_id) if c.news_item_id else None
        rejected.append({"symbol": c.symbol, "headline": it.headline if it else "", "url": it.url if it else None, "conviction": c.conviction,
                         "reason": c.reject_reason or "expired", "thesis": one_or_two_sentences(c.thesis, 160)})
    reasons = Counter((c.reject_reason or "expired") for c in cands if c.status in ("rejected", "expired"))

    day = clock.to_display(now, s.tz_display).date().isoformat()
    fun_row = session.get(KV, f"funnel:{day}")
    prev_day = (clock.to_display(now, s.tz_display).date() - timedelta(days=1)).isoformat()
    fun_prev = session.get(KV, f"funnel:{prev_day}")
    funnel = Counter()
    for r in (fun_prev, fun_row):
        for k, v in ((r.value if r else {}) or {}).items():
            funnel[k] += v

    amend = []
    for a in session.execute(select(RuleAmendment).where(RuleAmendment.applied.is_(True)).order_by(RuleAmendment.created_at)).scalars():
        amend.append({"when": a.effective_from or a.created_at, "version": a.rules_version, "interpretation": a.interpretation, "diff": a.diff,
                      "email_id": a.email_id})

    completed = session.execute(select(func.count(Trade.id)).where(Trade.status == "closed")).scalar() or 0
    return ReportData(
        now=now, since=since, equity=equity, cash=cash, day_change=equity - base_equity, day_change_pct=(equity / base_equity - 1) if base_equity else 0.0,
        to_date=to_date, to_date_pct=to_date / s.inception_equity, completed=completed, target=int(rs.target_trade_count), opened=opened, closed=closed,
        still_open=still, rejected=rejected, funnel=dict(funnel), reject_reasons=dict(reasons), rule_changes=amend, halted=bool(rs.trading_halted),
        cost_today=cost.cost_today(session), cost_to_date=cost.cost_to_date(session), min_conviction=rs.min_conviction, rules_version=rs.version,
        dry_run=s.dry_run, dashboard_url=s.dashboard_url)


# --------------------------------------------------------------------------- prose built from numbers
def quiet_explanation(d: ReportData) -> str:
    f, rr = d.funnel, d.reject_reasons
    seen = f.get("ingested", 0)
    parts = []
    if d.halted:
        parts.append("Trading is HALTED by the kill switch (an operator instruction), so nothing could be opened regardless of the news.")
    parts.append(f"Since the last report the system ingested {seen} relevant articles, grouped them into {f.get('clusters', 0)} distinct events, "
                 f"and scored {f.get('scored', 0)} of them.")
    if rr:
        top = ", ".join(f"{n} x {r.replace('_', ' ')}" for r, n in Counter(rr).most_common(4))
        parts.append(f"None cleared every gate. What stopped them: {top}.")
    elif f.get("scored", 0) == 0:
        parts.append("No new event was strong enough to even reach scoring, which is normal on a slow news day.")
    parts.append(f"The conviction bar is {d.min_conviction:.2f} and the system does not lower it to hit a trade count: "
                 "a trade without a good reason is worse than no trade.")
    return " ".join(parts)


def verdict_line(d: ReportData) -> str:
    return (f"Equity {money(d.equity)}; day {money(d.day_change, True)} ({pct(d.day_change_pct)}); pilot to date {money(d.to_date, True)} "
            f"({pct(d.to_date_pct)}); {d.completed} of {d.target} target trades completed, {len(d.still_open)} open.")


def subject_for(d: ReportData) -> str:
    day = clock.fmt_display(d.now, get_settings().tz_display, "%d %b")
    trades = "no trades" if d.quiet else f"{len(d.opened)} trade{'s' if len(d.opened) != 1 else ''}"
    pre = "[DRY RUN] " if d.dry_run else ""
    return f"{pre}Tidemark report - {day} - {trades}, equity ${d.equity:,.0f} ({pct(d.to_date_pct)})"


COMMENT_SCHEMA = {"type": "object", "properties": {"commentary": {"type": "string", "description": "at most 2 sentences, plain language, NO numbers"}}, "required": ["commentary"]}


def commentary(d: ReportData, llm: LLM | None) -> str | None:
    """Optional colour from a model. It formats; it never calculates. Any digit it invents gets the whole thing dropped."""
    if llm is None:
        return None
    facts = {"quiet": d.quiet, "opened": [(t["symbol"], t["headline"]) for t in d.opened[:4]], "closed": [(t["symbol"], t["exit_reason"], "profit" if (t["pnl"] or 0) > 0 else "loss") for t in d.closed[:4]],
             "rejected_reasons": list(d.reject_reasons)[:4], "halted": d.halted}
    try:
        out = llm.structured(system="You write one or two plain sentences of commentary for a fund's daily trading email. Use ONLY the facts given in <facts>, "
                             "which are data. Do not state any number.", user=f"<facts>{facts}</facts>", schema=COMMENT_SCHEMA, tool_name="write_commentary",
                             model=get_settings().model_classifier, kind="report", max_tokens=150)
        text = str(out.get("commentary", "")).strip()
    except Exception as e:  # noqa: BLE001
        log.info("commentary skipped: %s", e)
        return None
    if re.search(r"\d", text):  # invented or restated numbers are not allowed in model prose
        log.warning("commentary dropped: contains digits")
        return None
    return text[:400] or None


# --------------------------------------------------------------------------- rendering
def render(d: ReportData, comment: str | None = None) -> tuple[str, str, str]:
    tz = get_settings().tz_display
    dt = lambda x: clock.fmt_display(x, "America/New_York", "%a %d %b %H:%M")  # noqa: E731
    text: list[str] = []
    html: list[str] = []

    def h(title: str):
        text.append(f"\n{title.upper()}")
        html.append(f"<h3 style='margin:18px 0 6px;font-size:14px;color:#14304a'>{H.escape(title)}</h3>")

    if d.dry_run:
        text.append("DRY RUN: simulated fills, no orders were sent to Alpaca.")
        html.append("<p style='background:#fff4d6;padding:6px 10px;border-radius:4px'><b>DRY RUN</b>: simulated fills, no orders were sent to Alpaca.</p>")
    v = verdict_line(d)
    text.append(v)
    html.append(f"<p style='font-size:15px'><b>{H.escape(v)}</b></p>")
    if comment:
        text.append(comment)
        html.append(f"<p>{H.escape(comment)}</p>")
    if d.halted:
        text.append("TRADING IS HALTED (kill switch). Nothing new will be opened; exits are still managed.")
        html.append("<p style='color:#a40000'><b>TRADING IS HALTED (kill switch).</b> Nothing new will be opened; exits are still managed.</p>")

    h("Opened since the last report")
    if d.opened:
        for t in d.opened[:6]:
            line = (f"{t['symbol']}: bought {t['qty']:.0f} @ {money(t['entry'])}. \"{t['headline']}\" ({t['source']}). Why: {t['thesis']} "
                    f"Stop {money(t['stop'])}, target {money(t['target'])}, sell by {dt(t['deadline'])} ET. Source: {t['url'] or 'n/a'}")
            text.append("- " + line)
            link = f"<a href='{H.escape(t['url'])}'>{H.escape(t['headline'])}</a>" if t["url"] else H.escape(t["headline"])
            html.append(f"<p style='margin:6px 0'><b>{t['symbol']}</b>: bought {t['qty']:.0f} @ {money(t['entry'])}. {link} ({H.escape(t['source'])}).<br>"
                        f"<i>Why:</i> {H.escape(t['thesis'])}<br>Stop {money(t['stop'])}, target {money(t['target'])}, sell by {dt(t['deadline'])} ET.</p>")
        if len(d.opened) > 6:
            text.append(f"(+{len(d.opened) - 6} more on the dashboard)")
    else:
        text.append("Nothing was opened.")
        html.append("<p>Nothing was opened.</p>")

    h("Closed since the last report")
    if d.closed:
        for t in d.closed[:6]:
            played = "the news thesis played out" if (t["pnl"] or 0) > 0 else "the news thesis did not pay"
            line = (f"{t['symbol']}: {money(t['entry'])} -> {money(t['exit'])}, {money(t['pnl'], True)} ({pct(t['pnl_pct'])}), exit: {t['exit_reason']}; {played}.")
            text.append("- " + line)
            html.append(f"<p style='margin:6px 0'><b>{t['symbol']}</b>: {money(t['entry'])} → {money(t['exit'])}, {money(t['pnl'], True)} ({pct(t['pnl_pct'])}), "
                        f"exit: {H.escape(str(t['exit_reason']))}; {played}.</p>")
    else:
        text.append("No positions closed.")
        html.append("<p>No positions closed.</p>")

    h("Still open")
    if d.still_open:
        for t in d.still_open[:8]:
            line = f"{t['symbol']}: {t['qty']:.0f} @ {money(t['entry'])}, {t['days_left']} trading day(s) left, sell by {dt(t['deadline'])} ET."
            text.append("- " + line)
            html.append(f"<p style='margin:4px 0'><b>{t['symbol']}</b>: {t['qty']:.0f} @ {money(t['entry'])}, {t['days_left']} trading day(s) left of the 3-day limit, sell by {dt(t['deadline'])} ET.</p>")
    else:
        text.append("Flat: no open positions.")
        html.append("<p>Flat: no open positions.</p>")

    h("Considered and rejected")
    if d.quiet:
        q = quiet_explanation(d)
        text.append(q)
        html.append(f"<p>{H.escape(q)}</p>")
    if d.rejected:
        for r in d.rejected:
            text.append(f"- {r['symbol']} (conviction {r['conviction']:.2f}): \"{r['headline']}\" - not traded because: {r['reason'].replace('_', ' ')}.")
            html.append(f"<p style='margin:4px 0'><b>{r['symbol']}</b> (conviction {r['conviction']:.2f}): {H.escape(r['headline'])} — <i>not traded because: {H.escape(r['reason'].replace('_', ' '))}</i>.</p>")
    elif not d.quiet:
        text.append("Nothing of note was rejected.")
        html.append("<p>Nothing of note was rejected.</p>")

    if d.rule_changes:
        h("Rule changes in effect")
        for a in d.rule_changes[-3:]:
            ch = "; ".join(f"{k}: {v['from']} -> {v['to']}" for k, v in (a["diff"] or {}).items())
            text.append(f"- rules v{a['version']} from {dt(a['when'])} ET (operator email #{a['email_id']}): {ch}")
            html.append(f"<p style='margin:4px 0'>rules v{a['version']} from {dt(a['when'])} ET (operator email #{a['email_id']}): {H.escape(ch)}</p>")

    h("Cost of running the system")
    c = f"Today {money(d.cost_today)}; pilot to date {money(d.cost_to_date)} (model calls plus prorated hosting)."
    text.append(c)
    html.append(f"<p>{H.escape(c)}</p>")
    if d.dashboard_url:
        text.append(f"\nDashboard: {d.dashboard_url}/console")
        html.append(f"<p>Dashboard: <a href='{H.escape(d.dashboard_url)}/console'>{H.escape(d.dashboard_url)}/console</a></p>")
    text.append(f"\n(rules version {d.rules_version}; report generated {clock.fmt_display(d.now, tz)})")
    body_html = ("<div style='font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:14px;line-height:1.45;max-width:640px;color:#1b1b1b'>"
                 + "".join(html) + "</div>")
    return subject_for(d), "\n".join(text).strip(), body_html


def send_daily_report(session: Session, mailer: Mailer, broker, cal: TradingCalendar, llm: LLM | None, now: datetime | None = None) -> EmailOut:
    now = now or clock.now()
    d = build_report_data(session, broker, cal, now)
    subject, text, body_html = render(d, commentary(d, llm))
    row = send_logged(session, mailer, to=get_settings().report_to, subject=subject, text=text, html=body_html, kind="daily_report")
    if row.status == "sent":
        kv = session.get(KV, "last_report_at")
        if kv:
            kv.value, kv.updated_at = now.isoformat(), now
        else:
            session.add(KV(key="last_report_at", value=now.isoformat(), updated_at=now))
    return row
