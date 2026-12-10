"""Fund-fact-sheet figures from the daily NAV index — pure, no I/O.

Everything a Thai fund fact sheet states about performance and risk is read off
one series: the time-weighted index of the book (`/nav-index` points, flows
already taken out), beside the benchmark translated into the same currency.
Holdings-weighted figures (PORT → RISK) are not used here: a fact sheet
describes what the fund's unit did, and that is the NAV index.

Conventions (AIMC / SEC fact-sheet practice, GIPS-based):
  * a period return is the index at the end over the index at the period's
    start — the last point on or before that day; a period that starts before
    the first point is N/A (None), except YTD and since-inception, which run
    from the first point;
  * a return over more than one year is annualised, a shorter one is not;
  * SD is the standard deviation of daily returns × √252;
  * Sharpe = (annualised mean daily return − rf) ÷ annualised SD.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Optional, Sequence

ANN = 252
PERIODS = ("YTD", "3M", "6M", "1Y", "3Y", "5Y", "10Y", "SI")
_YEARS = {"1Y": 1, "3Y": 3, "5Y": 5, "10Y": 10}
_MONTHS = {"3M": 3, "6M": 6}


def _d(s: str) -> date:
    return date.fromisoformat(str(s)[:10])


def months_back(day: date, n: int) -> date:
    """Same day n months earlier (clamped to the month's last day)."""
    y, m = divmod(day.month - 1 - n, 12)
    y, m = day.year + y, m + 1
    for dd in (day.day, 30, 29, 28):
        try:
            return date(y, m, dd)
        except ValueError:
            continue
    raise ValueError(day)


def _base_at(dates: Sequence[date], idx: Sequence[Optional[float]], start: date) -> Optional[float]:
    """Index value of the last point on or before `start` (None when none)."""
    val = None
    for d, v in zip(dates, idx):
        if d > start:
            break
        val = v
    return val


def _ret(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or not a:
        return None
    return (b / a - 1.0) * 100.0


def _annualise(pct: Optional[float], years: float) -> Optional[float]:
    if pct is None or years <= 0:
        return None
    return ((1 + pct / 100.0) ** (1.0 / years) - 1.0) * 100.0


def period_returns(dates: Sequence[date], idx: Sequence[Optional[float]]) -> dict:
    """{period: % or None}. Periods over one year are annualised."""
    if len(dates) < 2:
        return {k: None for k in PERIODS}
    end, first = dates[-1], dates[0]
    last = idx[-1]
    out: dict[str, Optional[float]] = {}
    for k in PERIODS:
        if k == "SI":
            years = (end - first).days / 365.25
            r = _ret(idx[0], last)
            out[k] = _annualise(r, years) if years > 1 else r
            continue
        if k == "YTD":
            start = date(end.year - 1, 12, 31)
            base = _base_at(dates, idx, start) if start >= first else idx[0]
            out[k] = _ret(base, last)
            continue
        start = months_back(end, _MONTHS[k]) if k in _MONTHS else months_back(end, 12 * _YEARS[k])
        if start < first:
            out[k] = None
            continue
        r = _ret(_base_at(dates, idx, start), last)
        out[k] = _annualise(r, _YEARS[k]) if k in _YEARS and _YEARS[k] > 1 else r
    return out


def calendar_returns(dates: Sequence[date], idx: Sequence[Optional[float]]) -> list[dict]:
    """One row per calendar year in the series; `partial` when it does not cover the whole year."""
    out = []
    years = sorted({d.year for d in dates})
    for y in years:
        inside = [i for i, d in enumerate(dates) if d.year == y]
        prior = [i for i, d in enumerate(dates) if d.year < y]
        b = idx[prior[-1]] if prior else idx[inside[0]]
        e = idx[inside[-1]]
        partial = not prior and dates[inside[0]] > date(y, 1, 2) or dates[inside[-1]] < date(y, 12, 24)
        out.append({"year": y, "pct": _ret(b, e), "partial": bool(partial),
                    "from": dates[prior[-1] if prior else inside[0]].isoformat(),
                    "to": dates[inside[-1]].isoformat()})
    return out


def monthly_returns(dates: Sequence[date], idx: Sequence[Optional[float]]) -> list[dict]:
    """Each month: last point of the month over the last point of the month before."""
    out, prev_last = [], None
    month_ix: dict[tuple[int, int], list[int]] = {}
    for i, d in enumerate(dates):
        month_ix.setdefault((d.year, d.month), []).append(i)
    for (y, m), ix in sorted(month_ix.items()):
        b = idx[prev_last] if prev_last is not None else idx[ix[0]]
        out.append({"month": f"{y}-{m:02d}", "pct": _ret(b, idx[ix[-1]])})
        prev_last = ix[-1]
    return out


def daily_returns(idx: Sequence[Optional[float]]) -> list[Optional[float]]:
    out = []
    for a, b in zip(idx[:-1], idx[1:]):
        out.append(None if a is None or b is None or not a else b / a - 1.0)
    return out


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs)


def _sd(xs: Sequence[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def drawdown(dates: Sequence[date], idx: Sequence[float]) -> dict:
    """Series in % below the running peak, the deepest point, and how long it took to recover."""
    series, peak, peak_i = [], idx[0], 0
    worst, worst_i, worst_peak_i = 0.0, 0, 0
    for i, v in enumerate(idx):
        if v >= peak:
            peak, peak_i = v, i
        dd = (v / peak - 1.0) * 100.0
        series.append(dd)
        if dd < worst:
            worst, worst_i, worst_peak_i = dd, i, peak_i
    rec = next((j for j in range(worst_i, len(idx)) if idx[j] >= idx[worst_peak_i]), None) if worst < 0 else None
    return {
        "series": series, "max_pct": worst,
        "peak": dates[worst_peak_i].isoformat(), "trough": dates[worst_i].isoformat(),
        "recovered": dates[rec].isoformat() if rec is not None else None,
        "recovery_days": (dates[rec] - dates[worst_i]).days if rec is not None else None,
    }


def risk_stats(port_idx: Sequence[float], bench_idx: Sequence[Optional[float]], rf: float) -> dict:
    """SD, Sharpe and the benchmark-relative figures (beta, alpha, TE, IR), annualised by 252."""
    rp = daily_returns(port_idx)
    rb = daily_returns(bench_idx)
    p_all = [x for x in rp if x is not None]
    pairs = [(a, b) for a, b in zip(rp, rb) if a is not None and b is not None]
    sd_p = _sd(p_all)
    out = {"sd": sd_p * math.sqrt(ANN) * 100 if sd_p else None, "sharpe": None,
           "bench_sd": None, "beta": None, "alpha": None, "te": None, "ir": None, "n": len(p_all)}
    if sd_p:
        out["sharpe"] = (_mean(p_all) * ANN - rf) / (sd_p * math.sqrt(ANN))
    if len(pairs) < 20:
        return out
    a = [x for x, _ in pairs]
    b = [y for _, y in pairs]
    ma, mb = _mean(a), _mean(b)
    cov = sum((x - ma) * (y - mb) for x, y in pairs) / (len(pairs) - 1)
    var_b = sum((y - mb) ** 2 for y in b) / (len(b) - 1)
    sd_b = math.sqrt(var_b)
    te = _sd([x - y for x, y in pairs])
    out["bench_sd"] = sd_b * math.sqrt(ANN) * 100
    if var_b:
        beta = cov / var_b
        out["beta"] = beta
        out["alpha"] = ((ma * ANN - rf) - beta * (mb * ANN - rf)) * 100
    if te:
        out["te"] = te * math.sqrt(ANN) * 100
        out["ir"] = (ma - mb) * ANN / (te * math.sqrt(ANN))
    return out


def compute(points: list[dict], rf: float) -> dict:
    """All NAV-based figures for one fact sheet. `points` = /nav-index points up to the as-of day."""
    pts = [p for p in points if p.get("port_index") is not None]
    dates = [_d(p["date"]) for p in pts]
    pi = [float(p["port_index"]) for p in pts]
    bi = [float(p["bench_index"]) if p.get("bench_index") is not None else None for p in pts]
    has_bench = sum(v is not None for v in bi) >= 2
    bench_cmp = bi if has_bench else [None] * len(bi)
    dd = drawdown(dates, pi) if pi else None
    bench_dd = None
    if has_bench:
        bd = [(d, v) for d, v in zip(dates, bi) if v is not None]
        bench_dd = drawdown([d for d, _ in bd], [v for _, v in bd])["max_pct"]
    pm = monthly_returns(dates, pi)
    bm = {m["month"]: m["pct"] for m in monthly_returns(dates, bench_cmp)} if has_bench else {}
    for m in pm:
        m["bench_pct"] = bm.get(m["month"])
    pc = calendar_returns(dates, pi)
    bc = {c["year"]: c["pct"] for c in calendar_returns(dates, bench_cmp)} if has_bench else {}
    for c in pc:
        c["bench_pct"] = bc.get(c["year"])
    return {
        "start": dates[0].isoformat() if dates else None,
        "end": dates[-1].isoformat() if dates else None,
        "n_points": len(pts),
        "years": (dates[-1] - dates[0]).days / 365.25 if len(dates) > 1 else 0.0,
        "periods": period_returns(dates, pi),
        "bench_periods": period_returns(dates, bench_cmp) if has_bench else {k: None for k in PERIODS},
        "monthly": pm,
        "calendar": pc,
        "drawdown": dd,
        "bench_max_dd": bench_dd,
        "risk": risk_stats(pi, bench_cmp, rf),
        "has_bench": has_bench,
    }


def ytd_window(as_of: date) -> tuple[str, str]:
    return date(as_of.year, 1, 1).isoformat(), as_of.isoformat()


def last_month_end(today: date) -> date:
    return date(today.year, today.month, 1) - timedelta(days=1)
