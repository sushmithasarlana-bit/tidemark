"""SQLAlchemy 2.x schema. Postgres in production (JSONB / native arrays), SQLite in tests.

Every datetime is timezone-aware UTC. `UTCDateTime` enforces that on the way in and out,
because SQLite drops tzinfo and a naive datetime is exactly how an exit lands on the wrong day.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator):
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime refused: all timestamps must be timezone-aware (UTC)")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


JSONType = JSON().with_variant(JSONB(), "postgresql")
StrArray = JSON().with_variant(ARRAY(String()), "postgresql")
IntArray = JSON().with_variant(ARRAY(Integer()), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- sources & news
class Source(Base):
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    domain: Mapped[str | None] = mapped_column(String(200))
    tier: Mapped[str] = mapped_column(String(20))  # regulator|wire|outlet|aggregator|social
    weight: Mapped[float] = mapped_column(Float, default=0.5)
    alpha: Mapped[float | None] = mapped_column(Float)  # optional per-source learning-rate override
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)


class TierPrior(Base):
    """Per-tier prior so a brand-new outlet starts near its tier's average, not at a flat 0.5."""

    __tablename__ = "tier_priors"
    tier: Mapped[str] = mapped_column(String(20), primary_key=True)
    weight: Mapped[float] = mapped_column(Float, default=0.5)
    n_updates: Mapped[int] = mapped_column(Integer, default=0)


class NewsCluster(Base):
    __tablename__ = "news_clusters"
    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_news_item_id: Mapped[int | None] = mapped_column(Integer)  # set right after first member
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    member_ids: Mapped[list[int]] = mapped_column(IntArray, default=list)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime)
    corroboration_count: Mapped[int] = mapped_column(Integer, default=1)
    last_scored_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class NewsItem(Base):
    __tablename__ = "news_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    external_id: Mapped[str | None] = mapped_column(String(200))
    headline: Mapped[str] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    symbols: Mapped[list[str]] = mapped_column(StrArray, default=list)
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    cluster_id: Mapped[int | None] = mapped_column(ForeignKey("news_clusters.id"))

    source: Mapped[Source] = relationship()
    __table_args__ = (UniqueConstraint("source_id", "external_id", name="uq_news_source_ext"),)


# ---------------------------------------------------------------- judgement
class Candidate(Base):
    __tablename__ = "candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int | None] = mapped_column(ForeignKey("news_clusters.id"))
    news_item_id: Mapped[int | None] = mapped_column(ForeignKey("news_items.id"))  # R1 link
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id"))
    symbol: Mapped[str | None] = mapped_column(String(16), index=True)
    direction: Mapped[str] = mapped_column(String(10), default="none")  # long|none|bearish
    materiality: Mapped[float] = mapped_column(Float, default=0.0)
    novelty: Mapped[float] = mapped_column(Float, default=0.0)
    source_weight: Mapped[float] = mapped_column(Float, default=0.5)
    corroboration_count: Mapped[int] = mapped_column(Integer, default=1)
    conviction: Mapped[float] = mapped_column(Float, default=0.0)
    thesis: Mapped[str | None] = mapped_column(Text)
    expected_horizon_days: Mapped[int] = mapped_column(Integer, default=1)
    disqualifiers: Mapped[list[str]] = mapped_column(StrArray, default=list)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|taken|rejected|expired
    reject_reason: Mapped[str | None] = mapped_column(String(60))
    model: Mapped[str | None] = mapped_column(String(80))
    price_at_decision: Mapped[float | None] = mapped_column(Float)
    # shadow book (counterfactual learning)
    shadow_price_1d: Mapped[float | None] = mapped_column(Float)
    shadow_price_3d: Mapped[float | None] = mapped_column(Float)
    shadow_pnl_1d: Mapped[float | None] = mapped_column(Float)
    shadow_pnl_3d: Mapped[float | None] = mapped_column(Float)
    shadow_pnl_pct: Mapped[float | None] = mapped_column(Float)
    shadow_scored_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, index=True)


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id"))
    action: Mapped[str] = mapped_column(String(8))  # enter|skip|exit
    rules_version: Mapped[int] = mapped_column(Integer)
    checks: Mapped[dict[str, Any] | list | None] = mapped_column(JSONType)
    rationale: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(80))
    outcome: Mapped[str | None] = mapped_column(String(30))  # filled|unfilled|broker_rejected|blocked
    trade_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, index=True)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    trade_id: Mapped[int | None] = mapped_column(Integer)
    alpaca_order_id: Mapped[str | None] = mapped_column(String(64), index=True)
    client_order_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    role: Mapped[str] = mapped_column(String(16), default="entry")  # entry|exit_oco|exit_close
    symbol: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    qty: Mapped[float] = mapped_column(Float)
    type: Mapped[str] = mapped_column(String(16))
    filled_qty: Mapped[float | None] = mapped_column(Float)
    filled_avg_price: Mapped[float | None] = mapped_column(Float)
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)
    status: Mapped[str] = mapped_column(String(24))
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


class Trade(Base):
    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(8), default="open", index=True)  # open|closed
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("candidates.id"))
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("decisions.id"))
    source_id: Mapped[int | None] = mapped_column(ForeignKey("sources.id"))
    entry_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    exit_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    oco_order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    # R1: a trade cannot exist without its news item.
    entry_news_item_id: Mapped[int] = mapped_column(ForeignKey("news_items.id"), nullable=False)
    qty: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float | None] = mapped_column(Float)
    stop_price: Mapped[float | None] = mapped_column(Float)
    target_price: Mapped[float | None] = mapped_column(Float)
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    exit_reason: Mapped[str | None] = mapped_column(String(10))  # target|stop|time|rule|eod_flat
    pnl: Mapped[float | None] = mapped_column(Float)
    pnl_pct: Mapped[float | None] = mapped_column(Float)
    rationale: Mapped[str] = mapped_column(Text)
    deadline_at: Mapped[datetime] = mapped_column(UTCDateTime)
    deadline_note: Mapped[str | None] = mapped_column(Text)
    thesis_played_out: Mapped[bool | None] = mapped_column(Boolean)
    rules_version: Mapped[int | None] = mapped_column(Integer)


class PortfolioSnap(Base):
    __tablename__ = "portfolio_snaps"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    equity: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    positions: Mapped[list | dict | None] = mapped_column(JSONType)
    benchmark_spy: Mapped[float | None] = mapped_column(Float)


# ---------------------------------------------------------------- rules & email
class Rule(Base):
    """Append-only. One row per (key, version). Never UPDATE; amend() writes new versions."""

    __tablename__ = "rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, index=True)
    key: Mapped[str] = mapped_column(String(60), index=True)
    value: Mapped[Any] = mapped_column(JSONType)
    effective_from: Mapped[datetime] = mapped_column(UTCDateTime)
    source: Mapped[str] = mapped_column(String(120))  # seed | email:<message_id> | admin
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)
    __table_args__ = (UniqueConstraint("key", "version", name="uq_rules_key_version"),)


class RuleAmendment(Base):
    __tablename__ = "rule_amendments"
    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int | None] = mapped_column(ForeignKey("emails_in.id"))
    raw_excerpt: Mapped[str | None] = mapped_column(Text)
    interpretation: Mapped[str | None] = mapped_column(Text)
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    rules_version: Mapped[int | None] = mapped_column(Integer)
    effective_from: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reply_email_out_id: Mapped[int | None] = mapped_column(Integer)
    reply_body: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)


class EmailIn(Base):
    __tablename__ = "emails_in"
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(String(300), unique=True)
    from_addr: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime)
    classification: Mapped[str | None] = mapped_column(String(24))
    handled: Mapped[bool] = mapped_column(Boolean, default=False)


class EmailOut(Base):
    __tablename__ = "emails_out"
    id: Mapped[int] = mapped_column(primary_key=True)
    to_addr: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(Text)
    body_html: Mapped[str | None] = mapped_column(Text)
    body_text: Mapped[str | None] = mapped_column(Text)
    message_id: Mapped[str | None] = mapped_column(String(300))
    in_reply_to: Mapped[str | None] = mapped_column(String(300))
    sent_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)
    kind: Mapped[str] = mapped_column(String(30))  # daily_report|amendment_ack|answer|clarify|ack|test
    status: Mapped[str] = mapped_column(String(20))  # sent|failed|dry_run
    error: Mapped[str | None] = mapped_column(Text)


class Family(Base):
    __tablename__ = "families"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    contact_email: Mapped[str] = mapped_column(String(320))
    units: Mapped[int] = mapped_column(Integer)
    token: Mapped[str] = mapped_column(String(64), unique=True)  # opaque slug for /client/[token]


# ---------------------------------------------------------------- operations
class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_name: Mapped[str] = mapped_column(String(60), index=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|ok|error|skipped
    error: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


class CostEvent(Base):
    __tablename__ = "cost_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"))
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    kind: Mapped[str] = mapped_column(String(16))  # classify|analyse|report|inbox|infra
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, index=True)


class RiskEvent(Base):
    __tablename__ = "risk_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, index=True)
    type: Mapped[str] = mapped_column(String(40), index=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    action_taken: Mapped[str | None] = mapped_column(Text)


class SourceScoreHistory(Base):
    __tablename__ = "source_score_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)
    old_w: Mapped[float] = mapped_column(Float)
    new_w: Mapped[float] = mapped_column(Float)
    trade_id: Mapped[int | None] = mapped_column(Integer)
    candidate_id: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[float] = mapped_column(Float)
    is_shadow: Mapped[bool] = mapped_column(Boolean, default=False)
    alpha_used: Mapped[float] = mapped_column(Float)


class KV(Base):
    """Small durable state: last report time, session-open equity, etc."""

    __tablename__ = "kv_state"
    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)


Index("ix_trades_open", Trade.status, Trade.deadline_at)
