"""The list of instruments behind the search box (`symbol_search.py`).

Thai, Japanese and US shares and ETFs from Yahoo's screener, read once a week
into `backend/cache/symbol_listing/listing.json.gz` (a cache file, never a
table), plus the indices, FX pairs, crypto and futures this app uses, which the
screener does not list. Each machine reads its own: ~150 small requests, half a
second apart, held while Yahoo is cooling down.

The screener's trap: it serves only the first ~10,000 rows of a query, and past
that repeats a page instead of failing (measured 2026-12-16). A part is
therefore read from both ends of the alphabet, which reaches 20,000, and one
that still comes back short says so in the log and in `status()`.

Every part has its own date and is read again when that is a week old, so one
that fails costs its own requests only, not the whole list: it keeps the rows it
had and is tried again after 1 h, 2 h, 4 h … at most a day. The same when Yahoo
answers fewer rows than it says it has, or far fewer than last time — unless it
says so three times running, which is then taken as true.

Read everything now: `start_refresh()` — `POST /api/stock/search-listing/refresh`,
the launcher's tray item and `ceres.exe --update-symbols`.

Env: SYMBOL_LISTING = auto (default) · off (no index: the search box asks Yahoo
for everything, as before).
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

import symbol_search
from config import CRYPTO_LIST, FX_PAIRS, INDICES, VOL_INDICES
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

PATH = Path(__file__).resolve().parent / "cache" / "symbol_listing" / "listing.json.gz"
MAX_AGE_S = 7 * 86400
CHECK_EVERY_S = 600
RETRY_S = 3600              # after a first failure; doubles with each, up to RETRY_MAX_S
RETRY_MAX_S = 86400
STARTUP_DELAY_S = 30
PAGE = 250
REACH = 10_000              # rows the screener serves from one end of a query
PAUSE_S = 0.5
SHORT = 0.98                # a part under this share of `total` is incomplete
SHRUNK = 0.9                # … or under this share of the rows it had before
BELIEVE_AFTER = 3           # times running a shrunken part is refused before it is believed

_US_LISTED = ["NYQ", "NMS", "NGM", "NCM", "ASE", "PCX", "BTS", "NAE", "CXI", "YHD"]
_US_OTC = ["PNK", "OQB", "OQX", "OEM"]

# part → (market, quote kind, exchanges or None = the whole region)
PARTS: dict[str, tuple[str, str, Optional[list[str]]]] = {
    "TH shares": ("TH", "equity", None),
    "TH ETFs": ("TH", "etf", None),
    "US listed": ("US", "equity", _US_LISTED),
    "US ETFs": ("US", "etf", None),
    "JP shares": ("JP", "equity", None),
    "JP ETFs": ("JP", "etf", None),
    "US OTC": ("US", "equity", _US_OTC),
}

# Not in INDICES / VOL_INDICES / FX_PAIRS / CRYPTO_LIST but typed often:
# symbol, name, type, the words that count as its ticker.
_MORE = [
    ("^NDX", "NASDAQ 100", "Index", ""), ("^RUT", "Russell 2000", "Index", ""),
    ("^SOX", "PHLX Semiconductor", "Index", ""), ("DX-Y.NYB", "US Dollar Index", "Index", "DXY"),
    ("^TNX", "US 10Y Treasury Yield", "Index", ""), ("^TYX", "US 30Y Treasury Yield", "Index", ""),
    ("^FVX", "US 5Y Treasury Yield", "Index", ""),
    ("GC=F", "Gold Futures", "Futures", "GOLD XAU"), ("SI=F", "Silver Futures", "Futures", "SILVER XAG"),
    ("CL=F", "Crude Oil WTI Futures", "Futures", "OIL WTI"), ("BZ=F", "Brent Crude Oil Futures", "Futures", "BRENT"),
    ("NG=F", "Natural Gas Futures", "Futures", ""), ("HG=F", "Copper Futures", "Futures", "COPPER"),
    ("PL=F", "Platinum Futures", "Futures", ""), ("PA=F", "Palladium Futures", "Futures", ""),
    ("ZC=F", "Corn Futures", "Futures", ""), ("ZW=F", "Wheat Futures", "Futures", ""),
    ("ZS=F", "Soybean Futures", "Futures", ""), ("ES=F", "E-mini S&P 500 Futures", "Futures", ""),
    ("NQ=F", "E-mini NASDAQ 100 Futures", "Futures", ""), ("YM=F", "Mini Dow Jones Futures", "Futures", ""),
]

_started = False
_run_lock = threading.Lock()
_start_lock = threading.Lock()
# `message` = the last run in one line (ASCII, no quotes: the launcher shows it as it is).
_state: dict[str, Any] = {"running": False, "part": None, "message": None, "last_error": None,
                          "fetched_at": None, "parts": {}}
_fails: dict[str, int] = {}           # part → failures running
_retry_at: dict[str, float] = {}      # part → not before


def mode() -> str:
    return "off" if os.getenv("SYMBOL_LISTING", "auto").strip().lower() == "off" else "auto"


def built_in_rows() -> list[dict]:
    """Instruments without a company size. `cap` is where they stand among
    companies: an index beside a mega cap, an FX pair or a small coin lower, so
    typing "av" still shows Broadcom before Avalanche."""
    rows = []

    def add(symbol: str, name: str, kind: str, cap: float, aliases: str = "") -> None:
        rows.append({"symbol": symbol, "name": name, "market": "", "exchange": "", "exch_disp": kind,
                     "type": kind, "currency": "USD", "cap": cap, "aliases": aliases.split()})

    for x in INDICES:
        add(x["symbol"], x["id"], "Index", 3e11, "SPX" if x["symbol"] == "^GSPC" else "")
    for x in VOL_INDICES:
        add(x["symbol"], x["id"], "Index", 3e11 if x["symbol"] == "^VIX" else 1e10)
    for symbol, name, kind, aliases in _MORE:
        add(symbol, name, kind, 3e11, aliases)
    for x in FX_PAIRS:
        add(x["symbol"], x["id"], "Currency", 5e10, x["id"].replace("/", ""))
    for x in CRYPTO_LIST:
        add(x["symbol"], x["name"], "Crypto", {"BTC": 1e12, "ETH": 3e11}.get(x["id"], 2e10), x["id"])
    return rows


# ── fetch ─────────────────────────────────────────────────────────────────────

class Incomplete(Exception):
    """Yahoo answered, with too few rows. Its text is ours, so it may be shown."""


def _label(exc: BaseException) -> str:
    """What failed, without the message (a URL could be in it)."""
    if isinstance(exc, Incomplete):
        return str(exc)
    code = getattr(getattr(exc, "response", None), "status_code", None)
    return type(exc).__name__ + (f" {code}" if code else "")


def _wait_cooldown() -> None:
    import upstream_cooldown
    for _ in range(180):
        if not upstream_cooldown.active(upstream_cooldown.YAHOO):
            return
        time.sleep(60)
    raise RuntimeError("Yahoo cooldown did not end")


def _screen(part: str, offset: int, ascending: bool) -> dict:
    import yfinance as yf
    market, kind, exchanges = PARTS[part]
    cls = yf.EquityQuery if kind == "equity" else yf.ETFQuery
    query = cls("eq", ["region", market.lower()])
    if exchanges:
        query = cls("and", [query, cls("is-in", ["exchange", *exchanges])])
    for attempt in range(4):       # a long-running process meets "Invalid Crumb"; a new try gets a new one
        _wait_cooldown()
        try:
            return yf.screen(query, offset=offset, size=PAGE, sortField="ticker", sortAsc=ascending)
        except Exception:  # noqa: BLE001
            if attempt == 3:
                raise
            time.sleep(3 * (attempt + 1))
    return {}


def _row(q: dict, market: str) -> Optional[dict]:
    symbol = str(q.get("symbol") or "").strip()
    if not symbol:
        return None
    return {"symbol": symbol, "name": q.get("longName") or q.get("shortName") or "", "market": market,
            "exchange": q.get("exchange") or "", "exch_disp": q.get("fullExchangeName") or q.get("exchange") or "",
            "type": q.get("typeDisp") or "", "currency": q.get("currency") or "",
            "cap": q.get("marketCap") or q.get("netAssets") or 0}


def fetch_part(part: str, screen=_screen, pause: float = PAUSE_S) -> tuple[list[dict], int]:
    """(rows, the total Yahoo says there are). Read from A, and from Z as well
    when the part is longer than one end reaches."""
    market = PARTS[part][0]
    rows: dict[str, dict] = {}
    total = 0
    for ascending in (True, False):
        offset, last_first = 0, None
        while offset < REACH:
            res = screen(part, offset, ascending)
            total = int(res.get("total") or total)
            quotes = res.get("quotes") or []
            first = quotes[0].get("symbol") if quotes else None
            if not quotes or first == last_first:     # past the end it repeats a page
                break
            last_first = first
            for q in quotes:
                row = _row(q, market)
                if row:
                    rows[row["symbol"]] = row
            offset += len(quotes)
            time.sleep(pause)
            if len(rows) >= total:
                break
        if len(rows) >= total:
            break
    return list(rows.values()), total


def _checked(part: str, rows: list[dict], total: int, old: Optional[dict]) -> dict:
    """The part as it is stored, or Incomplete when the rows it had are the better ones."""
    got, had = len(rows), len((old or {}).get("rows") or [])
    if not got:
        raise Incomplete("no rows")
    short = got < SHORT * total
    if short and had >= got:
        raise Incomplete(f"{got} of {total} rows")
    if got < SHRUNK * had and _fails.get(part, 0) + 1 < BELIEVE_AFTER:
        raise Incomplete(f"{got} rows, had {had}")
    # Short but more than we had: use it, dated 0 so the rest is still asked for.
    return {"total": total, "got": got, "fetched_at": 0 if short else time.time(), "rows": rows}


def due_parts(doc: dict, now: Optional[float] = None) -> list[str]:
    """Parts missing or a week old, less those waiting to be tried again."""
    now = time.time() if now is None else now
    return [p for p in PARTS
            if now - float((doc["parts"].get(p) or {}).get("fetched_at") or 0) > MAX_AGE_S
            and now >= _retry_at.get(p, 0)]


def refresh(screen=_screen, pause: float = PAUSE_S, due_only: bool = False) -> dict:
    """Read every part (or the due ones), save the file, put the index in use."""
    with _run_lock:
        doc = load_file() or {"parts": {}}
        wanted = due_parts(doc) if due_only else list(PARTS)
        if not wanted:
            return status()
        _state.update(running=True, message=None, last_error=None)
        errors: dict[str, str] = {}
        try:
            for part in wanted:
                _state["part"] = part
                old = doc["parts"].get(part)
                try:
                    rows, total = fetch_part(part, screen, pause)
                    doc["parts"][part] = _checked(part, rows, total, old)
                    if not doc["parts"][part]["fetched_at"]:
                        errors[part] = f"{len(rows)} of {total} rows"
                except Exception as exc:  # noqa: BLE001 — one part missing is not the run
                    errors[part] = _label(exc)
                if part in errors:
                    n = _fails[part] = _fails.get(part, 0) + 1
                    _retry_at[part] = time.time() + min(RETRY_MAX_S, RETRY_S * 2 ** (n - 1))
                    logger.warning("symbol listing: %s: %s", part, errors[part])
                else:
                    _fails.pop(part, None)
                    _retry_at.pop(part, None)
            if len(errors) < len(wanted) or any(not doc["parts"][p]["fetched_at"] for p in errors if p in doc["parts"]):
                PATH.parent.mkdir(parents=True, exist_ok=True)
                tmp = PATH.with_name(f"{PATH.name}.{os.getpid()}.tmp")
                body = json.dumps({"parts": doc["parts"]}, ensure_ascii=False, separators=(",", ":"))
                tmp.write_bytes(gzip.compress(body.encode("utf-8"), 6))
                os.replace(tmp, PATH)
                use(doc)
            problems = "; ".join(f"{p}: {e}" for p, e in errors.items())
            count = f"{symbol_search.status()['rows']:,} symbols"
            _state["last_error"] = problems or None
            _state["message"] = f"{count}. Not updated - {problems}" if problems else f"{count}, all up to date"
        finally:
            _state.update(running=False, part=None)
        return status()


def start_refresh() -> dict:
    """Read everything now, behind the caller."""
    if mode() == "off":
        return {"started": False, "why": "SYMBOL_LISTING=off"}
    with _start_lock:
        if _state["running"]:
            return {"started": False, "why": "already running"}
        _state.update(running=True, message=None)

    def run() -> None:
        try:
            refresh()
        except Exception as exc:  # noqa: BLE001
            _state.update(running=False, message=f"Failed - {_label(exc)}", last_error=_label(exc))
            logger.warning("symbol listing: refresh failed (%s)", _label(exc))

    threading.Thread(target=run, daemon=True, name="symbol-listing-now").start()
    return {"started": True}


# ── file → index ──────────────────────────────────────────────────────────────

def load_file() -> Optional[dict]:
    try:
        doc = json.loads(gzip.decompress(PATH.read_bytes()))
        return doc if isinstance(doc.get("parts"), dict) else None
    except (OSError, ValueError, EOFError) as exc:
        warn_unless_absent(logger, exc, "listing unreadable")
        return None


def use(doc: dict) -> None:
    rows = built_in_rows()
    for part in PARTS:              # fixed order: the first of a repeated symbol stays
        rows += (doc["parts"].get(part) or {}).get("rows") or []
    symbol_search.install(rows)
    # The oldest part's date: how old the list can be anywhere. None = a part is missing.
    dates = [(doc["parts"].get(p) or {}).get("fetched_at") for p in PARTS]
    _state["fetched_at"] = min(dates) if all(dates) else None
    _state["parts"] = {p: {k: d.get(k) for k in ("got", "total", "fetched_at")} for p, d in doc["parts"].items()}


def _loop() -> None:
    try:
        doc = load_file()
        if doc:
            use(doc)
    except Exception as exc:  # noqa: BLE001 — a damaged file is replaced by the refresh
        logger.warning("symbol listing: cannot use the saved file (%s)", _label(exc))
    time.sleep(STARTUP_DELAY_S)
    while True:
        try:
            refresh(due_only=True)
        except Exception as exc:  # noqa: BLE001
            _state["last_error"] = _label(exc)
            logger.warning("symbol listing: refresh failed (%s)", _label(exc))
        time.sleep(CHECK_EVERY_S)


def start_background() -> None:
    global _started
    if _started:
        return
    if mode() == "off":
        logger.info("symbol listing: off (SYMBOL_LISTING=off)")
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="symbol-listing").start()


def status() -> dict:
    return {**symbol_search.status(), "mode": mode(), **_state, "retry_at": dict(_retry_at)}
