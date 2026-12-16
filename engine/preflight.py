"""Pre-flight checklist runner:  python -m engine.preflight [--live-order]

Reads the real environment. Each check prints PASS/FAIL with evidence. Nothing here is mocked.
--live-order places ONE real PAPER market order on SPY and closes it (a paper account: no real money).
"""
from __future__ import annotations

import sys
import time
import traceback
from datetime import timedelta

from engine.config import get_settings
from engine.core import clock

results: list[tuple[str, bool, str]] = []


def check(name: str):
    def deco(fn):
        try:
            ok, detail = fn()
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=2)}"
        results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}\n        {detail}")
        return fn
    return deco


ORDER_TEST_NAME = "ONE real PAPER order places, fills, and closes; client_order_id replay creates no second order"


def order_test(broker, symbol: str = "SPY", wait_s: float = 30.0, pause: float = 1.0) -> tuple[bool, str]:
    """Buy 1 share and sell it again on the PAPER account. Sends nothing if the market is closed or the symbol is already held."""
    from engine.adapters.types import client_order_id_for

    def held() -> bool:
        return any(p.symbol == symbol for p in broker.get_positions())

    def filled(order_id: str):
        end = time.monotonic() + wait_s
        o = broker.get_order(order_id)
        while not o.is_filled and time.monotonic() < end:
            time.sleep(pause)
            o = broker.get_order(order_id)
        return o

    if not broker.is_market_open():
        return False, "market is closed; no order was sent"
    if held():
        return False, f"{symbol} is already held; no order was sent (closing would sell the real position)"
    cid = client_order_id_for(999_000_000_000 + int(time.time()))
    o1 = broker.submit_market_order(symbol, 1, "buy", cid)
    o2 = broker.submit_market_order(symbol, 1, "buy", cid)
    buy = filled(o1.id)
    if not buy.is_filled:
        broker.cancel_open_orders(symbol)
    closed = broker.close_position(symbol) if held() else None
    sell = filled(closed.id) if closed else None
    flat = not held()
    ok = o1.id == o2.id and buy.is_filled and sell is not None and sell.is_filled and flat
    return ok, (f"replay returned the same order: {o1.id == o2.id}; buy {buy.status} at {buy.filled_avg_price}; "
                f"sell {sell.status if sell else 'not sent'} at {sell.filled_avg_price if sell else None}; {symbol} position flat: {flat}")


def run_order_test() -> dict:
    """Used by POST /admin/order-test: only the order check, so no test email is sent again."""
    from engine.adapters.alpaca import AlpacaBroker

    try:
        ok, detail = order_test(AlpacaBroker())  # always the real paper account, even when DRY_RUN=true
    except Exception as e:  # noqa: BLE001
        ok, detail = False, f"{type(e).__name__}: {e}"
    return {"passed": ok, "checks": [{"name": ORDER_TEST_NAME, "ok": ok, "detail": detail}]}


def main(argv: list[str]) -> int:
    results.clear()
    s = get_settings()
    from engine.core.guards import LiveTradingForbidden, assert_paper

    @check("paper-api guard rejects a live base URL")
    def _():
        try:
            assert_paper("https://api.alpaca.markets")
            return False, "live URL was accepted!"
        except LiveTradingForbidden:
            return True, "live URL refused; configured URL is " + s.alpaca_base_url

    from engine.adapters.alpaca import AlpacaBroker
    broker = None

    @check("GET /v2/account returns the paper account, equity near 100000")
    def _():
        nonlocal broker
        broker = AlpacaBroker()
        a = broker.get_account()
        return abs(a.equity - 100_000) < 5_000 and a.status.endswith("active"), f"equity ${a.equity:,.2f} cash ${a.cash:,.2f} status {a.status}"

    if broker is None:
        print("\nAlpaca not reachable; remaining checks skipped.")
        return 1

    @check("calendar for the pilot window comes from Alpaca /v2/calendar")
    def _():
        from engine.core.calendar import TradingCalendar
        cal = TradingCalendar(broker.calendar_provider())
        days = [d.isoformat() for d in cal.next_n_trading_days(clock.et_date(clock.now()) - timedelta(days=1), 4)]
        dl = cal.deadline_for(clock.now(), 3)
        return len(days) == 4, f"next sessions {days}; a position opened now must sell by {dl.isoformat()}"

    @check("IEX latest trade / minute-bar fallback works")
    def _():
        p = broker.get_price("SPY")
        return p is not None, f"SPY {p}"

    @check("News arrives from Alpaca REST")
    def _():
        from engine.adapters.news_sources import AlpacaNews
        items = AlpacaNews(broker).fetch(clock.now() - timedelta(hours=12), 10, pages=1)
        return len(items) > 0, f"{len(items)} items; first: {items[0].headline[:80] if items else None!r}"

    @check("News websocket connects and reconnects after a forced drop")
    def _():
        from engine.adapters.news_sources import AlpacaNewsStream
        st = AlpacaNewsStream(lambda items: None)
        st.start()
        time.sleep(6)
        first = st.connects
        st.force_drop()
        time.sleep(8)
        st.stop()
        return first >= 1 and st.connects >= first + 1, f"connects before drop {first}, after {st.connects}"

    @check("SEC EDGAR returns current 8-K filings with the required User-Agent")
    def _():
        from engine.adapters.news_sources import SecEdgar
        items = SecEdgar().fetch(clock.now() - timedelta(days=2), 20, enrich=2)
        return len(items) > 0, f"{len(items)} filings; e.g. {items[0].headline[:90] if items else None!r}"

    @check("LLM structured call works and is cost-metered")
    def _():
        from engine.adapters.llm import get_llm
        from engine.db.migrate import run_migrations
        run_migrations()
        out = get_llm().structured(system="Return the requested JSON.", user="same_event for two identical headlines: 'A'/'A'", model=s.model_classifier,
                                   schema={"type": "object", "properties": {"same_event": {"type": "boolean"}}, "required": ["same_event"]},
                                   tool_name="probe", kind="classify")
        return "same_event" in out, str(out)

    @check("IMAP login works (inbound operator mail)")
    def _():
        import imaplib
        imap = imaplib.IMAP4_SSL(s.imap_host, timeout=20)
        try:
            imap.login(s.smtp_user, s.smtp_pass)
            typ, _d = imap.select("INBOX", readonly=True)  # readonly: does not mark anything as read
            return typ == "OK", f"logged in as {s.smtp_user}; INBOX opened read-only"
        finally:
            try:
                imap.logout()
            except Exception:  # noqa: BLE001
                pass

    @check("A test report email is sent to the operator address")
    def _():
        from engine.adapters.mailer import get_mailer, send_logged
        from engine.db.session import session_scope
        with session_scope() as sess:
            row = send_logged(sess, get_mailer(), to=s.report_to, subject="[PRE-FLIGHT] Tidemark test report",
                              text="Pre-flight test. If you can read this, SMTP works.", html="<p>Pre-flight test. <a href='https://example.com'>link</a></p>", kind="test")
            return row.status == "sent", f"status {row.status} {row.error or ''}"

    if "--live-order" in argv:
        @check(ORDER_TEST_NAME)
        def _():
            return order_test(broker)

    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
    return 1 if bad else 0


def run_checks(live_order: bool = False) -> dict:
    """Used by POST /admin/preflight so the checks can run inside the deployed environment."""
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(["--live-order"] if live_order else [])
    return {"passed": code == 0, "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in results]}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
