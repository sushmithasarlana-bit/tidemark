"""Trading calendar. Wraps Alpaca GET /v2/calendar; never counts weekdays itself.

Everything is UTC internally. ET appears only when mapping an instant to its trading date.
"""
from __future__ import annotations

import bisect
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Protocol

from engine.core import clock
from engine.core.clock import ET

log = logging.getLogger("tidemark.calendar")


@dataclass(frozen=True)
class SessionDay:
    day: date
    open_utc: datetime
    close_utc: datetime


class CalendarProvider(Protocol):
    def fetch(self, start: date, end: date) -> list[SessionDay]: ...


def _to_utc(day: date, value) -> datetime:
    """Alpaca returns session times as naive ET datetimes (or time objects). Make them UTC."""
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=ET)
    elif isinstance(value, time):
        dt = datetime.combine(day, value, tzinfo=ET)
    else:
        hh, mm = str(value).split(":")[:2]
        dt = datetime.combine(day, time(int(hh), int(mm)), tzinfo=ET)
    return clock.ensure_utc(dt)


class AlpacaCalendarProvider:
    def __init__(self, trading_client):
        self.client = trading_client

    def fetch(self, start: date, end: date) -> list[SessionDay]:
        from alpaca.trading.requests import GetCalendarRequest

        rows = self.client.get_calendar(GetCalendarRequest(start=start, end=end))
        return [SessionDay(r.date, _to_utc(r.date, r.open), _to_utc(r.date, r.close)) for r in rows]


class StaticCalendarProvider:
    """Deterministic calendar for tests and the offline simulator. Production uses Alpaca's."""

    def __init__(self, holidays: set[date] | None = None, early_close: dict[date, time] | None = None):
        self.holidays = holidays or {date(2026, 12, 25), date(2027, 1, 1)}
        self.early = early_close or {}

    def fetch(self, start: date, end: date) -> list[SessionDay]:
        out, d = [], start
        while d <= end:
            if d.weekday() < 5 and d not in self.holidays:
                close_t = self.early.get(d, time(16, 0))
                out.append(SessionDay(d, _to_utc(d, time(9, 30)), _to_utc(d, close_t)))
            d += timedelta(days=1)
        return out


class TradingCalendar:
    def __init__(self, provider: CalendarProvider, start: date = date(2026, 12, 1), end: date = date(2027, 1, 31)):
        self.provider, self.start, self.end = provider, start, end
        self._days: dict[date, SessionDay] = {}
        self._sorted: list[date] = []

    def _load(self) -> None:
        if self._days:
            return
        for sd in self.provider.fetch(self.start, self.end):
            self._days[sd.day] = sd
        if not self._days:
            raise RuntimeError("trading calendar is empty; refusing to guess trading days")
        self._sorted = sorted(self._days)
        log.info("calendar cached: %d sessions %s..%s", len(self._sorted), self._sorted[0], self._sorted[-1])

    def is_trading_day(self, d: date) -> bool:
        self._load()
        return d in self._days

    def session_open(self, d: date) -> datetime:
        self._load()
        return self._days[d].open_utc

    def session_close(self, d: date) -> datetime:
        self._load()
        return self._days[d].close_utc

    def next_trading_day(self, d: date, inclusive: bool = False) -> date:
        self._load()
        i = bisect.bisect_left(self._sorted, d) if inclusive else bisect.bisect_right(self._sorted, d)
        if i >= len(self._sorted):
            raise RuntimeError(f"calendar does not extend past {self._sorted[-1]}")
        return self._sorted[i]

    def next_n_trading_days(self, d: date, n: int) -> list[date]:
        """The n trading days strictly after d."""
        self._load()
        i = bisect.bisect_right(self._sorted, d)
        if i + n > len(self._sorted):
            raise RuntimeError("calendar does not extend far enough")
        return self._sorted[i:i + n]

    def add_trading_days(self, d: date, n: int) -> date:
        """d must be a trading day (or it is first rolled forward to one); n=0 returns that day."""
        base = self.next_trading_day(d, inclusive=True)
        return base if n == 0 else self.next_n_trading_days(base, n)[-1]

    def trading_days_between(self, a: date, b: date) -> int:
        """Trading days in the half-open interval (a, b]."""
        self._load()
        if b <= a:
            return 0
        return bisect.bisect_right(self._sorted, b) - bisect.bisect_right(self._sorted, a)

    def trading_date_of(self, instant: datetime) -> date:
        """The trading date an instant belongs to: its ET date, rolled forward if not a session day."""
        return self.next_trading_day(clock.et_date(instant), inclusive=True)

    def deadline_for(self, opened_at: datetime, n_days: int) -> datetime:
        """Close of the n-th trading day after the opening session. Opened Thu + 3 -> following Tue close."""
        day0 = self.trading_date_of(opened_at)
        return self.session_close(self.add_trading_days(day0, n_days))

    def is_session_open(self, at: datetime) -> bool:
        self._load()
        d = clock.et_date(at)
        if d not in self._days:
            return False
        sd = self._days[d]
        return sd.open_utc <= clock.ensure_utc(at) < sd.close_utc

    def days_remaining(self, at: datetime, deadline: datetime) -> int:
        """Whole trading days left between an instant and a deadline (0 = deadline is today)."""
        return self.trading_days_between(clock.et_date(at), clock.et_date(deadline))


# ---------------------------------------------------------------- module singleton
_calendar: TradingCalendar | None = None


def get_calendar() -> TradingCalendar:
    global _calendar
    if _calendar is None:
        from engine.adapters.alpaca import get_broker

        provider = get_broker().calendar_provider()
        _calendar = TradingCalendar(provider)
    return _calendar


def set_calendar(cal: TradingCalendar | None) -> None:
    global _calendar
    _calendar = cal
