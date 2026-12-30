"""The portfolio risk line — how much risk the book carried on each past day.

PORT → RISK. The VaR / Monte Carlo panels measure the basket held
TODAY; nothing showed what risk was taken on the days behind the equity curve,
or whether it rose after a run of gains (house money) or after a fall from the
peak (break-even). This module answers that from what each day knew:

  holdings   every stock lot held at that day's close (entry ≤ day < exit, in
             the units of the stored closes), plus every option as its delta in
             shares of the underlying — Black–Scholes on the underlying's close
             with the position's last known IV (stored mark, else the fill's,
             else the next mark, else 60% and the day is flagged). The newest
             day takes the delta POSITIONS shows (`live_delta`, CRR American):
             "now" must read the same on both pages
  σ          ex-ante: today's weights × the last 60 days of returns (THB, FX
             included), annualised — no day after t is used for day t
  σ_hold     yesterday's quantities at today's prices, the same returns:
             σ − σ_hold is what that day's trades did to the risk
  beta       beta-adjusted exposure, × NAV: what the book does when SPY moves 1%.
             Today's weights × the last 60 days of returns (THB), regressed on
             SPY's return (its own USD) of the same day and of the day before —
             Bangkok closes before New York opens, so it answers a day later.
             An estimate: `beta_se` is its standard error, shown as a band. It
             sees only what moves with SPY, never one company's own news
  CVaR       mean of the worst 5% of the last 250 days' portfolio returns. An
             option is not its delta here: every lot is priced again in every
             scenario (share, currency, one day less to run), so a bought
             option cannot lose more than it is worth and a sold one loses
             more as the move grows. Twice — its IV held, and its IV moved by
             the ratio the VIX moved that day — and the worse one is shown:
             held flatters a sold option, moved flatters a bought one. The VIX
             stands in for the IV of a single stock, whose own history nobody
             stores; dividends inside the option's life are left out
  lots       the newest day's CVaR lot by lot: `cvar` = the lot by itself (its
             own worst days, the worse IV case), `part` = what it loses on the
             book's worst days. Only the parts add up to the book's CVaR; a lot
             that pays on those days has a part below 0
  cushion    gain since the first day, net of deposits / withdrawals; CVaR ÷
             that gain = how much of it one bad day takes back
  behaviour  each day sorted into NORMAL / AFTER GAIN (20-day return in the top
             fifth) / DRAWDOWN (≥ 10% below the TWR peak), and the risk the next
             10 days' trades added, averaged per state

A description of the book's own past, not a test and never a signal: the days
overlap, so the counts are not independent observations.

Rust `bt_native.riskline` computes; the numpy twins below give the same numbers
(tests/test_risk_line_native.py); `option_cvar`, `lot_cvar` and `market_beta` are
Rust only and held by fixed answers. Python here only reads SQLite and lays the
inputs out as arrays — the FastAPI / SQLite exception of the Rust-first rule.
"""
from __future__ import annotations

import logging
import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from typing import Optional

import numpy as np

import option_contract
import risk_free
from native_ext import NativeUnavailable, load_logged, require

logger = logging.getLogger(__name__)

# Bumped together with KERNEL_VERSION in native/bt_native/src/riskline.rs.
RISKLINE_KERNEL_VERSION = 4
_native, NATIVE_STATUS = load_logged("riskline", RISKLINE_KERNEL_VERSION)

VOL_WINDOW = 60       # trading days of returns behind σ
TAIL_WINDOW = 250     # trading days of returns behind CVaR
MIN_OBS = 20          # fewer returns than this → no σ / CVaR that day
ALPHA = 0.95
LOOKBACK = 20         # trailing return that sorts a day into AFTER GAIN
AHEAD = 10            # days of trades counted after a day
GAIN_QUANTILE = 0.8
DD_CUT = -0.10
DEFAULT_IV = 0.6      # an option with no IV known anywhere
MIN_IV = 0.05         # a stored IV below this is a bad quote (pre-open marks)
HISTORY_DAYS = 400    # calendar days of closes before the first NAV day
BENCH = "SPY"
VOL_INDEX = "^VIX"    # what moves an option's IV in a scenario
TREE_STEPS = 100      # of the CRR tree an American put is priced on
STATE_NAMES = ("NORMAL", "AFTER_GAIN", "DRAWDOWN")


def engine() -> str:
    return "rust" if _native is not None else "numpy"


# ── the kernel, or its twin ──────────────────────────────────────────────────

def series(qty, px, fx, nav, *, vol_window=VOL_WINDOW, tail_window=TAIL_WINDOW,
           min_obs=MIN_OBS, alpha=ALPHA, force_twin=False) -> dict:
    """{gross, net, top1, top5, eff_n, sigma, sigma_hold, cvar}: arrays per day."""
    q, p, f = (np.ascontiguousarray(a, dtype=np.float64) for a in (qty, px, fx))
    n = np.ascontiguousarray(nav, dtype=np.float64)
    if _native is not None and not force_twin:
        out = _native.series(q, p, f, n, vol_window, tail_window, min_obs, alpha)
    else:
        out = _series_numpy(q, p, f, n, vol_window, tail_window, min_obs, alpha)
    keys = ("gross", "net", "top1", "top5", "eff_n", "sigma", "sigma_hold", "cvar")
    return dict(zip(keys, out))


@dataclass
class OptionDays:
    """One entry per option lot and day held; `day` and `col` index the matrices."""
    day: list[int] = field(default_factory=list)
    col: list[int] = field(default_factory=list)
    strike: list[float] = field(default_factory=list)
    t_years: list[float] = field(default_factory=list)
    iv: list[float] = field(default_factory=list)
    call: list[bool] = field(default_factory=list)
    american: list[bool] = field(default_factory=list)
    shares: list[float] = field(default_factory=list)
    pid: list[str] = field(default_factory=list)     # the trade that opened the lot

    def on(self, day: int) -> "OptionDays":
        """The lots held on one day."""
        keep = [n for n, d in enumerate(self.day) if d == day]
        return OptionDays(**{f.name: [getattr(self, f.name)[n] for n in keep] for f in fields(self)})


def option_cvar(qty_stock, px, fx, nav, vol_ratio, lots: OptionDays, *, rate: float,
                tail_window=TAIL_WINDOW, min_obs=MIN_OBS, alpha=ALPHA,
                steps=TREE_STEPS) -> tuple[np.ndarray, np.ndarray]:
    """CVaR of the days that held options, each lot priced again in each scenario:
    (IV held, IV moved with `vol_ratio`); NaN on the other days. Rust only
    (raises NativeUnavailable without a current build)."""
    return require("riskline", RISKLINE_KERNEL_VERSION).option_cvar(
        *_option_args(qty_stock, px, fx, nav, vol_ratio, lots), tail_window, min_obs, alpha, rate, steps)


def lot_cvar(qty_stock, px, fx, nav, vol_ratio, lots: OptionDays, *, rate: float,
             tail_window=TAIL_WINDOW, min_obs=MIN_OBS, alpha=ALPHA,
             steps=TREE_STEPS) -> tuple[np.ndarray, np.ndarray]:
    """(alone, part) of each lot of ONE day (`lots.on(day)`), fractions of NAV:
    its own CVaR, and its mean loss on the book's worst days. Rust only (raises
    NativeUnavailable without a current build)."""
    return require("riskline", RISKLINE_KERNEL_VERSION).lot_cvar(
        *_option_args(qty_stock, px, fx, nav, vol_ratio, lots), tail_window, min_obs, alpha, rate, steps)


def _option_args(qty_stock, px, fx, nav, vol_ratio, lots: OptionDays) -> tuple:
    f8 = [np.ascontiguousarray(a, dtype=np.float64) for a in (qty_stock, px, fx, nav, vol_ratio)]
    num = {k: np.asarray(getattr(lots, k), dtype=np.float64) for k in ("strike", "t_years", "iv", "shares")}
    return (*f8, np.asarray(lots.day, dtype=np.int64), np.asarray(lots.col, dtype=np.int64),
            num["strike"], num["t_years"], num["iv"], np.asarray(lots.call, dtype=bool),
            np.asarray(lots.american, dtype=bool), num["shares"])


def market_beta(qty, px, fx, nav, bench, *, window=VOL_WINDOW,
                min_obs=MIN_OBS) -> tuple[np.ndarray, np.ndarray]:
    """(beta-adjusted exposure as a multiple of NAV, its standard error) per day.
    Rust only (raises NativeUnavailable without a current build)."""
    a = [np.ascontiguousarray(x, dtype=np.float64) for x in (qty, px, fx, nav, bench)]
    return require("riskline", RISKLINE_KERNEL_VERSION).market_beta(*a, window, min_obs)


def asset_vol(px, fx, *, window=VOL_WINDOW, min_obs=MIN_OBS, force_twin=False) -> np.ndarray:
    p = np.ascontiguousarray(px, dtype=np.float64)
    f = np.ascontiguousarray(fx, dtype=np.float64)
    if _native is not None and not force_twin:
        return _native.asset_vol(p, f, window, min_obs)
    return _asset_vol_numpy(p, f, window, min_obs)


def bs_delta(spot, strike, t_years, iv, is_call, *, rate=risk_free.FALLBACK_USD_CONTINUOUS, force_twin=False) -> np.ndarray:
    a = [np.ascontiguousarray(x, dtype=np.float64) for x in (spot, strike, t_years, iv)]
    c = np.ascontiguousarray(is_call, dtype=bool)
    if _native is not None and not force_twin:
        return _native.bs_delta(*a, c, rate)
    return _bs_delta_numpy(*a, c, rate)


def cushion(nav, flow, cvar, *, force_twin=False) -> dict:
    a = [np.ascontiguousarray(x, dtype=np.float64) for x in (nav, flow, cvar)]
    out = _native.cushion(*a) if _native is not None and not force_twin else _cushion_numpy(*a)
    return dict(zip(("gain", "cvar_money", "cvar_of_gain"), out))


def behaviour(ret, sigma, sigma_hold, *, lookback=LOOKBACK, ahead=AHEAD,
              gain_quantile=GAIN_QUANTILE, dd_cut=DD_CUT, force_twin=False) -> dict:
    a = [np.ascontiguousarray(x, dtype=np.float64) for x in (ret, sigma, sigma_hold)]
    if _native is not None and not force_twin:
        arrays, state, summary, gain_cut, med = _native.behaviour(*a, lookback, ahead, gain_quantile, dd_cut)
    else:
        arrays, state, summary, gain_cut, med = _behaviour_numpy(*a, lookback, ahead, gain_quantile, dd_cut)
    r_back, dd, added, ratio = arrays
    return {"r_back": r_back, "drawdown": dd, "added": added, "ratio_ahead": ratio,
            "state": state, "summary": np.asarray(summary).reshape(3, 4),
            "gain_cut": gain_cut, "sigma_median": med}


# ── numpy twins (same loops, same order) ─────────────────────────────────────

def _returns_numpy(px, fx):
    v = px * fx
    r = np.full(v.shape, np.nan)
    a, b = v[:-1], v[1:]
    ok = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        r[1:] = np.where(ok, b / a - 1.0, np.nan)
    return r


def _scenarios(r0, w, lo, hi):
    """Portfolio return of each scenario day lo..hi, terms added in column order."""
    p = np.zeros(hi + 1 - lo)
    for i in range(len(w)):
        if w[i] != 0.0:
            p = p + w[i] * r0[lo:hi + 1, i]
    return p


def _sigma_twin(p):
    n = len(p)
    s = 0.0
    for x in p:
        s += x
    mean = s / n
    ss = 0.0
    for x in p:
        d = x - mean
        ss += d * d
    return math.sqrt(ss / (n - 1)) * math.sqrt(252.0)


def _cvar_twin(p, alpha):
    losses = sorted((-x for x in p), reverse=True)
    k = max(1, math.ceil((1.0 - alpha) * len(losses) - 1e-9))
    s = 0.0
    for x in losses[:k]:
        s += x
    return s / k


def _series_numpy(qty, px, fx, nav, vol_window, tail_window, min_obs, alpha):
    days, cols = qty.shape
    r = _returns_numpy(px, fx)
    r0 = np.where(np.isfinite(r), r, 0.0)
    out = [np.full(days, np.nan) for _ in range(8)]
    gross_a, net_a, top1_a, top5_a, eff_a, sig_a, sigh_a, cvar_a = out
    v_all = px * fx
    need = max(min_obs, 2)
    for t in range(days):
        v = nav[t]
        if not (math.isfinite(v) and v > 0):
            continue
        p = v_all[t]
        fin = np.isfinite(p)
        e = np.where(fin, qty[t] * np.where(fin, p, 0.0), 0.0)
        w = e / v
        wh = np.where(fin, qty[t - 1] * np.where(fin, p, 0.0) / v, 0.0) if t > 0 else np.zeros(cols)
        gross = net = sq = 0.0
        for i in range(cols):
            gross += abs(e[i])
            net += e[i]
            sq += e[i] * e[i]
        ab = sorted((abs(x) for x in e), reverse=True)
        top5 = 0.0
        for x in ab[:5]:
            top5 += x
        gross_a[t], net_a[t] = gross / v, net / v
        top1_a[t] = (ab[0] if ab else 0.0) / v
        top5_a[t] = top5 / v
        eff_a[t] = gross * gross / sq if sq > 0 else 0.0
        if t == 0:
            continue
        lo = max(t + 1 - vol_window, 1)
        if t + 1 - lo >= need:
            sig_a[t] = _sigma_twin(_scenarios(r0, w, lo, t))
            sigh_a[t] = _sigma_twin(_scenarios(r0, wh, lo, t))
        lo_t = max(t + 1 - tail_window, 1)
        if t + 1 - lo_t >= need:
            cvar_a[t] = _cvar_twin(_scenarios(r0, w, lo_t, t), alpha)
    return out


def _asset_vol_numpy(px, fx, window, min_obs):
    r = _returns_numpy(px.reshape(-1, 1), fx.reshape(-1, 1))
    r0 = np.where(np.isfinite(r), r, 0.0)
    out = np.full(len(px), np.nan)
    w = np.array([1.0])
    for t in range(1, len(px)):
        lo = max(t + 1 - window, 1)
        if t + 1 - lo >= max(min_obs, 2):
            out[t] = _sigma_twin(_scenarios(r0, w, lo, t))
    return out


def _bs_delta_numpy(spot, strike, t, iv, is_call, rate):
    out = np.full(len(spot), np.nan)
    for k in range(len(spot)):
        s, x, tt, v = spot[k], strike[k], t[k], iv[k]
        if not (s > 0 and x > 0 and v > 0) or not math.isfinite(tt):
            continue
        if tt <= 0:
            out[k] = (1.0 if s > x else 0.0) if is_call[k] else (-1.0 if s < x else 0.0)
            continue
        d1 = (math.log(s / x) + (rate + 0.5 * v * v) * tt) / (v * math.sqrt(tt))
        n = 0.5 * (1.0 + math.erf(d1 / math.sqrt(2.0)))
        out[k] = n if is_call[k] else n - 1.0
    return out


def _cushion_numpy(nav, flow, cvar):
    n = len(nav)
    gain_a, money_a, ratio_a = (np.full(n, np.nan) for _ in range(3))
    gain, prev = 0.0, None
    for t in range(n):
        v = nav[t]
        if not math.isfinite(v):
            continue
        if prev is not None:
            f = flow[t] if math.isfinite(flow[t]) else 0.0
            gain += v - f - prev
        prev = v
        gain_a[t] = gain
        if math.isfinite(cvar[t]):
            money_a[t] = cvar[t] * v
            if gain > 0:
                ratio_a[t] = cvar[t] * v / gain
    return gain_a, money_a, ratio_a


def _quantile_sorted(s, q):
    """Linear ("type 7") quantile, written as the kernel writes it — numpy's own
    interpolates from the upper end past the midpoint, a different last bit."""
    pos = q * (len(s) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _behaviour_numpy(ret, sigma, sigma_hold, lookback, ahead, gain_quantile, dd_cut):
    n = len(ret)
    r_back, dd = np.full(n, np.nan), np.full(n, np.nan)
    index = peak = 1.0
    for t in range(n):
        if math.isfinite(ret[t]):
            index *= 1.0 + ret[t]
        peak = max(peak, index)
        dd[t] = index / peak - 1.0
        if t + 1 > lookback:
            g, ok = 1.0, True
            for s in range(t + 1 - lookback, t + 1):
                if not math.isfinite(ret[s]):
                    ok = False
                    break
                g *= 1.0 + ret[s]
            if ok:
                r_back[t] = g - 1.0
    fr = sorted(float(x) for x in r_back if math.isfinite(x))
    gain_cut = max(_quantile_sorted(fr, gain_quantile), 0.0) if fr else math.nan
    fs = sorted(float(x) for x in sigma if math.isfinite(x))
    med = _quantile_sorted(fs, 0.5) if fs else math.nan
    state = np.full(n, -1, dtype=np.int64)
    added, ratio = np.full(n, np.nan), np.full(n, np.nan)
    for t in range(n):
        if not math.isfinite(r_back[t]):
            continue
        state[t] = 2 if dd[t] <= dd_cut else (1 if (r_back[t] >= gain_cut and r_back[t] > 0) else 0)
        if t + ahead < n:
            a, ok = 0.0, True
            for s in range(t + 1, t + ahead + 1):
                d = sigma[s] - sigma_hold[s]
                if not math.isfinite(d):
                    ok = False
                    break
                a += d
            if ok:
                added[t] = a
            if math.isfinite(sigma[t + ahead]) and med > 0:
                ratio[t] = sigma[t + ahead] / med
    summary = np.full(12, np.nan)
    for k in range(3):
        days = sa = pos = na = sr = nr = 0.0
        for t in range(n):
            if state[t] != k:
                continue
            days += 1
            if math.isfinite(added[t]):
                sa += added[t]
                na += 1
                pos += added[t] > 0
            if math.isfinite(ratio[t]):
                sr += ratio[t]
                nr += 1
        summary[k * 4] = days
        if na:
            summary[k * 4 + 1], summary[k * 4 + 2] = sa / na, pos / na
        if nr:
            summary[k * 4 + 3] = sr / nr
    return (r_back, dd, added, ratio), state, summary, gain_cut, med


# ── inputs from SQLite ───────────────────────────────────────────────────────

def _f(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) else x


def _carried(series: list[tuple[str, Optional[float]]], axis: list[str]) -> np.ndarray:
    """The last close on or before each axis day (NaN before the first)."""
    pts = [(d, v) for d, v in series if v is not None and v > 0]
    days = [d for d, _ in pts]
    out = np.full(len(axis), np.nan)
    for k, d in enumerate(axis):
        j = bisect_right(days, d) - 1
        if j >= 0:
            out[k] = pts[j][1]
    return out


def _option_positions(conn, in_scope) -> list[dict]:
    """One row per option holding span: signed shares (contracts × multiplier),
    held from `start` to the day before `end` (a close or the expiry)."""
    rows = []
    for r in conn.execute("SELECT * FROM v_option_realized"):
        r = dict(r)
        if not in_scope(r["account_id"]):
            continue
        q = (_f(r.get("quantity")) or 0.0) * (_f(r.get("direction")) or 1.0)
        rows.append({"pid": r["open_trade_id"], "underlying": option_contract.yahoo_symbol(r.get("underlying")),
                     "strike": _f(r.get("strike")), "expiry": str(r.get("expiry") or "")[:10],
                     "call": str(r.get("option_type") or "").lower() == "call",
                     "shares": q * (_f(r.get("multiplier")) or 100.0),
                     "start": str(r.get("entry_date") or "")[:10],
                     "end": str(r.get("exit_date") or r.get("expiry") or "")[:10], "iv": None})
    for r in conn.execute("SELECT * FROM v_option_open_lots"):
        r = dict(r)
        if not in_scope(r["account_id"]):
            continue
        exp = str(r.get("expiry") or "")[:10]
        # Held through the expiry day itself; gone after it.
        end = (date.fromisoformat(exp) + timedelta(days=1)).isoformat() if exp else None
        rows.append({"pid": r["open_trade_id"], "underlying": option_contract.yahoo_symbol(r.get("underlying")),
                     "strike": _f(r.get("strike")), "expiry": exp,
                     "call": str(r.get("option_type") or "").lower() == "call",
                     "shares": (_f(r.get("quantity")) or 0.0) * (_f(r.get("multiplier")) or 100.0),
                     "start": str(r.get("entry_date") or "")[:10], "end": end,
                     "iv": _f(r.get("entry_iv"))})
    return [p for p in rows if p["underlying"] and p["strike"] and p["expiry"] and p["start"]]


def _iv_marks(conn) -> dict[str, list[tuple[str, float]]]:
    """position id → [(US session, IV)] from the stored marks, the latest read of a session kept."""
    import nav_options
    seen: dict[str, dict[str, tuple[str, float]]] = {}
    for pid, snap, iv, created, updated in conn.execute(
            "SELECT position_id, snapshot_date, iv, created_at, updated_at FROM option_greeks_snapshots"):
        v = _f(iv)
        if v is None or v < MIN_IV:
            continue
        stamp = str(updated or created or "")
        day = nav_options.mark_session(str(snap)[:10], updated or created)
        cur = seen.setdefault(pid, {}).get(day)
        if cur is None or stamp >= cur[0]:
            seen[pid][day] = (stamp, v)
    return {pid: sorted((d, v[1]) for d, v in days.items()) for pid, days in seen.items()}


def _fill_ivs(conn) -> dict[str, float]:
    out = {}
    for tid, iv in conn.execute("SELECT trade_id, iv FROM option_trade_greeks"):
        v = _f(iv)
        if v is not None and v >= MIN_IV:
            out[tid] = v
    return out


@dataclass
class Inputs:
    """Everything `assemble` needs, laid out on one day axis (history first)."""
    scope: str
    axis: list[str]
    nav_days: list[str]
    points: list[dict]          # perf_core.nav_index points of the NAV days
    symbols: list[str]
    qty: np.ndarray             # day × symbol, shares (options as delta shares)
    px: np.ndarray              # day × symbol, close in its own currency (carried)
    fx: np.ndarray              # day × symbol, to THB
    usd: np.ndarray             # USD/THB per day
    bench_px: np.ndarray        # SPY close per day
    opt_gross: np.ndarray       # |option delta exposure| per day, THB
    assumed_days: set
    warnings: list[str]
    twr_pct: Optional[float] = None
    live_deltas: int = 0        # option lots of the newest day on POSITIONS' delta
    qty_stock: Optional[np.ndarray] = None   # `qty` without the options
    options: OptionDays = field(default_factory=OptionDays)
    vol_ratio: Optional[np.ndarray] = None   # VIX ÷ the day before
    rate: float = risk_free.FALLBACK_USD_CONTINUOUS


def live_readings(scope: Optional[str]) -> tuple[dict[str, float], dict[str, float]]:
    """open lot → the delta, and the IV, POSITIONS shows for it ({} when there is
    none, or the chain cannot be read: the line then prices every day itself)."""
    from portfolio_options import open_option_positions
    try:
        lots = open_option_positions(scope, "THB")
    except Exception:  # noqa: BLE001 — a vendor failure must not take the page down
        logger.warning("risk line: live option readings failed", exc_info=True)
        return {}, {}
    out = []
    for name, least in (("delta", None), ("implied_volatility", MIN_IV)):
        got = {str(p["open_trade_id"]): _f(p.get(name)) for p in lots}
        out.append({k: v for k, v in got.items() if v is not None and (least is None or v >= least)})
    return out[0], out[1]


def build(conn, scope: Optional[str], days: int = 365, *, today: Optional[date] = None,
          fetch: bool = True, live_delta: Optional[dict[str, float]] = None,
          live_iv: Optional[dict[str, float]] = None) -> dict:
    """The risk line of a scope (account_scope rules), from the restated NAV."""
    inp = load_inputs(conn, scope, days, today=today, fetch=fetch, live_delta=live_delta,
                      live_iv=live_iv)
    if inp is None:
        return {"points": [], "note": "not enough NAV history", "engine": engine(), "warnings": []}
    return assemble(inp)


def load_inputs(conn, scope: Optional[str], days: int = 365, *, today: Optional[date] = None,
                fetch: bool = True, live_delta: Optional[dict[str, float]] = None,
                live_iv: Optional[dict[str, float]] = None) -> Optional[Inputs]:
    """Read the scope's NAV, lots, options and closes into day × symbol arrays."""
    import account_scope
    import nav_core
    import perf_core
    import price_bars
    from routers.portfolio_v2 import RESTATE_GAP_FLAG_PCT, get_nav_history
    from trade_symbol import trade_yf_symbol

    nav_rows = get_nav_history(account_id=scope, days=days, basis="restated")
    idx = perf_core.nav_index(nav_rows, "THB", RESTATE_GAP_FLAG_PCT)
    points = idx["points"]
    if len(points) < 2:
        return None
    nav_days = [p["date"] for p in points]
    first, last = nav_days[0], nav_days[-1]
    hist_start = (date.fromisoformat(first) - timedelta(days=HISTORY_DAYS)).isoformat()

    in_scope = account_scope.matcher(conn, scope)
    sql, params = account_scope.where(scope, "t.account_id")
    lots = [dict(r) for r in conn.execute(
        f"""SELECT t.* FROM trades t JOIN portfolio_accounts a ON a.id = t.account_id
            WHERE a.is_active = 1 AND {sql}""", params)]
    lots = [t for t in lots if not str(t["symbol"]).upper().startswith(("PUT_", "CALL_"))]
    ysym = {str(t["id"]): trade_yf_symbol(t) for t in lots}
    options = _option_positions(conn, in_scope)

    cur_of: dict[str, str] = {}
    for t in lots:
        s = ysym[str(t["id"])]
        if s:
            cur_of.setdefault(s, str(t.get("currency") or "THB").upper())
    for o in options:
        cur_of.setdefault(o["underlying"], "USD")
    symbols = sorted(cur_of)
    warnings: list[str] = []
    wanted = symbols + [BENCH] + ([VOL_INDEX] if options else [])
    if fetch:
        rep = price_bars.ensure_bars(conn, wanted, hist_start, today=today, who="risk_line")
        if rep.get("skipped"):
            warnings.append(f"price history not refreshed: {rep['skipped']}")
    closes = price_bars.closes_for(conn, wanted, hist_start)
    vix = closes.pop(VOL_INDEX, []) if VOL_INDEX not in symbols else closes[VOL_INDEX]
    splits = price_bars.splits_for(conn, symbols)
    lots = [nav_core.lot_in_current_units(t, splits[s]) if (s := ysym[str(t["id"])]) in splits else t
            for t in lots]

    # Day axis: weekdays any held market (or the benchmark) traded, from the
    # history start, plus every NAV day.
    have = {d for s in closes.values() for d, v in s if v}
    axis = sorted({d for d in have if date.fromisoformat(d).weekday() < 5 and hist_start <= d <= last}
                  | set(nav_days))
    D, N = len(axis), len(symbols)
    col = {s: i for i, s in enumerate(symbols)}

    usd = [(r[0], _f(r[1])) for r in conn.execute(
        "SELECT date, rate FROM fx_rates WHERE base = 'USD' AND quote = 'THB' AND date >= ? ORDER BY date",
        ((date.fromisoformat(hist_start) - timedelta(days=10)).isoformat(),))]
    usd_c = _carried(usd, axis)
    px = np.full((D, N), np.nan)
    fx = np.ones((D, N))
    for s, i in col.items():
        px[:, i] = _carried(closes.get(s, []), axis)
        if cur_of[s] == "USD":
            fx[:, i] = usd_c
        elif cur_of[s] != "THB":
            warnings.append(f"{s}: currency {cur_of[s]} counted as THB")

    qty = np.zeros((D, N))
    for t in lots:
        s = ysym[str(t["id"])]
        q = _f(t.get("volume"))
        start = str(t.get("date_entry") or "")[:10]
        if not s or not q or not start:
            continue
        end = str(t.get("date_exit") or "")[:10] or None
        # Held at the close of its entry day, not at the close of its exit day.
        lo = bisect_left(axis, start)
        hi = bisect_left(axis, end) if end else D
        if lo < hi:
            qty[lo:hi, col[s]] += q

    # Options → delta shares of the underlying, day by day.
    marks, fills = _iv_marks(conn), _fill_ivs(conn)
    qty_stock = qty.copy()
    held = OptionDays()
    opt_gross = np.zeros(D)
    assumed_days: set[str] = set()
    spot = []
    # Only when the newest day is the last closed session: today's delta on an
    # older day would describe neither.
    newest_closed = last >= price_bars.last_session(today)
    live = (live_delta or {}) if newest_closed else {}
    now_ivs = (live_iv or {}) if newest_closed else {}
    overrides: dict[int, float] = {}
    for o in options:
        i = col.get(o["underlying"])
        if i is None:
            continue
        lo = bisect_left(axis, o["start"])
        hi = bisect_left(axis, o["end"]) if o["end"] else D
        m = marks.get(o["pid"], [])
        m_days = [d for d, _ in m]
        exp = date.fromisoformat(o["expiry"])
        american = option_contract.exercise_style(o["underlying"]) == option_contract.AMERICAN
        for k in range(lo, hi):
            d = axis[k]
            now_delta = live.get(str(o["pid"])) if k == D - 1 else None
            if now_delta is not None:
                overrides[len(held.day)] = now_delta
            now_iv = now_ivs.get(str(o["pid"])) if k == D - 1 else None
            j = bisect_right(m_days, d) - 1
            if now_iv is not None:
                iv = now_iv
            elif j >= 0:
                iv = m[j][1]
            elif fills.get(o["pid"]) or o["iv"]:
                iv = fills.get(o["pid"]) or o["iv"]
            elif m:
                iv = m[0][1]
            else:
                iv = DEFAULT_IV
                if now_delta is None:
                    assumed_days.add(d)
            spot.append(px[k, i])
            held.day.append(k)
            held.col.append(i)
            held.strike.append(o["strike"])
            held.t_years.append((exp - date.fromisoformat(d)).days / 365.0)
            held.iv.append(iv)
            held.call.append(o["call"])
            held.american.append(american)
            held.shares.append(o["shares"])
            held.pid.append(str(o["pid"]))
    rate = risk_free.FALLBACK_USD_CONTINUOUS
    if held.day:
        # One rate for every past day: a point of it moves a delta by about 0.01.
        rate = risk_free.continuous() if fetch else rate
        delta = np.array(bs_delta(spot, held.strike, held.t_years, held.iv, held.call, rate=rate), dtype=float)
        for n, v in overrides.items():
            delta[n] = v
        for k, i, dl, sh in zip(held.day, held.col, delta, held.shares):
            if math.isfinite(dl):
                qty[k, i] += dl * sh
                p = px[k, i] * fx[k, i]
                if math.isfinite(p):
                    opt_gross[k] += abs(dl * sh * p)
    if assumed_days:
        warnings.append(f"{len(assumed_days)} day(s) priced an option with an assumed IV of {DEFAULT_IV:.0%}")

    vix_c = _carried(vix, axis)
    vol_ratio = np.full(D, np.nan)
    vol_ratio[1:] = vix_c[1:] / vix_c[:-1]
    if held.day and not np.isfinite(vol_ratio).any():
        warnings.append(f"no {VOL_INDEX} history: CVaR prices the options with their IV held only")

    return Inputs(scope=account_scope.label(scope), axis=axis, nav_days=nav_days, points=points,
                  symbols=symbols, qty=qty, px=px, fx=fx, usd=usd_c,
                  bench_px=_carried(closes.get(BENCH, []), axis), opt_gross=opt_gross,
                  assumed_days=assumed_days, warnings=warnings, twr_pct=idx.get("port_twr_pct"),
                  live_deltas=len(overrides), qty_stock=qty_stock, options=held,
                  vol_ratio=vol_ratio, rate=rate)


def _money(share: float, nav: float) -> Optional[float]:
    return round(float(share) * nav, 2) if math.isfinite(share) else None


def assemble(inp: Inputs) -> dict:
    """The kernel over the inputs, shaped for GET /api/v2/portfolio/risk/line."""
    axis, nav_days, points = inp.axis, inp.nav_days, inp.points
    qty, px, fx, opt_gross, assumed_days = inp.qty, inp.px, inp.fx, inp.opt_gross, inp.assumed_days
    warnings = list(inp.warnings)
    pos = {d: k for k, d in enumerate(axis)}
    col = {s: i for i, s in enumerate(inp.symbols)}
    D = len(axis)
    nav = np.full(D, np.nan)
    flow = np.full(D, np.nan)
    ret = np.full(D, np.nan)
    for p in points:
        k = pos[p["date"]]
        nav[k] = p["nav"]
        flow[k] = p["flow"]
        ret[k] = p["return_pct"] / 100.0
    unpriced = [s for s, i in col.items() if (qty[:, i] != 0).any()
                and not np.isfinite(px[np.nonzero(qty[:, i])[0], i]).all()]
    if unpriced:
        warnings.append("held without a close on some days (counted as 0): " + ", ".join(unpriced[:8]))

    sr = series(qty, px, fx, nav)
    cvar_iv: dict[int, str] = {}
    if inp.options.day:
        days_held = sorted(set(inp.options.day))
        try:
            iv_held, iv_moved = option_cvar(inp.qty_stock, px, fx, nav, inp.vol_ratio, inp.options, rate=inp.rate)
        except NativeUnavailable as e:
            # The delta figure is another quantity: say what is missing, never show it instead.
            iv_held = iv_moved = np.full(D, np.nan)
            warnings.append(f"CVaR of the days with options is missing. {e}")
        cvar = np.array(sr["cvar"], dtype=float)
        for k in days_held:
            cvar[k] = max(iv_held[k], iv_moved[k])
            if math.isfinite(cvar[k]):
                cvar_iv[k] = "MOVED" if iv_moved[k] > iv_held[k] else "HELD"
        sr["cvar"] = cvar
    try:
        beta, beta_se = market_beta(qty, px, fx, nav, inp.bench_px)
    except NativeUnavailable as e:
        beta = beta_se = np.full(D, np.nan)
        warnings.append(f"Beta-adjusted exposure is missing. {e}")
    bench = asset_vol(inp.bench_px, inp.usd)
    cu = cushion(nav, flow, sr["cvar"])

    sel = np.array([pos[d] for d in nav_days])
    bh = behaviour(ret[sel], sr["sigma"][sel], sr["sigma_hold"][sel])

    def num(a, k, nd=6):
        v = a[k]
        return round(float(v), nd) if math.isfinite(v) else None

    out_points = []
    for j, d in enumerate(nav_days):
        k = pos[d]
        g = sr["gross"][k]
        out_points.append({
            "date": d,
            "nav": round(float(nav[k]), 2),
            "gross": num(sr["gross"], k), "net": num(sr["net"], k),
            "beta": num(beta, k), "beta_se": num(beta_se, k),
            "top1": num(sr["top1"], k), "top5": num(sr["top5"], k), "eff_n": num(sr["eff_n"], k, 3),
            "options_share": round(float(opt_gross[k] * 1.0 / (g * nav[k])), 4) if g and nav[k] else 0.0,
            "sigma": num(sr["sigma"], k), "sigma_hold": num(sr["sigma_hold"], k),
            "decision": (round(float(sr["sigma"][k] - sr["sigma_hold"][k]), 6)
                         if math.isfinite(sr["sigma"][k]) and math.isfinite(sr["sigma_hold"][k]) else None),
            "cvar": num(sr["cvar"], k), "cvar_thb": num(cu["cvar_money"], k, 2),
            "cvar_iv": cvar_iv.get(k),
            "gain_thb": num(cu["gain"], k, 2), "cvar_of_gain": num(cu["cvar_of_gain"], k),
            "bench_sigma": num(bench, k),
            "twr_index": points[j]["port_index"],
            "drawdown": num(bh["drawdown"], j), "r_back": num(bh["r_back"], j),
            "state": STATE_NAMES[int(bh["state"][j])] if bh["state"][j] >= 0 else None,
            "iv_assumed": d in assumed_days,
        })

    # The days whose own trades added the most risk, with what changed.
    ranked = sorted((p for p in out_points if p["decision"] is not None),
                    key=lambda p: p["decision"], reverse=True)[:8]
    top_days = []
    for p in ranked:
        k = pos[p["date"]]
        moved = [(s, float(qty[k, i] - qty[k - 1, i])) for s, i in col.items()
                 if k > 0 and abs(qty[k, i] - qty[k - 1, i]) > 1e-9]
        moved.sort(key=lambda x: -abs(x[1] * (px[k, col[x[0]]] if math.isfinite(px[k, col[x[0]]]) else 0.0)))
        top_days.append({"date": p["date"], "decision": p["decision"], "sigma": p["sigma"],
                         "state": p["state"], "symbols": [s for s, _ in moved[:4]]})

    summ = bh["summary"]
    beh_rows = [{"state": STATE_NAMES[s], "days": int(summ[s, 0]),
                 "mean_added": None if not math.isfinite(summ[s, 1]) else round(float(summ[s, 1]), 6),
                 "share_added": None if not math.isfinite(summ[s, 2]) else round(float(summ[s, 2]), 4),
                 "ratio_ahead": None if not math.isfinite(summ[s, 3]) else round(float(summ[s, 3]), 4)}
                for s in range(3)]
    med = bh["sigma_median"]
    latest = next((p for p in reversed(out_points) if p["sigma"] is not None), out_points[-1])
    lots = []
    today_lots = inp.options.on(pos[latest["date"]])
    if today_lots.day and latest["cvar"] is not None:     # None: no build (said above) or no history
        alone, part = lot_cvar(inp.qty_stock, px, fx, nav, inp.vol_ratio, today_lots, rate=inp.rate)
        lots = [{"id": pid, "cvar": num(alone, n), "cvar_thb": _money(alone[n], latest["nav"]),
                 "part": num(part, n), "part_thb": _money(part[n], latest["nav"])}
                for n, pid in enumerate(today_lots.pid)]
    return {
        "scope": inp.scope,
        "start": nav_days[0], "end": nav_days[-1],
        "engine": engine(),
        "params": {"vol_window": VOL_WINDOW, "tail_window": TAIL_WINDOW, "alpha": ALPHA,
                   "lookback": LOOKBACK, "ahead": AHEAD, "gain_quantile": GAIN_QUANTILE,
                   "dd_cut": DD_CUT, "bench": BENCH},
        "sigma_median": round(float(med), 6) if math.isfinite(med) else None,
        "gain_cut": round(float(bh["gain_cut"]), 6) if math.isfinite(bh["gain_cut"]) else None,
        "latest": latest,
        "lots": lots,
        "behaviour": beh_rows,
        "top_days": top_days,
        "points": out_points,
        "warnings": warnings,
        "twr_pct": inp.twr_pct,
        "live_deltas": inp.live_deltas,
    }
