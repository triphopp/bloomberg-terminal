"""When a dividend is really paid: XD date → pay date, from who announces it.

Yahoo's dividend history has the XD date and the amount but no pay date, so rows
were booked with the pay date = the XD date. AOT went ex on 2026-12-08 and pays on
2027-02-04: the cash showed up two months before the broker had it.

* Thai shares (`.BK`): SETTRADE's rights-and-benefits page of the share — the
  exchange's own XD and payment dates, about the last 3 years and what is declared.
  The data sits in the page as a Nuxt payload, `(function(a,b,…){return {…}})(1,"x",…)`:
  values are the function's arguments. set.or.th and SETTRADE's `/api/` refuse
  scripts (403); this page answers, and robots.txt allows it.
* US shares and ETFs: Alpaca corporate actions (`ex_date`, `payable_date`).
  No keys, or no answer → Yahoo's calendar, for the one XD it names.

Checked 2026-12-23 against pay dates typed from broker statements (DMT, OR, TASCO,
BH, TTW, STANLY, SGOV, MSFT, MU, UNH): the same day in each.

A pay date nobody states is None — never the XD date, never a guess.

Python, not Rust: a plain fetch and a lookup (exceptions 2–3 of the Rust-first rule).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date, timedelta
from typing import Optional
from urllib.parse import quote

import requests

import call_origin
from persist_cache import PersistentStore

logger = logging.getLogger(__name__)

SETTRADE_URL = "https://www.settrade.com/th/equities/quote/{}/rights-benefits"
_UA = {"User-Agent": "Mozilla/5.0 (ceres terminal; research client)"}

FRESH_S = 6 * 3600         # a held answer is used this long
RETRY_S = 30 * 60          # a failed pull is not asked again sooner
KEEP_S = 30 * 86400        # the last good answer stays as fallback this long
YEARS_BACK = 3
DAYS_AHEAD = 120
# Two sources may name the XD a day or two apart (record date, holidays).
MATCH_DAYS = 3
# Yahoo's calendar can pair an XD with the NEXT payment (MU 2026-10-14 → 2027-01-13;
# it paid on 10-29). A US dividend is paid within weeks of its XD.
YAHOO_MAX_GAP = 60

_store = PersistentStore("dividend_dates", max_age=KEEP_S, maxsize=1000)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="dividend-dates")
_lock = threading.Lock()
_inflight: dict[str, Future] = {}


def _split(text: str) -> list[str]:
    """`text` cut at its top-level commas (strings and brackets kept whole)."""
    parts, depth, start, i, in_string = [], 0, 0, 0, False
    while i < len(text):
        c = text[i]
        if in_string:
            if c == "\\":
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return parts


def _value(text: Optional[str]):
    text = (text or "").strip()
    if text.startswith('"'):
        return json.loads(text)
    try:
        return float(text)      # ".223" is a number in JavaScript, not in JSON
    except ValueError:
        return None


def parse_settrade(html: str, symbol: str) -> list[dict]:
    """Cash dividends of `symbol` in the page, oldest first. Raises when the page
    is not in the known form: "no dividends" must not be how a redesign reads."""
    m = re.search(r"window\.__NUXT__=\(function\(([^)]*)\)\{(.*?)</script>", html, re.S)
    if not m:
        raise ValueError("no payload in the page")
    body = m.group(2)
    end = body.rindex("}(")
    values = _split(body[end + 2:].strip().rstrip(";").removesuffix("))"))
    names = [n.strip() for n in m.group(1).split(",")]
    if len(names) != len(values):
        raise ValueError(f"payload has {len(names)} names for {len(values)} values")
    held = dict(zip(names, values))
    if "benefits:[" not in body:
        raise ValueError("no benefits list in the payload")

    out: dict[str, dict] = {}
    for item in re.findall(r"\{currency:[^{}]*\}", body):
        row = {k.strip(): _value(held.get(v.strip(), v))
               for k, _, v in (p.partition(":") for p in _split(item[1:-1]))}
        ex, amount = row.get("xdate"), row.get("dividend")
        if row.get("caType") != "XD" or row.get("symbol") != symbol or not ex or not amount:
            continue
        pay = row.get("paymentDate")
        same_day = out.get(ex[:10], {}).get("amount", 0)     # e.g. a special beside the regular one
        out[ex[:10]] = {"ex_date": ex[:10], "pay_date": pay[:10] if pay else None,
                        "amount": round(same_day + amount, 9)}
    return [out[k] for k in sorted(out)]


def _from_settrade(yf_symbol: str) -> list[dict]:
    symbol = yf_symbol.removesuffix(".BK")
    r = requests.get(SETTRADE_URL.format(quote(symbol, safe="")), headers=_UA, timeout=(5, 15))
    r.raise_for_status()
    r.encoding = "utf-8"
    return parse_settrade(r.text, symbol)


def _from_alpaca(yf_symbol: str) -> list[dict]:
    import alpaca_client

    today = date.today()
    rows = alpaca_client.cash_dividends(
        yf_symbol, today - timedelta(days=365 * YEARS_BACK), today + timedelta(days=DAYS_AHEAD))
    return sorted(({"ex_date": r["ex_date"], "pay_date": r.get("payable_date"), "amount": r.get("rate")}
                   for r in rows if r.get("ex_date")), key=lambda r: r["ex_date"])


def _source(yf_symbol: str) -> Optional[tuple[str, object]]:
    if yf_symbol.endswith(".BK"):
        return "SETTRADE", _from_settrade
    # Another exchange's suffix (7203.T) or a crypto pair: neither source has it.
    if re.fullmatch(r"[A-Z]+(-[A-Z])?", yf_symbol):
        import alpaca_client

        if alpaca_client.configured():
            return "Alpaca", _from_alpaca
    return None


def _pull(yf_symbol: str, name: str, fetch) -> None:
    now = time.time()
    prev = _store.get(yf_symbol) or {}
    try:
        _store.put(yf_symbol, {"rows": fetch(yf_symbol), "source": name, "ts": now, "tried": now, "error": None})
    except Exception as exc:  # noqa: BLE001 — kept with the entry, asked again after RETRY_S
        logger.warning("dividend dates of %s from %s: %s", yf_symbol, name, type(exc).__name__)
        _store.put(yf_symbol, {"rows": prev.get("rows") or [], "source": name, "ts": prev.get("ts", now),
                               "tried": now, "error": type(exc).__name__})


def _due(entry: Optional[dict]) -> bool:
    if entry is None:
        return True
    return time.time() - entry.get("tried", 0) > (RETRY_S if entry.get("error") else FRESH_S)


def events(yf_symbol: str, wait: float = 20.0) -> tuple[list[dict], Optional[str]]:
    """([{ex_date, pay_date, amount}], who said so). Waits at most `wait` seconds;
    a slower pull goes on behind it and answers the next call."""
    sym = (yf_symbol or "").strip().upper()
    found = _source(sym)
    if found is None:
        return [], None
    if _due(_store.get(sym)):
        with _lock:
            job = _inflight.get(sym)
            if job is None or job.done():
                job = _inflight[sym] = _pool.submit(call_origin.carry(_pull), sym, *found)
        try:
            job.result(timeout=wait)
        except TimeoutError:
            pass
        with _lock:
            if job.done() and _inflight.get(sym) is job:
                del _inflight[sym]
    entry = _store.get(sym) or {}
    return entry.get("rows") or [], entry.get("source")


def _gap(a: str, b: str) -> int:
    return (date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days


def _from_yahoo_calendar(yf_symbol: str, ex_date: str) -> Optional[str]:
    """Yahoo's pay date, only when its calendar is about THIS ex-date."""
    try:
        from sources import market_data

        cal = market_data.get_ticker(yf_symbol).calendar or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Yahoo calendar %s: %s", yf_symbol, exc)
        return None
    if not isinstance(cal, dict):
        return None

    def iso(v) -> Optional[str]:
        return str(v)[:10] if v else None

    if iso(cal.get("Ex-Dividend Date")) != ex_date[:10]:
        return None
    pay = iso(cal.get("Dividend Date"))
    return pay if pay and 0 <= _gap(pay, ex_date) <= YAHOO_MAX_GAP else None


def pay_date(yf_symbol: str, ex_date: str, wait: float = 20.0) -> tuple[Optional[str], Optional[str]]:
    """(pay date, source) of the dividend that went ex on `ex_date`, or (None, None)."""
    rows, source = events(yf_symbol, wait)
    near = min(rows, key=lambda r: abs(_gap(r["ex_date"], ex_date)), default=None)
    if near and abs(_gap(near["ex_date"], ex_date)) <= MATCH_DAYS:
        if near["pay_date"]:
            return near["pay_date"], source
    pay = _from_yahoo_calendar(yf_symbol, ex_date)
    return (pay, "Yahoo") if pay else (None, None)


def for_entry(*, account_id: str, asset: str, ex_date: Optional[str], market=None,
              wait: float = 8.0) -> Optional[dict]:
    """The market dividend an entry in PORT → CASH is about.

    With an XD date: the one nearest to it. Without: the latest this account was
    entitled to and has not booked. None = nothing to offer."""
    import dividend_check
    from db import get_db
    from dividend_auto import _already_booked
    from routers.portfolio_v2 import _trade_yf_symbol

    asset = (asset or "").strip().upper()
    with get_db() as conn:      # closed before anything goes out to the network
        lots = [dict(r) for r in conn.execute(
            "SELECT * FROM trades WHERE account_id = ? AND upper(symbol) = ?", (account_id, asset)).fetchall()]
        booked = [dict(r) for r in conn.execute(
            "SELECT id, ex_date, pay_date FROM dividends WHERE account_id = ? AND upper(asset) = ?",
            (account_id, asset)).fetchall()]
    yf_symbol = _trade_yf_symbol(lots[0]) if lots else None
    if not yf_symbol:
        return None
    recs = [r for r in (market or dividend_check._market_dividends)(yf_symbol) if r.ex_date and r.amount]
    if ex_date:
        near = [r for r in recs if abs(_gap(r.ex_date, ex_date)) <= dividend_check._WINDOW_DAYS]
        rec = min(near, key=lambda r: abs(_gap(r.ex_date, ex_date)), default=None)
    else:
        today = date.today().isoformat()
        rec = max((r for r in recs if r.ex_date[:10] <= today
                   and dividend_check.held_on(lots, r.ex_date) > 0
                   and not _already_booked(booked, r.ex_date)),
                  key=lambda r: r.ex_date, default=None)
    if rec is None:
        return None
    pay, source = pay_date(yf_symbol, rec.ex_date[:10], wait)
    return {"ex_date": rec.ex_date[:10], "pay_date": pay, "pay_source": source,
            "amount_per_unit": round(float(rec.amount), 6)}
