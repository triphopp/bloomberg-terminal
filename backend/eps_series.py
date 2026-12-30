"""EPS by quarter, GAAP beside non-GAAP, ready to compute with (2026-12-29).

GET /api/company/eps/{symbol}  →  `for_symbol`

Python only fetches here (SEC facts, Yahoo's report dates and splits: three HTTP answers) and names
the fields; the arithmetic is the Rust kernel `bt_native.eps`.

Two sources, because no free one has both:

* **GAAP** = what the company filed with the SEC (XBRL, diluted). The fourth quarter is not in a
  10-K, so it is the year less nine months (`worked`); every figure is put in today's shares.
* **street** = the figure Yahoo keeps for each report, the one analysts' estimates are measured
  against. It is the company's own non-GAAP figure when it publishes one (26 of 28 earnings
  releases read here; the other two were older than a split) and its GAAP figure when it does not
  (GOOGL). Yahoo never says which, so `basis` is read from the last eight quarters.

`gaap` is as last filed, `gaap_first` as first filed on `filed`: a study of the past uses the
second, or it knows of restatements nobody had seen. SEC facts exist for companies that file 10-Qs:
Thai and Japanese shares and most foreign issuers (TSM, ASML) have the street figure alone, and so
has a company that states its EPS by share class (V).
"""
from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, Optional

import pandas as pd

import call_origin
import native_ext
import price_bars
from cache import TTLCache
from market_requests import as_http_error
from routers import company_filings as edgar
from sources import market_data

logger = logging.getLogger("eps_series")

EPS_KERNEL_VERSION = 1

HOUR = 3600
_cache = TTLCache(ttl=HOUR, maxsize=300)
_reports_cache = TTLCache(ttl=HOUR, maxsize=300)
#: An answer without its SEC half because the SEC did not answer: asked again soon.
_PARTIAL_TTL = 300

#: A company with a loss files one figure for both, under the second name (PANW until 2022).
_EPS_TAGS = ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted")
_SHARES_TAG = "WeightedAverageNumberOfDilutedSharesOutstanding"


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def reports(symbol: str) -> list[dict]:
    """Yahoo's reports of a company, oldest first: day, figure, what was expected. Raises when
    Yahoo refuses; [] when it has none."""
    sym = symbol.upper()
    held = _reports_cache.get(sym)
    if held is not None:
        return held
    table = market_data.get_ticker(sym).get_earnings_dates(limit=60)
    rows = [] if table is None else [
        {"date": pd.Timestamp(at).date().isoformat(), "eps": _num(row.get("Reported EPS")),
         "expected": _num(row.get("EPS Estimate"))}
        for at, row in table.iterrows()
    ]
    rows.sort(key=lambda r: r["date"])
    _reports_cache.set(sym, rows)
    return rows


def _facts(cik: str, tag: str, unit: str) -> list[dict]:
    """One line of the SEC's company facts; [] = the company does not file it. Raises when the SEC
    does not answer: that is not the same as having none."""
    res = edgar._SESSION.get(
        f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/us-gaap/{tag}.json",
        headers={"Host": "data.sec.gov"}, timeout=edgar._TIMEOUT)
    if res.status_code == 404:
        return []
    res.raise_for_status()
    return [r for r in res.json().get("units", {}).get(unit, [])
            if r.get("start") and r.get("end") and r.get("filed") and _num(r.get("val")) is not None]


def _columns(rows: list[dict]) -> tuple[list[int], list[int], list[int], list[float]]:
    days = lambda key: [date.fromisoformat(r[key]).toordinal() for r in rows]  # noqa: E731
    return days("start"), days("end"), days("filed"), [float(r["val"]) for r in rows]


def _day(ordinal: Optional[int]) -> Optional[str]:
    return None if ordinal is None else date.fromordinal(ordinal).isoformat()


def combine(symbol: str, eps: list[dict], shares: list[dict], splits: list[tuple[str, float]],
            told: list[dict], today: str) -> dict:
    """The answer from what was fetched. No I/O — `tests/test_eps_series.py`."""
    told = [r for r in told if r["eps"] is not None and r["date"] <= today]
    kernel = native_ext.require("eps", EPS_KERNEL_VERSION)
    found = kernel.series(
        _columns(eps), _columns(shares),
        [(date.fromisoformat(d).toordinal(), float(r)) for d, r in splits],
        [(date.fromisoformat(r["date"]).toordinal(), r["eps"]) for r in told])
    quarters = []
    for q in found["quarters"]:
        report = told[q["report"]] if q["report"] is not None else {}
        quarters.append({
            "start": _day(q["start"]), "end": _day(q["end"]), "gaap": q["gaap"], "gaap_first": q["gaap_first"],
            "filed": _day(q["filed"]), "worked": q["worked"], "reported": report.get("date"),
            "street": report.get("eps"), "expected": report.get("expected"), "same": q["same"],
            "year_gaap": q["year_gaap"], "year_street": q["year_street"]})
    years = [{**y, "start": _day(y["start"]), "end": _day(y["end"]), "filed": _day(y["filed"])}
             for y in found["years"]]

    def last(own: str, total: str, day: str) -> Optional[dict]:
        """Twelve months to the newest quarter with a figure; an older sum is not today's (PTT)."""
        q = next((q for q in reversed(quarters) if q[own] is not None), None)
        return {"value": q[total], "to": q[day]} if q and q[total] is not None else None

    return {
        "symbol": symbol,
        "basis": found["basis"], "compared": found["compared"], "agreed": found["agreed"],
        "year_gaap": last("gaap", "year_gaap", "end"), "year_street": last("street", "year_street", "reported"),
        "quarters": quarters, "years": years,
        "splits": [{"date": d, "ratio": r, "counted": c} for (d, r), c in zip(splits, found["splits"])],
    }


def for_symbol(symbol: str) -> dict:
    sym = symbol.strip().upper()
    held = _cache.get(sym)
    if held is None:
        held = _cache.get(f"{sym}:partial", ttl=_PARTIAL_TTL)
    if held is not None:
        return held

    # No reports is an answer only when Yahoo gave it: its refusal goes out as one.
    try:
        told = reports(sym)
    except Exception as exc:
        raise as_http_error(exc) from exc
    gaap, note = "none", None
    eps: list[dict] = []
    shares: list[dict] = []
    splits: list[tuple[str, float]] = []
    if edgar._US_TICKER.match(sym):
        try:
            listed = edgar._cik_map()
            if not listed:
                raise RuntimeError("the SEC's list of companies did not answer")
            cik = listed.get(sym)
            if cik:
                with ThreadPoolExecutor(4) as pool:
                    parts = [pool.submit(call_origin.carry(_facts), cik, tag, "USD/shares") for tag in _EPS_TAGS]
                    counts = pool.submit(call_origin.carry(_facts), cik, _SHARES_TAG, "shares")
                    cuts = pool.submit(call_origin.carry(price_bars._ticker_splits), sym)
                    eps = [r for p in parts for r in p.result()]
                    # Without the splits every older figure would be in the wrong shares: no GAAP then.
                    shares, splits = counts.result(), cuts.result()
                gaap = "SEC" if eps else "none"
        except Exception as exc:
            logger.warning("eps %s: the filed half could not be read: %s", sym, exc)
            eps, shares, splits = [], [], []
            gaap, note = "failed", "The SEC or the list of splits did not answer; GAAP is left out for now."
    out = {**combine(sym, eps, shares, splits, told, date.today().isoformat()), "gaap": gaap, "note": note}
    _cache.set(f"{sym}:partial" if gaap == "failed" else sym, out)
    return out
