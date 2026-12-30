"""The short risk-free rate: one number per currency, one place that decides it.

Every option price, delta, probability and Sharpe in the app reads this module; no other
file holds a short rate of its own (`tests/test_risk_free.py`). Until 2026-12-23 there were
five: 5.25% behind held lots and the payoff, 5% in the browser, 4% in the risk line,
4.3% in the Sharpe commands, and this live one behind the American IV.

    USD  FRED DGS3MO (3-month Treasury), else Yahoo ^IRX, else FALLBACK
    THB  BOT policy rate, else FALLBACK

* **Currency.** A return in THB takes the THB rate. A US yield against a THB series books
  the whole rate differential as negative alpha.
* **Horizon.** Daily excess returns and options of a few months want a short rate. The 10-year
  yield is another quantity (a discount rate for cash flows years away): DCF, rate stress and
  sector valuation read that one themselves and must not be pointed here.
* **Saved chains** keep the rate stored with them (`chain_store._inputs`), not today's.

A plain fetch, so Python. `short_rate` never raises: with every source down it answers the
fallback and says so in `source` (`series` is None).
"""
from __future__ import annotations

import logging
import math
import threading
from typing import Optional

from cache import TTLCache

logger = logging.getLogger("risk_free")

#: Annual, decimal. Used only when every live source failed.
FALLBACK: dict[str, float] = {"THB": 0.0175, "USD": 0.0425}
#: A fallback is asked again after this; a real rate moves slowly and is kept 12 h.
FALLBACK_TTL_S = 600

_cache: TTLCache = TTLCache(ttl=43200, maxsize=8)
_lock = threading.Lock()


def from_fred() -> Optional[dict]:
    """US 3-month Treasury, constant maturity. Needs FRED_API_KEY."""
    try:
        from routers.global_yields import _fred_fetch
        rows = _fred_fetch("DGS3MO", limit=10)
    except Exception as exc:  # noqa: BLE001 — the next source answers
        logger.warning("FRED DGS3MO, next source used: %s", exc)
        return None
    if not rows:
        return None
    return {
        "rate": round(float(rows[-1]["value"]) / 100, 6),
        "source": "FRED DGS3MO — US 3-month Treasury (constant maturity)",
        "series": "DGS3MO",
        "as_of": rows[-1]["date"],
    }


def from_tbill() -> Optional[dict]:
    """13-week T-bill yield from Yahoo (`^IRX`) — no API key, so it covers the case where
    FRED_API_KEY is unset or the call fails. Quoted in percent already (3.70 = 3.70%).
    Slightly below DGS3MO because ^IRX is the discount rate rather than the
    bond-equivalent yield."""
    try:
        from sources import market_data
        closes = market_data.get_ticker("^IRX").history(period="1mo")["Close"].dropna()
    except Exception as exc:  # noqa: BLE001 — the fallback answers
        logger.warning("^IRX, next source used: %s", exc)
        return None
    if closes.empty:
        return None
    return {
        "rate": round(float(closes.iloc[-1]) / 100, 6),
        "source": "^IRX (yfinance) — US 13-week T-bill yield",
        "series": "^IRX",
        "as_of": str(closes.index[-1].date()),
    }


def _from_bot() -> Optional[dict]:
    try:
        from routers.bot import get_policy_rate
        pol = get_policy_rate() or {}
        if pol.get("rate") is None:
            return None
        return {
            "rate": round(float(pol["rate"]) / 100, 6),
            "source": "BOT policy rate (1-day repurchase)",
            "series": "BOT/PolicyRate",
            "as_of": pol.get("effective_datetime") or pol.get("announcement_date"),
        }
    except Exception as exc:  # noqa: BLE001 — the fallback answers
        logger.warning("BOT policy rate, fallback used: %s", exc)
        return None


def short_rate(currency: str = "USD") -> dict:
    """{rate (annual, decimal), source, series, as_of, currency}, with provenance:
    a rate whose origin is not shown is a rate nobody can check."""
    ccy = str(currency or "USD").upper()
    with _lock:   # one fetch when many ask at once on a cold cache
        cached = _cache.get(ccy)
        if cached is None or (cached["series"] is None and _cache.get(ccy, ttl=FALLBACK_TTL_S) is None):
            out = (from_fred() or from_tbill()) if ccy == "USD" else _from_bot() if ccy == "THB" else None
            cached = {**(out or {
                "rate": FALLBACK.get(ccy, 0.02),
                "source": f"fallback constant (live {ccy} rate unavailable)",
                "series": None,
                "as_of": None,
            }), "currency": ccy}
            _cache.set(ccy, cached)
    return dict(cached)


def continuous(info: Optional[dict] = None) -> float:
    """The continuously compounded rate option models want. `info` = a rate with its
    provenance (a saved chain's own); None = today's USD rate. DGS3MO and ^IRX are
    quoted annually."""
    return math.log1p(float((info or short_rate("USD"))["rate"]))


#: For pure functions called with no rate (tests, a leg priced by hand). App code passes one.
FALLBACK_USD_CONTINUOUS = math.log1p(FALLBACK["USD"])
