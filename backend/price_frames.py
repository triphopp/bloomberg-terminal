"""Daily closes of several symbols side by side by date, the exchange rates between their
currencies, and the returns made of the two: what a beta, a covariance or an index line
is worked out from.

`fetch_close_frame` is the one download (kept 5 minutes), `fx_close` a dated rate or
FxHistoryMissing, `aligned_returns` one trading calendar for every symbol, translated to
the report currency. Used by the risk modules (book_*.py) and nav_history.py; import it from here,
never from a router. Python: a fetch through yfinance; the alignment is moved as it was
from routers/risk.py (2026-12-30) and goes to a kernel when it is next changed.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf

from cache import TTLCache
from db import get_db
from portfolio_currency import USD_EQUIVALENTS, normalize_currency, report_currency

logger = logging.getLogger("price_frames")

_returns_cache: TTLCache = TTLCache(ttl=300, maxsize=100)

# Minimum price history a holding needs before it may enter a regression or a
# covariance matrix. A freshly-listed name used to drag the WHOLE book down to
# its own length (see `aligned_returns`), so one 19-bar IPO reduced a 252-day
# portfolio beta to 23 observations.
MIN_HISTORY_DAYS = 60

# Symbols that trade 7 days a week (crypto). Their weekend bars must not define
# the trading calendar for an equity book, or every equity gets ~100 fabricated
# zero-return days a year.
_ALWAYS_ON_BARS_PER_YEAR = 300


def fetch_close_frame(symbols: list[str], days: int = 252) -> "pd.DataFrame":
    """Adjusted closes for `symbols`, indexed by DATE. Cached 5min.

    Returning the DatetimeIndex is the whole point: every consumer here pairs
    one asset's day against another's, and the previous `.values` return threw
    the dates away — leaving callers to line series up by ROW POSITION. A Thai
    holiday, or crypto's weekend bars, then silently paired different dates.
    """
    symbols = [s for s in dict.fromkeys(symbols) if s]
    if not symbols:
        return pd.DataFrame()
    cache_key = f"frame:{','.join(sorted(symbols))}_{days}"
    cached = _returns_cache.get(cache_key)
    if cached is not None:
        return cached

    end = datetime.utcnow()
    # 1.5x for weekends/holidays + fixed cushion so short windows (e.g. 21d ≈ 1M)
    # still clear the observation gates below.
    start = end - timedelta(days=int(days * 1.5) + 14)

    def _download() -> "pd.DataFrame":
        df = yf.download(
            symbols, start=start.strftime("%Y-%m-%d"),
            end=end.strftime("%Y-%m-%d"),
            progress=False, auto_adjust=True, threads=True,
        )
        if df.empty:
            return pd.DataFrame()
        close = df["Close"] if "Close" in df.columns else df
        if not hasattr(close, "columns"):          # single symbol → Series
            close = close.to_frame(name=symbols[0])
        return close.reindex(columns=[s for s in symbols if s in close.columns])

    # yf.download() resets yfinance's MODULE-GLOBAL result dicts on every call
    # (yfinance/multi.py: shared._DFS = {}), so a download running at the same
    # moment in another router can wipe ours: 2026-09-27 the heatmap's failing
    # DX=F download left nav-index a 64×0 frame, which was then cached for 5
    # minutes and the SPY line vanished from ANALYTICS INDEX. A wipe loses
    # every column, so a frame with NONE of our symbols is retried once and never
    # cached. A partial frame is kept as before: one holding with no Yahoo data
    # must not turn every CAPM call into two downloads.
    try:
        close = _download()
        if close.shape[1] == 0:
            time.sleep(0.4)
            close = _download()
        if close.shape[1] > 0:
            _returns_cache.set(cache_key, close)
        return close
    except Exception as exc:
        logger.warning("price history: %s", exc)
        return pd.DataFrame()


def fetch_returns(symbols: list[str], days: int = 252) -> dict[str, np.ndarray]:
    """Per-symbol log-return arrays (each on its OWN calendar).

    Kept for single-symbol callers (Kelly sizing) where there is nothing to
    align against. Anything that combines two or more series must use
    `aligned_returns` instead — bare arrays cannot be date-matched.
    """
    close = fetch_close_frame(symbols, days)
    if close.empty:
        return {}
    out: dict[str, np.ndarray] = {}
    for sym in symbols:
        if sym not in close.columns:
            continue
        s = close[sym].dropna()
        if len(s) >= 20:
            out[sym] = np.log(s / s.shift(1)).dropna().values[-days:]
    return out


class FxHistoryMissing(LookupError):
    """No dated rate between two currencies that differ. Never `None`: that is the
    answer for one currency, and read as such it left the figures unconverted
    without a word (audit 2026-12-28)."""


#: Fewer daily closes than this is a failed pull, not a rate history.
_MIN_FX_BARS = 20
#: Kept rates that end earlier than this say nothing about the days since.
_KEPT_FX_MAX_AGE_DAYS = 10


def _kept_usd_leg(ccy: str, days: int) -> Optional["pd.Series"]:
    """`ccy` per 1 USD from `fx_rates` (what the NAV history is built on), over the
    window `fetch_close_frame` would have asked for. None when it is not kept."""
    since = (datetime.utcnow() - timedelta(days=int(days * 1.5) + 14)).strftime("%Y-%m-%d")
    try:
        with get_db() as conn:
            rows = conn.execute(
                "SELECT date, rate FROM fx_rates WHERE base = 'USD' AND quote = ? AND date >= ? ORDER BY date",
                (ccy, since),
            ).fetchall()
    except sqlite3.Error as exc:
        logger.warning("kept USD/%s rates could not be read: %s", ccy, exc)
        return None
    if len(rows) < _MIN_FX_BARS:
        return None
    out = pd.Series([float(r[1]) for r in rows], index=pd.to_datetime([r[0] for r in rows]))
    if (datetime.utcnow() - out.index[-1]).days > _KEPT_FX_MAX_AGE_DAYS:
        return None
    return out


def _usd_leg(ccy: str, days: int) -> "pd.Series":
    """Close series of `ccy` per 1 USD: Yahoo's, else the rates kept in the database.
    Raises FxHistoryMissing when neither has it."""
    sym = f"{ccy}=X"
    frame = fetch_close_frame([sym], days)
    if not frame.empty and sym in frame.columns:
        leg = frame[sym].dropna()
        if len(leg) >= _MIN_FX_BARS:
            return leg
    kept = _kept_usd_leg(ccy, days)
    if kept is None:
        logger.warning("no USD/%s history from Yahoo and none kept: figures that need it are left out", ccy)
        raise FxHistoryMissing(f"no USD/{ccy} history")
    logger.warning("USD/%s history did not come from Yahoo: the kept rates are used (to %s)",
                   ccy, kept.index[-1].date())
    return kept


def fx_close(from_ccy: str, to_ccy: str, days: int) -> Optional["pd.Series"]:
    """`to_ccy` units per one `from_ccy` unit, as a dated series.

    Cross rates go through USD (rate = usd_to(to) / usd_to(from)), which is how
    both legs are quoted by the provider. `None` = one currency, nothing to
    convert, and only that; a rate that cannot be had raises FxHistoryMissing.
    """
    from_ccy, to_ccy = (
        "USD" if c in USD_EQUIVALENTS else c
        for c in ((from_ccy or "USD").upper(), (to_ccy or "USD").upper())
    )
    if from_ccy == to_ccy:
        return None
    if from_ccy == "USD":
        return _usd_leg(to_ccy, days)
    if to_ccy == "USD":
        return 1.0 / _usd_leg(from_ccy, days)
    joined = pd.concat([_usd_leg(to_ccy, days).rename("t"), _usd_leg(from_ccy, days).rename("f")],
                       axis=1).dropna()
    return joined["t"] / joined["f"]


def aligned_returns(
    symbols: list[str],
    days: int,
    ccy_map: Optional[dict[str, str]] = None,
    base_currency: Optional[str] = None,
    calendar: Optional["pd.DatetimeIndex"] = None,
    min_history: int = MIN_HISTORY_DAYS,
    common_only: bool = True,
    close: Optional["pd.DataFrame"] = None,
) -> tuple["pd.DataFrame", list[dict]]:
    """Date-aligned log-return matrix, optionally translated to `base_currency`.

    Returns `(returns_df, excluded)`. `excluded` lists symbols dropped for want
    of history — dropping them is what keeps ONE new listing from truncating
    every other holding's series (the old `min_len` behaviour).

    Alignment: every series is reindexed onto a single trading calendar and
    forward-filled, so a day a market was shut reads as a 0 return for that
    market instead of shifting its whole history by one row. The calendar is
    the union of the non-24/7 symbols' own trading days — crypto's weekend bars
    would otherwise invent ~100 zero-return days a year for every equity.

    A holding whose exchange-rate history cannot be had empties the frame, with
    the reason in `excluded`: left in unconverted it is another number, and
    dropping every dollar holding would hand its weight to the baht ones.

    `common_only=False` keeps the days before a symbol was listed as NaN
    instead of cutting every symbol down to the youngest one's history (the
    Monte Carlo fills those days itself — `port_mc.backfill`). `close` = a
    close frame the caller already fetched (and repaired), used as is.
    """
    if close is None:
        close = fetch_close_frame(symbols, days)
    if close.empty:
        return pd.DataFrame(), [{"symbol": s, "reason": "no data", "bars": 0} for s in symbols]

    keep, excluded = [], []
    for sym in symbols:
        bars = int(close[sym].dropna().shape[0]) if sym in close.columns else 0
        if bars >= max(20, min(min_history, days)):
            keep.append(sym)
        else:
            excluded.append({
                "symbol": sym,
                "reason": "no data" if bars == 0 else "insufficient history",
                "bars": bars,
            })
    if not keep:
        return pd.DataFrame(), excluded

    if calendar is None:
        equity_like = [s for s in keep
                       if close[s].dropna().shape[0] <= _ALWAYS_ON_BARS_PER_YEAR * days / 252]
        idx = None
        for sym in (equity_like or keep):
            days_idx = close[sym].dropna().index
            idx = days_idx if idx is None else idx.union(days_idx)
        calendar = idx

    aligned = close[keep].reindex(calendar).ffill()
    rets = np.log(aligned / aligned.shift(1))

    if base_currency and ccy_map:
        base = report_currency(base_currency)
        fx_cache: dict[str, Optional[pd.Series]] = {}
        no_rate: list[dict] = []
        for sym in keep:
            ccy = normalize_currency(ccy_map.get(sym) or base)
            if ccy == base:
                continue
            if ccy not in fx_cache:
                try:
                    fx_cache[ccy] = fx_close(ccy, base, days)
                except FxHistoryMissing:
                    no_rate = [{"symbol": s, "reason": f"no {ccy}/{base} rate",
                                "bars": int(close[s].dropna().shape[0])}
                               for s in keep if normalize_currency(ccy_map.get(s) or base) == ccy]
                    break
            fx = fx_cache[ccy]
            if fx is None:
                continue
            # An asset's return to a base-currency investor is its local return
            # PLUS the currency's move. Converting only the position VALUE (as
            # the weights already do) leaves the FX out of risk entirely.
            fx_ret = np.log(fx.reindex(calendar).ffill()).diff()
            rets[sym] = rets[sym] + fx_ret
        if no_rate:
            return pd.DataFrame(), excluded + no_rate

    rets = rets.dropna() if common_only else rets.dropna(how="all")
    if len(rets) > days:
        rets = rets.iloc[-days:]
    return rets, excluded


def benchmark_currency(symbol: str) -> str:
    """Quote currency of an index/ETF ticker. Suffix-driven, like the rest of
    the symbol handling here — no extra network call for a single field."""
    sym = (symbol or "").upper()
    if sym.endswith(".BK"):
        return "THB"
    if sym.endswith(".T"):
        return "JPY"
    if sym.endswith((".L",)):
        return "GBP"
    if sym.endswith((".HK",)):
        return "HKD"
    return "USD"


def index_return(symbol: str, since: Optional[str], base_currency: str) -> Optional[dict]:
    """Benchmark total return from `since` to today, in `base_currency`.

    The portfolio return this is compared against covers a specific span, so the
    index has to cover the SAME span — an index number from a different window
    is not a comparison, it is two unrelated facts subtracted.
    """
    if not since:
        return None
    frame = fetch_close_frame([symbol], 900)
    if frame.empty or symbol not in frame.columns:
        return None
    px = frame[symbol].dropna()
    if len(px) < 2:
        return None
    base = report_currency(base_currency)
    ccy = benchmark_currency(symbol)
    if ccy != base:
        try:
            fx = fx_close(ccy, base, 900)
        except FxHistoryMissing:
            return None                 # a dollar return is not a baht one
        if fx is not None:
            px = (px * fx.reindex(px.index).ffill().bfill()).dropna()
    try:
        window = px[px.index >= pd.to_datetime(since)]
    except (TypeError, ValueError):
        return None
    if len(window) < 2:
        return None
    days = max((window.index[-1] - window.index[0]).days, 1)
    cum = float(window.iloc[-1] / window.iloc[0] - 1)
    return {
        "cumulative_pct": round(cum * 100, 2),
        "annual_pct": round(((1 + cum) ** (365 / days) - 1) * 100, 2),
        "from": str(window.index[0].date()),
        "to": str(window.index[-1].date()),
        "days": days,
    }
