"""
Alpaca market data — US stock trades and NBBO quotes from the SIP (every venue,
off-exchange FINRA ADF / TRF prints included).

Why Alpaca and not Webull: Webull's OpenAPI market data is licensed for
non-display use only (no screen, no stored history, no derived works), so a
footprint or a volume profile drawn for a person cannot come from it. Alpaca's
data plans are for one user's own use, on screen included.

Plans (2026-12-18, docs.alpaca.markets/docs/about-market-data-api):
  basic  free — SIP history since 2016 except the latest 15 minutes
         (403 "subscription does not permit querying recent SIP data"),
         200 calls / min
  plus   Algo Trader Plus, $99 / month — real-time SIP, 10,000 calls / min
`ALPACA_DATA_PLAN` says which one the keys have; on basic every `end` is
clamped to now − 15 min so a request is never refused for being recent.
The websocket side of the same data is `sip_stream.py`.

All calls go through `requests`, so `upstream_health` sees them (source
"Alpaca"); the keys ride in headers, never in a URL. One budget is shared by
every caller of this process (`_Budget`): a page is ~2 s and 10,000 rows, and
the limit is per account, so two loops pulling at once must not add up past it.
A part of it (`URGENT_RESERVE`) is kept for the session in progress (`urgent=True`):
back-filling old sessions may take every call but those.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import Iterator

import requests

import config

#: Rows per page — Alpaca's maximum.
PAGE_LIMIT = 10_000
#: How far behind now the free plan answers.
#: Measured 2026-12-18: 899 s back is answered, 880 s is refused (403).
BASIC_DELAY = timedelta(minutes=15, seconds=5)
#: Calls a minute that only `urgent` requests may use.
URGENT_RESERVE = 20
_TIMEOUT = (10, 60)


class AlpacaError(RuntimeError):
    def __init__(self, status: int | None, message: str):
        super().__init__(message)
        self.status = status


def configured() -> bool:
    return bool(config.ALPACA_API_KEY_ID and config.ALPACA_API_SECRET_KEY)


def realtime() -> bool:
    """True when the keys carry a real-time SIP plan (ALPACA_DATA_PLAN=plus)."""
    return config.ALPACA_DATA_PLAN == "plus"


def latest_end(now: datetime | None = None) -> datetime:
    """The latest instant this plan may ask for."""
    now = now or datetime.now(timezone.utc)
    return now if realtime() else now - BASIC_DELAY


def to_alpaca_symbol(symbol: str) -> str:
    """Yahoo writes share classes with '-' (BRK-B), Alpaca with '.' (BRK.B)."""
    return symbol.strip().upper().replace("-", ".")


class _Budget:
    """Calls per rolling minute, shared by every thread of this process."""

    def __init__(self, per_min: int, reserve: int = 0):
        self.per_min = max(1, per_min)
        self.reserve = min(max(0, reserve), self.per_min // 2)
        self._times: deque[float] = deque()
        self._lock = threading.Lock()
        self._paused_until = 0.0

    def take(self, urgent: bool = False) -> None:
        room = self.per_min if urgent else self.per_min - self.reserve
        while True:
            with self._lock:
                now = time.monotonic()
                while self._times and now - self._times[0] >= 60:
                    self._times.popleft()
                wait = max(self._paused_until - now, 0.0)
                if not wait and len(self._times) < room:
                    self._times.append(now)
                    return
                if not wait:
                    wait = 60 - (now - self._times[len(self._times) - room])
            time.sleep(min(max(wait, 0.05), 5.0))

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._paused_until = max(self._paused_until, time.monotonic() + seconds)


_budget = _Budget(config.ALPACA_CALLS_PER_MIN, URGENT_RESERVE)


def _headers() -> dict:
    return {"APCA-API-KEY-ID": config.ALPACA_API_KEY_ID, "APCA-API-SECRET-KEY": config.ALPACA_API_SECRET_KEY}


def _get(path: str, params: dict, urgent: bool = False) -> dict:
    if not configured():
        raise AlpacaError(None, "Alpaca keys not set (ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY in backend/.env)")
    url = f"{config.ALPACA_DATA_URL}{path}"
    for attempt in range(4):
        _budget.take(urgent)
        try:
            r = requests.get(url, headers=_headers(), params=params, timeout=_TIMEOUT)
        except requests.RequestException as exc:
            if attempt == 3:
                raise AlpacaError(None, f"Alpaca unreachable: {type(exc).__name__}") from exc
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 429:
            reset = r.headers.get("X-RateLimit-Reset")
            try:
                wait = max(float(reset) - time.time(), 1.0) if reset else 10.0
            except ValueError:
                wait = 10.0
            _budget.pause(min(wait, 60.0))
            continue
        if r.status_code >= 500 and attempt < 3:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code != 200:
            try:
                msg = r.json().get("message") or r.text[:200]
            except ValueError:
                msg = r.text[:200]
            raise AlpacaError(r.status_code, f"Alpaca {r.status_code}: {msg}")
        return r.json()
    raise AlpacaError(429, "Alpaca kept answering 429")


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def pages(kind: str, symbol: str, start: datetime, end: datetime, feed: str = "sip",
          urgent: bool = False) -> Iterator[list[dict]]:
    """Every row of `kind` ("trades" | "quotes") for one symbol from start to end,
    a page at a time, oldest first. `end` is clamped to what the plan allows, and
    Alpaca includes a row stamped exactly `end`."""
    if kind not in ("trades", "quotes"):
        raise ValueError(kind)
    end = min(end, latest_end())
    if end <= start:
        return
    sym = to_alpaca_symbol(symbol)
    params = {"symbols": sym, "feed": feed, "start": _iso(start), "end": _iso(end), "limit": PAGE_LIMIT, "sort": "asc"}
    token = None
    while True:
        if token:
            params["page_token"] = token
        body = _get(f"/v2/stocks/{kind}", params, urgent)
        rows = (body.get(kind) or {}).get(sym) or []
        if rows:
            yield rows
        token = body.get("next_page_token")
        if not token:
            return


def cash_dividends(symbol: str, start: date, end: date) -> list[dict]:
    """Cash dividends with an ex-date in [start, end], declared ones included:
    `{ex_date, payable_date, record_date, rate, special, …}`. On the free plan too."""
    params = {"symbols": to_alpaca_symbol(symbol), "types": "cash_dividend",
              "start": start.isoformat(), "end": end.isoformat(), "limit": 1000}
    rows: list[dict] = []
    while True:
        body = _get("/v1/corporate-actions", params)
        rows += (body.get("corporate_actions") or {}).get("cash_dividends") or []
        if not body.get("next_page_token"):
            return rows
        params["page_token"] = body["next_page_token"]


def exchanges() -> dict[str, str]:
    """Exchange code → name (`D` = FINRA ADF, the off-exchange prints)."""
    return _get("/v2/stocks/meta/exchanges", {})
