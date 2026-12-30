"""Monte Carlo of the book as it is held today, and its down-tilted stress ขาลง
(/risk/monte-carlo, /risk/bear-paths).

The models are port_mc.py and bear_paths.py, which know no book. Here is what they are fed:
the holdings, the cash and the option lots (`inputs`, kept 10 minutes per book), ~3 years of
whole days to draw from — and how the answer reads.

Python: SQLite and price reads around the Rust path kernel; moved from routers/risk.py
(2026-12-30) and cut into steps, same figures.
"""
from __future__ import annotations

import hashlib
import logging
import math
import time
from dataclasses import dataclass
from datetime import date
from typing import Optional

import numpy as np
import pandas as pd

import account_scope
import bear_paths
import book_summary
import home_market
import option_contract
import port_mc
import price_frames
import risk_free
import risk_inputs
from absent import warn_unless_absent
from cache import TTLCache
from db import get_db
from portfolio_currency import convert_amount, normalize_currency, report_currency

logger = logging.getLogger("book_monte_carlo")

WINDOW_DAYS = 750          # ~3y of whole days to draw from
_cache: TTLCache = TTLCache(ttl=600, maxsize=64)

_OPTION_GROUP = "options Δ"   # the group of what options move, beside the accounts


# ── What is held ─────────────────────────────────────────────────────────────

def book_stamp(account_id: Optional[str]) -> str:
    """What is held, as a short hash: open stock lots (account, symbol, shares)
    and open option lots. Part of the cache key, so a buy or a sell is in the
    next run instead of waiting out the 10 minutes."""
    where, params = account_scope.and_where(account_id)
    with get_db() as conn:
        rows = [tuple(r) for r in conn.execute(
            "SELECT account_id, symbol, ROUND(SUM(volume), 7) FROM trades "
            f"WHERE win_loss = 'P'{where} GROUP BY account_id, symbol ORDER BY 1, 2", params)]
        try:
            rows += [tuple(r) for r in conn.execute(
                "SELECT account_id, occ_symbol, ROUND(SUM(quantity), 7) FROM v_option_open_lots "
                f"WHERE 1 = 1{where} GROUP BY account_id, occ_symbol ORDER BY 1, 2", params)]
        except Exception as exc:
            # no option tables: stocks alone decide
            warn_unless_absent(logger, exc, "option lots missing from the Monte Carlo stamp")
    return hashlib.md5(repr(rows).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class _Book:
    """The scope in the report currency, one entry per market symbol (`risk_inputs.book_of`)."""
    value: dict[str, float]          # net exposure: stocks + option delta
    label: dict[str, str]
    currency: dict[str, str]
    delta: dict[str, float]          # the part of `value` that options move
    by_account: dict[str, dict[str, float]]
    nav: float
    cash: Optional[float]
    lots: list[dict]                 # open option lots


def _book(account_id: Optional[str], base: str) -> _Book:
    positions = risk_inputs.open_positions_priced(account_id)
    try:
        summ = book_summary.summary(base_currency=base, account_id=account_id)
    except Exception as exc:
        logger.warning("book summary missing from Monte Carlo: %s", exc)
        summ = None
    cash, lots = risk_inputs.extras(account_id, base, summ)

    # Same book as /risk/metrics: one row per market symbol, base-currency value.
    lot_values, totals, held = risk_inputs.book_of(positions, lots, cash, base)
    by_account: dict[str, dict[str, float]] = {}
    for pos, v in zip(positions, lot_values):
        sym = risk_inputs.position_yf_symbol(pos)
        if sym and v:
            acct = by_account.setdefault(str(pos["account_id"]), {})
            acct[sym] = acct.get(sym, 0.0) + v
    delta = {e["key"]: e["options"] for e in held}
    moved = {s: d for s, d in delta.items() if d}
    if moved:
        by_account[_OPTION_GROUP] = moved
    return _Book(
        value={e["key"]: e["net"] for e in held}, label={e["key"]: e["label"] for e in held},
        currency={e["key"]: e["currency"] for e in held}, delta=delta, by_account=by_account,
        nav=totals["risk_nav"], cash=cash, lots=lots,
    )


# ── The days it is drawn from ────────────────────────────────────────────────

def _closes(symbols: list[str]) -> pd.DataFrame:
    """Daily closes over the window. A joint download can come back without one of its
    symbols (yfinance's shared result dict, see `price_frames.fetch_close_frame`) and the
    frame is then cached for 5 min. Here that would silently drop a holding from the
    simulation, so whatever is missing is asked for once more on its own."""
    close = price_frames.fetch_close_frame(symbols, WINDOW_DAYS)
    lost = [s for s in symbols if s not in close.columns or not close[s].notna().any()]
    if not lost or close.empty:
        return close
    again = price_frames.fetch_close_frame(lost, WINDOW_DAYS)
    found = [s for s in lost if s in again.columns and again[s].notna().any()]
    if not found:
        return close
    return close.drop(columns=[s for s in found if s in close.columns]).join(
        again[found], how="outer").sort_index()


@dataclass(frozen=True)
class _Days:
    """The window as port_mc draws it: a column per holding, a row per day."""
    Z: np.ndarray                    # standardized residuals, a new listing's gap filled
    s2: np.ndarray                   # today's variance
    lr: np.ndarray                   # long-run variance
    factor_Z: np.ndarray             # each holding's home market on the same days
    own_days: list[int]
    filled: list[int]


def _days(rets: pd.DataFrame, keep: list[str], extra: list[str], factor_of: dict[str, str]) -> _Days:
    cols = keep + [f for f in extra if f in rets.columns]
    col_of = {c: i for i, c in enumerate(cols)}
    R = np.expm1(rets[cols].values)             # simple returns — port_mc's unit
    Z, s2, lr = port_mc.garch_filter(R)
    n = len(keep)
    factor_Z = np.column_stack([
        Z[:, col_of[factor_of[s]]] if factor_of[s] in col_of else np.full(len(R), np.nan)
        for s in keep
    ])
    own, filled = port_mc.backfill(Z[:, :n], factor_Z)
    return _Days(own, s2[:n], lr[:n], factor_Z, (~np.isnan(R[:, :n])).sum(axis=0).tolist(), filled.tolist())


def _daily_moves(px: pd.Series, calendar: pd.DatetimeIndex) -> np.ndarray:
    """Simple return of a price series on each day of `calendar`, in its own unit:
    0 on a day it did not trade, NaN before it was listed."""
    p = px.dropna().sort_index()
    p = p.reindex(p.index.union(calendar)).ffill()
    return (p / p.shift(1) - 1).where(p.shift(1).notna()).reindex(calendar).to_numpy(dtype=float)


def _priced_options(lots: list[dict], keep: list[str], close: pd.DataFrame, calendar: pd.DatetimeIndex,
                    factor_Z: np.ndarray, base: str, scale: float) -> tuple[Optional[dict], dict[str, float]]:
    """The open option lots as port_mc prices them along a path, and what stays
    outside: {symbol: delta notional} of the lots that cannot be priced (no IV, no
    spot, past expiry), which go on moving like shares.

    Each underlying gets a column in its own currency and each currency one, on the
    holdings' days."""
    cols: dict[str, int] = {}
    moves, factors, out = [], [], []
    linear: dict[str, float] = {}
    today = date.today()

    def column(key: str, series: pd.Series, factor: np.ndarray) -> int:
        if key not in cols:
            cols[key] = len(moves)
            moves.append(_daily_moves(series, calendar))
            factors.append(factor)
        return cols[key]

    for o in lots:
        sym = str(o.get("underlying") or "").strip().upper()
        if sym not in keep:
            continue
        ccy = normalize_currency(o.get("currency") or base)
        try:
            fx = price_frames.fx_close(ccy, base, WINDOW_DAYS) if ccy != base else None
        except price_frames.FxHistoryMissing:
            fx = None                   # not `ok` below: the lot goes by its delta
        try:
            expiry = date.fromisoformat(str(o.get("expiry") or "")[:10])
        except ValueError:
            expiry = None
        ok = (expiry is not None and expiry >= today and not o.get("expired") and (ccy == base or fx is not None)
              and all((o.get(k) or 0) > 0 for k in ("spot", "strike", "implied_volatility", "mark")))
        if not ok:
            linear[sym] = linear.get(sym, 0.0) + float(o.get("delta_notional_base") or 0.0)
            continue
        j = keep.index(sym)
        spot_col = column(sym, close[sym], factor_Z[:, j])
        fx_col = column(f"{ccy}/{base}", fx, np.full(len(calendar), np.nan)) if fx is not None else -1
        size = float(o["quantity"]) * float(o.get("multiplier") or 100.0)
        out.append(port_mc.OptionLot(
            owner=j, spot_col=spot_col, fx_col=fx_col, units=size * convert_amount(1.0, ccy, base) * scale,
            spot=float(o["spot"]), strike=float(o["strike"]), iv=float(o["implied_volatility"]),
            mark=float(o["mark"]), is_call=str(o.get("option_type")).lower() == "call",
            american=option_contract.exercise_style(sym) == option_contract.AMERICAN, expiry=expiry))
    if not out:
        return None, linear
    Z, s2, lr = port_mc.garch_filter(np.column_stack(moves))
    Z, _ = port_mc.backfill(Z, np.column_stack(factors))
    return {"lots": out, "Z": Z, "s2": s2, "lr": lr, "rate": risk_free.continuous(), "today": today}, linear


# ── Inputs ───────────────────────────────────────────────────────────────────

def inputs(account_id: Optional[str], base: str, fresh: bool = False) -> dict:
    """The slow half of a Monte Carlo run: the book as held (positions, cash,
    option deltas) and ~3y of base-currency daily returns filtered into
    residual days. Cached 10 min per book — a trade changes the book stamp and
    so builds new inputs at once; prices and cash refresh with the 10 minutes.
    The simulation itself takes ~0.1 s and re-runs for every horizon / path
    count / volatility choice."""
    key = f"in:{account_id or 'all'}:{base}:{book_stamp(account_id)}"
    hit = None if fresh else _cache.get(key)
    if hit is not None:
        return hit

    book = _book(account_id, base)
    if not book.value or book.nav <= 0:
        return {"symbols": [], "note": "no open positions"}

    symbols = list(book.value)
    factor_of = {s: home_market.factor_for(s) for s in symbols}
    extra = sorted(set(factor_of.values()) - set(symbols))
    close = _closes(symbols + extra)
    rets, dropped = price_frames.aligned_returns(symbols + extra, WINDOW_DAYS, ccy_map=book.currency,
                                                 base_currency=base, common_only=False, close=close)
    keep = [s for s in symbols if s in rets.columns]
    excluded = [{**e, "weight_pct": round(100 * book.value[e["symbol"]] / book.nav, 2),
                 "symbol": book.label[e["symbol"]]} for e in dropped if e["symbol"] in book.value]
    if not keep:
        why = sorted({e["reason"] for e in excluded if e["reason"].endswith(" rate")})
        return {"symbols": [], "note": ", ".join(why) or "no price history", "excluded": excluded}
    days = _days(rets, keep, extra, factor_of)

    # No history = no simulation: those names lend their exposure to the rest,
    # as /risk/metrics does, so the invested share of the book stays what it is.
    exposure = np.array([book.value[s] for s in keep])
    scale = sum(book.value.values()) / exposure.sum() if excluded and abs(exposure.sum()) > 1e-9 else 1.0
    groups = {
        acct: np.array([vals.get(s, 0.0) for s in keep]) * scale
        for acct, vals in book.by_account.items()
    } if len(book.by_account) > 1 else {}

    # The options priced along the paths leave the linear book; `exposure` keeps
    # them as delta, for the weights shown and for ขาลง (bear_paths).
    options, linear = _priced_options(book.lots, keep, close, rets.index, days.factor_Z, base, scale)
    repriced = np.array([(book.delta[s] - linear.get(s, 0.0)) if options else 0.0 for s in keep])
    if options and _OPTION_GROUP in groups:
        left = groups.pop(_OPTION_GROUP) - repriced * scale
        if np.abs(left).max() > 0.005:
            groups[_OPTION_GROUP] = left

    out = {
        "symbols": keep, "labels": [book.label[s] for s in keep],
        "linear_exposure": (exposure - repriced) * scale, "options": options,
        "factors": [home_market.label(factor_of[s]) for s in keep],
        "exposure": exposure * scale, "nav": float(book.nav), "cash": float(book.cash or 0.0),
        "option_delta_value": float(sum(book.delta.values())),
        "Z": days.Z, "s2": days.s2, "lr": days.lr, "groups": groups,
        "history_days": days.own_days, "filled": days.filled,
        "window_days": int(len(rets)), "window_from": rets.index[0].strftime("%Y-%m-%d"),
        "as_of": rets.index[-1].strftime("%Y-%m-%d"),
        "excluded": excluded, "stamp": time.time(),
    }
    _cache.set(key, out)
    return out


# ── The two answers ──────────────────────────────────────────────────────────

def _holdings(inp: dict, assets: list[dict]) -> list[dict]:
    """Each holding's part of the worst 5%, the heaviest first."""
    return sorted((
        {"symbol": inp["labels"][j], "yf_symbol": s,
         "exposure": round(float(inp["exposure"][j]), 2),
         "weight_pct": round(float(inp["exposure"][j]) / inp["nav"] * 100, 2),
         "vol_now_pct": round(float(np.sqrt(inp["s2"][j] * 252)) * 100, 1),
         "vol_longrun_pct": round(float(np.sqrt(inp["lr"][j] * 252)) * 100, 1),
         "history_days": inp["history_days"][j], "filled_days": inp["filled"][j],
         "factor": inp["factors"][j], **assets[j]}
        for j, s in enumerate(inp["symbols"])
    ), key=lambda h: -h["tail_share_pct"])


def _about(inp: dict, scope: Optional[str], base: str, vol: str, t0: float) -> dict:
    """What was simulated, from which days, and how long it took."""
    return {
        "vol": vol, "account_id": scope or "all", "base_currency": base,
        "nav": round(inp["nav"], 2), "cash": round(inp["cash"], 2),
        "window_days": inp["window_days"], "window_from": inp["window_from"], "as_of": inp["as_of"],
        "excluded": inp["excluded"], "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }


def monte_carlo(account_id: Optional[str], horizon: int, n_paths: int, vol: str,
                drift_annual_pct: float, base_currency: str, fresh: bool = False) -> dict:
    """`n_paths` ways the book may go over `horizon` trading days, nothing traded."""
    base = report_currency(base_currency)
    scope = None if account_scope.is_all(account_id) else account_id
    inp = inputs(scope, base, fresh)
    if not inp.get("symbols"):
        return {"holdings": [], "note": inp.get("note", "no open positions"),
                "excluded": inp.get("excluded", [])}

    key = f"out:{scope or 'all'}:{base}:{inp['stamp']}:{horizon}:{n_paths}:{vol}:{drift_annual_pct}"
    hit = _cache.get(key)
    if hit is not None:
        return hit

    t0 = time.perf_counter()
    start = "s2" if vol == "current" else "lr"
    priced = inp["options"]
    out = port_mc.simulate(
        inp["linear_exposure"], inp["nav"], inp["Z"], inp[start], inp["lr"],
        horizon=horizon, n_paths=n_paths,
        drift_daily=math.log1p(drift_annual_pct / 100) / 252,
        groups=inp["groups"],
        options=priced and port_mc.OptionBook(
            lots=priced["lots"], Z=priced["Z"], s2_start=priced[start],
            lr_var=priced["lr"], rate=priced["rate"], today=priced["today"]),
    )
    about = _about(inp, scope, base, vol, t0)
    out["holdings"] = _holdings(inp, out.pop("assets"))
    lots = priced["lots"] if priced else []
    out.update({
        "model": "FHS", "drift_annual_pct": drift_annual_pct, **about,
        "option_delta_value": round(inp["option_delta_value"], 2),
        "option_lots": len(lots),
        "option_value": round(sum(o.units * o.mark for o in lots), 2) if lots else 0.0,
    })
    _cache.set(key, out)
    return out


def bear(account_id: Optional[str], p_down: float, n_paths: int, vol: str,
         base_currency: str, fresh: bool = False) -> dict:
    """The same book through paths that hold more losing days than winning ones (ขาลง)."""
    base = report_currency(base_currency)
    scope = None if account_scope.is_all(account_id) else account_id
    inp = inputs(scope, base, fresh)
    if not inp.get("symbols"):
        return {"horizons": [], "note": inp.get("note", "no open positions"),
                "excluded": inp.get("excluded", [])}

    key = f"bear:{scope or 'all'}:{base}:{inp['stamp']}:{p_down}:{n_paths}:{vol}"
    hit = _cache.get(key)
    if hit is not None:
        return hit

    t0 = time.perf_counter()
    try:
        out = bear_paths.simulate(
            inp["exposure"], inp["nav"], inp["Z"],
            inp["s2"] if vol == "current" else inp["lr"], inp["lr"],
            p_down=p_down, n_paths=n_paths, labels=inp["labels"],
        )
    except ValueError as e:
        return {"horizons": [], "note": str(e), "excluded": inp.get("excluded", [])}
    out.update({"model": "FHS, down-tilted", **_about(inp, scope, base, vol, t0)})
    _cache.set(key, out)
    return out
