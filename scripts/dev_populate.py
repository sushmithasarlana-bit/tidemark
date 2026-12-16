"""DEV ONLY. Fills a THROWAWAY database with clearly synthetic rows so the dashboard can be eyeballed.

Refuses to run unless DATABASE_URL points at localhost. The rows are fake (headlines say SYNTHETIC); never run this on the pilot database.
    DATABASE_URL=postgresql://postgres@127.0.0.1:5544/tidemark python scripts/dev_populate.py
"""
from __future__ import annotations

import math
import os
import sys
from datetime import datetime, timedelta, timezone

from engine.db import models as m
from engine.db.session import init_engine, session_scope

url = os.environ.get("DATABASE_URL", "")
if not any(h in url for h in ("127.0.0.1", "localhost")):
    sys.exit("refusing: DATABASE_URL is not local")
init_engine(url)
U = timezone.utc
now = datetime(2026, 12, 15, 17, 0, tzinfo=U)

with session_scope() as s:
    src = s.query(m.Source).order_by(m.Source.id).all()
    # equity curve: 3 days of 30-min snapshots
    t0 = now - timedelta(days=2)
    spy0 = 600.0
    for i in range(0, 4 * 24 * 2, 1):
        t = t0 + timedelta(minutes=30 * i)
        if t > now:
            break
        eq = 100000 * (1 + 0.012 * math.sin(i / 14) + i * 0.00006)
        s.add(m.PortfolioSnap(ts=t, equity=eq, cash=eq * 0.62, benchmark_spy=spy0 * (1 + 0.004 * math.sin(i / 10) + i * 0.00002), positions=[{"symbol": "NVDA", "value": eq * 0.09}, {"symbol": "PFE", "value": eq * 0.07}]))
    specs = [("AAPL", 0, 3.1, "closed", "target_hit", 0.021), ("PFE", 1, 5, "closed", "stop_hit", -0.012), ("NVDA", 2, 2.2, "open", None, None), ("BA", 2, 2.5, "open", None, None), ("MSFT", 1, 4, "closed", "deadline", 0.004)]
    for k, (sym, si, hrs, status, reason, ret) in enumerate(specs):
        opened = now - timedelta(hours=hrs * 5)
        item = m.NewsItem(source_id=src[si].id, external_id=f"dev-{k}", headline=f"SYNTHETIC: {sym} announces a material development", body="synthetic", url=f"https://example.com/{sym}", published_at=opened - timedelta(minutes=12), symbols=[sym], content_hash=f"dev-{k}")
        s.add(item); s.flush()
        cl = m.NewsCluster(symbol=sym, canonical_news_item_id=item.id, member_ids=[item.id], first_seen_at=item.published_at, corroboration_count=2); s.add(cl); s.flush()
        c = m.Candidate(cluster_id=cl.id, news_item_id=item.id, source_id=src[si].id, symbol=sym, direction="long", materiality=0.82, novelty=0.9, source_weight=src[si].weight, corroboration_count=2, conviction=0.71 + k * 0.02, thesis=f"Synthetic thesis for {sym}.", expected_horizon_days=2, status="traded", model="fake", created_at=opened); s.add(c); s.flush()
        d = m.Decision(candidate_id=c.id, action="enter", rules_version=1, rationale="synthetic", model="fake", outcome="filled", created_at=opened,
                       checks=[{"name": "R1_news_linked", "passed": True, "detail": "ok"}, {"name": "R3_position_cap", "passed": True, "detail": "8.0% <= 10%"}, {"name": "R4_cash_floor", "passed": True, "detail": "ok"}]); s.add(d); s.flush()
        px = 100.0
        t = m.Trade(symbol=sym, candidate_id=c.id, decision_id=d.id, source_id=src[si].id, entry_news_item_id=item.id, qty=80, entry_price=px, stop_price=px * 0.97, target_price=px * 1.05, opened_at=opened, deadline_at=opened + timedelta(days=3), status=status,
                    rationale=f"SYNTHETIC rationale: {sym} on {item.headline} ({item.url})", rules_version=1, exit_reason=reason, thesis_played_out=(ret > 0.005) if ret is not None else None)
        if ret is not None:
            t.exit_price = px * (1 + ret); t.closed_at = opened + timedelta(hours=hrs); t.pnl = 80 * px * ret; t.pnl_pct = ret
        s.add(t); d.trade_id = None
    for j, sym in enumerate(["TSLA", "KO", "XOM"]):
        item = m.NewsItem(source_id=src[3].id, external_id=f"devr-{j}", headline=f"SYNTHETIC: rumour about {sym}", body="synthetic", url="https://example.com/r", published_at=now - timedelta(hours=j + 2), symbols=[sym], content_hash=f"devr-{j}")
        s.add(item); s.flush()
        s.add(m.Candidate(news_item_id=item.id, source_id=src[3].id, symbol=sym, direction="long", materiality=0.5, novelty=0.4, source_weight=0.4, corroboration_count=1, conviction=0.41, thesis="synthetic", expected_horizon_days=1, status="rejected", reject_reason=["R_conviction_below_min", "R_already_priced_in", "R_universe_liquidity"][j], model="fake", shadow_pnl_pct=[0.018, -0.004, None][j], created_at=now - timedelta(hours=j + 2)))
    for i, sc in enumerate(src[:3]):
        w = 0.5
        for n in range(4):
            nw = min(0.95, max(0.1, w + 0.25 * ((1 if (n + i) % 2 else 0) - w)))
            s.add(m.SourceScoreHistory(source_id=sc.id, ts=now - timedelta(days=2 - n * 0.5), old_w=w, new_w=nw, outcome=1.0 if (n + i) % 2 else 0.0, alpha_used=0.25, is_shadow=False)); w = nw
        sc.weight = w
    for dd in range(3):
        for kind, usd in (("analyst", 0.31), ("report", 0.04), ("infra", 0.17)):
            s.add(m.CostEvent(provider="synthetic", model="n/a", kind=kind, usd=usd, input_tokens=0, output_tokens=0, created_at=now - timedelta(days=dd)))
    s.add(m.Run(job_name="heartbeat", started_at=now - timedelta(minutes=2), finished_at=now - timedelta(minutes=2), status="ok", metrics={"equity": 101200.0, "cash": 62000.0, "market_open": True, "dry_run": True, "opened": 5, "target": 20, "sessions_remaining": 3, "required_per_session": 5.0, "behind_pace": True}))
    s.add(m.Run(job_name="intraday_cycle", started_at=now - timedelta(minutes=20), finished_at=now - timedelta(minutes=19), status="ok", metrics={}))
    s.add(m.RiskEvent(type="pacing_widened", detail={"before": 12, "after": 31}, action_taken="widened search; min_conviction unchanged", ts=now - timedelta(hours=1)))
    s.add(m.KV(key=f"funnel:2026-12-15", value={"headlines": 212, "clusters": 64, "scored": 25, "candidates": 9, "traded": 2}))
    print("populated")
