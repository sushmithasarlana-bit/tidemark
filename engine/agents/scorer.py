"""Source reliability learning.

Real outcome of a closed trade, normalised:  pnl_pct > +0.5% -> 1.0 ; < -0.5% -> 0.0 ; else 0.5
    w_new = w_old + alpha * (outcome - w_old),  alpha = 0.25, clamped to [0.1, 0.95]
Multi-source clusters split the update by how early each source reported (first reporter: most credit AND blame).

Shadow book: rejected candidates are tracked at +1d / +3d and update weights at HALF alpha (0.125), because an
unexecuted outcome is noisier. 20 real trades are too few signals to move a weight defensibly; the shadow
book gives the system several times more evidence in the same window.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.core import clock
from engine.core.calendar import TradingCalendar
from engine.core.reasons import RejectReason
from engine.db.models import Candidate, NewsCluster, NewsItem, Source, SourceScoreHistory, TierPrior, Trade

log = logging.getLogger("tidemark.scorer")
ALPHA = 0.25
SHADOW_ALPHA = ALPHA / 2
W_MIN, W_MAX = 0.10, 0.95
WIN, LOSS = 0.005, -0.005
SHADOW_EXCLUDED = {RejectReason.SYMBOL_NOT_IN_ARTICLE.value, RejectReason.NO_DIRECTION.value}


def normalise_outcome(pnl_pct: float) -> float:
    return 1.0 if pnl_pct > WIN else 0.0 if pnl_pct < LOSS else 0.5


def credit_shares(session: Session, cluster_id: int | None, fallback_source_id: int | None) -> dict[int, float]:
    """source_id -> share of the update, by publication order within the cluster (earlier = larger)."""
    if cluster_id:
        cl = session.get(NewsCluster, cluster_id)
        items = session.execute(select(NewsItem).where(NewsItem.id.in_(cl.member_ids)).order_by(NewsItem.published_at, NewsItem.id)).scalars().all() if cl else []
        first_by_source: dict[int, int] = {}
        for rank, it in enumerate(items):
            first_by_source.setdefault(it.source_id, rank)
        if first_by_source:
            raw = {sid: 1.0 / (1 + i) for i, sid in enumerate(sorted(first_by_source, key=first_by_source.get))}  # type: ignore[arg-type]
            tot = sum(raw.values())
            return {sid: v / tot for sid, v in raw.items()}
    return {fallback_source_id: 1.0} if fallback_source_id else {}


def apply_update(session: Session, source_id: int, outcome: float, alpha: float, *, trade_id: int | None = None,
                 candidate_id: int | None = None, shadow: bool = False, now: datetime | None = None) -> SourceScoreHistory:
    src = session.get(Source, source_id)
    old = src.weight
    new = min(W_MAX, max(W_MIN, old + alpha * (outcome - old)))
    src.weight = round(new, 5)
    h = SourceScoreHistory(source_id=source_id, ts=now or clock.now(), old_w=old, new_w=src.weight, trade_id=trade_id, candidate_id=candidate_id,
                           outcome=outcome, is_shadow=shadow, alpha_used=alpha)
    session.add(h)
    session.flush()
    return h


def update_tier_priors(session: Session) -> None:
    """A tier's prior tracks the mean weight of its sources that have actually been scored."""
    for prior in session.execute(select(TierPrior)).scalars():
        ws = session.execute(select(Source.weight).where(Source.tier == prior.tier, Source.id.in_(select(SourceScoreHistory.source_id)))).scalars().all()
        if ws:
            prior.weight, prior.n_updates = round(sum(ws) / len(ws), 4), len(ws)


def score_closed_trades(session: Session, now: datetime | None = None) -> int:
    done_ids = set(session.execute(select(SourceScoreHistory.trade_id).where(SourceScoreHistory.trade_id.isnot(None), SourceScoreHistory.is_shadow.is_(False))).scalars())
    n = 0
    for t in session.execute(select(Trade).where(Trade.status == "closed").order_by(Trade.closed_at)).scalars():
        if t.id in done_ids or t.pnl_pct is None:
            continue
        cand = session.get(Candidate, t.candidate_id) if t.candidate_id else None
        outcome = normalise_outcome(t.pnl_pct)
        for sid, share in credit_shares(session, cand.cluster_id if cand else None, t.source_id).items():
            apply_update(session, sid, outcome, ALPHA * share, trade_id=t.id, now=now)
        n += 1
    return n


def _close_on(broker, symbol: str, day) -> float | None:
    start = clock.ensure_utc(datetime.combine(day, datetime.min.time(), tzinfo=clock.ET))
    bars = broker.get_bars([symbol], "1Day", start - timedelta(hours=1), start + timedelta(days=1)).get(symbol, [])
    bars = [b for b in bars if clock.et_date(b.ts) == day or abs((b.ts - start).total_seconds()) < 86400]
    return bars[-1].close if bars else None


def score_shadow_book(session: Session, broker, cal: TradingCalendar, now: datetime | None = None) -> dict:
    now = now or clock.now()
    out = {"updated": 0, "pending": 0}
    q = select(Candidate).where(Candidate.status.in_(["rejected", "expired"]), Candidate.direction == "long", Candidate.price_at_decision.isnot(None),
                                Candidate.shadow_scored_at.is_(None))
    for c in session.execute(q).scalars():
        if c.reject_reason in SHADOW_EXCLUDED or not c.price_at_decision:
            continue
        try:
            day0 = cal.trading_date_of(c.created_at)
            horizon = 1 if (c.expected_horizon_days or 1) <= 1 else 3
            for n_days, attr_px, attr_pnl in ((1, "shadow_price_1d", "shadow_pnl_1d"), (3, "shadow_price_3d", "shadow_pnl_3d")):
                if getattr(c, attr_px) is not None:
                    continue
                d = cal.add_trading_days(day0, n_days)
                if cal.session_close(d) + timedelta(minutes=20) > now:
                    continue  # that day has not closed yet
                px = _close_on(broker, c.symbol, d)
                if px:
                    setattr(c, attr_px, px)
                    setattr(c, attr_pnl, round(px / c.price_at_decision - 1, 5))
            pnl = c.shadow_pnl_1d if horizon == 1 else c.shadow_pnl_3d
            if pnl is None:
                out["pending"] += 1
                continue
            c.shadow_pnl_pct, c.shadow_scored_at = pnl, now
            if c.source_id:
                apply_update(session, c.source_id, normalise_outcome(pnl), SHADOW_ALPHA, candidate_id=c.id, shadow=True, now=now)
            out["updated"] += 1
        except (RuntimeError, KeyError) as e:  # calendar edge / no data: leave for the next run
            log.info("shadow scoring skipped for candidate %s: %s", c.id, e)
            out["pending"] += 1
    return out


def tag_thesis_outcomes(session: Session, broker) -> int:
    """Did the news thesis play out, separately from whether the trade made money?
    Played out = the stock beat SPY over the holding period by more than 0.5%. A correct read can lose money in a falling
    market; a lucky win in a rising one is not a correct read. No SPY data -> leave untagged rather than guess."""
    n = 0
    for t in session.execute(select(Trade).where(Trade.status == "closed", Trade.thesis_played_out.is_(None))).scalars():
        try:
            bars = broker.get_bars(["SPY"], "1Min", t.opened_at - timedelta(minutes=5), t.closed_at + timedelta(minutes=5)).get("SPY", [])
        except Exception:  # noqa: BLE001
            continue
        if len(bars) < 2:
            continue
        spy = bars[-1].close / bars[0].close - 1
        t.thesis_played_out = bool((t.pnl_pct or 0) - spy > WIN)
        n += 1
    return n


def run_scoring(session: Session, broker, cal: TradingCalendar, now: datetime | None = None) -> dict:
    res = {"trades_scored": score_closed_trades(session, now), "shadow": score_shadow_book(session, broker, cal, now),
           "thesis_tagged": tag_thesis_outcomes(session, broker)}
    update_tier_priors(session)
    return res
