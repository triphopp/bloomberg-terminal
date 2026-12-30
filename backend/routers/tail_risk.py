"""
Tail Risk Monitor v2 — six risk dimensions over fresh volatility data.

GET /api/tail-risk/signals   — dimension scores, signal states, vol table, history
GET /api/tail-risk/vix-term  — VIX9D / VIX / VIX3M / VIX6M term structure
GET /api/tail-risk/macro-context — FOMC/CPI/NFP/PCE/GDP calendar + Fed, curve, regime (context only)

Three rules this module is built around, each of which v1 broke:

1. **Never judge on stale data.** Every signal is tri-state — `on`, `off`, or
   `unknown` — and a series that fails `vol_indices` freshness checks yields
   `unknown` with a reason. v1 read `dropna().iloc[-1]` off a VIX9D feed that
   had been frozen for 28 days and reported a term-structure inversion that did
   not exist; that was the only "active" signal on the board.

2. **One code path per signal.** The vol and flow signals are computed as full
   boolean Series; "today" is the last row and "history" is the last 90 rows of
   the *same* frame. v1 computed the header and the history chart separately and
   they disagreed on the same day.

3. **Count evidence, not restatements.** Three VIX signals firing together is
   one observation about equity vol, not three. The composite gate counts
   dimensions in ALERT, not raw signals.

Signals with no backtest behind them (the VVIX/SKEW/OVX/GVZ family added in v2)
are labelled UNVALIDATED rather than shown with blank statistics.
"""

from __future__ import annotations

import logging
import threading
import time
import warnings
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import yfinance as yf
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

import last_good
import tail_events
import tail_snapshots
from cache import TTLCache
from vol_indices import VolFrame, load_vol_indices

logger = logging.getLogger("tail_risk")

router = APIRouter(prefix="/api/tail-risk", tags=["tail-risk"])

_cache = TTLCache(ttl=300)       # 5-min result cache
_yf_cache = TTLCache(ttl=270)    # SPY/AGG OHLCV
_dcc_cache = TTLCache(ttl=290)   # DCC asset returns
_xa_cache = TTLCache(ttl=280)    # cross-asset panel for the event classifier
_fred_cache = TTLCache(ttl=3600) # FRED credit/breakeven history

# ─── Dimensions ───────────────────────────────────────────────────────────────

DIMENSIONS: dict[str, dict] = {
    "equity_vol": {
        "label": "EQUITY VOL",
        "question": "Is equity volatility abnormal right now?",
        "order": 1,
    },
    "tail_pricing": {
        "label": "TAIL PRICING",
        "question": "Is the market paying up for crash protection?",
        "order": 2,
    },
    "cross_asset_vol": {
        "label": "CROSS-ASSET VOL",
        "question": "Is the stress confined to equities or spreading?",
        "order": 3,
    },
    "credit_stress": {
        "label": "CREDIT / STRESS",
        "question": "Are financial conditions tightening?",
        "order": 4,
    },
    "flow_positioning": {
        "label": "FLOW / POSITIONING",
        "question": "Is there actual selling, or just nerves?",
        "order": 5,
    },
    "correlation": {
        "label": "CORRELATION",
        "question": "Is everything starting to move as one?",
        "order": 6,
    },
}

# ─── Backtest stats (2026-06-07 suite, IS 2015-2022 @ L2 −3% / 5-day) ─────────
# Only the signals that were actually backtested appear here. Anything missing
# is reported as UNVALIDATED instead of rendering empty statistic slots.

_BACKTEST: dict[str, dict] = {
    "vix_term_inversion": {"prec_is": 0.168, "rec_is": 0.875, "fires_is": 0.254, "fires_oos": 0.278, "verdict": "USEFUL"},
    "vix_level":          {"prec_is": 0.198, "rec_is": 0.844, "fires_is": 0.170, "fires_oos": 0.089, "verdict": "USEFUL"},
    "vix_momentum":       {"prec_is": 0.186, "rec_is": 0.656, "fires_is": 0.107, "fires_oos": 0.063, "verdict": "USEFUL"},
    "hy_spread":          {"prec_is": 0.055, "rec_is": 0.219, "fires_is": 0.026, "fires_oos": 0.000, "verdict": "WEAK"},
    "stl_fsi":            {"prec_is": 0.080, "rec_is": 0.531, "fires_is": 0.286, "fires_oos": 0.020, "verdict": "USEFUL"},
    "nfci":               {"prec_is": 0.333, "rec_is": 0.156, "fires_is": 0.018, "fires_oos": 0.000, "verdict": "SENSITIVE"},
    "fg_extreme_fear":    {"prec_is": 0.143, "rec_is": 0.438, "fires_is": 0.124, "fires_oos": 0.028, "verdict": "USEFUL"},
    "sector_convergent":  {"prec_is": 0.055, "rec_is": 0.906, "fires_is": 0.504, "fires_oos": 0.581, "verdict": "SENSITIVE"},
    "rsi_oversold":       {"prec_is": 0.265, "rec_is": 0.219, "fires_is": 0.026, "fires_oos": 0.012, "verdict": "USEFUL"},
    "layer_a_bearish":    {"prec_is": 0.098, "rec_is": 0.781, "fires_is": 0.487, "fires_oos": 0.496, "verdict": "SENSITIVE"},
    "volume_surge":       {"prec_is": 0.125, "rec_is": 0.156, "fires_is": 0.080, "fires_oos": 0.028, "verdict": "USEFUL"},
    "crisis_composite":   {"prec_is": 1.000, "rec_is": 0.031, "fires_is": 0.004, "fires_oos": 0.000, "verdict": "SENSITIVE"},
    # DCC backtest 2026-06-07 (SPIKE+, L1 −1.5%, 5-day lookahead)
    "dcc_v1":  {"prec_is": 0.35, "rec_is": 0.41, "fires_is": 0.229, "fires_oos": 0.028,
                "verdict": "MIXED", "prec_oos": 0.21, "prec_fwd": 0.15, "edge_fwd_pp": 8},
    # COT crowding 2026-09-25 (backtest-idea/06_cot_crowding, release-dated, L2 −3% / 5-day).
    # Union of 9 flags is lit ~72–94% of days → no information; stays counted=False.
    "cot_crowding": {"prec_is": 0.065, "rec_is": 0.844, "fires_is": 0.723, "fires_oos": 0.944,
                     "verdict": "WEAK", "prec_fwd": 0.007, "edge_fwd_pp": -3,
                     "note": "fires most days; per-flag context only — no flag robust across IS/OOS/FWD"},
    "dcc_hmm": {"prec_is": 0.32, "rec_is": 0.30, "fires_is": 0.211, "fires_oos": 0.048,
                "verdict": "MIXED", "prec_oos": 0.33, "prec_fwd": 0.24, "edge_fwd_pp": 18,
                "note": "EXTREME level alone: 58% precision / +55pp edge on OOS"},
}

SIGNAL_META: dict[str, dict] = {
    # ── equity_vol ────────────────────────────────────────────────────────────
    "vix_level": {
        "label": "VIX Spike", "dimension": "equity_vol",
        "rule": "VIX 20d z-score > 1.5, or VIX > 30 absolute",
        "why": "Realized panic bid in index options",
    },
    "vix_momentum": {
        "label": "VIX Momentum", "dimension": "equity_vol",
        "rule": "VIX up ≥ 20% over 5 sessions",
        "why": "Fear accelerating, not just elevated",
    },
    "vix_term_inversion": {
        "label": "VIX Term Inversion", "dimension": "equity_vol",
        "rule": "VIX9D > VIX (front) or VIX > VIX3M (back)",
        "why": "Near-dated hedges bid above longer ones — classic stress shape",
    },
    # ── tail_pricing ──────────────────────────────────────────────────────────
    "skew_elevated": {
        "label": "SKEW > 145", "dimension": "tail_pricing",
        "rule": "CBOE SKEW index > 145",
        "why": "OTM puts expensive relative to ATM — crash insurance being bought",
    },
    "vvix_elevated": {
        "label": "VVIX > 110", "dimension": "tail_pricing",
        "rule": "VVIX > 110",
        "why": "Vol-of-vol bid: the options on VIX itself are being hedged",
    },
    "vvix_vix_ratio": {
        "label": "VVIX/VIX Stretch", "dimension": "tail_pricing",
        "rule": "VVIX ÷ VIX 63d z-score > 1.5",
        "why": "Convexity demand outrunning spot vol — hedging ahead of the move",
    },
    # ── cross_asset_vol ───────────────────────────────────────────────────────
    "ovx_spike": {
        "label": "Oil Vol (OVX)", "dimension": "cross_asset_vol",
        "rule": "OVX 63d z-score > 1.5",
        "why": "Energy shock channel — separate driver from equity vol",
    },
    "gvz_spike": {
        "label": "Gold Vol (GVZ)", "dimension": "cross_asset_vol",
        "rule": "GVZ 63d z-score > 1.5",
        "why": "Stress in the haven itself — monetary/currency rather than growth",
    },
    "move_spike": {
        "label": "Rates Vol (MOVE)", "dimension": "cross_asset_vol",
        "rule": "MOVE 63d z-score > 1.5",
        "why": "Treasury vol — the channel policy and duration risk travel through, and the one "
               "cross-asset gauge that moves BEFORE equity vol in a rates-led selloff",
    },
    "vxn_vix_spread": {
        "label": "VXN−VIX Spread", "dimension": "cross_asset_vol",
        "rule": "(VXN − VIX) 63d z-score > 1.5",
        "why": "Risk concentrated in tech rather than the broad market",
    },
    # ── credit_stress ─────────────────────────────────────────────────────────
    "hy_spread": {
        "label": "HY Spread", "dimension": "credit_stress",
        "rule": "US HY OAS above crisis.py threshold",
        "why": "Corporate credit repricing default risk",
    },
    "stl_fsi": {
        "label": "STL Financial Stress", "dimension": "credit_stress",
        "rule": "St. Louis Fed FSI > 0 (weekly)",
        "why": "Broad funding/market stress composite",
    },
    "nfci": {
        "label": "Chicago NFCI", "dimension": "credit_stress",
        "rule": "Chicago Fed NFCI > 0 (weekly)",
        "why": "Financial conditions tighter than average",
    },
    "crisis_composite": {
        "label": "Crisis Composite", "dimension": "credit_stress",
        "rule": "/api/crisis level ≥ 2",
        "why": "Multi-indicator crisis gate from the credit router",
    },
    # ── flow_positioning ──────────────────────────────────────────────────────
    "rsi_oversold": {
        "label": "SPY RSI < 35", "dimension": "flow_positioning",
        "rule": "SPY 14d Wilder RSI < 35",
        "why": "Price already in forced-selling territory",
    },
    "volume_surge": {
        "label": "Volume Surge", "dimension": "flow_positioning",
        "rule": "SPY volume 63d z-score > 2",
        "why": "Institutional liquidation leaves a volume print",
    },
    "layer_a_bearish": {
        "label": "SPY vs AGG (Layer A)", "dimension": "flow_positioning",
        "rule": "20d SPY−AGG relative return, 252d z-score < −0.5",
        "why": "Money actually rotating from equities into bonds",
    },
    "fg_extreme_fear": {
        "label": "Fear & Greed < 25", "dimension": "flow_positioning",
        "rule": "CNN Fear & Greed < 25",
        "why": "Sentiment at capitulation levels",
    },
    "cot_crowding": {
        "label": "COT Crowding", "dimension": "flow_positioning",
        "rule": "Any CFTC crowding flag: net/OI 3y z ≥ |2| or pct ≤ 5 / ≥ 95 (weekly, as of Tue)",
        "why": "The positions themselves, not a price proxy — a crowded book is fuel for a forced unwind",
        # Weekly, 3-day-lagged, and WEAK in the 2026-09-25 backtest (_BACKTEST
        # above): shown in its dimension as evidence, NOT counted toward the
        # dimension status or the composite.
        "counted": False,
    },
    # ── correlation ───────────────────────────────────────────────────────────
    "dcc_v1": {
        "label": "DCC Corr Spike (V1)", "dimension": "correlation",
        "rule": "EWMA-DCC cross-asset correlation ≥ SPIKE (z > 2 or pctile > 85)",
        "why": "Diversification failing across the 7-asset pool",
    },
    "dcc_hmm": {
        "label": "DCC HMM Regime (V3)", "dimension": "correlation",
        "rule": "HMM crisis-state probability ≥ 55%",
        "why": "Correlation regime shift rather than a single spike",
    },
    "sector_convergent": {
        "label": "Sector Convergence", "dimension": "correlation",
        "rule": "Regime label = CONVERGENT",
        "why": "All 11 sectors moving together — risk-off herding",
    },
}

# Signals whose history can be reconstructed from a continuous daily series.
# The rest (credit, DCC, regime) are point-in-time only and are excluded from
# the history chart rather than back-filled with a guess.
_HISTORICAL_SIGNALS = (
    "vix_level", "vix_momentum", "vix_term_inversion",
    "skew_elevated", "vvix_elevated", "vvix_vix_ratio",
    "ovx_spike", "gvz_spike", "move_spike", "vxn_vix_spread",
    "rsi_oversold", "volume_surge", "layer_a_bearish",
)

_DCC_ASSETS = ["SPY", "QQQ", "TLT", "GLD", "NVDA", "HYG", "XLF"]

#: Rows a signal may carry its last state across a missing bar on the union
#: calendar (see `_vol_signal_frame`).
_CARRY_BARS = 2
_DCC_RANK = {"NORMAL": 0, "CAUTION": 1, "SPIKE": 2, "EXTREME": 3}

# ─── Yahoo access: one gate for every download in this module ────────────────
# Opening TAIL cold fired SPY/AGG, the 7 DCC assets and the 22-ticker panel at
# once, each yf.download running one thread per ticker by default — dozens of
# simultaneous connections plus their DNS lookups, on top of the crisis, macro,
# calendar and ticker fan-outs. That burst coincided with the home connection
# dropping. Downloads now queue behind one lock, use at most 4 threads, and
# stop for a while after Yahoo returns nothing (429) instead of retrying on
# every request and extending the ban.

_YF_THREADS = 4
_YF_BACKOFF_S = 600
_yf_gate = threading.Lock()
_yf_backoff_until = 0.0


def _yf_download(tickers, **kw):
    global _yf_backoff_until
    if time.time() < _yf_backoff_until:
        return None
    kw.setdefault("threads", _YF_THREADS)
    with _yf_gate:
        if time.time() < _yf_backoff_until:
            return None
        raw = yf.download(tickers, **kw)
        if raw is None or raw.empty:
            _yf_backoff_until = time.time() + _YF_BACKOFF_S
            logger.warning(f"Yahoo returned nothing — pausing downloads {_YF_BACKOFF_S}s")
        return raw


# ─── Small helpers ────────────────────────────────────────────────────────────


def _call_internal(name: str) -> tuple[dict, bool]:
    """Read another router's data by calling its handler in this process.

    v1 issued an HTTP request to its own port for each of these. That hardcoded
    the port, burned a second threadpool slot per dependency, and — the
    reason it actually mattered — timed out at 10s whenever the upstream cache
    was cold, which downgraded every credit and regime signal to `unknown` on
    exactly the requests that took the longest. The handlers are plain sync
    functions over their own module-level caches, so calling them directly is
    both faster and honest about what it is doing.

    Imports are local to dodge a module-level cycle: ticker.py reads this
    module's DCC cache.
    """
    try:
        if name == "crisis":
            from routers.crisis import get_crisis

            return get_crisis(), True
        if name == "fear_greed":
            from routers.fear_greed import get_current

            return get_current(), True
        if name == "ticker":
            from routers.ticker import get_ticker

            return get_ticker(account_id="all"), True
        raise ValueError(f"unknown internal source {name!r}")
    except Exception as exc:
        logger.warning(f"internal call failed {name}: {exc}")
        return {}, False


def _rolling_z(s: pd.Series, window: int) -> pd.Series:
    mu = s.rolling(window, min_periods=window).mean()
    sd = s.rolling(window, min_periods=window).std()
    return (s - mu) / sd.replace(0, np.nan)


def _wilder_rsi(prices: pd.Series, period: int = 14) -> pd.Series:
    """Wilder smoothing — matches the RSI drawn on the app's charts. v1 used a
    simple moving average here, so the number on this page disagreed with the
    number on the chart for the same symbol and period."""
    delta = prices.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + rs)
    # A window with no down-closes divides by zero above. That is RSI 100, not
    # "no reading" — leaving it NaN would silently turn the signal unknown.
    warmed = avg_gain.notna() & avg_loss.notna()
    rsi = rsi.mask(warmed & (avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask(warmed & (avg_loss == 0) & (avg_gain == 0), 50.0)
    return rsi


def _last_bool(s: pd.Series | None) -> bool | None:
    """Last value of a boolean series as a tri-state. None when there is no
    usable observation, so the caller reports `unknown`."""
    if s is None or len(s) == 0:
        return None
    v = s.dropna()
    if v.empty:
        return None
    return bool(v.iloc[-1])


# ─── DCC (unchanged maths, v1 + v3) ───────────────────────────────────────────


def _fetch_dcc_prices() -> pd.DataFrame | None:
    def compute() -> pd.DataFrame | None:
        start = (datetime.now() - timedelta(days=600)).strftime("%Y-%m-%d")
        try:
            raw = _yf_download(_DCC_ASSETS, start=start, auto_adjust=True, progress=False)
            if raw.empty:
                return None
            close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) or "Close" in raw.columns else raw
            close = close.dropna(how="all").tail(420)
            available = close.columns[close.notna().sum() >= 20].tolist()
            if len(available) < 4:
                return None
            close = close[available].ffill(limit=3).dropna()
            ret = np.log(close / close.shift(1)).dropna().tail(400)
            return ret if len(ret) >= 50 else None
        except Exception as exc:
            logger.warning(f"DCC fetch error: {exc}")
            return None

    fresh = _dcc_cache.get_or_set("prices", compute)
    if fresh is not None:
        return _remember("dcc_prices", fresh)
    return _recall("dcc_prices")[0]


def _compute_dcc_v1_signal(ret: pd.DataFrame, lambda_: float = 0.94) -> str:
    """EWMA-DCC symmetric signal (v1, production model). UNKNOWN = not computed:
    never NORMAL for a level nobody measured."""
    R = ret.values
    T, n = R.shape
    if T < 30 or n < 2:
        return "UNKNOWN"

    H = np.zeros((T, n))
    H[0] = np.maximum(np.var(R[: min(20, T)], axis=0), 1e-12)
    for t in range(1, T):
        H[t] = lambda_ * H[t - 1] + (1 - lambda_) * R[t - 1] ** 2
    H = np.maximum(H, 1e-12)
    eps = R / np.sqrt(H)

    Q = np.zeros((T, n, n))
    Q[0] = np.eye(n)
    for t in range(1, T):
        Q[t] = lambda_ * Q[t - 1] + (1 - lambda_) * np.outer(eps[t - 1], eps[t - 1])

    avg_corr: list[float] = []
    for t in range(T):
        q_diag = np.sqrt(np.maximum(np.diag(Q[t]), 1e-10))
        c = Q[t] / np.outer(q_diag, q_diag)
        off = [abs(float(c[i][j])) for i in range(n) for j in range(i + 1, n)]
        avg_corr.append(float(np.mean(off)) if off else 0.0)

    arr = np.array(avg_corr)
    current = arr[-1]
    z = (current - arr.mean()) / (arr.std() + 1e-8)
    pctile = float(np.mean(arr <= current) * 100)
    trend_slope = float(np.polyfit(range(min(10, len(arr))), arr[-min(10, len(arr)):], 1)[0])

    if z > 3.0 or pctile > 95:
        return "EXTREME"
    if z > 2.0 or pctile > 85:
        return "SPIKE"
    if z > 1.0 or pctile > 70 or trend_slope > 0.003:
        return "CAUTION"
    return "NORMAL"


def _compute_dcc_v3_signal(ret: pd.DataFrame, corr_window: int = 21) -> str:
    """HMM 2-regime signal (v3). UNKNOWN when it could not be computed (no hmmlearn,
    too short a history, a fit that failed)."""
    try:
        from hmmlearn.hmm import GaussianHMM  # noqa: F401 — the twin; missing → fail early

        warnings.filterwarnings("ignore")
    except ImportError:
        return "UNKNOWN"

    R = ret.values
    T, n = R.shape
    if T < corr_window + 30 or n < 2:
        return "UNKNOWN"

    corr_series: list[float] = []
    for t in range(corr_window, T + 1):
        w = R[t - corr_window:t]
        c = np.corrcoef(w.T)
        off = [abs(float(c[i][j])) for i in range(n) for j in range(i + 1, n)]
        corr_series.append(float(np.mean(off)) if off else 0.0)

    if len(corr_series) < 40:
        return "UNKNOWN"

    arr = np.array(corr_series)
    is_len = max(30, int(len(arr) * 0.70))
    try:
        # Seeded: hmmlearn initialises from a global RNG, so the same input
        # produced different regimes on consecutive refreshes (observed
        # NORMAL then SPIKE minutes apart on identical data) and the ticker
        # alert flapped with it. The model spec is unchanged — only the draw
        # is now reproducible.
        # = GaussianHMM(2, "diag", n_iter=100, random_state=42).fit() (tol is hmmlearn's
        # default 1e-2), EM in Rust when bt_native is built.
        from analytics import gaussian_hmm

        model = gaussian_hmm.fit(arr[:is_len].reshape(-1, 1), 2, "diag",
                                 n_iter=100, tol=1e-2, random_state=42)
        crisis_state = int(np.argmax(model.means_.flatten()))
        pred_obs = arr[-corr_window:].reshape(-1, 1)
        states = model.predict(pred_obs)
        probs = model.predict_proba(pred_obs)
        crisis_frac = float(np.mean(states == crisis_state))
        crisis_prob = float(probs[-1, crisis_state])
    except Exception as exc:
        logger.warning("DCC v3 failed, UNKNOWN reported: %s", exc)
        return "UNKNOWN"

    if crisis_prob > 0.80 and crisis_frac > 0.50:
        return "EXTREME"
    if crisis_prob > 0.55 or crisis_frac > 0.55:
        return "SPIKE"
    if crisis_prob > 0.35:
        return "CAUTION"
    return "NORMAL"


def _dcc_levels() -> tuple[str, str]:
    """(v1, v3) correlation levels, computed once per cache window.

    Own cache key so the levels are computed once per window, not per caller.
    """

    def compute() -> tuple[str, str]:
        ret = _fetch_dcc_prices()
        if ret is None:
            return "UNKNOWN", "UNKNOWN"
        return _compute_dcc_v1_signal(ret), _compute_dcc_v3_signal(ret)

    return _dcc_cache.get_or_set("levels", compute)


# ─── Market data (SPY / AGG) ──────────────────────────────────────────────────


def _fetch_market() -> pd.DataFrame | None:
    """Two years of SPY + AGG. v1 pulled 70 calendar days (~48 trading days),
    which silently starved the Layer-A signal's 252d/60-min_periods window — it
    could never produce a value, so it never once fired."""

    def compute() -> pd.DataFrame | None:
        try:
            raw = _yf_download(["SPY", "AGG"], period="2y", auto_adjust=True, progress=False)
            if raw is None or raw.empty:
                return None
            out = pd.DataFrame(
                {
                    "spy": raw["Close"]["SPY"],
                    "agg": raw["Close"]["AGG"],
                    "spy_vol": raw["Volume"]["SPY"],
                }
            ).dropna(subset=["spy"])
            return out
        except Exception as exc:
            logger.warning(f"market fetch error: {exc}")
            return None

    fresh = _yf_cache.get_or_set("spy_agg", compute)
    if fresh is not None and not fresh.empty:
        return _remember("spy_agg", fresh)
    return _recall("spy_agg")[0]


# ─── Signal frames — one code path for "now" and for "history" ────────────────


def _vol_signal_frame(vf: VolFrame) -> tuple[pd.DataFrame, dict[str, str]]:
    """Boolean series per vol-based signal, plus a reason for each omission.

    A signal is present as a column only when its inputs passed the freshness
    check. Missing column ⇒ the caller reports `unknown`, never `off`.
    """
    cols: dict[str, pd.Series] = {}
    missing: dict[str, str] = {}

    def reason(*names: str) -> str:
        bad = [n for n in names if not vf.usable(n)]
        details = []
        for n in bad:
            h = vf.health.get(n)
            details.append(f"{n}: {h.reason if h else 'unavailable'}")
        return "; ".join(details) or "unavailable"

    vix = vf.get("VIX")

    # ── equity_vol ────────────────────────────────────────────────────────────
    if vix is not None:
        cols["vix_level"] = (_rolling_z(vix, 20) > 1.5) | (vix > 30)
        cols["vix_momentum"] = vix.pct_change(5) >= 0.20
    else:
        missing["vix_level"] = reason("VIX")
        missing["vix_momentum"] = reason("VIX")

    v9d, v3m = vf.get("VIX9D"), vf.get("VIX3M")
    if vix is not None and (v9d is not None or v3m is not None):
        # Each CBOE series has its own start date, so align to the VIX calendar
        # before comparing — pandas refuses to compare differently-labelled
        # Series, and silently unioning them would invent bars.
        blank = pd.Series(False, index=vix.index)
        front = (v9d.reindex(vix.index) > vix) if v9d is not None else blank
        back = (vix > v3m.reindex(vix.index)) if v3m is not None else blank
        cols["vix_term_inversion"] = front.fillna(False) | back.fillna(False)
    else:
        missing["vix_term_inversion"] = reason("VIX", "VIX9D", "VIX3M")

    # ── tail_pricing ──────────────────────────────────────────────────────────
    skew = vf.get("SKEW")
    if skew is not None:
        cols["skew_elevated"] = skew > 145
    else:
        missing["skew_elevated"] = reason("SKEW")

    vvix = vf.get("VVIX")
    if vvix is not None:
        cols["vvix_elevated"] = vvix > 110
    else:
        missing["vvix_elevated"] = reason("VVIX")

    if vvix is not None and vix is not None:
        ratio = (vvix / vix.replace(0, np.nan)).dropna()
        cols["vvix_vix_ratio"] = _rolling_z(ratio, 63) > 1.5
    else:
        missing["vvix_vix_ratio"] = reason("VVIX", "VIX")

    # ── cross_asset_vol ───────────────────────────────────────────────────────
    for sig, name in (("ovx_spike", "OVX"), ("gvz_spike", "GVZ"), ("move_spike", "MOVE")):
        s = vf.get(name)
        if s is not None:
            cols[sig] = _rolling_z(s, 63) > 1.5
        else:
            missing[sig] = reason(name)

    vxn = vf.get("VXN")
    if vxn is not None and vix is not None:
        spread = (vxn - vix).dropna()
        cols["vxn_vix_spread"] = _rolling_z(spread, 63) > 1.5
    else:
        missing["vxn_vix_spread"] = reason("VXN", "VIX")

    if not cols:
        return pd.DataFrame(), missing

    # Union calendar, not the VIX calendar. CBOE publishes VIX a session after
    # Yahoo publishes MOVE, so aligning to VIX threw away MOVE's newest bar —
    # on 2026-09-23 that was a +17.5% MOVE session, and TAIL read NORMAL. A
    # series with no bar on a date carries its last state for at most
    # `_CARRY_BARS` rows (a one-day Yahoo gap is not an all-clear); beyond that
    # it reads False, and `vf.usable` has already dropped anything truly stale.
    base = pd.DatetimeIndex(sorted(set().union(*(v.index for v in cols.values()))))
    frame = pd.DataFrame(
        {
            k: v.astype(float).reindex(base).ffill(limit=_CARRY_BARS).fillna(0.0).astype(bool)
            for k, v in cols.items()
        },
        index=base,
    )
    return frame, missing


def _flow_signal_frame(market: pd.DataFrame | None) -> tuple[pd.DataFrame, dict[str, str]]:
    if market is None or market.empty:
        return pd.DataFrame(), {
            s: "SPY/AGG price data unavailable"
            for s in ("rsi_oversold", "volume_surge", "layer_a_bearish")
        }

    spy, agg, vol = market["spy"], market["agg"], market["spy_vol"]
    cols: dict[str, pd.Series] = {}
    missing: dict[str, str] = {}

    rsi = _wilder_rsi(spy, 14)
    cols["rsi_oversold"] = rsi < 35

    if len(vol.dropna()) >= 63:
        cols["volume_surge"] = _rolling_z(vol, 63) > 2.0
    else:
        missing["volume_surge"] = f"only {len(vol.dropna())} volume bars, need 63"

    rel20 = spy.pct_change(20) - agg.pct_change(20)
    daily = spy.pct_change() - agg.pct_change()
    if len(daily.dropna()) >= 252:
        z = (rel20 - daily.rolling(252).mean()) / daily.rolling(252).std().replace(0, np.nan)
        cols["layer_a_bearish"] = z < -0.5
    else:
        missing["layer_a_bearish"] = f"only {len(daily.dropna())} bars, need 252"

    frame = pd.DataFrame(
        {k: v.reindex(spy.index, fill_value=False).astype(bool) for k, v in cols.items()},
        index=spy.index,
    )
    return frame, missing


# ─── Cross-asset panel for the event classifier ───────────────────────────────
# The dimensions read vol levels. Naming an event needs the other side of each
# move — did yields rise or fall, did gold and the dollar confirm, did stocks
# follow — so the classifier reads one daily panel across asset classes.

_XA_YF: dict[str, str] = {
    "SPY": "SPY", "QQQ": "QQQ", "TLT": "TLT", "GLD": "GLD", "HYG": "HYG",
    "DXY": "DX-Y.NYB", "USDJPY": "JPY=X", "CRUDE": "CL=F",
    "UST3M": "^IRX", "UST5Y": "^FVX", "UST10Y": "^TNX", "UST30Y": "^TYX",
    "VIX": "^VIX", "MOVE": "^MOVE", "VVIX": "^VVIX", "SKEW": "^SKEW",
    "OVX": "^OVX", "GVZ": "^GVZ", "VXN": "^VXN", "VIX3M": "^VIX3M",
    # Energy futures (front month). HO = NY Harbor ULSD — the diesel benchmark.
    "BRENT": "BZ=F", "HO": "HO=F", "RB": "RB=F",
}
_XA_YIELDS = ("UST3M", "UST5Y", "UST10Y", "UST30Y")

#: CBOE is the source of record for these; Yahoo only fills bars CBOE has not
#: published yet (it lags a session). Capped so a frozen Yahoo feed — the
#: VIX9D failure in vol_indices' docstring — cannot extend a series for weeks.
_CBOE_BACKED = ("VIX", "VIX3M", "VVIX", "SKEW", "OVX", "GVZ", "VXN")
_YAHOO_TAIL_BARS = 2

_XA_FRED = {
    "HY_OAS": "BAMLH0A0HYM2", "IG_OAS": "BAMLC0A0CM",
    "BE5": "T5YIE", "BE10": "T10YIE",
    # TIPS constant-maturity real yields — the official real rate, not nominal
    # minus breakeven. Published a session late.
    "REAL5": "DFII5", "REAL10": "DFII10",
}

#: HO and RB quote in $/gallon; crude in $/barrel.
_GAL_PER_BBL = 42.0

#: Same-day real-yield estimate may run at most this many bars past FRED.
_REAL_EST_BARS = 3


def _energy_spreads(cols: dict[str, pd.Series]) -> None:
    """Crack spreads in $/bbl, only on dates where every leg printed.

    Diesel crack  = HO×42 − WTI
    Gasoline crack = RB×42 − WTI
    3-2-1 crack   = (2·RB×42 + HO×42 − 3·WTI) / 3 — the standard US refinery margin
    Brent − WTI   = seaborne vs inland crude
    Front-month futures roll on different days per contract, and RBOB switches
    between summer and winter grade in Apr/Sep, so single-day jumps on those
    dates are contract mechanics, not market news.
    """
    legs = {k: cols.get(k) for k in ("CRUDE", "HO", "RB", "BRENT")}
    if legs["CRUDE"] is None:
        return
    df = pd.DataFrame({k: v for k, v in legs.items() if v is not None})
    if "HO" in df:
        cols["DIESEL_CRACK"] = (df["HO"] * _GAL_PER_BBL - df["CRUDE"]).dropna()
    if "RB" in df:
        cols["GAS_CRACK"] = (df["RB"] * _GAL_PER_BBL - df["CRUDE"]).dropna()
    if "HO" in df and "RB" in df:
        cols["CRACK_321"] = (
            (2 * df["RB"] * _GAL_PER_BBL + df["HO"] * _GAL_PER_BBL - 3 * df["CRUDE"]) / 3
        ).dropna()
    if "BRENT" in df:
        cols["BRENT_WTI"] = (df["BRENT"] - df["CRUDE"]).dropna()


def _extend_real_yield(cols: dict[str, pd.Series], real: str, nominal: str, be: str) -> str | None:
    """Carry the TIPS real yield to sessions FRED has not published yet:
    real_d ≈ real_L + (nominal_d − nominal_L) − (breakeven_d − breakeven_L),
    anchored on the last official print L. Same identity, same-day inputs
    (Yahoo nominal, FRED breakeven which prints a day earlier than DFII).
    Returns the last official date so the payload can flag estimates."""
    r, n, b = cols.get(real), cols.get(nominal), cols.get(be)
    if r is None or r.empty or n is None or b is None:
        return None
    last = r.index[-1]
    # Anchor on the latest date all three printed — Yahoo skips days (no ^TNX
    # bar on 2026-09-22), so FRED's last date is not always usable.
    common = r.index.intersection(n.index).intersection(b.index)
    if common.empty:
        return last.strftime("%Y-%m-%d")
    a = common[-1]
    newer = [d for d in n.index if d > last and d in b.index][:_REAL_EST_BARS]
    if newer:
        est = pd.Series([r[a] + (n[d] - n[a]) - (b[d] - b[a]) for d in newer], index=newer)
        cols[real] = pd.concat([r, est])
    return last.strftime("%Y-%m-%d")


#: Full 2-year history is re-pulled this often; in between only the last few
#: sessions are refreshed. The history of a daily panel does not change, and
#: re-downloading 22 tickers × 2 years every five minutes was a meaningful
#: share of the traffic that got the whole backend throttled on 2026-09-24.
_XA_HISTORY_TTL = 6 * 3600
_XA_TAIL_TTL = 280

# Last-good datasets live in `last_good.py` (shared, reported to the health
# board). Keys keep the `tail_` prefix so earlier `backend/cache/tail_*.pkl`
# copies stay valid.
_LG_LABEL = {
    "xa_panel": ("TAIL cross-asset panel", "Yahoo"),
    "spy_agg": ("TAIL SPY/AGG", "Yahoo"),
    "dcc_prices": ("TAIL DCC correlation", "Yahoo"),
    "fred_hist": ("TAIL OAS / TIPS / breakeven", "FRED"),
}


def _remember(key: str, value):
    return last_good.remember(f"tail_{key}", value)


def _recall(key: str):
    label, source = _LG_LABEL.get(key, (key, None))
    return last_good.recall(f"tail_{key}", label, source)


def _download_panel(period: str) -> pd.DataFrame | None:
    """One yf.download of the cross-asset tickers, as canonical columns.
    Columns Yahoo returned empty are dropped rather than kept as all-NaN, so a
    merge never overwrites good history with a failed ticker."""
    try:
        raw = _yf_download(list(_XA_YF.values()), period=period, auto_adjust=True, progress=False)
        if raw is None or raw.empty:
            return None
        close = raw["Close"]
        out = pd.DataFrame({k: close[t] for k, t in _XA_YF.items() if t in close.columns})
        if "SPY" in raw["Volume"].columns:
            out["SPY_VOL"] = raw["Volume"]["SPY"].where(lambda v: v > 0)
        for k in _XA_YIELDS:
            # Yahoo has quoted ^TNX both as 4.96 and as 49.6 over the years.
            if k in out and out[k].dropna().median() > 20:
                out[k] = out[k] / 10
        out.index = pd.DatetimeIndex(out.index).tz_localize(None).normalize()
        out = out.dropna(axis=1, how="all")
        return out if "SPY" in out.columns else None
    except Exception as exc:
        logger.warning(f"cross-asset fetch error ({period}): {exc}")
        return None


def _fetch_cross_asset() -> tuple[pd.DataFrame | None, float | None]:
    """(panel, stale_age_seconds). `stale_age` is None when the panel is fresh.

    History (2y) and tail (5d) are separate cache entries: the tail is
    refreshed often and laid over the history column by column, so one ticker
    Yahoo fails to return keeps its previous bars instead of vanishing.
    """
    hist = _xa_cache.get_or_set("history", lambda: _download_panel("2y"), ttl=_XA_HISTORY_TTL)
    if hist is None:
        prev, age = _recall("xa_panel")
        if prev is not None:
            logger.warning(f"cross-asset history failed — using last good ({age / 3600:.1f}h old)")
        return prev, age
    tail = _xa_cache.get_or_set("tail", lambda: _download_panel("5d"), ttl=_XA_TAIL_TTL)
    panel = hist if tail is None else tail.combine_first(hist).sort_index()
    _remember("xa_panel", panel)
    return panel, None


def _fetch_fred_history() -> dict[str, pd.Series]:
    """400 sessions of HY/IG OAS and the 10Y breakeven. The crisis router keeps
    only ~60 prints — too short for a trailing-year distribution of changes."""

    def compute() -> pd.DataFrame | None:
        from routers.global_yields import _fred_fetch

        out: dict[str, pd.Series] = {}
        for key, sid in _XA_FRED.items():
            try:
                obs = _fred_fetch(sid, limit=420)
                if obs:
                    out[key] = pd.Series(
                        [o["value"] for o in obs], index=pd.to_datetime([o["date"] for o in obs])
                    )
            except Exception as exc:
                # Type only: the exception text embeds the request URL, API key included.
                logger.warning(f"FRED {sid} failed: {type(exc).__name__}")
        # None, not {}: an empty dict is a cache HIT, and a one-minute DNS blip
        # would then blank credit and real yields for the full hour.
        return pd.DataFrame(out) if out else None

    fresh = _fred_cache.get_or_set("hist", compute)
    if fresh is None or fresh.empty:
        fresh = _recall("fred_hist")[0]
    else:
        _remember("fred_hist", fresh)
    if fresh is None:
        return {}
    return {k: fresh[k].dropna() for k in fresh.columns}


def _series_from_crisis(crisis: dict, key: str) -> pd.Series | None:
    rows = ((crisis.get("signals") or {}).get(key) or {}).get("series") or []
    pts = [(r["date"], r["value"]) for r in rows if r.get("value") is not None]
    if not pts:
        return None
    s = pd.Series([v for _, v in pts], index=pd.to_datetime([d for d, _ in pts]))
    return s.sort_index()


def _build_event_panel(vf: VolFrame, crisis: dict) -> tuple[pd.DataFrame | None, float | None]:
    xa, stale_age = _fetch_cross_asset()
    cols: dict[str, pd.Series] = {}
    if xa is not None:
        for k in xa.columns:
            cols[k] = xa[k].dropna()
    for k in _CBOE_BACKED:
        cboe = vf.get(k)
        if cboe is None or cboe.empty:
            continue
        cboe = cboe.copy()
        cboe.index = pd.DatetimeIndex(cboe.index).normalize()
        yahoo = cols.get(k)
        if yahoo is not None:
            newer = yahoo[yahoo.index > cboe.index[-1]].head(_YAHOO_TAIL_BARS)
            cboe = pd.concat([cboe, newer])
        cols[k] = cboe
    for k, s in _fetch_fred_history().items():
        cols[k] = s
    for k, ck in (("STL_FSI", "stl_fsi"), ("NFCI", "nfci")):
        s = _series_from_crisis(crisis, ck)
        if s is not None:
            cols[k] = s
    if not cols:
        return None, stale_age
    _energy_spreads(cols)
    estimated_from = {}
    for real, nominal, be in (("REAL5", "UST5Y", "BE5"), ("REAL10", "UST10Y", "BE10")):
        last = _extend_real_yield(cols, real, nominal, be)
        if last:
            estimated_from[real] = last
    panel = pd.DataFrame(cols).sort_index()
    panel.attrs["estimated_from"] = estimated_from
    return panel, stale_age


def _session_open(asof: str | None) -> bool:
    """True while `asof` is today's US session and it has not closed: the
    evaluation bar is intraday and every change on it is provisional."""
    if not asof:
        return False
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("America/New_York"))
    return asof == now.strftime("%Y-%m-%d") and (now.hour, now.minute) < (16, 15)


def _catalyst_dates() -> list[tuple[str, str]]:
    try:
        from event_calendar import calendar_payload

        cal = calendar_payload(datetime.now(timezone.utc).date())
    except Exception as exc:
        logger.warning(f"calendar for events failed: {exc}")
        return []
    evs = (cal.get("past") or []) + (cal.get("upcoming") or [])
    return [(e["date"], e["kind"]) for e in evs if e.get("impact") == "high" and e.get("date")]


def _market_events(vf: VolFrame, crisis: dict, ctx: dict) -> dict:
    try:
        panel, stale_age = _build_event_panel(vf, crisis)
        out = tail_events.run(panel, snapshot_ctx=ctx, catalysts=_catalyst_dates())
        # Serving yesterday's panel after a failed pull: say so, with its age.
        out["stale_hours"] = (None if stale_age is None or stale_age < last_good.STALE_REPORT_AFTER_S
                              else round(stale_age / 3600, 1))
        out["ok"] = out.get("asof") is not None
        return out
    except Exception as exc:
        logger.warning(f"event classifier failed: {exc}")
        return {"ok": False, "asof": None, "events": [], "log": [], "inputs": [],
                "inputs_missing": [], "error": str(exc)}


# ─── Assembly ─────────────────────────────────────────────────────────────────


def _cot_state() -> dict:
    """COT crowding from the stored CFTC snapshot. Stale (> 1 release behind) = unknown."""
    try:
        from routers import cot
        snap = cot.build_snapshot()
    except Exception as exc:
        return _state(None, reason=f"COT unavailable: {type(exc).__name__}")
    if not snap["contracts"]:
        return _state(None, reason="COT backfill not run yet")
    as_of = snap["as_of"]
    behind = (datetime.fromisoformat(cot.expected_as_of()) - datetime.fromisoformat(as_of)).days
    if behind > 7:
        return _state(None, reason=f"COT stale: as of {as_of}, expected {cot.expected_as_of()}")
    flags = snap["flags"]
    detail = "; ".join(f"{f['label']} {f['contract']} z{f['z']:+.1f} p{f['pct']:.0f}" for f in flags)
    return _state(bool(flags), value=len(flags),
                  detail=f"as of {as_of} · " + (detail or "no crowding flag"))


def _state(active: bool | None, *, value=None, detail=None, reason=None) -> dict:
    return {
        "state": "unknown" if active is None else ("on" if active else "off"),
        "active": bool(active) if active is not None else None,
        "value": value,
        "detail": detail,
        "reason": reason,
    }


def _dcc_states(v1: str, v3: str) -> dict[str, dict]:
    """Each level on its own: v3 (the HMM fit) can fail while v1 answers."""
    out = {}
    for sig, level in (("dcc_v1", v1), ("dcc_hmm", v3)):
        if level in _DCC_RANK:
            out[sig] = _state(_DCC_RANK[level] >= 2, value=level, detail=level)
        else:
            out[sig] = _state(None, reason="DCC asset download failed" if v1 == "UNKNOWN"
                              else "correlation model did not run")
    return out


def _vol_table(vf: VolFrame) -> list[dict]:
    """The raw board: every index with level, 1-day change, z and percentile."""
    spec = [
        ("VIX", "S&P 500 30d implied vol"),
        ("VIX9D", "S&P 500 9d implied vol"),
        ("VIX3M", "S&P 500 3-month implied vol"),
        ("VIX6M", "S&P 500 6-month implied vol"),
        ("VVIX", "Vol-of-vol (options on VIX)"),
        ("SKEW", "Tail pricing, 100–150 typical"),
        ("VXN", "Nasdaq-100 implied vol"),
        ("OVX", "Crude oil implied vol"),
        ("GVZ", "Gold implied vol"),
        ("MOVE", "Treasury implied vol (ICE BofA, 1m options on 2/5/10/30y)"),
    ]
    out = []
    for name, desc in spec:
        h = vf.health.get(name)
        out.append(
            {
                "name": name,
                "description": desc,
                "value": vf.value(name),
                "change_1d": vf.change_1d(name),
                "z63": vf.zscore(name, 63),
                "pctile_1y": vf.percentile(name, 252),
                "ok": bool(h and h.ok),
                "last_date": h.last_date if h else None,
                "source": h.source if h else None,
                "reason": h.reason if h else None,
            }
        )
    return out


def _compute() -> dict:
    vf = load_vol_indices()
    market = _fetch_market()

    vol_frame, vol_missing = _vol_signal_frame(vf)
    flow_frame, flow_missing = _flow_signal_frame(market)

    states: dict[str, dict] = {}

    # ── Series-derived signals: "now" is literally the last row of the frame
    #    used to draw the history, so the two can never disagree. ─────────────
    for frame, missing in ((vol_frame, vol_missing), (flow_frame, flow_missing)):
        for sig in frame.columns:
            states[sig] = _state(_last_bool(frame[sig]))
        for sig, why in missing.items():
            states[sig] = _state(None, reason=why)

    # Attach the readings behind the vol signals so the UI can show evidence.
    if "vix_level" in states:
        states["vix_level"]["value"] = vf.value("VIX")
        states["vix_level"]["detail"] = f"z63 {vf.zscore('VIX', 63)}"
    if "vix_momentum" in states and vf.get("VIX") is not None:
        chg = vf.get("VIX").pct_change(5).iloc[-1]
        states["vix_momentum"]["value"] = round(float(chg) * 100, 1) if pd.notna(chg) else None
        states["vix_momentum"]["detail"] = "5d %"
    for sig, name in (
        ("skew_elevated", "SKEW"),
        ("vvix_elevated", "VVIX"),
        ("ovx_spike", "OVX"),
        ("gvz_spike", "GVZ"),
        ("move_spike", "MOVE"),
    ):
        if sig in states:
            states[sig]["value"] = vf.value(name)
            states[sig]["detail"] = f"z63 {vf.zscore(name, 63)}"

    vix_v, v9_v, v3_v = vf.value("VIX"), vf.value("VIX9D"), vf.value("VIX3M")
    if "vix_term_inversion" in states and vix_v is not None:
        states["vix_term_inversion"]["detail"] = (
            f"9D {v9_v if v9_v is not None else '--'} / 30D {vix_v} / 3M {v3_v if v3_v is not None else '--'}"
        )
    if "vxn_vix_spread" in states:
        vxn_v = vf.value("VXN")
        if vxn_v is not None and vix_v is not None:
            states["vxn_vix_spread"]["value"] = round(vxn_v - vix_v, 2)
            states["vxn_vix_spread"]["detail"] = f"VXN {vxn_v} − VIX {vix_v}"
    if "vvix_vix_ratio" in states and vf.value("VVIX") is not None and vix_v:
        states["vvix_vix_ratio"]["value"] = round(vf.value("VVIX") / vix_v, 2)
        states["vvix_vix_ratio"]["detail"] = "VVIX ÷ VIX"

    rsi_now: float | None = None
    if market is not None and not market.empty:
        r = _wilder_rsi(market["spy"], 14).dropna()
        if not r.empty:
            rsi_now = round(float(r.iloc[-1]), 1)
    if "rsi_oversold" in states:
        states["rsi_oversold"]["value"] = rsi_now
        states["rsi_oversold"]["detail"] = "SPY 14d Wilder"

    if market is not None and not market.empty:
        vz = _rolling_z(market["spy_vol"], 63).dropna()
        if not vz.empty and states.get("volume_surge", {}).get("state") != "unknown":
            states["volume_surge"]["value"] = round(float(vz.iloc[-1]), 2)
            states["volume_surge"]["detail"] = "volume z63"
        daily = market["spy"].pct_change() - market["agg"].pct_change()
        rel20 = market["spy"].pct_change(20) - market["agg"].pct_change(20)
        if len(daily.dropna()) >= 252 and states.get("layer_a_bearish", {}).get("state") != "unknown":
            la = ((rel20 - daily.rolling(252).mean()) / daily.rolling(252).std().replace(0, np.nan)).dropna()
            if not la.empty:
                states["layer_a_bearish"]["value"] = round(float(la.iloc[-1]), 2)
                states["layer_a_bearish"]["detail"] = "SPY−AGG z252"

    # ── Credit / stress — from the crisis router ──────────────────────────────
    crisis, crisis_ok = _call_internal("crisis")
    c_sigs = crisis.get("signals", {}) if crisis_ok else {}
    for sig, key in (("hy_spread", "hy_spread"), ("stl_fsi", "stl_fsi"), ("nfci", "nfci")):
        if not crisis_ok:
            states[sig] = _state(None, reason="crisis router unavailable")
        elif key in c_sigs:
            entry = c_sigs[key]
            states[sig] = _state(
                bool(entry.get("triggered", False)),
                value=entry.get("value"),
                detail=entry.get("label") or entry.get("description"),
            )
        else:
            states[sig] = _state(None, reason=f"crisis router has no '{key}'")

    if crisis_ok and crisis.get("level") is not None:
        lvl = int(crisis["level"])
        states["crisis_composite"] = _state(lvl >= 2, value=lvl, detail=f"crisis level {lvl}/4")
    else:
        states["crisis_composite"] = _state(None, reason="crisis router unavailable")

    # ── Sentiment ─────────────────────────────────────────────────────────────
    fg, fg_ok = _call_internal("fear_greed")
    fg_value = fg.get("value") if fg_ok else None
    if fg_value is not None:
        states["fg_extreme_fear"] = _state(float(fg_value) < 25, value=round(float(fg_value), 1))
    else:
        states["fg_extreme_fear"] = _state(None, reason="fear & greed unavailable")

    # ── Regime ────────────────────────────────────────────────────────────────
    ticker_data, ticker_ok = _call_internal("ticker")
    regime_label, regime_score = None, None
    for item in ticker_data.get("items", []):
        if item.get("type") == "regime":
            regime_label = item.get("regime_label")
            regime_score = item.get("regime_score")
            break
    if regime_label is not None:
        states["sector_convergent"] = _state(
            regime_label == "CONVERGENT", value=regime_score, detail=f"regime {regime_label}"
        )
    else:
        states["sector_convergent"] = _state(
            None, reason="regime unavailable" if ticker_ok else "ticker router unavailable"
        )

    # ── Correlation (DCC) ─────────────────────────────────────────────────────
    dcc_v1, dcc_v3 = _dcc_levels()
    dcc_ok = dcc_v1 != "UNKNOWN"
    states.update(_dcc_states(dcc_v1, dcc_v3))

    # ── Positioning (CFTC COT, SQLite — no outbound call here) ───────────────
    states["cot_crowding"] = _cot_state()

    # ── Build signal payload ──────────────────────────────────────────────────
    signals_out = []
    for sig_id, meta in SIGNAL_META.items():
        st = states.get(sig_id) or _state(None, reason="not computed")
        bt = _BACKTEST.get(sig_id)
        signals_out.append(
            {
                "id": sig_id,
                "label": meta["label"],
                "dimension": meta["dimension"],
                "rule": meta["rule"],
                "why": meta["why"],
                "state": st["state"],
                "active": st["active"],
                "value": st["value"],
                "detail": st["detail"],
                "reason": st["reason"],
                "validated": bt is not None,
                "verdict": bt["verdict"] if bt else "UNVALIDATED",
                "counted": meta.get("counted", True),
                "stats": (
                    {
                        "prec_is": bt.get("prec_is"),
                        "rec_is": bt.get("rec_is"),
                        "fires_is": bt.get("fires_is"),
                        "fires_oos": bt.get("fires_oos"),
                        "prec_oos": bt.get("prec_oos"),
                        "prec_fwd": bt.get("prec_fwd"),
                        "edge_fwd_pp": bt.get("edge_fwd_pp"),
                        "note": bt.get("note"),
                    }
                    if bt
                    else None
                ),
            }
        )

    # ── Dimension scoring ─────────────────────────────────────────────────────
    dimensions_out = []
    for dim_id, dim in sorted(DIMENSIONS.items(), key=lambda kv: kv[1]["order"]):
        # `counted: False` signals are displayed in the card but are evidence
        # only — they never move a dimension's status (see cot_crowding).
        members = [s for s in signals_out if s["dimension"] == dim_id and s["counted"]]
        on = [s for s in members if s["state"] == "on"]
        unknown = [s for s in members if s["state"] == "unknown"]
        if len(on) >= 2:
            status = "ALERT"
        elif len(on) == 1:
            status = "WATCH"
        elif len(unknown) == len(members) and members:
            status = "UNKNOWN"
        else:
            status = "NORMAL"
        dimensions_out.append(
            {
                "id": dim_id,
                "label": dim["label"],
                "question": dim["question"],
                "status": status,
                "on_count": len(on),
                "total": len(members),
                "unknown_count": len(unknown),
                "degraded": bool(unknown),
                "active_signals": [s["id"] for s in on],
                "unknown_signals": [s["id"] for s in unknown],
            }
        )

    alert_dims = [d["id"] for d in dimensions_out if d["status"] == "ALERT"]
    watch_dims = [d["id"] for d in dimensions_out if d["status"] == "WATCH"]

    # Counting dimensions, not signals: three VIX signals firing together is one
    # observation about equity vol restated three ways, and v1's ≥3-signal gate
    # could trip on that alone.
    if len(alert_dims) >= 3:
        risk_level = "HIGH"
    elif len(alert_dims) >= 2:
        risk_level = "ELEVATED"
    elif alert_dims or len(watch_dims) >= 2:
        risk_level = "CAUTION"
    else:
        risk_level = "NORMAL"

    # ── Named market events — may raise the composite, never lower it ─────────
    # The dimension gate needs two signals in each of two dimensions, so one
    # channel breaking hard (a 4σ MOVE day with VIX asleep) could never leave
    # NORMAL. A SEVERE event sets a floor; the rule that set it is returned.
    vxn_spread_z = None
    vxn_s, vix_s = vf.get("VXN"), vf.get("VIX")
    if vxn_s is not None and vix_s is not None:
        zs = _rolling_z((vxn_s - vix_s).dropna(), 63).dropna()
        vxn_spread_z = round(float(zs.iloc[-1]), 2) if not zs.empty else None
    hy_thr = ((crisis.get("signals") or {}).get("hy_spread") or {}).get("threshold") if crisis_ok else None
    market_events = _market_events(vf, crisis if crisis_ok else {}, {
        "dcc_v1": dcc_v1 if dcc_ok else None,
        "dcc_v3": dcc_v3 if dcc_v3 in _DCC_RANK else None,
        "rsi": rsi_now,
        "fear_greed": float(fg_value) if fg_value is not None else None,
        "vxn_vix_spread_z": vxn_spread_z,
        "hy_threshold": hy_thr,
    })
    ev_objs = market_events.get("events") or []
    floor_level, floor_rule = tail_events.event_floor_from_dicts(ev_objs)
    risk_level_dimensions = risk_level
    risk_level = tail_events.max_level(risk_level, floor_level)
    risk_basis = {
        "dimensions": risk_level_dimensions,
        "events": floor_level,
        "events_rule": floor_rule,
        "final": risk_level,
        "driver": (
            "events" if risk_level != risk_level_dimensions
            else "dimensions" if risk_level != "NORMAL" else None
        ),
    }

    # ── History — same frames, 90 sessions (the export uses every row) ────────
    history = _history_rows(_combined_frame(vol_frame, flow_frame).tail(90))

    health = vf.health_payload()
    health["sources"] = {
        "cboe_vol_indices": health["ok"],
        "cross_asset_panel": bool(market_events.get("ok")),
        "crisis_router": crisis_ok,
        "fear_greed_router": fg_ok,
        "ticker_router": ticker_ok,
        "spy_agg_prices": market is not None and not market.empty,
        "dcc_assets": dcc_ok,
    }
    health["unknown_signals"] = [s["id"] for s in signals_out if s["state"] == "unknown"]
    health["degraded_count"] = len(health["unknown_signals"])

    return {
        "ok": True,
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "data_date": vf.reference_date or "N/A",
        "risk_level": risk_level,
        "risk_level_dimensions": risk_level_dimensions,
        "risk_basis": risk_basis,
        "events": ev_objs,
        "event_log": market_events.get("log") or [],
        "event_asof": market_events.get("asof"),
        "event_inputs": market_events.get("inputs") or [],
        "event_inputs_missing": market_events.get("inputs_missing") or [],
        "decomposition": market_events.get("decomposition") or {},
        "events_ok": bool(market_events.get("ok")),
        "events_stale_hours": market_events.get("stale_hours"),
        "event_partial": _session_open(market_events.get("asof")),
        "alert_dimensions": alert_dims,
        "watch_dimensions": watch_dims,
        "dimensions": dimensions_out,
        "signals": signals_out,
        "vol_table": _vol_table(vf),
        "vix_term": {
            "vix9d": vf.value("VIX9D"),
            "vix": vf.value("VIX"),
            "vix3m": vf.value("VIX3M"),
            "vix6m": vf.value("VIX6M"),
            "backwardation_front": (
                None if (v9_v is None or vix_v is None) else v9_v > vix_v
            ),
            "backwardation_back": (
                None if (vix_v is None or v3_v is None) else vix_v > v3_v
            ),
        },
        "fear_greed": round(float(fg_value), 1) if fg_value is not None else None,
        "spy_rsi": rsi_now,
        "sector_regime": regime_label,
        "sector_corr": regime_score,
        "crisis_level": crisis.get("level") if crisis_ok else None,
        "dcc_v1_signal": dcc_v1,
        "dcc_v3_signal": dcc_v3,
        "history": history,
        "data_health": health,
    }


# ─── Signal history — the 90D chart and the export read the same frame ───────


def _combined_frame(vol_frame: pd.DataFrame, flow_frame: pd.DataFrame) -> pd.DataFrame:
    """Every series-derived signal on one calendar (the vol calendar when there
    is one; flow-only dates are dropped, as the chart always did). A signal with
    no reading on a date is False here — the export marks those unknown."""
    parts = []
    if not vol_frame.empty:
        parts.append(vol_frame)
    if not flow_frame.empty:
        parts.append(flow_frame.reindex(vol_frame.index) if not vol_frame.empty else flow_frame)
    if not parts:
        return pd.DataFrame()
    combined = pd.concat(parts, axis=1).fillna(False).astype(bool)
    return combined[[c for c in combined.columns if c in _HISTORICAL_SIGNALS]]


def _dimension_counts(row: pd.Series) -> dict[str, int]:
    per_dim: dict[str, int] = {}
    for sig, on in row.items():
        dim = SIGNAL_META.get(sig, {}).get("dimension")
        if bool(on) and dim:
            per_dim[dim] = per_dim.get(dim, 0) + 1
    return per_dim


def _history_rows(combined: pd.DataFrame) -> list[dict]:
    rows = []
    for date, row in combined.iterrows():
        per_dim = _dimension_counts(row)
        rows.append(
            {
                "date": date.strftime("%Y-%m-%d"),
                "signals_on": int(sum(bool(v) for v in row.values)),
                "alert_dimensions": sum(1 for c in per_dim.values() if c >= 2),
            }
        )
    return rows


#: The reading each signal is decided on. Where it is missing on a date (before
#: the series starts, inside a rolling window's warm-up) the export says the
#: signal was unknown that day, not off.
SIGNAL_INPUT = {
    "vix_level": "VIX_z20",  # or VIX > 30 alone, which needs no window
    "vix_momentum": "VIX_chg5_pct",
    "vix_term_inversion": "VIX",
    "skew_elevated": "SKEW",
    "vvix_elevated": "VVIX",
    "vvix_vix_ratio": "VVIX_VIX_z63",
    "ovx_spike": "OVX_z63",
    "gvz_spike": "GVZ_z63",
    "move_spike": "MOVE_z63",
    "vxn_vix_spread": "VXN_VIX_z63",
    "rsi_oversold": "SPY_RSI14",
    "volume_surge": "SPY_volume_z63",
    "layer_a_bearish": "layer_a_z",
}

EVIDENCE_COLUMNS = {
    "VIX": "VIX close (CBOE)",
    "VIX_z20": "z of VIX vs its trailing 20 sessions — vix_level fires > 1.5 (or VIX > 30)",
    "VIX_chg5_pct": "VIX % change over 5 sessions — vix_momentum fires ≥ 20",
    "VIX9D": "VIX9D close — vix_term_inversion fires when VIX9D > VIX",
    "VIX3M": "VIX3M close — vix_term_inversion fires when VIX > VIX3M",
    "SKEW": "CBOE SKEW — skew_elevated fires > 145",
    "VVIX": "VVIX — vvix_elevated fires > 110",
    "VVIX_VIX_z63": "z of VVIX/VIX vs 63 sessions — vvix_vix_ratio fires > 1.5",
    "OVX": "OVX close", "OVX_z63": "z of OVX vs 63 sessions — ovx_spike fires > 1.5",
    "GVZ": "GVZ close", "GVZ_z63": "z of GVZ vs 63 sessions — gvz_spike fires > 1.5",
    "MOVE": "MOVE close", "MOVE_z63": "z of MOVE vs 63 sessions — move_spike fires > 1.5",
    "VXN": "VXN close", "VXN_VIX_z63": "z of VXN−VIX vs 63 sessions — vxn_vix_spread fires > 1.5",
    "SPY": "SPY close (adjusted)", "AGG": "AGG close (adjusted)", "SPY_volume": "SPY volume",
    "SPY_RSI14": "Wilder RSI(14) of SPY — rsi_oversold fires < 35",
    "SPY_volume_z63": "z of SPY volume vs 63 sessions — volume_surge fires > 2",
    "layer_a_z": "z of SPY−AGG 20d relative return vs 252 sessions — layer_a_bearish fires < −0.5",
}


def _evidence_frame(vf: VolFrame, market: pd.DataFrame | None) -> pd.DataFrame:
    """The readings behind each series signal, each on its own dates."""
    cols: dict[str, pd.Series] = {}
    vix = vf.get("VIX")
    if vix is not None:
        cols["VIX"] = vix
        cols["VIX_z20"] = _rolling_z(vix, 20)
        cols["VIX_chg5_pct"] = vix.pct_change(5) * 100
    for name in ("VIX9D", "VIX3M", "SKEW", "VVIX"):
        s = vf.get(name)
        if s is not None:
            cols[name] = s
    vvix = vf.get("VVIX")
    if vvix is not None and vix is not None:
        cols["VVIX_VIX_z63"] = _rolling_z((vvix / vix.replace(0, np.nan)).dropna(), 63)
    for name in ("OVX", "GVZ", "MOVE"):
        s = vf.get(name)
        if s is not None:
            cols[name] = s
            cols[f"{name}_z63"] = _rolling_z(s, 63)
    vxn = vf.get("VXN")
    if vxn is not None:
        cols["VXN"] = vxn
        if vix is not None:
            cols["VXN_VIX_z63"] = _rolling_z((vxn - vix).dropna(), 63)
    if market is not None and not market.empty:
        spy, agg, vol = market["spy"], market["agg"], market["spy_vol"]
        cols["SPY"], cols["AGG"], cols["SPY_volume"] = spy, agg, vol
        cols["SPY_RSI14"] = _wilder_rsi(spy, 14)
        if len(vol.dropna()) >= 63:
            cols["SPY_volume_z63"] = _rolling_z(vol, 63)
        rel20 = spy.pct_change(20) - agg.pct_change(20)
        daily = spy.pct_change() - agg.pct_change()
        if len(daily.dropna()) >= 252:
            cols["layer_a_z"] = (rel20 - daily.rolling(252).mean()) / daily.rolling(252).std().replace(0, np.nan)
    if not cols:
        return pd.DataFrame()
    index = pd.DatetimeIndex(sorted(set().union(*(s.index for s in cols.values()))))
    return pd.DataFrame({k: v.reindex(index) for k, v in cols.items()}, index=index)


def signal_history_table(
    vol_frame: pd.DataFrame, flow_frame: pd.DataFrame, evidence: pd.DataFrame
) -> pd.DataFrame:
    """Every date of the series signals: each signal 1 / 0 / blank (unknown),
    the chart's two counts, the per-dimension count, then the readings.

    The states are the live board's own frames, so the last row is what TAIL
    shows today and the last 90 rows are the 90D chart."""
    combined = _combined_frame(vol_frame, flow_frame)
    if combined.empty:
        return pd.DataFrame()
    idx = combined.index
    ev = evidence.reindex(idx) if not evidence.empty else pd.DataFrame(index=idx)
    out = pd.DataFrame(index=idx)
    for sig in _HISTORICAL_SIGNALS:
        if sig not in combined.columns:
            out[sig] = pd.Series(pd.NA, index=idx, dtype="Int64")
            continue
        state = combined[sig].astype("Int64")
        src = SIGNAL_INPUT.get(sig)
        if src in evidence.columns:
            # Same carry the vol frame applies across a missing bar.
            known = evidence[src].reindex(idx).ffill(limit=_CARRY_BARS).notna()
            if sig == "vix_level" and "VIX" in evidence.columns:
                known |= evidence["VIX"].reindex(idx).ffill(limit=_CARRY_BARS) > 30
            state = state.where(known, pd.NA)
        out[sig] = state
    rows = _history_rows(combined)
    out["signals_on"] = [r["signals_on"] for r in rows]
    out["alert_dimensions"] = [r["alert_dimensions"] for r in rows]
    dims = sorted({SIGNAL_META[s]["dimension"] for s in combined.columns if s in SIGNAL_META})
    counts = [_dimension_counts(row) for _, row in combined.iterrows()]
    for d in dims:
        out[f"{d}_on"] = [c.get(d, 0) for c in counts]
    for col in EVIDENCE_COLUMNS:
        if col in ev.columns:
            out[col] = ev[col].round(6)
    out.index = out.index.strftime("%Y-%m-%d")
    out.index.name = "date"
    return out


# ─── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/signals")
def get_signals():  # sync: blocking requests/yfinance — FastAPI runs it in a threadpool
    def build() -> dict:
        try:
            result = _compute()
        except Exception as exc:  # never hand the UI a bare {}
            logger.warning(f"compute failed: {exc}")
            return {
                "ok": False,
                "error": "signal computation failed",
                "detail": str(exc),
                "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "dimensions": [],
                "signals": [],
                "vol_table": [],
                "history": [],
                "events": [],
                "event_log": [],
                "data_health": {"ok": False, "degraded": ["all"], "indices": []},
            }
        # The board's only history for credit / DCC / regime / events / the
        # composite is what gets written down here (tail_snapshots).
        try:
            tail_snapshots.record(result)
        except Exception as exc:
            logger.warning(f"snapshot not recorded: {exc}")
        return result

    # Stale-while-revalidate: the compute takes 6 s warm and minutes while Yahoo
    # is slow, and the ribbon on every view asks for it. The payload carries
    # its own `ts`, so a copy kept across a restart says how old it is.
    return _cache.get_or_refresh(
        "signals", build, max_stale=12 * 3600, persist="tail_signals",
        valid=lambda d: bool(d.get("ok")),
    )


# ─── Macro context ────────────────────────────────────────────────────────────
# Shown BESIDE the six dimensions, never counted in the composite: nothing here
# has a backtest behind it, and a scheduled release is known in advance rather
# than evidence of stress. What it does change is how a lit vol signal reads —
# VIX bid into an FOMC decision is the market pricing an event, not a crack.

# Signals whose firing is routinely explained by a scheduled event.
EVENT_SENSITIVE_SIGNALS = ("vix_level", "vix_momentum", "vix_term_inversion")


def assess_regime(indicators: dict) -> dict:
    """Four-way read of the US macro backdrop from the latest prints.

    Thresholds carried over unchanged from the retired MACRO dashboard so the
    labels users already learned keep their meaning.
    """
    def v(key: str):
        ind = indicators.get(key) or {}
        return ind.get("value")

    gdp, cpi, unem, rate = v("gdp"), v("cpi"), v("unemployment"), v("fed_rate")

    def pick(val, rules, default):
        if val is None:
            return {"state": None, "tone": "unknown"}
        for test, state, tone in rules:
            if test(val):
                return {"state": state, "tone": tone}
        return {"state": default[0], "tone": default[1]}

    return {
        "growth": pick(gdp, [(lambda x: x >= 2, "EXPANDING", "good"),
                             (lambda x: x >= 0, "SLOWING", "watch")], ("CONTRACTING", "bad")),
        "inflation": pick(cpi, [(lambda x: x > 3.0, "ELEVATED", "bad"),
                                (lambda x: x > 2.0, "ABOVE TARGET", "watch")], ("AT/BELOW TARGET", "good")),
        "labor": pick(unem, [(lambda x: x < 4.0, "TIGHT", "watch"),
                             (lambda x: x < 5.5, "BALANCED", "good")], ("SLACK", "bad")),
        "policy": pick(rate, [(lambda x: x > 4.0, "RESTRICTIVE", "bad"),
                              (lambda x: x > 2.5, "NEUTRAL", "watch")], ("ACCOMMODATIVE", "good")),
    }


# ── MACRO READ ────────────────────────────────────────────────────────────────
# Three axes, each from one number and its direction, each with the rule printed
# next to it. Deliberately NOT a model: there is no backtest behind any of this,
# so it says what the data IS, never what the market will do. The axes are read
# separately on purpose — "inflation sticky AND growth expanding" is a different
# world from "inflation sticky AND growth contracting", and a single blended
# score would hide exactly that difference.

#: The Fed's target is 2% on core PCE. Everything below measures distance from it.
INFLATION_TARGET = 2.0

#: Change over three months that counts as a direction rather than noise (pp).
INFLATION_TREND_PP = 0.15


def _trend_3m(series: list[dict] | None, current: float | None) -> float | None:
    """Change over ~3 prints. `series` is newest-first from /api/macro."""
    if current is None or not series or len(series) < 4:
        return None
    old = series[3].get("value")
    return None if old is None else round(current - float(old), 3)


def _read_inflation(ind: dict) -> dict:
    """Core PCE against the target, with headline and core CPI as cross-checks.

    Core PCE is the measure the Fed's own forecasts are written in; core CPI
    stands in only when PCE has not printed yet, and the payload says which one
    was used so the reader is never guessing.
    """
    core_pce = ind.get("pce_core") or {}
    core_cpi = ind.get("cpi_core") or {}
    used, src = core_pce, "core PCE"
    if used.get("value") is None:
        used, src = core_cpi, "core CPI"
    v = used.get("value")
    if v is None:
        return {
            "id": "inflation", "label": "INFLATION", "state": None, "tone": "unknown",
            "value": None, "unit": "%", "detail": "no print", "source": None,
            "rule": f"core PCE YoY vs {INFLATION_TARGET}% target, direction over 3 months",
        }
    gap = round(v - INFLATION_TARGET, 2)
    d3 = _trend_3m(used.get("series"), v)
    if d3 is not None and d3 <= -INFLATION_TREND_PP:
        state, tone = "DISINFLATION", ("good" if gap <= 0.4 else "watch")
    elif d3 is not None and d3 >= INFLATION_TREND_PP:
        state, tone = "REFLATION", "bad"
    elif gap > 0.4:
        state, tone = "STICKY", ("bad" if gap > 1.0 else "watch")
    else:
        state, tone = "AT TARGET", "good"
    bits = [f"{src} {v:.2f}%", f"{gap:+.2f}pp vs target"]
    if d3 is not None:
        bits.append(f"3m {d3:+.2f}pp")
    return {
        "id": "inflation", "label": "INFLATION", "state": state, "tone": tone,
        "value": v, "unit": "%", "gap_vs_target": gap, "trend_3m": d3,
        "source": src, "detail": " · ".join(bits),
        "cross_check": {
            "cpi": (ind.get("cpi") or {}).get("value"),
            "cpi_core": core_cpi.get("value"),
            "pce": (ind.get("pce") or {}).get("value"),
            "pce_core": core_pce.get("value"),
        },
        "rule": f"core PCE YoY vs {INFLATION_TARGET}% target; a 3m move of "
                f"±{INFLATION_TREND_PP}pp sets the direction",
    }


def _read_growth(ind: dict, parts: dict | None) -> dict:
    """The ISM proxy: regional Fed surveys, 0 = neutral, in units of their own sd."""
    from routers.macro import ISM_PROXY_STALL_BAND

    ism = ind.get("ism_proxy") or {}
    v = ism.get("value")
    if v is None:
        return {
            "id": "growth", "label": "GROWTH (ISM PROXY)", "state": None, "tone": "unknown",
            "value": None, "unit": "sd", "detail": "no print", "proxy": True,
            "rule": "regional Fed manufacturing composite, 0 = neutral",
        }
    d3 = _trend_3m(ism.get("series"), v)
    if v > ISM_PROXY_STALL_BAND:
        state, tone = "EXPANDING", "good"
    elif v < -ISM_PROXY_STALL_BAND:
        state, tone = "CONTRACTING", "bad"
    else:
        state, tone = "STALLING", "watch"
    bits = [f"{v:+.2f} sd", "0 = neutral"]
    if d3 is not None:
        bits.append(f"3m {d3:+.2f}")
    if parts and parts.get("parts"):
        bits.append(" ".join(f"{k[:3].upper()} {val:+.0f}" for k, val in parts["parts"].items()))
    return {
        "id": "growth", "label": "GROWTH (ISM PROXY)", "state": state, "tone": tone,
        "value": v, "unit": "sd", "trend_3m": d3, "proxy": True,
        "components": parts, "detail": " · ".join(bits),
        "rule": f"Philly + Empire + Dallas diffusion, each divided by its own 10y sd, "
                f"then averaged; |x| < {ISM_PROXY_STALL_BAND} = stalling. A PROXY for "
                f"the ISM, not the ISM — FRED dropped those series in 2022",
    }


#: MOVE levels. The bands are the ones traders quote, not fitted ones: sub-80 is
#: the post-2010 calm regime, 110+ is where dealers widen, 140+ is 2022/2023
#: territory. The z-score catches a fast move that has not yet reached a level.
MOVE_ELEVATED, MOVE_STRESSED = 110.0, 140.0


def _read_rates_vol(vf: VolFrame) -> dict:
    """MOVE — implied vol on Treasuries, the channel policy risk travels through."""
    v = vf.value("MOVE")
    h = vf.health.get("MOVE")
    if v is None:
        return {
            "id": "rates_vol", "label": "RATES VOL (MOVE)", "state": None, "tone": "unknown",
            "value": None, "unit": "", "detail": (h.reason if h else "no data") or "no data",
            "rule": f"MOVE level ({MOVE_ELEVATED}/{MOVE_STRESSED}) or 63d z > 1.5",
        }
    z = vf.zscore("MOVE", 63)
    pct = vf.percentile("MOVE", 252)
    if v >= MOVE_STRESSED or (z is not None and z > 1.5):
        state, tone = "STRESSED", "bad"
    elif v >= MOVE_ELEVATED or (z is not None and z > 0.5):
        state, tone = "ELEVATED", "watch"
    else:
        state, tone = "CALM", "good"
    bits = [f"{v:.1f}"]
    if z is not None:
        bits.append(f"z {z:+.2f}")
    if pct is not None:
        bits.append(f"{pct:.0f}th pct 1y")
    return {
        "id": "rates_vol", "label": "RATES VOL (MOVE)", "state": state, "tone": tone,
        "value": round(v, 2), "unit": "", "z63": z, "pctile_1y": pct,
        "detail": " · ".join(bits),
        "rule": f"level >= {MOVE_STRESSED} or 63d z > 1.5 = stressed; "
                f">= {MOVE_ELEVATED} or z > 0.5 = elevated",
    }


def _macro_read(indicators: dict | None, parts: dict | None, oil: dict | None = None) -> dict:
    """The four axes plus a one-line summary. Never counted in the composite."""
    ind = indicators or {}
    try:
        vf = load_vol_indices(("VIX", "MOVE"))
    except Exception as exc:
        logger.warning(f"MOVE load failed: {exc}")
        vf = VolFrame()
    from oil_inventory import read_energy

    inflation = _read_inflation(ind)
    # Energy sits next to inflation: it is read against the state of that axis.
    axes = [inflation, read_energy(oil, inflation.get("state")),
            _read_growth(ind, parts), _read_rates_vol(vf)]
    known = [a for a in axes if a["state"]]
    return {
        "counted_in_composite": False,
        "validated": False,
        "axes": axes,
        "summary": " · ".join(f"{a['label'].split(' (')[0]} {a['state']}" for a in known) or None,
        "note": "อ่านสภาพแวดล้อม ไม่ใช่การทำนาย — ไม่มี backtest รองรับ",
    }


def _macro_context() -> dict:
    from event_calendar import calendar_payload
    from routers.macro import get_macro

    today = datetime.now(timezone.utc).date()
    out: dict = {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "counted_in_composite": False,
        "event_sensitive_signals": list(EVENT_SENSITIVE_SIGNALS),
    }
    try:
        out["calendar"] = calendar_payload(today)
    except Exception as exc:
        logger.warning(f"calendar failed: {exc}")
        out["calendar"] = None

    try:
        from oil_inventory import oil_payload

        out["oil"] = oil_payload()
    except Exception as exc:
        logger.warning(f"oil balance failed: {type(exc).__name__}")
        out["oil"] = None

    try:
        macro = get_macro()
        ind = macro.get("indicators") or {}
        forecasts = _forecasts(today)
        out["indicators"] = {
            k: ({"value": i.get("value"), "prev": i.get("prev"), "date": i.get("date"),
                 "released": i.get("released"), "new": bool(i.get("new")),
                 "pending": bool(i.get("pending")), "forecast": forecasts.get(k)} if i else None)
            for k, i in ind.items()
        }
        yc = macro.get("yield_curve") or {}
        out["yield_curve"] = {
            k: yc.get(k) for k in ("3m", "2y", "5y", "10y", "30y", "spread_10y_2y", "spread_10y_3m")
        }
        s2, s3m = yc.get("spread_10y_2y"), yc.get("spread_10y_3m")
        out["yield_curve"]["inverted_10y_2y"] = None if s2 is None else s2 < 0
        out["yield_curve"]["inverted_10y_3m"] = None if s3m is None else s3m < 0
        fed = macro.get("fed") or {}
        out["fed"] = {"rate": fed.get("current_rate"), "stance": fed.get("stance")}
        out["regime"] = assess_regime(ind)
        out["ism_proxy_components"] = macro.get("ism_proxy_components")
        # Built from the FULL macro indicators, not the trimmed copy above: the
        # trend legs need each series' last few prints, which the payload drops.
        out["macro_read"] = _macro_read(ind, out["ism_proxy_components"], out["oil"])
        out["macro_ok"] = True
    except Exception as exc:
        logger.warning(f"macro context failed: {exc}")
        # The macro side is what failed; MOVE comes from the vol feed and can
        # still be read, so the rates-vol axis survives a FRED outage.
        out.update(indicators=None, yield_curve=None, fed=None, regime=None,
                   ism_proxy_components=None, macro_ok=False)
        out["macro_read"] = _macro_read(None, None, out["oil"])
    return out


def _forecasts(today) -> dict[str, dict]:
    """{indicator: {"next", "last"}} — the estimates CAL shows (fred_release_dates),
    under the names the prints table uses. Answered from what is held."""
    import fred_release_dates
    from routers.macro import _INDICATOR_CFG

    try:
        board = fred_release_dates.forecast_board(today)
    except Exception as exc:
        logger.warning(f"macro forecasts failed: {exc}")
        return {}
    return {k: board[c["fred_id"]] for k, c in _INDICATOR_CFG.items() if c["fred_id"] in board}


@router.get("/macro-context")
def get_macro_context():  # sync: FRED + macro disk cache
    # A complete answer is kept 10 min; a degraded one (FRED timeout, macro
    # series missing) only 60 s, so a transient miss does not stick.
    hit = _cache.get("macro-context", ttl=600)
    if hit is not None and _context_complete(hit):
        return hit
    hit = _cache.get("macro-context", ttl=60)
    if hit is not None:
        return hit
    out = _macro_context()
    _cache.set("macro-context", out)
    return out


def _context_complete(ctx: dict) -> bool:
    cal = ctx.get("calendar") or {}
    return bool(ctx.get("macro_ok")) and bool(cal.get("releases_ok"))


@router.get("/oil")
def get_oil():  # sync: one EIA call per 6h, FRED prices per hour — otherwise memory
    """US petroleum balance (EIA weekly) + the energy read. Context only."""
    from oil_inventory import oil_payload, read_energy

    oil = oil_payload()
    if oil is None:
        return {"oil": None, "energy": read_energy(None)}
    ctx = _cache.get("macro-context", ttl=600) or {}
    axes = (ctx.get("macro_read") or {}).get("axes") or []
    energy = next((a for a in axes if a.get("id") == "energy"), None) or read_energy(oil)
    return {"oil": oil, "energy": energy}


def _check_date(name: str, value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise HTTPException(422, f"{name} must be YYYY-MM-DD, got {value!r}") from None


def _csv_response(text: str, stem: str) -> Response:
    day = datetime.now(timezone.utc).date().isoformat()
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{stem}-{day}.csv"'},
    )


_HISTORY_NOTES = [
    "Rebuilt from daily series with today's rules and today's copy of the data — "
    "the same frames the live board and the 90D chart read; the last row is today's board.",
    "1 = on, 0 = off, blank = unknown (the reading did not exist yet that day: "
    "series not started, or a rolling window still filling).",
    "signals_on / alert_dimensions = the 90D chart's two numbers (unknown counts as off there). "
    "<dimension>_on = signals on in that dimension; a dimension is ALERT at 2.",
    "Vol series: CBOE daily files, 5 years. SPY/AGG (rsi_oversold, volume_surge, layer_a_bearish): Yahoo, 2 years.",
    "Credit, DCC, regime, Fear & Greed, market events and the composite risk level cannot be rebuilt — "
    "they are in /api/tail-risk/snapshots from the day recording started.",
]


@router.get("/history")
def get_signal_history(
    format: str = Query("csv", pattern="^(csv|json)$"),
    start: str | None = Query(None, description="YYYY-MM-DD, inclusive"),
    end: str | None = Query(None, description="YYYY-MM-DD, inclusive"),
):
    """Every date of the 13 series-derived signals, for analysis outside the app."""
    start_d, end_d = _check_date("start", start), _check_date("end", end)
    vf = load_vol_indices()
    market = _fetch_market()
    vol_frame, _ = _vol_signal_frame(vf)
    flow_frame, _ = _flow_signal_frame(market)
    table = signal_history_table(vol_frame, flow_frame, _evidence_frame(vf, market))
    if not table.empty:
        if start_d:
            table = table[table.index >= start_d]
        if end_d:
            table = table[table.index <= end_d]
    if format == "csv":
        return _csv_response(table.to_csv(lineterminator="\n"), "tail-signal-history")
    records = [
        {"date": d, **{k: (None if pd.isna(v) else (int(v) if k in _HISTORICAL_SIGNALS else v))
                       for k, v in row.items()}}
        for d, row in table.iterrows()
    ]
    return {
        "rows": records,
        "count": len(records),
        "first": records[0]["date"] if records else None,
        "last": records[-1]["date"] if records else None,
        "signals": {s: {"label": SIGNAL_META[s]["label"], "dimension": SIGNAL_META[s]["dimension"],
                        "rule": SIGNAL_META[s]["rule"], "input": SIGNAL_INPUT.get(s)}
                    for s in _HISTORICAL_SIGNALS},
        "evidence": EVIDENCE_COLUMNS,
        "notes": _HISTORY_NOTES,
    }


@router.get("/snapshots/summary")
def get_snapshot_summary():
    """How much of the board has been recorded — answered from SQLite only."""
    return tail_snapshots.summary()


@router.get("/snapshots")
def get_snapshots(
    format: str = Query("csv", pattern="^(csv|json)$"),
    start: str | None = Query(None, description="YYYY-MM-DD, inclusive"),
    end: str | None = Query(None, description="YYYY-MM-DD, inclusive"),
):
    """The board as recorded, one row per market date (`tail_signal_snapshots`)."""
    rows = tail_snapshots.list_rows(_check_date("start", start), _check_date("end", end))
    if format == "csv":
        return _csv_response(tail_snapshots.to_csv(rows, list(SIGNAL_META)), "tail-board-snapshots")
    return {"rows": rows, "count": len(rows), **tail_snapshots.summary()}


@router.get("/vix-term")
def get_vix_term():
    """Term structure only. Reads the same loader as /signals, so the two can no
    longer report different VIX9D values for the same day (they did in v1 —
    different yfinance windows landed in different caches)."""
    vf = load_vol_indices(("VIX", "VIX9D", "VIX3M", "VIX6M"))
    v9, v, v3, v6 = (vf.value(n) for n in ("VIX9D", "VIX", "VIX3M", "VIX6M"))
    return {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "data_date": vf.reference_date,
        "vix9d": v9,
        "vix": v,
        "vix3m": v3,
        "vix6m": v6,
        "backwardation_front": None if (v9 is None or v is None) else v9 > v,
        "backwardation_back": None if (v is None or v3 is None) else v > v3,
        "health": vf.health_payload(),
    }
