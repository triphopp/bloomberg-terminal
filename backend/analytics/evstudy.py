"""Event-study engine for reversal patterns × order flow (research, not an app
feature): the calls into the Rust kernel `bt_native.evstudy` (src/evstudy.rs) and
their Python twins — same rules, same order of summation, held equal by
tests/test_evstudy_native.py.

Used by a research notebook that is not in this repository: it was
`research-empirical-analysis/` until 2026-12-30 and is kept on the author's Google
Drive (orderflow_reversals.py fetches SIP sessions through sip_prints.py and hands
the bars here). No route, no UI reads it.

Patterns (direction = the way price is expected to turn: −1 after a top):
  PIVOT   swing high / low, k bars each side, known k bars later
  DOUBLE  a pivot near an earlier one of the same kind (double top / bottom)
  KEY     key reversal bar: a new N-bar high that closes below the bar before
  CLIMAX  a run of same-way closes, a big move on heavy volume, then a close the other way
  FAILED  a break of the last N bars' range that falls back inside within F bars
Rules in detail: the header of src/evstudy.rs.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

from native_ext import load_logged

EVSTUDY_KERNEL_VERSION = 3
_native, NATIVE_STATUS = load_logged("evstudy", EVSTUDY_KERNEL_VERSION)

PATTERNS = ("PIVOT", "DOUBLE", "KEY", "CLIMAX", "FAILED")
FEATURES = ("delta", "sweep", "off", "rvol", "cvd", "lmid")


@dataclass(frozen=True)
class Params:
    pivot_k: int = 3
    double_lookback: int = 24
    double_tol: float = 0.25
    key_lookback: int = 12
    climax_run: int = 4
    climax_move: float = 3.0
    climax_rvol: float = 2.0
    break_lookback: int = 12
    fail_bars: int = 3


def engine() -> str:
    return "rust" if _native is not None else "numpy"


def _ratio(a: float, b: float) -> float:
    return a / b if b > 0 else math.nan


def _sessions(day) -> list[tuple[int, int]]:
    out, s, n = [], 0, len(day)
    while s < n:
        e = s + 1
        while e < n and day[e] == day[s]:
            e += 1
        out.append((s, e))
        s = e
    return out


# ── twins ────────────────────────────────────────────────────────────────────

def _events_twin(day, high, low, close, refp, volume, pivot_k, double_lookback, double_tol,
                 key_lookback, climax_run, climax_move, climax_rvol, break_lookback, fail_bars,
                 horizons) -> dict:
    """Twin of bt_native.evstudy.events (plain loops, same order of summation)."""
    out = {k: [] for k in ("anchor", "entry", "pattern", "dir", "fwd")}
    k = pivot_k

    def push(e, anchor, entry, pattern, d):
        out["anchor"].append(anchor)
        out["entry"].append(entry)
        out["pattern"].append(pattern)
        out["dir"].append(d)
        for h in horizons:
            j = entry + h
            ok = j < e and refp[entry] > 0 and refp[j] > 0
            out["fwd"].append(math.log(refp[j] / refp[entry]) * 1e4 * d if ok else math.nan)

    def pivot_at(s, e, p):
        if k == 0 or p < s + k or p + k >= e:
            return False, False
        is_h = is_l = True
        for j in range(p - k, p):
            if high[j] >= high[p]:
                is_h = False
            if low[j] <= low[p]:
                is_l = False
        for j in range(p + 1, p + k + 1):
            if high[j] > high[p]:
                is_h = False
            if low[j] < low[p]:
                is_l = False
        return is_h, is_l

    for s, e in _sessions(day):
        sum_range = sum_vol = sum_adiff = 0.0
        piv_hi: list[tuple[int, float]] = []
        piv_lo: list[tuple[int, float]] = []
        open_breaks: list[tuple[int, float, int]] = []
        prev_up = prev_dn = False
        for i in range(s, e):
            sum_range += high[i] - low[i]
            sum_vol += volume[i]
            adiff_prev = sum_adiff
            if i > s:
                sum_adiff += abs(close[i] - close[i - 1])
            else:
                adiff_prev = 0.0
            nb = float(i - s + 1)
            mean_range = sum_range / nb
            mean_vol = sum_vol / nb

            if k > 0 and i >= s + 2 * k:
                p = i - k
                is_h, is_l = pivot_at(s, e, p)
                if is_h:
                    push(e, p, i, 0, -1)
                    found = False
                    for p1, h1 in reversed(piv_hi):
                        if p - p1 > double_lookback:
                            break
                        if abs(high[p] - h1) <= double_tol * mean_range:
                            lim = min(h1, high[p])
                            if all(high[j] < lim for j in range(p1 + 1, p)):
                                found = True
                                break
                    if found:
                        push(e, p, i, 1, -1)
                    piv_hi.append((p, high[p]))
                if is_l:
                    push(e, p, i, 0, 1)
                    found = False
                    for p1, l1 in reversed(piv_lo):
                        if p - p1 > double_lookback:
                            break
                        if abs(low[p] - l1) <= double_tol * mean_range:
                            lim = max(l1, low[p])
                            if all(low[j] > lim for j in range(p1 + 1, p)):
                                found = True
                                break
                    if found:
                        push(e, p, i, 1, 1)
                    piv_lo.append((p, low[p]))

            lk = key_lookback
            if lk > 0 and i >= s + lk:
                hh, ll = -math.inf, math.inf
                for j in range(i - lk, i):
                    hh, ll = max(hh, high[j]), min(ll, low[j])
                if high[i] > hh and close[i] < close[i - 1]:
                    push(e, i, i, 2, -1)
                if low[i] < ll and close[i] > close[i - 1]:
                    push(e, i, i, 2, 1)

            r = climax_run
            if r > 0 and i >= s + r + 1:
                up = dn = True
                for j in range(i - r, i):
                    if close[j] <= close[j - 1]:
                        up = False
                    if close[j] >= close[j - 1]:
                        dn = False
                mean_adiff = adiff_prev / float(i - s - 1)
                mv = close[i - 1] - close[i - 1 - r]
                rv = max(volume[i - 1], volume[i]) / mean_vol
                big = mean_adiff > 0 and abs(mv) >= climax_move * mean_adiff and rv >= climax_rvol
                if big and up and close[i] < close[i - 1]:
                    push(e, i, i, 3, -1)
                if big and dn and close[i] > close[i - 1]:
                    push(e, i, i, 3, 1)

            keep = []
            for j, level, d in open_breaks:
                failed = close[i] < level if d > 0 else close[i] > level
                if failed:
                    push(e, i, i, 4, -d)
                elif i - j < fail_bars:
                    keep.append((j, level, d))
            open_breaks = keep
            lb = break_lookback
            up = dn = False
            if lb > 0 and i >= s + lb:
                hh, ll = -math.inf, math.inf
                for j in range(i - lb, i):
                    hh, ll = max(hh, high[j]), min(ll, low[j])
                up, dn = close[i] > hh, close[i] < ll
                if up and not prev_up and fail_bars > 0:
                    open_breaks.append((i, hh, 1))
                if dn and not prev_dn and fail_bars > 0:
                    open_breaks.append((i, ll, -1))
            prev_up, prev_dn = up, dn
    return {"anchor": np.array(out["anchor"], np.int64), "entry": np.array(out["entry"], np.int64),
            "pattern": np.array(out["pattern"], np.uint8), "dir": np.array(out["dir"], np.int8),
            "fwd": np.array(out["fwd"], np.float64)}


def _features_twin(day, refp, volume, buy, sell, off, sweep_buy, sweep_sell) -> dict:
    """Twin of bt_native.evstudy.features."""
    n = len(day)
    out = {f: np.full(n, np.nan) for f in FEATURES}
    for s, e in _sessions(day):
        vsum = cum = 0.0
        for i in range(s, e):
            vsum += volume[i]
            cum += buy[i] - sell[i]
            mean_vol = vsum / float(i - s + 1)
            out["delta"][i] = _ratio(buy[i] - sell[i], buy[i] + sell[i])
            out["sweep"][i] = _ratio(sweep_buy[i] - sweep_sell[i], volume[i])
            out["off"][i] = _ratio(off[i], volume[i])
            out["rvol"][i] = _ratio(volume[i], mean_vol)
            out["cvd"][i] = _ratio(cum, mean_vol)
            out["lmid"][i] = math.log(refp[i]) * 1e4 if refp[i] > 0 else math.nan
    return out


def _profile_twin(day, anchor, dir_, x, before: int, after: int, relative: bool) -> np.ndarray:
    """Twin of bt_native.evstudy.profile."""
    w = before + after + 1
    n = len(day)
    out = np.full(len(anchor) * w, np.nan)
    for r, (a, d) in enumerate(zip(anchor, dir_)):
        if a < 0 or a >= n:
            continue
        base = x[a] if relative else 0.0
        if relative and not math.isfinite(base):
            continue
        for c in range(w):
            j = a + c - before
            if j < 0 or j >= n or day[j] != day[a]:
                continue
            v = x[j]
            if math.isfinite(v):
                out[r * w + c] = (v - base) * float(d)
    return out


def _cluster_diff_twin(day, x, flag) -> tuple:
    """Twin of bt_native.evstudy.cluster_diff."""
    n1 = n0 = s1 = s0 = 0.0
    for xi, f in zip(x, flag):
        if not math.isfinite(xi) or f > 1:
            continue
        if f == 1:
            n1 += 1.0
            s1 += xi
        else:
            n0 += 1.0
            s0 += xi
    m1 = s1 / n1 if n1 > 0 else math.nan
    m0 = s0 / n0 if n0 > 0 else math.nan
    v = v1 = v0 = c = c1 = c0 = 0.0
    i, n = 0, len(x)
    while i < n:
        j = i
        psi = e1 = e0 = 0.0
        has = has1 = has0 = False
        while j < n and day[j] == day[i]:
            if math.isfinite(x[j]) and flag[j] <= 1:
                has = True
                if flag[j] == 1:
                    r = x[j] - m1
                    psi += r / n1
                    e1 += r
                    has1 = True
                else:
                    r = x[j] - m0
                    psi -= r / n0
                    e0 += r
                    has0 = True
            j += 1
        if has:
            c += 1.0
            v += psi * psi
        if has1:
            c1 += 1.0
            v1 += e1 * e1
        if has0:
            c0 += 1.0
            v0 += e0 * e0
        i = j
    se = math.sqrt(c / (c - 1.0) * v) if n1 > 0 and n0 > 0 and c > 1 else math.nan
    se1 = math.sqrt(c1 / (c1 - 1.0) * v1) / n1 if c1 > 1 else math.nan
    se0 = math.sqrt(c0 / (c0 - 1.0) * v0) / n0 if c0 > 1 else math.nan
    return (n1, n0, m1, m0, m1 - m0, se, se1, se0, c)


# ── calls ────────────────────────────────────────────────────────────────────

def _f64(a) -> np.ndarray:
    return np.ascontiguousarray(a, np.float64)


def events(day, high, low, close, refp, volume, params: Params = Params(),
           horizons=(1, 3, 6, 12)) -> dict:
    """Reversal events: anchor, entry, pattern (index into PATTERNS), dir, fwd (n × H, bp)."""
    args = (np.ascontiguousarray(day, np.int32), _f64(high), _f64(low), _f64(close), _f64(refp), _f64(volume),
            *asdict(params).values(), [int(h) for h in horizons])
    ev = _native.events(*args) if _native is not None else _events_twin(*args)
    ev = {k: np.asarray(v) for k, v in ev.items()}
    ev["fwd"] = ev["fwd"].reshape(len(ev["anchor"]), len(horizons))
    return ev


def features(day, refp, volume, buy, sell, off, sweep_buy, sweep_sell) -> dict[str, np.ndarray]:
    args = (np.ascontiguousarray(day, np.int32), *(_f64(a) for a in
            (refp, volume, buy, sell, off, sweep_buy, sweep_sell)))
    f = _native.features(*args) if _native is not None else _features_twin(*args)
    return {k: np.asarray(v) for k, v in f.items()}


def profile(day, anchor, dir_, x, before: int, after: int, relative: bool = False) -> np.ndarray:
    """x around each anchor (× dir; relative = minus the anchor's value): n × (before + after + 1)."""
    args = (np.ascontiguousarray(day, np.int32), np.ascontiguousarray(anchor, np.int64),
            np.ascontiguousarray(dir_, np.int8), _f64(x), int(before), int(after), bool(relative))
    p = _native.profile(*args) if _native is not None else _profile_twin(*args)
    return np.asarray(p).reshape(len(anchor), before + after + 1)


def cluster_diff(day, x, flag) -> dict:
    """Mean(flag 1) − mean(flag 0) with session-clustered SEs (flag 2 = left out)."""
    args = (np.ascontiguousarray(day, np.int32), _f64(x), np.ascontiguousarray(flag, np.uint8))
    r = _native.cluster_diff(*args) if _native is not None else _cluster_diff_twin(*args)
    n1, n0, m1, m0, diff, se, se1, se0, c = (float(v) for v in r)
    fin = lambda v: v if math.isfinite(v) else None  # noqa: E731
    t = diff / se if math.isfinite(diff) and math.isfinite(se) and se > 0 else None
    return {"n1": int(n1), "n0": int(n0), "m1": fin(m1), "m0": fin(m0), "diff": fin(diff), "se": fin(se),
            "se1": fin(se1), "se0": fin(se0), "t": t, "days": int(c)}


def cluster_mean(day, x) -> dict:
    """Mean of x with a session-clustered SE (all rows on one side)."""
    r = cluster_diff(day, x, np.ones(len(x), np.uint8))
    return {"n": r["n1"], "mean": r["m1"], "se": r["se1"], "days": r["days"]}
