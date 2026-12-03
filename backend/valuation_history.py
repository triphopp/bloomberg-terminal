"""Valuation history behind the chart's P/E pane — pure arithmetic, no network.

`routers/stock.py` fetches the raw pieces (reported EPS by report date, weekly
closes, cash-flow statements, the 10Y yield) and hands them here. Everything a
reader of the pane might ask "where did this number come from?" about is
computed in this one place:

* **TTM EPS steps** — rolling 4 reported quarters, valid from the REPORT date
  (what the market knew that day), with year-on-year TTM growth once 8 quarters
  exist.
* **FCF per share steps** — trailing free cash flow ÷ diluted average shares,
  valid from the first earnings report after the fiscal period closed (else
  period end + 45 days), so no bar sees a cash flow before it was published.
* **Weekly history** — P/E, PEG (P/E ÷ TTM EPS growth %), earnings yield,
  earnings yield − 10Y (an equity risk premium proxy, the "Fed model") and FCF
  yield, each with its own distribution (p10 / median / p90) for the bands.

A value that is not defined (TTM EPS ≤ 0, growth ≤ 0, no FCF yet) stays None —
it is never filled, so a gap on the chart means "not meaningful", not "zero".
"""

from __future__ import annotations

import bisect
from datetime import date, timedelta
from typing import Iterable

FCF_PUBLISH_LAG_DAYS = 45  # fallback when no earnings date follows a period end


def _r(v: float | None, nd: int = 4) -> float | None:
    return None if v is None else round(v, nd)


def eps_steps(quarters: list[tuple[date, float]]) -> list[dict]:
    """[(report_date, reported_eps)] oldest-first → TTM steps from the 4th quarter on."""
    out: list[dict] = []
    ttms: list[float] = []
    for j in range(len(quarters)):
        if j < 3:
            continue
        ttm = sum(q[1] for q in quarters[j - 3 : j + 1])
        ttms.append(ttm)
        growth = None
        if len(ttms) >= 5:
            prev = ttms[-5]
            if prev > 0:
                growth = (ttm / prev - 1.0) * 100.0
        out.append({
            "date": quarters[j][0].isoformat(),
            "ttmEps": _r(ttm),
            "growth": _r(growth, 2),
        })
    return out


def _available_on(period_end: date, report_dates: list[date]) -> date:
    """First earnings report strictly after the period closed — when the figure became public."""
    i = bisect.bisect_right(report_dates, period_end)
    if i < len(report_dates) and (report_dates[i] - period_end).days <= 120:
        return report_dates[i]
    return period_end + timedelta(days=FCF_PUBLISH_LAG_DAYS)


def fcf_steps(
    annual: Iterable[tuple[date, float | None, float | None]],
    quarterly: Iterable[tuple[date, float | None, float | None]],
    report_dates: list[date],
) -> list[dict]:
    """(period_end, fcf, diluted_avg_shares) rows → trailing FCF per share steps.

    Annual rows are a year of FCF on their own. Quarterly rows are summed four at
    a time (consecutive quarters only); their shares are the latest quarter's.
    Where both give a point for the same availability date the quarterly TTM wins
    (it is the same year, read later and fresher).
    """
    pts: dict[str, dict] = {}

    for end, fcf, sh in sorted(annual, key=lambda r: r[0]):
        if fcf is None or not sh or sh <= 0:
            continue
        avail = _available_on(end, report_dates)
        pts[avail.isoformat()] = {
            "date": avail.isoformat(), "periodEnd": end.isoformat(), "basis": "FY",
            "fcfTtm": _r(fcf, 0), "shares": _r(sh, 0), "fcfPs": _r(fcf / sh),
        }

    q = sorted(quarterly, key=lambda r: r[0])
    for j in range(3, len(q)):
        window = q[j - 3 : j + 1]
        if any(r[1] is None for r in window):
            continue
        # consecutive quarters: whole span ≤ ~10 months
        if (window[-1][0] - window[0][0]).days > 300:
            continue
        sh = window[-1][2]
        if not sh or sh <= 0:
            continue
        fcf = sum(r[1] for r in window)  # type: ignore[misc]
        avail = _available_on(window[-1][0], report_dates)
        pts[avail.isoformat()] = {
            "date": avail.isoformat(), "periodEnd": window[-1][0].isoformat(), "basis": "TTM",
            "fcfTtm": _r(fcf, 0), "shares": _r(sh, 0), "fcfPs": _r(fcf / sh),
        }

    return [pts[k] for k in sorted(pts)]


def _asof(dates: list[str], i_date: str) -> int:
    return bisect.bisect_right(dates, i_date) - 1


def _dist(vals: list[float]) -> dict | None:
    if len(vals) < 4:
        return None
    s = sorted(vals)
    n = len(s)

    def q(p: float) -> float:
        # linear interpolation, same as pandas' default
        k = (n - 1) * p
        lo = int(k)
        hi = min(lo + 1, n - 1)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    cur = vals[-1]
    return {
        "current": round(cur, 2),
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
        "median": round(q(0.5), 2),
        "p10": round(q(0.10), 2),
        "p90": round(q(0.90), 2),
        "currentPct": round(sum(1 for v in vals if v <= cur) / n * 100.0, 1),
    }


def weekly_history(
    closes: list[tuple[date, float]],
    eps: list[dict],
    fcf: list[dict],
    rates: list[tuple[date, float]],
) -> tuple[list[dict], dict]:
    """Weekly rows + per-metric distributions (the `bands`)."""
    e_dates = [s["date"] for s in eps]
    f_dates = [s["date"] for s in fcf]
    r_dates = [d.isoformat() for d, _ in rates]

    rows: list[dict] = []
    for d, close in closes:
        ds = d.isoformat()
        j = _asof(e_dates, ds)
        if j < 0:
            continue
        step = eps[j]
        ttm = step["ttmEps"]
        pe = close / ttm if ttm and ttm > 0 else None
        g = step["growth"]
        peg = pe / g if pe is not None and g is not None and g > 0 else None
        ey = 100.0 / pe if pe else None
        k = _asof(r_dates, ds)
        y10 = rates[k][1] if k >= 0 and (d - rates[k][0]).days <= 21 else None
        erp = ey - y10 if ey is not None and y10 is not None else None
        f = _asof(f_dates, ds)
        fcf_y = None
        if f >= 0 and close > 0 and (d - date.fromisoformat(f_dates[f])).days <= 500:
            fcf_y = fcf[f]["fcfPs"] / close * 100.0
        rows.append({
            "time": ds,
            "pe": _r(pe, 2),
            "eps": ttm,
            "close": round(close, 2),
            "growth": g,
            "peg": _r(peg, 3),
            "ey": _r(ey, 3),
            "y10": _r(y10, 3),
            "erp": _r(erp, 3),
            "fcfYield": _r(fcf_y, 3),
        })

    def col(key: str) -> list[float]:
        return [r[key] for r in rows if r[key] is not None]

    bands = {
        "pe": _dist(col("pe")),
        "peg": _dist(col("peg")),
        "erp": _dist(col("erp")),
        "fcfYield": _dist(col("fcfYield")),
    }
    return rows, bands
