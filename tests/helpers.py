from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.adapters.alpaca import get_broker
from engine.agents.executor import Executor
from engine.agents.harvester import Harvester
from engine.core.calendar import get_calendar
from engine.core.universe import Universe
from engine.db.models import Candidate, NewsCluster, NewsItem, Source
from engine.jobs.common import Ctx

UTC = timezone.utc
# Tue 15 Dec 2026 10:00 ET (15:00 UTC): inside the session
IN_SESSION = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)


def make_ctx(sim, llm, sources=None) -> Ctx:
    cal = get_calendar()
    uni = Universe(sim)
    return Ctx(broker=sim, llm=llm, cal=cal, universe=uni, harvester=Harvester(uni, llm), executor=Executor(sim, cal, sleep=lambda s: None),
               sources=sources or [])


def make_candidate(s, symbol="AAPL", conviction=0.80, price_at=None, tier="wire", status="pending", news=True) -> Candidate:
    src = s.query(Source).filter(Source.name == f"test-{tier}").first() or Source(name=f"test-{tier}", domain="t.com", tier=tier, weight=0.5)
    s.add(src)
    s.flush()
    item = NewsItem(source_id=src.id, external_id=f"x-{symbol}-{datetime.now().timestamp()}", headline=f"{symbol} announces something material",
                    body="body text", url=f"https://example.com/{symbol}", published_at=IN_SESSION - timedelta(minutes=10), symbols=[symbol],
                    content_hash=f"h-{symbol}-{datetime.now().timestamp()}")
    s.add(item)
    s.flush()
    cl = NewsCluster(symbol=symbol, canonical_news_item_id=item.id, member_ids=[item.id], first_seen_at=item.published_at, corroboration_count=1)
    s.add(cl)
    s.flush()
    c = Candidate(cluster_id=cl.id, news_item_id=item.id if news else None, source_id=src.id, symbol=symbol, direction="long", materiality=0.9,
                  novelty=0.9, source_weight=0.5, corroboration_count=1, conviction=conviction,
                  thesis=f"{symbol} has a specific, material catalyst.", expected_horizon_days=2, status=status, model="fake",
                  price_at_decision=price_at, created_at=IN_SESSION)
    s.add(c)
    s.flush()
    return c
