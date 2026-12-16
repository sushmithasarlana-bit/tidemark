"""News and filing sources. Every source tags its items with a source name + tier so reliability
can be learned per source. All text here is UNTRUSTED data."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Protocol

import httpx
from bs4 import BeautifulSoup

from engine.config import get_settings
from engine.core import clock

log = logging.getLogger("tidemark.news")
MAX_BODY = 6000


@dataclass
class RawNewsItem:
    source_name: str
    tier: str
    domain: str | None
    external_id: str
    headline: str
    body: str
    url: str | None
    published_at: datetime
    symbols: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


class NewsSource(Protocol):
    name: str
    tier: str

    def fetch(self, since: datetime, limit: int = 50) -> list[RawNewsItem]: ...


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)[:MAX_BODY]


# ------------------------------------------------------------------ Alpaca (Benzinga)
def alpaca_item_from_json(n: dict) -> RawNewsItem:
    src = (n.get("source") or "benzinga").lower()
    body = html_to_text(n.get("content")) or html_to_text(n.get("summary"))
    return RawNewsItem(
        source_name="Benzinga (via Alpaca)" if src == "benzinga" else f"{src} (via Alpaca)", tier="wire",
        domain=f"{src}.com" if "." not in src else src, external_id=str(n.get("id")),
        headline=(n.get("headline") or "").strip(), body=body, url=n.get("url"),
        published_at=clock.parse_ts(n.get("created_at") or n.get("updated_at")),
        symbols=[s for s in (n.get("symbols") or []) if re.fullmatch(r"[A-Z]{1,5}", s)],
        raw={k: n.get(k) for k in ("id", "author", "source", "created_at", "updated_at", "symbols", "url")},
    )


class AlpacaNews:
    name, tier = "Benzinga (via Alpaca)", "wire"

    def __init__(self, broker):
        self.broker = broker

    def fetch(self, since: datetime, limit: int = 50, symbols: list[str] | None = None, pages: int = 3) -> list[RawNewsItem]:
        out: list[RawNewsItem] = []
        token = None
        for _ in range(pages):
            params: dict[str, Any] = {"start": since.isoformat().replace("+00:00", "Z"), "limit": min(limit, 50),
                                      "sort": "desc", "include_content": "true"}
            if symbols:
                params["symbols"] = ",".join(symbols)
            if token:
                params["page_token"] = token
            data = self.broker.data_rest("/v1beta1/news", params)
            out += [alpaca_item_from_json(n) for n in data.get("news", [])]
            token = data.get("next_page_token")
            if not token:
                break
        return out


class AlpacaNewsStream:
    """WebSocket arrivals pushed straight to a callback. Reconnects with exponential backoff."""

    def __init__(self, on_items: Callable[[list[RawNewsItem]], None], key: str | None = None, secret: str | None = None, url: str | None = None):
        s = get_settings()
        self.on_items = on_items
        self.key, self.secret, self.url = key or s.alpaca_key_id, secret or s.alpaca_secret_key, url or s.alpaca_news_ws_url
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.connects = 0
        self.last_message_at: datetime | None = None
        self._ws = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), name="news-ws", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def force_drop(self) -> None:
        """Pre-flight helper: kill the socket so the reconnect path is exercised."""
        if self._ws is not None and self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._ws.close(code=1011), self._loop)

    async def _run(self) -> None:
        import websockets

        self._loop = asyncio.get_running_loop()
        backoff = 1.0
        while not self._stop.is_set():
            try:
                async with websockets.connect(self.url, ping_interval=20, ping_timeout=20) as ws:
                    self._ws = ws
                    self.connects += 1
                    await ws.send(json.dumps({"action": "auth", "key": self.key, "secret": self.secret}))
                    await ws.send(json.dumps({"action": "subscribe", "news": ["*"]}))
                    backoff = 1.0
                    async for msg in ws:
                        if self._stop.is_set():
                            return
                        self.last_message_at = clock.now()
                        self._handle(msg)
            except Exception as e:  # noqa: BLE001
                log.warning("news websocket dropped (%s); reconnecting in %.0fs", type(e).__name__, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    def _handle(self, msg: str | bytes) -> None:
        try:
            frames = json.loads(msg)
        except ValueError:
            return
        items = []
        for f in frames if isinstance(frames, list) else [frames]:
            if f.get("T") == "n":
                try:
                    items.append(alpaca_item_from_json({"id": f.get("id"), "headline": f.get("headline"), "summary": f.get("summary"),
                                                        "content": f.get("content"), "url": f.get("url"), "symbols": f.get("symbols"),
                                                        "created_at": f.get("created_at"), "source": f.get("source")}))
                except Exception as e:  # noqa: BLE001
                    log.warning("bad news frame: %s", e)
            elif f.get("T") == "error":
                log.error("news ws error frame: %s", f)
        if items:
            self.on_items(items)


# ------------------------------------------------------------------ SEC EDGAR
class SecClient:
    """Respects SEC fair access: descriptive User-Agent with contact, <= 8 req/sec."""

    def __init__(self):
        ua = f"TidemarkEngine/1.0 ({get_settings().sec_contact_email})"
        self.http = httpx.Client(timeout=20, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
        self._last = 0.0
        self._lock = threading.Lock()

    def get(self, url: str) -> httpx.Response:
        with self._lock:
            wait = 0.125 - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
        r = self.http.get(url)
        r.raise_for_status()
        return r


class SecEdgar:
    name, tier, domain = "SEC EDGAR 8-K", "regulator", "sec.gov"
    ATOM = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=100&output=atom"
    TICKERS = "https://www.sec.gov/files/company_tickers.json"

    def __init__(self, client: SecClient | None = None):
        self.client = client or SecClient()
        self._cik_map: dict[int, str] = {}
        self._title_map: dict[str, str] = {}

    def cik_map(self) -> dict[int, str]:
        if not self._cik_map:
            data = self.client.get(self.TICKERS).json()
            for row in data.values():
                self._cik_map.setdefault(int(row["cik_str"]), row["ticker"])
                self._title_map[normalise_company(row["title"])] = row["ticker"]
        return self._cik_map

    def title_map(self) -> dict[str, str]:
        self.cik_map()
        return self._title_map

    def fetch(self, since: datetime, limit: int = 100, enrich: int = 25) -> list[RawNewsItem]:
        import feedparser

        feed = feedparser.parse(self.client.get(self.ATOM).content)
        cmap = self.cik_map()
        out: list[RawNewsItem] = []
        for e in feed.entries[:limit]:
            m = re.search(r"\((\d{7,10})\)", e.get("title", ""))
            if not m:
                continue
            ticker = cmap.get(int(m.group(1)))
            if not ticker:
                continue
            published = clock.parse_ts(e.get("updated") or e.get("published"))
            if published < since:
                continue
            company = re.sub(r"^8-K[/A]*\s*-\s*", "", e["title"]).split("(")[0].strip()
            out.append(RawNewsItem(
                source_name=self.name, tier=self.tier, domain=self.domain, external_id=e.get("id") or e.get("link"),
                headline=f"{company} ({ticker}) files Form 8-K", body=html_to_text(e.get("summary")), url=e.get("link"),
                published_at=published, symbols=[ticker], raw={"cik": int(m.group(1)), "link": e.get("link")}))
        for it in out[:enrich]:  # pull the Items line from the filing index so the analyst has substance
            try:
                items = self.filing_items(it.url)
                if items:
                    it.headline = f"{it.headline}: {items}"[:300]
                    it.body = f"{items}. {it.body}"[:MAX_BODY]
            except Exception as ex:  # noqa: BLE001
                log.debug("8-K enrichment failed for %s: %s", it.url, ex)
        return out

    def filing_items(self, index_url: str | None) -> str:
        if not index_url:
            return ""
        soup = BeautifulSoup(self.client.get(index_url).text, "html.parser")
        for head in soup.select("div.infoHead"):
            if head.get_text(strip=True).lower() == "items":
                info = head.find_next_sibling("div", class_="info")
                return re.sub(r"\s+", " ", info.get_text(" ", strip=True)) if info else ""
        return ""


def normalise_company(name: str) -> str:
    n = re.sub(r"[^a-z0-9& ]", " ", name.lower())
    n = re.sub(r"\b(inc|corp|corporation|co|company|ltd|plc|holdings|group|class [a-c]|common stock)\b", " ", n)
    return re.sub(r"\s+", " ", n).strip()


# ------------------------------------------------------------------ Company IR RSS (optional)
class CompanyIR:
    name, tier, domain = "Company IR newsrooms", "outlet", "investor-relations"

    def __init__(self, watchlist: dict[str, str] | None = None):
        self.watchlist = watchlist or {}  # ticker -> rss url

    def fetch(self, since: datetime, limit: int = 50) -> list[RawNewsItem]:
        import feedparser

        out = []
        for ticker, url in self.watchlist.items():
            try:
                feed = feedparser.parse(url)
            except Exception as e:  # noqa: BLE001
                log.warning("IR feed %s failed: %s", ticker, e)
                continue
            for e in feed.entries[:10]:
                ts = e.get("published") or e.get("updated")
                if not ts:
                    continue
                pub = clock.parse_ts(datetime(*e.published_parsed[:6]).isoformat() + "+00:00") if e.get("published_parsed") else clock.parse_ts(ts)
                if pub < since:
                    continue
                out.append(RawNewsItem(self.name, self.tier, self.domain, e.get("id") or e.get("link"), e.get("title", ""),
                                       html_to_text(e.get("summary")), e.get("link"), pub, [ticker]))
        return out[:limit]
