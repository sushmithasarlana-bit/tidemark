"""Boot-time safety guards."""
from __future__ import annotations

import logging

log = logging.getLogger("tidemark.guards")


class LiveTradingForbidden(RuntimeError):
    """Raised when the configured broker URL is not the Alpaca paper endpoint."""


def assert_paper(base_url: str) -> None:
    """Live trading is forbidden. If the URL does not contain 'paper-api', refuse to boot."""
    if "paper-api" not in (base_url or "").lower():
        log.critical("REFUSING TO BOOT: ALPACA_BASE_URL=%r is not a paper-api endpoint. Live trading is forbidden.", base_url)
        raise LiveTradingForbidden(f"ALPACA_BASE_URL {base_url!r} is not a paper endpoint")
