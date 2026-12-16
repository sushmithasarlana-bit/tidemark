"""One clock. All timestamps are timezone-aware UTC; display conversion happens at the edge."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
ET = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")

_frozen: datetime | None = None


def now() -> datetime:
    return _frozen if _frozen is not None else datetime.now(UTC)


def freeze(dt: datetime | None) -> None:
    """Tests and dry-run simulation only."""
    global _frozen
    _frozen = ensure_utc(dt) if dt is not None else None


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_ts(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return ensure_utc(value)
    v = value.strip().replace("Z", "+00:00")
    return ensure_utc(datetime.fromisoformat(v))


def to_et(dt: datetime) -> datetime:
    return ensure_utc(dt).astimezone(ET)


def to_ist(dt: datetime) -> datetime:
    return ensure_utc(dt).astimezone(IST)


def to_display(dt: datetime, tz: str = "Asia/Kolkata") -> datetime:
    return ensure_utc(dt).astimezone(ZoneInfo(tz))


def fmt_display(dt: datetime, tz: str = "Asia/Kolkata", fmt: str = "%d %b %H:%M") -> str:
    d = to_display(dt, tz)
    return f"{d.strftime(fmt)} {d.tzname()}"


def et_date(dt: datetime):
    return to_et(dt).date()
