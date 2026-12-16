from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from engine.adapters.sim import SimBroker
from engine.adapters.types import client_order_id_for
from engine.core import clock, rules
from engine.core.calendar import StaticCalendarProvider, TradingCalendar
from engine.core.reasons import RejectReason
from engine.core.sizing import position_size
from engine.db.models import Decision, Rule
from engine.db.session import session_scope

UTC = timezone.utc


@pytest.fixture
def cal():
    return TradingCalendar(StaticCalendarProvider())


# ------------------------------------------------------------------ sizing
def _rs():
    return rules.get_active_ruleset(fresh=True)


def test_position_over_cap_rejected_and_at_cap_accepted():
    rs = _rs()
    # equity 100k, price 100 -> 100 shares = exactly 10%: ok. 100.1 shares-equivalent (10.01%) is rejected
    qty, why = position_size("AAPL", 100.0, 100_000, 100_000, rs, [], avg_dollar_vol=9e6, requested_qty=100)
    assert (qty, why) == (100, None)
    qty, why = position_size("AAPL", 100.1, 100_000, 100_000, rs, [], avg_dollar_vol=9e6, requested_qty=100)  # 10,010 = 10.01%
    assert qty == 0 and why == RejectReason.EXCEEDS_POSITION_CAP


def test_cash_floor_breach_rejected():
    rs = _rs()
    # 96k cash, 8k buy -> 88k left is fine; but only 10k cash with 100k equity: buy 6k leaves 4k < 5k floor
    qty, why = position_size("AAPL", 100.0, 100_000, 10_000, rs, [], avg_dollar_vol=9e6, requested_qty=60)
    assert qty == 0 and why == RejectReason.BREACHES_CASH_FLOOR
    qty, why = position_size("AAPL", 100.0, 100_000, 10_000, rs, [], avg_dollar_vol=9e6, requested_qty=50)
    assert why is None  # leaves exactly the 5% floor


def test_sizing_order_and_other_reasons():
    rs = _rs()
    assert position_size("X", 4.99, 1e5, 1e5, rs, [], 9e6)[1] == RejectReason.PRICE_BELOW_MIN
    assert position_size("X", 50, 1e5, 1e5, rs, [], 1e6)[1] == RejectReason.ILLIQUID
    assert position_size("X", 50, 1e5, 1e5, rs, [], None)[1] == RejectReason.NO_VOLUME_DATA
    assert position_size("AAPL", 50, 1e5, 1e5, rs, ["AAPL"], 9e6)[1] == RejectReason.ALREADY_HELD
    assert position_size("X", 50, 1e5, 1e5, rs, [f"S{i}" for i in range(12)], 9e6)[1] == RejectReason.MAX_POSITIONS
    assert position_size("X", 9000, 1e5, 1e5, rs, [], 9e6)[1] == RejectReason.QTY_ZERO
    qty, why = position_size("X", 50, 1e5, 1e5, rs, [], 9e6)  # default intended size = 8% of equity
    assert why is None and qty == 160


# ------------------------------------------------------------------ calendar
def test_deadline_respects_weekend_and_holiday(cal):
    # Thursday 17 Dec 2026 + 3 trading days -> Fri 18, Mon 21, Tue 22 (Tuesday, not Sunday)
    opened = datetime(2026, 12, 17, 15, 0, tzinfo=UTC)
    dl = cal.deadline_for(opened, 3)
    assert clock.et_date(dl) == date(2026, 12, 22)
    assert dl == datetime(2026, 12, 22, 21, 0, tzinfo=UTC)  # 16:00 ET
    # Christmas Friday is skipped: opened Wed 23 Dec +3 -> Thu 24, Mon 28, Tue 29
    assert clock.et_date(cal.deadline_for(datetime(2026, 12, 23, 15, 0, tzinfo=UTC), 3)) == date(2026, 12, 29)


def test_calendar_helpers(cal):
    assert cal.is_trading_day(date(2026, 12, 18)) and not cal.is_trading_day(date(2026, 12, 19))
    assert cal.next_n_trading_days(date(2026, 12, 18), 2) == [date(2026, 12, 21), date(2026, 12, 22)]
    assert cal.trading_days_between(date(2026, 12, 15), date(2026, 12, 18)) == 3
    assert cal.session_open(date(2026, 12, 15)) == datetime(2026, 12, 15, 14, 30, tzinfo=UTC)
    assert cal.is_session_open(datetime(2026, 12, 15, 14, 31, tzinfo=UTC))
    assert not cal.is_session_open(datetime(2026, 12, 15, 21, 0, tzinfo=UTC))


def test_early_close_day():
    from datetime import time
    c = TradingCalendar(StaticCalendarProvider(early_close={date(2026, 12, 24): time(13, 0)}))
    assert c.session_close(date(2026, 12, 24)) == datetime(2026, 12, 24, 18, 0, tzinfo=UTC)


# ------------------------------------------------------------------ idempotency
def test_duplicate_client_order_id_does_not_create_second_order():
    b = SimBroker()
    b.set_price("AAPL", 100)
    cid = client_order_id_for(42)
    o1 = b.submit_market_order("AAPL", 10, "buy", cid)
    o2 = b.submit_market_order("AAPL", 10, "buy", cid)  # retried after a timeout
    assert o1.id == o2.id and len(b.orders) == 1 and b.positions["AAPL"]["qty"] == 10
    assert client_order_id_for(42) == cid != client_order_id_for(43) != client_order_id_for(42, "oco")


def test_alpaca_adapter_returns_existing_on_duplicate(monkeypatch):
    """The real adapter must swallow the broker's 'client_order_id must be unique' error and return the first order."""
    from alpaca.common.exceptions import APIError

    from engine.adapters import alpaca as ap

    class FakeReq:
        client_order_id = "abc"

    b = object.__new__(ap.AlpacaBroker)
    b.stats = ap.Counter()
    b.trade_bucket = ap.TokenBucket(10_000)
    existing = ap.OrderInfo(id="1", client_order_id="abc", symbol="AAPL", side="buy", qty=1, type="market", status="filled")

    class Trading:
        def submit_order(self, req):
            raise APIError('{"code":40010001,"message":"client_order_id must be unique"}')

    b.trading = Trading()
    b.get_order_by_client_id = lambda cid: existing
    assert b._submit(FakeReq()) is existing


def test_retry_backoff_and_rate_limiter():
    from engine.adapters import alpaca as ap

    calls, sleeps = [], []

    class Boom(Exception):
        status_code = 429

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise Boom()
        return "ok"

    assert ap.call_with_retry(flaky, sleep=sleeps.append) == "ok" and len(calls) == 3 and len(sleeps) == 2
    assert sleeps[1] > sleeps[0] * 0.5  # exponential growth (with jitter)

    class Fatal(Exception):
        status_code = 422

    with pytest.raises(Fatal):
        ap.call_with_retry(lambda: (_ for _ in ()).throw(Fatal()), sleep=sleeps.append)

    t = [0.0]
    waited = []
    tb = ap.TokenBucket(60, now=lambda: t[0], sleep=lambda s: (waited.append(s), t.__setitem__(0, t[0] + s)))
    for _ in range(61):
        tb.acquire()
    assert waited, "61st request in the same instant must have waited"


def test_alpaca_requires_paper_url():
    from engine.adapters.alpaca import AlpacaBroker
    from engine.core.guards import LiveTradingForbidden

    with pytest.raises(LiveTradingForbidden):
        AlpacaBroker("k", "s", "https://api.alpaca.markets")


# ------------------------------------------------------------------ rules store
def test_amendment_takes_effect_next_read_and_old_decisions_keep_old_version():
    with session_scope() as s:
        rs1 = rules.get_active_ruleset(s, fresh=True)
        d_old = Decision(action="enter", rules_version=rs1.version, rationale="before")
        s.add(d_old)
        s.flush()
        old_id = d_old.id
    assert rs1.max_position_pct == 0.10 and rs1.version == 1

    v = rules.amend({"max_position_pct": 0.05}, source="email:<abc@x>", note="Reduce max position to 5%")
    assert v == 2
    rs2 = rules.get_active_ruleset()  # cached read, but amend busted the cache
    assert rs2.max_position_pct == 0.05 and rs2.version == 2 and rs2.min_conviction == 0.62

    with session_scope() as s:
        assert s.get(Decision, old_id).rules_version == 1  # old decision still shows v1
        # append-only: v1 row still present, new row alongside
        rows = s.execute(select(Rule).where(Rule.key == "max_position_pct").order_by(Rule.version)).scalars().all()
        assert [(r.version, r.value, r.source) for r in rows] == [(1, 0.10, "seed"), (2, 0.05, "email:<abc@x>")]
    assert rules.diff(1, 2) == {"max_position_pct": {"from": 0.10, "to": 0.05}}


def test_future_effective_from_is_not_active_yet():
    clock.freeze(datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    rules.amend({"max_position_pct": 0.05}, "email:x", effective_from=datetime(2026, 12, 16, 3, 0, tzinfo=UTC))
    assert rules.get_active_ruleset(fresh=True).max_position_pct == 0.10
    clock.freeze(datetime(2026, 12, 16, 4, 0, tzinfo=UTC))
    assert rules.get_active_ruleset(fresh=True).max_position_pct == 0.05


def test_amendment_validation_bounds_and_unknown_keys():
    with pytest.raises(rules.RuleValidationError):
        rules.amend({"max_position_pct": 0.5}, "email:x")  # 50% is outside guard rails
    with pytest.raises(rules.RuleValidationError):
        rules.amend({"made_up_key": 1}, "email:x")
    with pytest.raises(rules.RuleValidationError):
        rules.amend({"allow_short": True}, "email:x")
    assert rules.amend({"max_position_pct": 0.10}, "email:x") == 1  # no-op does not create a version
    with session_scope() as s:
        assert s.execute(select(func.max(Rule.version))).scalar() == 1
