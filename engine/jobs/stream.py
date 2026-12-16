from __future__ import annotations

import logging

from engine.adapters.news_sources import AlpacaNewsStream, RawNewsItem
from engine.config import get_settings
from engine.core import rules
from engine.db.session import session_scope
from engine.jobs.common import Ctx

log = logging.getLogger("tidemark.stream")


def start_news_stream(ctx: Ctx) -> AlpacaNewsStream | None:
    """WebSocket arrivals go straight into news_items (scoring happens on the next cycle)."""
    s = get_settings()
    if not (s.alpaca_key_id and s.alpaca_secret_key):
        log.warning("news websocket not started: Alpaca keys not set")
        return None

    def on_items(items: list[RawNewsItem]) -> None:
        try:
            with ctx.ingest_lock, session_scope() as sess:
                rs = rules.get_active_ruleset(sess)
                ctx.harvester.ingest(sess, items, rs)
        except Exception:  # noqa: BLE001  never let a bad frame kill the socket thread
            log.exception("websocket ingest failed")

    stream = AlpacaNewsStream(on_items)
    stream.start()
    ctx.stream = stream
    return stream
