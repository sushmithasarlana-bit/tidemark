from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from engine.adapters.types import Bar
from engine.agents import scorer
from engine.core import clock, cost, families
from engine.core.conviction import conviction
from engine.core.calendar import get_calendar
from engine.db.models import Candidate, CostEvent, Family, NewsItem, PortfolioSnap, Source, SourceScoreHistory, Trade
from engine.db.session import session_scope
from tests.helpers import IN_SESSION, make_candidate

UTC = timezone.utc


def closed_trade(s, cand, pnl_pct, hours=4):
    t = Trade(symbol=cand.symbol, status="closed", candidate_id=cand.id, source_id=cand.source_id, entry_news_item_id=cand.news_item_id, qty=10,
              entry_price=100.0, exit_price=100 * (1 + pnl_pct), opened_at=IN_SESSION, closed_at=IN_SESSION + timedelta(hours=hours),
              pnl=round(1000 * pnl_pct, 2), pnl_pct=pnl_pct, exit_reason="time", rationale="x", deadline_at=IN_SESSION + timedelta(days=3))
    s.add(t)
    s.flush()
    return t


def test_three_losing_trades_drop_a_source_below_0_3_and_its_news_stops_clearing_the_bar(sim):
    with session_scope() as s:
        cands = [make_candidate(s, "AAPL", 0.8) for _ in range(3)]
        src = s.get(Source, cands[0].source_id)
        assert src.weight == 0.5
        for c in cands:
            closed_trade(s, c, -0.03)
        assert scorer.score_closed_trades(s) == 3 and scorer.score_closed_trades(s) == 0  # idempotent
        assert src.weight < 0.3 and src.weight == pytest.approx(0.2109, abs=1e-3)
        # strong news (0.9 x 0.9, three sources corroborating) from this source no longer clears 0.62
        assert conviction(0.9, 0.9, src.weight, 3) < 0.62
        hist = s.query(SourceScoreHistory).order_by(SourceScoreHistory.id).all()
        assert [round(h.new_w, 3) for h in hist] == [0.375, 0.281, 0.211] and all(not h.is_shadow and h.trade_id for h in hist)


def test_shadow_win_nudges_half_as_much_as_a_real_win(sim):
    with session_scope() as s:
        a, b = make_candidate(s, "AAPL", 0.8, tier="wire"), make_candidate(s, "MSFT", 0.5, tier="outlet")
        closed_trade(s, a, +0.04)  # real win on source A
        scorer.score_closed_trades(s)
        real_move = s.get(Source, a.source_id).weight - 0.5
        b.status, b.reject_reason, b.price_at_decision, b.created_at = "rejected", "below_min_conviction", 100.0, datetime(2026, 12, 14, 16, 0, tzinfo=UTC)
        b.expected_horizon_days = 1
        sim.bars["MSFT"] = [Bar(datetime(2026, 12, 15, 21, 0, tzinfo=UTC), 105, 105, 105, 105, 1e6)]
        res = scorer.score_shadow_book(s, sim, get_calendar(), now=datetime(2026, 12, 16, 3, 0, tzinfo=UTC))
        shadow_move = s.get(Source, b.source_id).weight - 0.5
        assert res["updated"] == 1 and b.shadow_pnl_pct == pytest.approx(0.05) and b.shadow_scored_at
        assert shadow_move == pytest.approx(real_move / 2, rel=1e-6)  # 0.125 vs 0.25 alpha
        h = s.query(SourceScoreHistory).filter(SourceScoreHistory.is_shadow.is_(True)).one()
        assert h.alpha_used == 0.125 and h.candidate_id == b.id and h.trade_id is None
        assert scorer.score_shadow_book(s, sim, get_calendar(), now=datetime(2026, 12, 16, 4, 0, tzinfo=UTC))["updated"] == 0  # scored once


def test_shadow_book_waits_for_the_day_to_close_and_skips_untrustworthy_rejections(sim):
    with session_scope() as s:
        c = make_candidate(s, "AAPL", 0.5)
        c.status, c.reject_reason, c.price_at_decision = "rejected", "below_min_conviction", 100.0
        bad = make_candidate(s, "MSFT", 0.5)
        bad.status, bad.reject_reason, bad.price_at_decision = "rejected", "symbol_not_in_article", 100.0
        r = scorer.score_shadow_book(s, sim, get_calendar(), now=IN_SESSION + timedelta(hours=1))  # same day: +1d not closed yet
        assert r["updated"] == 0 and r["pending"] == 1 and bad.shadow_scored_at is None


def test_first_reporter_carries_the_most_credit_and_blame(sim):
    from engine.db.models import NewsCluster
    with session_scope() as s:
        c = make_candidate(s, "AAPL", 0.8, tier="regulator")
        wire = Source(name="wire2", tier="wire", weight=0.5)
        s.add(wire)
        s.flush()
        it2 = NewsItem(source_id=wire.id, external_id="z", headline="same event", published_at=IN_SESSION - timedelta(minutes=2), symbols=["AAPL"], content_hash="zz")
        s.add(it2)
        s.flush()
        cl = s.get(NewsCluster, c.cluster_id)
        cl.member_ids = [*cl.member_ids, it2.id]
        shares = scorer.credit_shares(s, cl.id, c.source_id)
        assert shares[c.source_id] == pytest.approx(2 / 3) and shares[wire.id] == pytest.approx(1 / 3) and sum(shares.values()) == pytest.approx(1)
        closed_trade(s, c, -0.04)
        scorer.score_closed_trades(s)
        d_first, d_second = 0.5 - s.get(Source, c.source_id).weight, 0.5 - wire.weight
        assert d_first == pytest.approx(2 * d_second, rel=1e-3)  # weights are stored to 5 d.p.


def test_weights_are_clamped_and_tier_priors_follow_results(sim):
    with session_scope() as s:
        src = Source(name="x", tier="social", weight=0.12)
        s.add(src)
        s.flush()
        scorer.apply_update(s, src.id, 0.0, 0.25)
        assert src.weight == 0.10
        scorer.apply_update(s, src.id, 1.0, 1.0)
        assert src.weight == 0.95
        scorer.update_tier_priors(s)
        from engine.db.models import TierPrior
        assert s.get(TierPrior, "social").weight == 0.95
        assert scorer.normalise_outcome(0.0051) == 1.0 and scorer.normalise_outcome(-0.0051) == 0.0 and scorer.normalise_outcome(0.004) == 0.5


def test_new_source_starts_at_its_tier_prior_not_flat_half(sim, fake_llm):
    from engine.agents.harvester import get_or_create_source
    with session_scope() as s:
        assert get_or_create_source(s, "SEC filing feed 2", "sec.gov", "regulator").weight == 0.60
        assert get_or_create_source(s, "some blog", "blog.example", "social").weight == 0.30


def test_thesis_played_out_is_separate_from_profit(sim):
    with session_scope() as s:
        c = make_candidate(s, "AAPL", 0.8)
        lost_but_right = closed_trade(s, c, -0.01)  # lost money while SPY fell 3%: the read was right
        won_by_luck = closed_trade(s, make_candidate(s, "MSFT", 0.8), +0.01)  # made money while SPY rose 3%: not the news
        t0, t1 = IN_SESSION, IN_SESSION + timedelta(hours=4)
        sim.bars["SPY"] = [Bar(t0, 100, 100, 100, 100, 1), Bar(t1, 97, 97, 97, 97, 1)]
        assert scorer.tag_thesis_outcomes(s, sim) == 2
        assert lost_but_right.thesis_played_out is True  # -1% vs SPY -3% -> +2% excess
        sim.bars["SPY"] = [Bar(t0, 100, 100, 100, 100, 1), Bar(t1, 103, 103, 103, 103, 1)]
        other = closed_trade(s, make_candidate(s, "PFE", 0.8), +0.01)
        scorer.tag_thesis_outcomes(s, sim)
        assert other.thesis_played_out is False


# ------------------------------------------------------------------ cost meter and families
def test_cost_meter_and_the_negative_pnl_case(sim, fake_llm):
    with session_scope() as s:
        assert cost.llm_cost_usd("claude-sonnet-5-5", 1_000_000, 100_000) == pytest.approx(3.0 + 1.5)
        cost.record_cost(s, run_id=None, provider="anthropic", model="claude-haiku-5-5", input_tokens=2000, output_tokens=100, kind="classify")
        cost.record_cost(s, run_id=None, provider="anthropic", model="claude-sonnet-5-5", input_tokens=3000, output_tokens=400, kind="analyse")
        today = cost.cost_today(s)
        assert today == pytest.approx(0.0025 + 0.015 + cost.daily_infra_usd(), abs=1e-4)
        assert cost.cost_today(s) == today  # the infra line is added once per day
        r = cost.cost_as_pct_of_pnl(s)
        assert r["pct"] is None and r["label"] == "cost exceeded gains"  # no gains yet: no nonsense percentage
        c = make_candidate(s, "AAPL", 0.8)
        closed_trade(s, c, -0.02)
        assert cost.cost_as_pct_of_pnl(s)["label"] == "cost exceeded gains"
        closed_trade(s, make_candidate(s, "MSFT", 0.8), 0.10)  # +$100 against -$20 => +$80 net
        r = cost.cost_as_pct_of_pnl(s)
        assert r["pct"] is not None and r["pct"] > 0 and cost.cost_per_decision(s) is None
        assert {"day", "kind", "usd"} <= set(cost.spend_by_day_and_kind(s)[0])


def test_llm_daily_budget_is_a_hard_stop(sim, monkeypatch):
    from engine.adapters.llm import LLMBudgetExceeded, _Guard
    with session_scope() as s:
        cost.record_cost(s, run_id=None, provider="anthropic", model="claude-sonnet-5-5", input_tokens=0, output_tokens=0, kind="analyse", usd=5.01)
    with pytest.raises(LLMBudgetExceeded):
        _Guard().check()


def test_family_units_and_values_reconcile_to_equity(sim):
    with session_scope() as s:
        fams = s.query(Family).all()
        assert len(fams) == 12 and families.total_units(s) == 100_000 and len({f.units for f in fams}) > 10  # uneven
        assert all(f.contact_email.endswith(".example") for f in fams) and len({f.token for f in fams}) == 12
        for equity in (100_000.0, 101_234.56, 98_765.43):
            assert sum(families.family_value(s, f.id, equity) for f in fams) == pytest.approx(equity, abs=0.01)
            assert sum(families.family_pnl(s, f.id, equity) for f in fams) == pytest.approx(equity - 100_000, abs=0.01)
        big = max(fams, key=lambda f: f.units)
        c = make_candidate(s, "AAPL", 0.8)
        t = closed_trade(s, c, 0.05)
        assert families.family_share_of_trade(s, big.id, t) == pytest.approx(t.pnl * big.units / 100_000)
        assert sum(families.family_share_of_trade(s, f.id, t) for f in fams) == pytest.approx(t.pnl)
        assert families.nav_per_unit(s) is None  # no snapshot yet: unavailable, not invented
        s.add(PortfolioSnap(ts=IN_SESSION, equity=100_500.0, cash=50_000.0, positions=[]))
        s.flush()
        assert families.nav_per_unit(s) == pytest.approx(1.005)
