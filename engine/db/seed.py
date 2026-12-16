"""Idempotent seed: rules v1, the 12 Tidemark Fund client accounts, starter sources, tier priors."""
from __future__ import annotations

import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.core import rules
from engine.db.models import Family, Source, TierPrior

# Tidemark Fund: 12 client accounts with uneven allocations summing to exactly 100,000 units ($1.00/unit at inception).
FAMILIES: list[tuple[str, int]] = [
    ("Alder Holdings", 16200), ("Birchwood Partners", 13400), ("Cobalt Ridge Trust", 11800),
    ("Dunmore Estate", 10500), ("Elmstead Capital", 9300), ("Fenwick Trust", 8200),
    ("Garnet Row Partners", 7400), ("Halloran Trust", 6300), ("Ivybridge Holdings", 5400),
    ("Juniper Hall Trust", 4600), ("Kestrel Partners", 3700), ("Linden Fund", 3200),
]
assert sum(u for _, u in FAMILIES) == 100_000 and len(FAMILIES) == 12


# Starter sources. Brief: tier + weight 0.5. Per-domain outlets are created on demand at the tier prior.
STARTER_SOURCES: list[tuple[str, str, str]] = [
    ("SEC EDGAR 8-K", "sec.gov", "regulator"),
    ("Benzinga (via Alpaca)", "benzinga.com", "wire"),
    ("Company IR newsrooms", "investor-relations", "outlet"),
    ("Aggregators (unattributed)", "aggregator", "aggregator"),
    ("Social (unverified)", "social", "social"),
]

# Starting priors per tier (updated as outcomes arrive). New sources start at their tier's prior.
TIER_PRIORS = {"regulator": 0.60, "wire": 0.55, "outlet": 0.50, "aggregator": 0.40, "social": 0.30}


def seed(session: Session) -> dict[str, int]:
    rules.seed_rules(session)
    if not session.execute(select(func.count(Family.id))).scalar():
        for name, units in FAMILIES:
            session.add(Family(
                name=name,
                contact_email=f"contact@{name.lower().replace(' ', '-')}.example",
                units=units,
                token=secrets.token_urlsafe(18),
            ))
    for tier, w in TIER_PRIORS.items():
        if not session.get(TierPrior, tier):
            session.add(TierPrior(tier=tier, weight=w))
    for name, domain, tier in STARTER_SOURCES:
        if not session.execute(select(Source).where(Source.name == name)).scalar():
            session.add(Source(name=name, domain=domain, tier=tier, weight=0.5))
    session.flush()
    return {
        "rules": session.execute(select(func.count()).select_from(rules.Rule)).scalar() or 0,
        "families": session.execute(select(func.count(Family.id))).scalar() or 0,
        "sources": session.execute(select(func.count(Source.id))).scalar() or 0,
    }
