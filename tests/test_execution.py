from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from engine.adapters.types import client_order_id_for
from engine.agents import reconcile_core
from engine.agents.exit_manager import run_exit_checks
from engine.core import clock, rules
from engine.core.reasons import RejectReason
from engine.core.risk import RiskStatus, evaluate_monitors, pre_trade_checks
from engine.db.models import Candidate, Decision, Order, RiskEvent, Run, Trade
from engine.db.session import session_scope
from engine.jobs import pipeline
from engine.jobs.intraday import intraday_cycle_body, safety_sweep_body
from engine.jobs.close import preclose_body
from tests.helpers import IN_SESSION, make_candidate, make_ctx

UTC = timezone.utc


def _enter(ctx, s, cand, ruleset=None, risk=None):
    ruleset = ruleset or rules.get_active_ruleset(s, fresh=True)
    risk = risk or evaluate_monitors(s, ruleset, 100_000.0, ctx.cal)
    eq, cash = ctx.broker.get_equity_and_cash()
    return ctx.executor.execute(s, cand, ruleset, risk, eq, cash, [], ctx.broker.avg_dollar_volume(cand.symbol))


def test_entry_creates_decision_trade_news_link_and_broker_side_protection(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        cand = make_candidate(s, "AAPL", 0.80, price_at=100.0)
        r = _enter(ctx, s, cand)
        assert r.status == "filled"
        t = s.get(Trade, r.trade_id)
        dec = s.get(Decision, r.decision_id)
        assert dec.rules_version == 1 and dec.outcome == "filled" and dec.action == "enter"
        assert all(c["passed"] for c in dec.checks) and len(dec.checks) >= 8
        assert t.entry_news_item_id == cand.news_item_id and t.qty == 80 and t.entry_price == 100.0  # 8% of 100k at $100
        assert "https://example.com/AAPL" in t.rationale and "announces something material" in t.rationale  # R7
        assert t.stop_price == 96.0 and t.target_price == 106.0
        assert t.deadline_at == datetime(2026, 12, 18, 21, 0, tzinfo=UTC)  # Tue + 3 trading days = Fri close
        assert t.oco_order_id is not None and any(o.role == "exit_oco" for o in s.query(Order).all())
        assert s.get(Candidate, cand.id).status == "taken"
        assert s.query(Order).filter(Order.role == "entry").one().client_order_id == client_order_id_for(dec.id)


def test_gate_blocks_and_names_the_reason(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        rs = rules.get_active_ruleset(s, fresh=True)
        ok = RiskStatus(effective_min_conviction=rs.min_conviction)
        base = dict(symbol="AAPL", news_item_id=1, conviction=0.8, price=100.0, equity=1e5, cash=1e5, ruleset=rs, risk=ok, cal=ctx.cal,
                    now=IN_SESSION, open_symbols=[], avg_dollar_vol=1e8)
        assert pre_trade_checks(**base).passed
        assert pre_trade_checks(**{**base, "news_item_id": None}).reason == RejectReason.NO_NEWS_LINK  # R1
        assert pre_trade_checks(**{**base, "requested_qty": 101}).reason == RejectReason.EXCEEDS_POSITION_CAP  # R3 (10.1%)
        assert pre_trade_checks(**{**base, "cash": 10_000, "requested_qty": 60}).reason == RejectReason.BREACHES_CASH_FLOOR  # R4
        assert pre_trade_checks(**{**base, "side": "sell"}).reason == RejectReason.NOT_LONG_ONLY
        assert pre_trade_checks(**{**base, "conviction": 0.5}).reason == RejectReason.BELOW_MIN_CONVICTION  # R5
        halted = RiskStatus(halted=True, halt_reasons=["kill_switch"], effective_min_conviction=0.62)
        assert pre_trade_checks(**{**base, "risk": halted}).reason == RejectReason.TRADING_HALTED  # R6
        assert pre_trade_checks(**{**base, "avg_dollar_vol": 1e6}).reason == RejectReason.ILLIQUID  # R7
        # R2: 5 minutes before the flatten instant on the last day - nothing sensible can be opened
        late = datetime(2026, 12, 18, 20, 55, tzinfo=UTC)
        clock.freeze(late)
        assert pre_trade_checks(**{**base, "now": late}).reason == RejectReason.BAD_DEADLINE
        # every check is evaluated and recorded even when an earlier one fails
        assert len(pre_trade_checks(**{**base, "news_item_id": None}).checks) >= 8


def test_blocked_candidate_is_recorded_not_traded(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        cand = make_candidate(s, "PFE", 0.5)  # below the 0.62 floor
        r = _enter(ctx, s, cand)
        assert r.status == "blocked" and r.reason == RejectReason.BELOW_MIN_CONVICTION.value
        assert s.get(Candidate, cand.id).status == "rejected" and s.query(Trade).count() == 0 and sim.submit_count == 0
        d = s.get(Decision, r.decision_id)
        assert d.action == "skip" and d.outcome == "blocked" and any(not c["passed"] for c in d.checks)


def test_price_that_already_ran_is_not_chased(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        cand = make_candidate(s, "NVDA", 0.9, price_at=94.0)  # now 100 = +6.4%
        r = _enter(ctx, s, cand)
        assert r.reason == RejectReason.PRICE_MOVED.value and sim.submit_count == 0


def test_retried_decision_cannot_double_fill(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        cand = make_candidate(s, "AAPL", 0.9)
        r = _enter(ctx, s, cand)
        d = s.get(Decision, r.decision_id)
        again = sim.submit_market_order("AAPL", 80, "buy", client_order_id_for(d.id))  # a timeout-driven retry
        assert sim.positions["AAPL"]["qty"] == 80 and again.client_order_id == client_order_id_for(d.id)


def test_unfilled_order_times_out_and_is_not_a_trade(sim, fake_llm):
    clock.freeze(IN_SESSION)
    sim.unfillable.add("MSFT")
    ctx = make_ctx(sim, fake_llm)
    t = [0.0]
    ctx.executor.mono, ctx.executor.sleep = (lambda: t[0]), (lambda dt: t.__setitem__(0, t[0] + 30))
    with session_scope() as s:
        cand = make_candidate(s, "MSFT", 0.9)
        r = _enter(ctx, s, cand)
        assert r.status == "unfilled" and s.query(Trade).count() == 0
        assert s.get(Candidate, cand.id).reject_reason == RejectReason.UNFILLED.value


def test_daily_drawdown_halts_new_entries_but_exits_continue(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        rs = rules.get_active_ruleset(s, fresh=True)
        r0 = evaluate_monitors(s, rs, 100_000.0, ctx.cal)  # records the session-open equity
        assert not r0.halted and r0.session_open_equity == 100_000.0
        sim.cash = 96_500.0  # -3.5% vs the open
        risk = evaluate_monitors(s, rs, 96_500.0, ctx.cal)
        assert risk.halted and "daily_drawdown" in risk.halt_reasons
        assert s.query(RiskEvent).filter(RiskEvent.type == "daily_drawdown_halt").count() == 1
        evaluate_monitors(s, rs, 96_000.0, ctx.cal)
        assert s.query(RiskEvent).filter(RiskEvent.type == "daily_drawdown_halt").count() == 1  # logged once per session
        make_candidate(s, "AAPL", 0.9)
        res = pipeline.enter_candidates(ctx, s, rs, risk, None)
        assert res.get("halted") and sim.submit_count == 0


def test_three_consecutive_losses_raise_the_conviction_bar(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        rs = rules.get_active_ruleset(s, fresh=True)
        for i in range(3):
            s.add(Trade(symbol="AAPL", status="closed", entry_news_item_id=make_candidate(s, "AAPL").news_item_id, qty=1, entry_price=100,
                        exit_price=95, opened_at=IN_SESSION - timedelta(hours=3), closed_at=IN_SESSION - timedelta(minutes=30 - i),
                        pnl=-5.0, pnl_pct=-0.05, exit_reason="stop", rationale="x", deadline_at=IN_SESSION))
        s.flush()
        risk = evaluate_monitors(s, rs, 100_000.0, ctx.cal)
        assert risk.loss_streak == 3 and risk.effective_min_conviction == pytest.approx(0.70) and not risk.halted
        assert s.query(RiskEvent).filter(RiskEvent.type == "consecutive_losses").count() == 1
        base = dict(symbol="AAPL", news_item_id=1, conviction=0.66, price=100.0, equity=1e5, cash=1e5, ruleset=rs, risk=risk, cal=ctx.cal,
                    now=IN_SESSION, open_symbols=[], avg_dollar_vol=1e8)
        assert pre_trade_checks(**base).reason == RejectReason.BELOW_MIN_CONVICTION  # 0.66 cleared 0.62 but not 0.70


def test_kill_switch_via_rules_halts_entries_and_logs(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    rules.amend({"trading_halted": True}, source="admin", note="Please stop trading entirely")
    with session_scope() as s:
        rs = rules.get_active_ruleset(s, fresh=True)
        risk = evaluate_monitors(s, rs, 100_000.0, ctx.cal)
        assert risk.halted and risk.halt_reasons == ["kill_switch"]
        ev = s.query(RiskEvent).filter(RiskEvent.type == "kill_switch").one()
        assert ev.detail["halted"] is True
        evaluate_monitors(s, rs, 100_000.0, ctx.cal)
        assert s.query(RiskEvent).filter(RiskEvent.type == "kill_switch").count() == 1


def _open_position(ctx, s, symbol="AAPL", opened=IN_SESSION):
    cand = make_candidate(s, symbol, 0.9)
    r = _enter(ctx, s, cand)
    t = s.get(Trade, r.trade_id)
    t.opened_at = opened
    s.flush()
    return t


def test_safety_sweep_force_closes_anything_past_its_deadline(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        t = _open_position(ctx, s)
        t.deadline_at = IN_SESSION - timedelta(minutes=1)  # somehow overdue
        s.flush()
        acts = run_exit_checks(s, sim, ctx.cal, rules.get_active_ruleset(s, fresh=True), None, None, now=IN_SESSION)
        assert [a.reason for a in acts] == ["time"] and acts[0].closed
        assert t.status == "closed" and "AAPL" not in sim.positions and t.exit_reason == "time"


def test_deadline_day_forces_close_at_1545_et_not_before(sim, fake_llm):
    ctx = make_ctx(sim, fake_llm)
    clock.freeze(IN_SESSION)
    with session_scope() as s:
        t = _open_position(ctx, s)
        rs = rules.get_active_ruleset(s, fresh=True)
        t.deadline_at = datetime(2026, 12, 15, 21, 0, tzinfo=UTC)  # today's close
        before = datetime(2026, 12, 15, 20, 44, tzinfo=UTC)
        assert run_exit_checks(s, sim, ctx.cal, rs, None, None, now=before) == []
        after = datetime(2026, 12, 15, 20, 45, tzinfo=UTC)  # 15:45 ET
        acts = run_exit_checks(s, sim, ctx.cal, rs, None, None, now=after)
        assert acts and acts[0].closed and t.status == "closed"


def test_amendment_shortening_hold_pulls_the_exit_forward(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        t = _open_position(ctx, s)
        assert t.deadline_at == datetime(2026, 12, 18, 21, 0, tzinfo=UTC)
    rules.amend({"max_hold_trading_days": 1}, source="email:<m1@x>", note="sell sooner")
    with session_scope() as s:
        rs = rules.get_active_ruleset(s, fresh=True)
        t = s.query(Trade).one()
        run_exit_checks(s, sim, ctx.cal, rs, None, None, now=IN_SESSION)
        assert t.deadline_at == datetime(2026, 12, 16, 21, 0, tzinfo=UTC) and "rules v2" in t.deadline_note
        assert s.query(RiskEvent).filter(RiskEvent.type == "deadline_shortened").count() == 1


def test_global_flatten_on_the_18th_closes_everything_as_eod_flat(sim, fake_llm):
    ctx = make_ctx(sim, fake_llm)
    clock.freeze(datetime(2026, 12, 17, 15, 0, tzinfo=UTC))
    with session_scope() as s:
        _open_position(ctx, s, "AAPL", datetime(2026, 12, 17, 15, 0, tzinfo=UTC))
        _open_position(ctx, s, "MSFT", datetime(2026, 12, 17, 15, 1, tzinfo=UTC))
    clock.freeze(datetime(2026, 12, 18, 20, 45, tzinfo=UTC))
    out = preclose_body(ctx, 1)
    with session_scope() as s:
        trades = s.query(Trade).all()
        assert out["flatten"] and all(t.status == "closed" and t.exit_reason == "eod_flat" for t in trades)
        assert sim.positions == {} and all(t.closed_at.isoformat().startswith("2026-12-18T20:45") for t in trades)


def test_reconciler_books_oco_target_and_stop_fills(sim, fake_llm):
    clock.freeze(IN_SESSION)
    ctx = make_ctx(sim, fake_llm)
    with session_scope() as s:
        a, b = _open_position(ctx, s, "AAPL"), _open_position(ctx, s, "MSFT")
        sim.set_price("AAPL", 106.5)
        sim.set_price("MSFT", 95.0)
        sim.tick()
        summary = reconcile_core.reconcile_trades(s, sim)
        assert summary["closed"] == 2
        assert (a.exit_reason, a.exit_price) == ("target", 106.0) and a.pnl == pytest.approx(480.0, abs=0.01)
        assert (b.exit_reason, b.exit_price) == ("stop", 96.0) and b.pnl < 0 and b.status == "closed"


def test_full_simulated_cycle_in_dry_run(sim, fake_llm):
    """harvest -> cluster -> score -> gate -> execute -> protect, end to end, nothing leaves the box."""
    from engine.adapters.news_sources import RawNewsItem

    clock.freeze(IN_SESSION)
    fake_llm.handlers["score_news"] = lambda s_, u: dict(symbol="AAPL", direction="long", materiality=0.93, novelty=0.92, horizon_days=2,
        thesis="Apple authorised a $110B buyback, 4x the prior programme.", disqualifiers=[])

    class FakeSource:
        name, tier = "fake", "wire"
        def fetch(self, since, limit=50):
            return [RawNewsItem("Benzinga (via Alpaca)", "wire", "benzinga.com", "n1", "Apple authorises $110B share repurchase",
                                "Apple's board approved a $110B buyback.", "https://example.com/aapl-buyback", IN_SESSION - timedelta(minutes=8), ["AAPL"])]

    ctx = make_ctx(sim, fake_llm, [FakeSource()])
    m = intraday_cycle_body(ctx, 1)
    assert m["harvest"]["new_items"] == 1 and m["score"] == {"scored": 1, "pending": 1}
    assert m["entries"]["filled"] == 1 and not m["halted"]
    with session_scope() as s:
        t = s.query(Trade).one()
        assert t.symbol == "AAPL" and t.entry_news_item_id and t.oco_order_id and "buyback" in t.rationale
    assert "AAPL" in sim.positions


def test_a_failing_job_does_not_kill_the_scheduler_and_is_recorded():
    from engine.jobs.common import run_job

    def boom(run_id):
        raise RuntimeError("kaboom")

    assert run_job("boom", boom) is None
    with session_scope() as s:
        r = s.query(Run).filter(Run.job_name == "boom").one()
        assert r.status == "error" and "kaboom" in r.error and r.finished_at is not None


def test_scheduler_cron_is_utc_and_times_map_to_ist_and_et():
    from engine.jobs.scheduler import build_scheduler, log_next_fire_times

    sched = build_scheduler()
    sched.start(paused=True)
    try:
        by = {j.id: j for j in sched.get_jobs()}
        for name in ("premarket_sweep", "final_sweep", "open_entries", "intraday_cycle", "preclose", "reconcile", "heartbeat", "safety_sweep"):
            assert name in by
        rows = {r["job"]: r for r in log_next_fire_times(sched, n=20)}
        assert rows["open_entries"]["utc"].endswith("14:35") and rows["open_entries"]["ist"].endswith("20:05") and rows["open_entries"]["et"].endswith("09:35")
        assert rows["preclose"]["utc"].endswith("20:45") and rows["preclose"]["et"].endswith("15:45") and rows["preclose"]["ist"].endswith("02:15")
        assert rows["premarket_sweep"]["ist"].endswith("18:00")
        assert by["open_entries"].misfire_grace_time == 300 and by["open_entries"].coalesce
    finally:
        sched.shutdown(wait=False)
