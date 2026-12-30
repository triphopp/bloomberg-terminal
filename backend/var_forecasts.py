"""The live test of the VaR figure: one forecast written per day, judged by the next trading day
(GET /api/v2/portfolio/risk/var-backtest).

`record` is called by the guard scheduler (guard_scheduler.py), so a day nobody looked still
has its forecast. The figures are book_var.compute's — the same ones RISK shows. Python:
SQLite around them; moved as it was from routers/risk.py (2026-12-30).
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd

import book_var
import price_frames
import risk_inputs
from analytics import var_stats
from db import get_db
from portfolio_currency import trade_currency


def record(account_id: str = "all", confidence: float = 0.95) -> Optional[dict]:
    """Write today's VaR forecast for the book once (no-op if already written).

    Judged later against the NEXT trading day's return of exactly these
    holdings (GET /risk/var-backtest), so it can never see its own outcome.
    """
    today = datetime.now().date().isoformat()
    with get_db() as conn:
        if conn.execute(
            "SELECT 1 FROM var_forecasts WHERE forecast_date = ? AND account_id = ?",
            (today, account_id),
        ).fetchone():
            return None
    positions = risk_inputs.open_positions_priced(account_id)
    cash, opt = risk_inputs.extras(account_id, "THB")
    m, _ = book_var.compute(positions, 252, confidence, "THB", cash_base=cash, option_lots=opt)
    assets = m.get("assets") or []
    if not assets:
        return None
    ccy = {}
    for p in positions:
        y = risk_inputs.position_yf_symbol(p)
        if y:
            ccy.setdefault(y, trade_currency(p))
    holdings = {a["yf_symbol"]: {"w": a["weight_pct"] / 100, "ccy": ccy.get(a["yf_symbol"], "THB")}
                for a in assets}
    row = {
        "forecast_date": today, "account_id": account_id, "confidence": confidence,
        "var_hist_pct": m.get("var_historical_pct"), "cvar_pct": m.get("cvar_pct"),
        "var_cf_pct": m.get("var_cf_pct"), "cvar_mc_pct": m.get("cvar_mc_pct"),
        "ensemble_pct": m.get("ensemble_conservative_pct"),
        "portfolio_value": m.get("portfolio_value"),
    }
    with get_db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO var_forecasts (forecast_date, account_id, confidence, var_hist_pct, "
            "cvar_pct, var_cf_pct, cvar_mc_pct, ensemble_pct, portfolio_value, holdings) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (*row.values(), json.dumps(holdings)),
        )
        conn.commit()
    return row


def evaluate(forecasts: list[dict], returns: pd.DataFrame) -> dict:
    """Pure: score each forecast against the first return dated AFTER it.

    `returns` = date-indexed base-currency LOG returns per yf symbol. A
    forecast's realized loss is the next trading day's simple return of its
    own weights (renormalised over the symbols that have a return that day).
    """
    methods = {"hist": "var_hist_pct", "cvar": "cvar_pct", "cf": "var_cf_pct", "ensemble": "ensemble_pct"}
    rows, pending = [], 0
    idx = returns.index if not returns.empty else pd.DatetimeIndex([])
    for f in sorted(forecasts, key=lambda r: r["forecast_date"]):
        d = pd.Timestamp(f["forecast_date"])
        later = idx[idx > d]
        if not len(later):
            pending += 1
            continue
        day = later[0]
        h = json.loads(f["holdings"]) if isinstance(f["holdings"], str) else f["holdings"]
        r = returns.loc[day]
        w = {s: v["w"] for s, v in h.items() if s in r.index and pd.notna(r[s])}
        tot = sum(w.values())
        w_all = sum(v["w"] for v in h.values())
        if tot <= 0:
            pending += 1
            continue
        # Weights are NAV-basis (cash = the missing part), so the book's return
        # is Σ w·r; only a symbol with no return that day is spread over the rest.
        realized = sum(wi * float(np.expm1(r[s])) for s, wi in w.items()) * (w_all / tot) * 100
        row = {"forecast_date": f["forecast_date"], "return_date": day.date().isoformat(),
               "realized_pct": round(realized, 3),
               "coverage_pct": round(tot / w_all * 100, 1) if w_all else 0.0}
        for k, col in methods.items():
            v = f.get(col)
            row[k] = v
            row[f"{k}_exception"] = bool(v is not None and realized < -float(v))
        rows.append(row)

    conf = float(forecasts[0]["confidence"]) if forecasts else 0.95
    summary = {}
    for k in methods:
        n = sum(1 for r in rows if r.get(k) is not None)
        e = sum(1 for r in rows if r.get(f"{k}_exception"))
        rate = e / n if n else 0.0
        exp = 1 - conf
        summary[k] = {
            "n": n, "exceptions": e, "rate_pct": round(rate * 100, 2),
            "expected_pct": round(exp * 100, 2),
            "kupiec_p": round(var_stats.kupiec_pvalue(e, n, conf), 4) if n >= 30 else None,
            "signal": ("INSUFFICIENT_DATA" if n < 30 else
                       "GREEN" if rate <= exp else "YELLOW" if rate <= exp * 1.6 else "RED"),
        }
    return {"rows": list(reversed(rows)), "summary": summary, "pending": pending,
            "confidence": conf, "first_forecast": forecasts[0]["forecast_date"] if forecasts else None}


def backtest(account_id: str) -> dict:
    """Live VaR test: each day's logged forecast vs the next trading day's
    return of the holdings it was made for. Needs ~30 days before Kupiec means
    anything; until then `signal` = INSUFFICIENT_DATA."""
    with get_db() as conn:
        forecasts = [dict(r) for r in conn.execute(
            "SELECT * FROM var_forecasts WHERE account_id = ? ORDER BY forecast_date",
            (account_id,),
        ).fetchall()]
    if not forecasts:
        return {"rows": [], "summary": {}, "pending": 0, "first_forecast": None,
                "note": "no forecasts logged yet — the guard notifier writes one per day"}
    ccy: dict[str, str] = {}
    for f in forecasts:
        for s, v in json.loads(f["holdings"]).items():
            ccy.setdefault(s, v.get("ccy") or "THB")
    first = pd.Timestamp(forecasts[0]["forecast_date"])
    days = max(30, int((pd.Timestamp.now() - first).days * 0.8) + 15)
    rets, _ = price_frames.aligned_returns(sorted(ccy), days, ccy_map=ccy, base_currency="THB", min_history=1)
    out = evaluate(forecasts, rets)
    out["account_id"] = account_id
    return out
