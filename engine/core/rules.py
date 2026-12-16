"""Versioned, append-only rules store.

The R1-R8 brief is the SEED. Values live in the `rules` table and are read fresh each cycle,
so an email from the operator changes behaviour from that moment with no redeploy.

Versioning: one amendment = one new global version number N; every changed key gets a row
(key, N). A RuleSet is the highest version <= now (by effective_from) of each key; its
`version` is the max version among those rows. Every decision stores that number.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.core import clock
from engine.db.models import Rule
from engine.db.session import session_scope


class RuleValidationError(ValueError):
    pass


@dataclass(frozen=True)
class RuleSpec:
    key: str
    kind: str  # float|int|bool|datetime
    seed: Any
    description: str
    lo: float | None = None
    hi: float | None = None
    allowed: tuple | None = None  # explicit whitelist of values (e.g. shorting can only be False)
    amendable: bool = True

    def coerce(self, value: Any) -> Any:
        try:
            if self.kind == "bool":
                if isinstance(value, str):
                    v = value.strip().lower()
                    if v in ("true", "yes", "1"):
                        value = True
                    elif v in ("false", "no", "0"):
                        value = False
                    else:
                        raise ValueError
                if not isinstance(value, bool):
                    raise ValueError
                out: Any = value
            elif self.kind == "int":
                if isinstance(value, bool) or int(value) != float(value):
                    raise ValueError
                out = int(value)
            elif self.kind == "float":
                if isinstance(value, bool):
                    raise ValueError
                out = float(value)
            elif self.kind == "datetime":
                out = clock.parse_ts(value).isoformat()
            else:  # pragma: no cover
                raise ValueError
        except (TypeError, ValueError):
            raise RuleValidationError(f"{self.key}: {value!r} is not a valid {self.kind}") from None
        if self.kind in ("int", "float"):
            if self.lo is not None and out < self.lo:
                raise RuleValidationError(f"{self.key}: {out} is below the allowed minimum {self.lo}")
            if self.hi is not None and out > self.hi:
                raise RuleValidationError(f"{self.key}: {out} is above the allowed maximum {self.hi}")
        if self.allowed is not None and out not in self.allowed:
            raise RuleValidationError(f"{self.key}: value {out!r} is not permitted (allowed: {list(self.allowed)})")
        return out

    def parse(self, stored: Any) -> Any:
        if self.kind == "datetime" and stored is not None:
            return clock.parse_ts(stored)
        return stored


# NOTE on bounds: they are guard rails on what an *email* may set, not trading constants.
# They exist so a typo ("50" for "5%") cannot silently disable a safety rule.
RULE_SPECS: dict[str, RuleSpec] = {s.key: s for s in [
    RuleSpec("max_position_pct", "float", 0.10, "R3: max single-stock weight at entry, fraction of equity", 0.01, 0.20),
    RuleSpec("max_hold_trading_days", "int", 3, "R2: max trading days a position may be held", 1, 5),
    RuleSpec("cash_floor_pct", "float", 0.05, "R4: cash reserve orders may not touch, fraction of equity", 0.01, 0.50),
    RuleSpec("min_conviction", "float", 0.62, "Minimum conviction to open a position", 0.30, 0.95),
    RuleSpec("target_trade_count", "int", 20, "R5: target completed round trips by end of pilot", 1, 100),
    RuleSpec("allow_short", "bool", False, "Shorting (not supported; can only be false)", allowed=(False,)),
    RuleSpec("allow_margin", "bool", False, "Margin (not supported; can only be false)", allowed=(False,)),
    RuleSpec("max_daily_loss_pct", "float", 0.03, "Drawdown vs session open that halts new entries", 0.005, 0.20),
    RuleSpec("max_position_count", "int", 12, "Max simultaneous open positions", 1, 30),
    RuleSpec("per_trade_stop_pct", "float", 0.04, "Protective stop distance below entry", 0.005, 0.20),
    RuleSpec("per_trade_target_pct", "float", 0.06, "Take-profit distance above entry", 0.005, 0.50),
    RuleSpec("flatten_all_by", "datetime", "2026-12-18T16:00:00-05:00",
             "R8: every position is closed by this instant (force-close starts 15 min earlier)"),
    RuleSpec("universe_min_price", "float", 5.00, "Minimum share price", 0.5, 1000),
    RuleSpec("universe_min_dollar_vol", "float", 5_000_000, "Minimum 20-day average dollar volume (as measured on IEX data)", 0, 5e9),
    RuleSpec("trading_halted", "bool", False, "Kill switch: open nothing, keep managing exits"),
    RuleSpec("target_position_pct", "float", 0.08, "Intended position size, fraction of equity (capped by max_position_pct)", 0.01, 0.20),
    RuleSpec("max_entry_drift_pct", "float", 0.03, "Skip an entry if the price already ran this far above the price at scoring time (already priced in)", 0.005, 0.20),
    RuleSpec("consecutive_loss_trigger", "int", 3, "Losing closes in a row that raise the conviction bar", 1, 10),
    RuleSpec("consecutive_loss_conviction_bump", "float", 0.08, "Added to min_conviction after the trigger, for the rest of the session", 0.0, 0.30),
]}

# Plain-text restatement of the brief, stored alongside the numbers (not amendable).
RULE_TEXT = {
    "R1": "Every position must be opened because of a specific, identified news event; a trade with no linked news_item_id is rejected before it reaches Alpaca.",
    "R2": "Every position must be closed within the max-hold number of trading days (Alpaca /v2/calendar).",
    "R3": "No single stock may exceed max_position_pct of equity, measured at entry.",
    "R4": "Never run out of cash. Long-only, no margin, no shorting. Cash floor of cash_floor_pct of equity.",
    "R5": "Target at least target_trade_count completed round trips by the end of the pilot.",
    "R6": "A trade without a good reason is worse than no trade; a quiet day is acceptable and is reported.",
    "R7": "Every trade carries an auditable rationale including source URL and headline.",
    "R8": "All positions are flat by flatten_all_by.",
}


def known_keys() -> list[str]:
    return [k for k, s in RULE_SPECS.items() if s.amendable]


def seed_values() -> dict[str, Any]:
    return {k: s.coerce(s.seed) for k, s in RULE_SPECS.items()}


def validate_changes(changes: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Returns (valid_changes, errors). Unknown keys are errors; they are never invented."""
    ok: dict[str, Any] = {}
    errs: dict[str, str] = {}
    for k, v in changes.items():
        spec = RULE_SPECS.get(k)
        if spec is None or not spec.amendable:
            errs[k] = "unknown rule key"
            continue
        try:
            ok[k] = spec.coerce(v)
        except RuleValidationError as e:
            errs[k] = str(e)
    return ok, errs


@dataclass(frozen=True)
class RuleSet:
    values: dict[str, Any]
    version: int
    as_of: datetime
    rows: dict[str, int] = field(default_factory=dict)  # key -> version that supplied it

    def get(self, key: str) -> Any:
        spec = RULE_SPECS[key]
        return spec.parse(self.values[key])

    def __getattr__(self, name: str) -> Any:  # ruleset.max_position_pct
        if name in RULE_SPECS:
            return self.get(name)
        raise AttributeError(name)

    def as_dict(self) -> dict[str, Any]:
        return {k: self.values[k] for k in RULE_SPECS if k in self.values}

    def summary(self) -> str:
        return "; ".join(f"{k}={self.values[k]}" for k in RULE_SPECS if k in self.values) + f" (rules v{self.version})"


# ------------------------------------------------------------------ store
_CACHE_TTL = 60.0
_cache: dict[str, Any] = {"at": 0.0, "rs": None}


def bust_cache() -> None:
    _cache["at"] = 0.0
    _cache["rs"] = None


def _build(session: Session, now: datetime) -> RuleSet:
    rows = session.execute(
        select(Rule).where(Rule.effective_from <= now).order_by(Rule.key, Rule.version.desc())
    ).scalars().all()
    chosen: dict[str, Rule] = {}
    for r in rows:
        chosen.setdefault(r.key, r)
    values = seed_values()  # defaults guard against a key missing from an older DB
    supplied: dict[str, int] = {}
    for k, r in chosen.items():
        if k in RULE_SPECS:
            values[k] = r.value
            supplied[k] = r.version
    version = max(supplied.values()) if supplied else 0
    return RuleSet(values=values, version=version, as_of=now, rows=supplied)


def get_active_ruleset(session: Session | None = None, *, fresh: bool = False, now: datetime | None = None) -> RuleSet:
    """Cached 60s, cache busted on amendment. Decision cycles call with fresh=True."""
    t = time.monotonic()
    if not fresh and now is None and _cache["rs"] is not None and t - _cache["at"] < _CACHE_TTL:
        return _cache["rs"]
    at = now or clock.now()
    if session is not None:
        rs = _build(session, at)
    else:
        with session_scope() as s:
            rs = _build(s, at)
    if now is None:
        _cache["rs"], _cache["at"] = rs, t
    return rs


def ruleset_as_of(session: Session, at: datetime) -> RuleSet:
    return _build(session, clock.ensure_utc(at))


def max_version(session: Session) -> int:
    return session.execute(select(func.max(Rule.version))).scalar() or 0


def amend(
    changes: dict[str, Any],
    source: str,
    note: str | None = None,
    effective_from: datetime | None = None,
    session: Session | None = None,
) -> int:
    """Append a new version. Never UPDATEs. Returns the new version (or the current one if no-op)."""
    valid, errs = validate_changes(changes)
    if errs:
        raise RuleValidationError("; ".join(f"{k}: {v}" for k, v in errs.items()))
    if not valid:
        raise RuleValidationError("no changes supplied")

    def _do(s: Session) -> int:
        eff = clock.ensure_utc(effective_from) if effective_from else clock.now()
        current = _build(s, max(eff, clock.now()))
        really = {k: v for k, v in valid.items() if current.values.get(k) != v}
        if not really:
            return current.version
        new_version = max_version(s) + 1
        for k, v in really.items():
            s.add(Rule(version=new_version, key=k, value=v, effective_from=eff, source=source, note=note))
        s.flush()
        return new_version

    if session is not None:
        v = _do(session)
    else:
        with session_scope() as s:
            v = _do(s)
    bust_cache()
    return v


def values_at_version(session: Session, version: int) -> dict[str, Any]:
    """Rule values as of a version number (ignores effective_from; used for diffs/audit)."""
    rows = session.execute(select(Rule).where(Rule.version <= version).order_by(Rule.key, Rule.version.desc())).scalars().all()
    out: dict[str, Any] = {}
    for r in rows:
        out.setdefault(r.key, r.value)
    return out


def diff(v_from: int, v_to: int, session: Session | None = None) -> dict[str, dict[str, Any]]:
    def _do(s: Session) -> dict[str, dict[str, Any]]:
        a, b = values_at_version(s, v_from), values_at_version(s, v_to)
        return {k: {"from": a.get(k), "to": b.get(k)} for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}

    if session is not None:
        return _do(session)
    with session_scope() as s:
        return _do(s)


def seed_rules(session: Session) -> None:
    """Version 1, source 'seed'. Idempotent."""
    if session.execute(select(func.count(Rule.id))).scalar():
        return
    eff = clock.parse_ts("2026-12-01T00:00:00+00:00")
    for k, v in seed_values().items():
        session.add(Rule(version=1, key=k, value=v, effective_from=eff, source="seed", note=_note_for(k)))
    for rid, text in RULE_TEXT.items():
        session.add(Rule(version=1, key=f"text.{rid}", value=text, effective_from=eff, source="seed", note="brief"))
    session.flush()


def _note_for(key: str) -> str | None:
    return RULE_SPECS[key].description
