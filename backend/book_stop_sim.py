"""The stop simulator on the real book: what obeying stops, or a trade typed as "what if",
does to it in a market that moves +1 / 0 / −1 / −2 SD (/risk/stop-sim, /risk/what-if-sim).

The model is stop_sim.py; here are its inputs — the guard's rows (positions, stops, flags),
each holding's beta against its home market, how the markets move together — and the answer.
Python: moved from routers/risk.py (2026-12-30), same figures.
"""
from __future__ import annotations

from typing import Literal, Optional

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

import guard_book
import home_market
import price_frames
import stop_sim
import trade_guard
from cache import TTLCache

_cache: TTLCache = TTLCache(ttl=600, maxsize=16)


def _beta_of(asset: pd.Series, factor: pd.Series) -> tuple[float, float, int]:
    """(β, residual daily σ, n) from date-joined log returns (last 250)."""
    df = pd.concat([asset.rename("a"), factor.rename("f")], axis=1).dropna()
    df = np.log(df / df.shift(1)).dropna().iloc[-250:]
    n = len(df)
    if n < price_frames.MIN_HISTORY_DAYS:
        return 1.0, 0.02, n
    var = float(df["f"].var())
    beta = float(df["a"].cov(df["f"]) / var) if var > 0 else 1.0
    resid = float((df["a"] - beta * df["f"]).std())
    return beta, max(resid, 0.001), n


def _key(row: dict) -> str:
    return f"{row.get('account_id') or ''}|{row['yf_symbol']}"


def _closes(rows: list[dict]) -> tuple[pd.DataFrame, dict[str, str], list[str]]:
    """(daily closes, the market of each holding, those markets) — Thailand by its
    fallback when the SET50 fund has too little history."""
    factor_of = {r["yf_symbol"]: home_market.factor_for(r["yf_symbol"]) for r in rows}
    factors = sorted(set(factor_of.values()))
    close = price_frames.fetch_close_frame(sorted(set(factor_of) | set(factors) | {home_market.TH_FALLBACK}), 400)
    th = home_market.FACTORS["TH"]
    if th in factors and (th not in close.columns
                          or close[th].dropna().shape[0] < price_frames.MIN_HISTORY_DAYS):
        factor_of = {k: (home_market.TH_FALLBACK if v == th else v) for k, v in factor_of.items()}
        factors = sorted(set(factor_of.values()))
    return close, factor_of, factors


def _factor_cov(close: pd.DataFrame, factors: list[str]) -> tuple[np.ndarray, list[str]]:
    """(daily covariance of the markets, those it had to make up)."""
    fr, _ = price_frames.aligned_returns([f for f in factors if f in close.columns], 252)
    usable = list(fr.columns)
    missing = [f for f in factors if f not in usable]
    if not missing:
        return np.cov(fr[factors].values, rowvar=False).reshape(len(factors), len(factors)), missing
    # A factor with no history: treat it as independent with 1.5%/day.
    cov = np.eye(len(factors)) * 0.015 ** 2
    if usable:
        ix = [factors.index(u) for u in usable]
        cov[np.ix_(ix, ix)] = np.cov(fr[usable].values, rowvar=False).reshape(len(usable), len(usable))
    return cov, missing


def _inputs(account_id: Optional[str], fresh: bool = False) -> dict:
    """Everything the simulator needs that is slow to get: the guard snapshot
    (positions, stops, flags), β / residual vol per holding and the factor
    covariance. Cached 10 min — the simulation itself is cheap and re-runs
    for every what-if the user ticks."""
    key = f"inputs:{account_id or 'all'}"
    hit = None if fresh else _cache.get(key)
    if hit is not None:
        return hit

    snap = guard_book.snapshot(account_id, "THB")
    rows = snap.get("positions", [])
    if not rows:
        return {"rows": [], "holdings": [], "note": "no open positions"}

    close, factor_of, factors = _closes(rows)
    holdings, thin = [], []
    for r in rows:
        f = factor_of[r["yf_symbol"]]
        if r["yf_symbol"] in close.columns and f in close.columns:
            beta, resid, n = _beta_of(close[r["yf_symbol"]], close[f])
        else:
            beta, resid, n = 1.0, 0.02, 0
        if n < price_frames.MIN_HISTORY_DAYS:
            thin.append(r["symbol"])
        holdings.append(stop_sim.Holding(
            symbol=r["symbol"], value=float(r["market_value"]), price=float(r["price"]),
            stop=float(r["stop"]) if r.get("stop") else None,
            factor=f, beta=beta, resid_vol=resid, key=_key(r),
        ))
    cov, missing = _factor_cov(close, factors)

    out = {
        "rows": rows, "holdings": holdings, "cov": cov, "factors": factors,
        "missing": missing, "thin": thin,
        "cash": float(snap.get("cash_value") or 0.0), "as_of": snap.get("as_of"),
    }
    _cache.set(key, out)
    return out


def _run(inp: dict, horizon: int, n_paths: int,
         scale: Optional[list[float]] = None, follow_stops: bool = True,
         market: str = "sd") -> dict:
    cov, factors = inp["cov"], inp["factors"]
    out = stop_sim.simulate(
        inp["holdings"], cov, factors, cash=inp["cash"],
        horizon=horizon, n_paths=n_paths, scale=scale, follow_stops=follow_stops,
        market=market,
    )
    fvol = np.sqrt(np.diag(cov))
    out["factors"] = [
        {"key": f, "label": home_market.label(f),
         "daily_vol_pct": round(float(fvol[i]) * 100, 3),
         "sd_horizon_pct": round(float(np.expm1(fvol[i] * np.sqrt(horizon))) * 100, 2),
         "estimated": f not in inp["missing"]}
        for i, f in enumerate(factors)
    ]
    out["thin_history"] = inp["thin"]
    out["base_currency"] = "THB"
    out["as_of"] = inp["as_of"]
    return out


def stops(account_id: Optional[str], horizon: int, n_paths: int, fresh: bool) -> dict:
    """Obeying every stop against holding everything."""
    inp = _inputs(account_id, fresh)
    if not inp["holdings"]:
        return {"scenarios": [], "holdings": [], "note": inp.get("note", "no open positions")}
    return _run(inp, horizon, n_paths)


class WhatIfSimIn(BaseModel):
    account_id: Optional[str] = None
    horizon: int = Field(20, ge=5, le=120)
    n_paths: int = Field(1000, ge=100, le=5000)
    # key (account|yf_symbol) → shares after the trade. Missing = unchanged.
    target_volume: dict[str, float] = Field(default_factory=dict)
    follow_stops: bool = True
    # "sd" = market pinned at +1/0/−1/−2 SD; "random" = market not pinned.
    market: Literal["sd", "random"] = "sd"
    fresh: bool = False


def _suggestions(rows: list[dict]) -> list[dict]:
    """The guard's own advice, as trades: sell what broke its stop, cut what is
    over the single-name cap back to the cap. ERC trims come from
    /risk/metrics (`trim_signals`) and are merged in by the UI."""
    total = sum(float(r["market_value"]) for r in rows) or 0.0
    out = []
    for r in rows:
        key, vol = _key(r), float(r["volume"])
        if "STOP_HIT" in (r.get("flags") or []):
            out.append({"key": key, "code": "STOP_HIT", "target_volume": 0.0,
                        "text": f"ขายทั้งหมด — หลุด stop {trade_guard.fmt_px(r['stop'])}",
                        "overridden": bool(r.get("override"))})
        if "OVERWEIGHT" in (r.get("flags") or []) and total > 0 and r["market_value"] > 0:
            cap_value = trade_guard.MAX_WEIGHT * total
            target = vol * min(1.0, cap_value / float(r["market_value"]))
            out.append({"key": key, "code": "OVERWEIGHT", "target_volume": round(target, 7),
                        "text": f"ลดเหลือ {trade_guard.MAX_WEIGHT * 100:g}% ของพอร์ต "
                                f"(ตอนนี้ {r['weight_pct']:.1f}%)",
                        "overridden": bool(r.get("override"))})
    return out


def what_if(body: WhatIfSimIn) -> dict:
    """The book with the trades of `body` done today (`disciplined`) against the book as it
    is (`hold`), over the same draws, with the rows a trade is picked from."""
    inp = _inputs(body.account_id, body.fresh)
    if not inp["holdings"]:
        return {"scenarios": [], "holdings": [], "positions": [], "suggestions": [],
                "note": inp.get("note", "no open positions")}
    rows_by_key = {_key(r): r for r in inp["rows"]}
    scale = []
    for h in inp["holdings"]:
        vol = float(rows_by_key[h.key]["volume"])
        tgt = body.target_volume.get(h.key)
        scale.append(1.0 if tgt is None or vol <= 0 else max(float(tgt), 0.0) / vol)
    out = _run(inp, body.horizon, body.n_paths, scale=scale,
               follow_stops=body.follow_stops, market=body.market)
    out["positions"] = [
        {"key": _key(r), "account_id": r.get("account_id"), "symbol": r["symbol"],
         "yf_symbol": r["yf_symbol"], "currency": r.get("currency"), "sector": r.get("sector"),
         "volume": r["volume"], "price": r["price"], "entry_price": r["entry_price"],
         "stop": r["stop"], "stop_source": r.get("stop_source"), "to_stop_pct": r.get("to_stop_pct"),
         "market_value": r["market_value"], "weight_pct": r["weight_pct"],
         "return_pct": r.get("return_pct"), "flags": r.get("flags") or [],
         "override": bool(r.get("override"))}
        for r in inp["rows"]
    ]
    out["suggestions"] = _suggestions(inp["rows"])
    return out
