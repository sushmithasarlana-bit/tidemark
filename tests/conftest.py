from __future__ import annotations

import os

import pytest

from engine.config import reset_settings_cache
from engine.core import clock, rules
from engine.db import session as dbsession
from engine.db.models import Base
from engine.db.seed import seed


@pytest.fixture(autouse=True)
def db(monkeypatch):
    test_url = os.environ.get("TEST_DATABASE_URL", "sqlite://")  # set to a postgresql+psycopg:// URL to run the suite on Postgres
    monkeypatch.setenv("DATABASE_URL", test_url)
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("ALPACA_KEY_ID", "")
    reset_settings_cache()
    engine = dbsession.init_engine(test_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with dbsession.session_scope() as s:
        seed(s)
    rules.bust_cache()
    clock.freeze(None)
    yield
    clock.freeze(None)
    rules.bust_cache()
    Base.metadata.drop_all(engine)


# ------------------------------------------------------------------ shared fakes
from datetime import datetime, timedelta, timezone  # noqa: E402

from engine.adapters import alpaca as alpaca_mod  # noqa: E402
from engine.adapters import llm as llm_mod  # noqa: E402
from engine.adapters.sim import SimBroker  # noqa: E402
from engine.adapters.types import Bar  # noqa: E402
from engine.core import calendar as calmod  # noqa: E402


def make_bars(price: float = 100.0, vol: float = 1_000_000, n: int = 25):
    end = datetime(2026, 12, 14, 21, 0, tzinfo=timezone.utc)
    return [Bar(end - timedelta(days=n - i), price, price, price, price, vol) for i in range(n)]


@pytest.fixture
def sim():
    b = SimBroker()
    for sym, px in {"AAPL": 100.0, "MSFT": 100.0, "TSLA": 100.0, "NVDA": 100.0, "PFE": 30.0, "BA": 50.0}.items():
        b.set_price(sym, px)
        b.adv[sym] = px * 1_000_000
        b.bars[sym] = make_bars(px)
    alpaca_mod.set_broker(b)
    calmod.set_calendar(calmod.TradingCalendar(calmod.StaticCalendarProvider()))
    yield b
    alpaca_mod.set_broker(None)
    calmod.set_calendar(None)


@pytest.fixture
def fake_llm():
    llm = llm_mod.FakeLLM()
    llm_mod.set_llm(llm)
    yield llm
    llm_mod.set_llm(None)
