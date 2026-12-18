"""Rotation arithmetic — Rust `bt_native.rotation`, numpy twin.

    cap_weighted_index(closes, caps)  a group's chain-linked, cap-weighted index
                                      (sector_membership.cap_weighted_index)
    rrg_frame(close, bench)           weekly RS-Ratio / RS-Mom of a close against a
                                      benchmark (routers/rotation._rrg_frame)

MKT → ROT, NEWS → ROTATION, `/api/rotation/table|map|tilt`. The table for the SET
builds 35 group indices and 35 RRG frames from ~200 members' closes on every
rebuild; this did it in pandas (~1.2 s of CPU per rebuild, held under the GIL while
the rest of a cold page load waited).

Which of the four exceptions this Python is (Rust first, 2026-12-18): the twin, kept
for a machine without the build — the kernel does the work. The twin adds in the
kernel's order (columns left to right, a window oldest first), so the two give the
same bits; against the pandas code they replaced both agree to rounding
(tests/test_rotation_native.py).
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from native_ext import load_logged

# Bumped together with KERNEL_VERSION in native/bt_native/src/rotation.rs.
ROTATION_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("rotation", ROTATION_KERNEL_VERSION)
ENGINE = "rust" if _native is not None else "numpy"

RRG_MIN_DAYS = 70  # ~14 weeks of common daily closes
RATIO_WINDOW = 8
MOM_WINDOW = 4


def _day_numbers(index: pd.Index) -> np.ndarray:
    """Calendar day of each index entry as days since 1970-01-01."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return np.ascontiguousarray(idx.values.astype("datetime64[D]").astype(np.int64))


# ── cap-weighted index ──────────────────────────────────────────────────────

def cap_weighted_index(closes: pd.DataFrame, caps: dict[str, float]) -> Optional[pd.Series]:
    """Chain-linked, market-cap-weighted index of `caps`' columns (level 1.0 at the start).

    Shares are held constant (cap ÷ last close), so each day's weight is that
    member's market value the day before — the way a cap-weighted index moves
    between rebalances. A member that starts trading mid-window joins on its
    first day instead of jumping the level. None when no member has a last close.
    """
    cols = [c for c in caps if c in closes.columns]
    if not cols:
        return None
    px = np.ascontiguousarray(closes[cols].to_numpy(dtype=np.float64))
    w = np.ascontiguousarray([float(caps[c]) for c in cols], dtype=np.float64)
    if _native is not None:
        out = _native.cap_weighted_index(px, w)
    else:
        out = _cap_index_twin(px, w)
    if out is None:
        return None
    level, started = out
    if not started.any():
        return None
    return pd.Series(level[started], index=closes.index[started])


def _cap_index_twin(px: np.ndarray, caps: np.ndarray):
    rows, cols = px.shape
    if rows == 0:
        return None
    p = pd.DataFrame(px).ffill().to_numpy()
    last = p[-1]
    keep = [(c, caps[c] / last[c]) for c in range(cols) if not np.isnan(last[c]) and last[c] > 0]
    if not keep:
        return None
    level = np.full(rows, np.nan)
    started = np.zeros(rows, dtype=bool)
    acc = 1.0
    any_started = False
    for r in range(rows):
        if not any(not np.isnan(p[r, c]) for c, _ in keep):
            continue
        daily = 0.0
        if r > 0:
            num = den = 0.0
            n_num = n_den = 0
            for c, shares in keep:
                before, now = p[r - 1, c], p[r, c]
                prev_mv = before * shares
                ret = now / before - 1.0
                if np.isnan(ret):
                    continue
                term = prev_mv * ret
                if not np.isnan(term):
                    num += term
                    n_num += 1
                if not np.isnan(prev_mv):
                    den += prev_mv
                    n_den += 1
            num = num if n_num else np.nan
            den = den if n_den else np.nan
            with np.errstate(divide="ignore", invalid="ignore"):
                d = np.float64(num) / np.float64(den)
            daily = 0.0 if np.isnan(d) else float(d)
        acc = acc * (1.0 + daily) if any_started else 1.0 + daily
        any_started = True
        level[r] = acc
        started[r] = True
    return level, started


# ── relative rotation (RRG) ─────────────────────────────────────────────────

def rrg_frame(close: pd.Series, bench: pd.Series) -> Optional[pd.DataFrame]:
    """Weekly RS-Ratio / RS-Mom, oldest first, indexed by each week's last session.
    None when the common history is too short.

    JdK-style approximation: RS = close / bench (last session of each W-FRI week),
    RS-Ratio = 100·RS / SMA8(RS), RS-Mom = 100·Ratio / SMA4(Ratio).
    """
    if close is None or bench is None or close.empty or bench.empty:
        return None
    args = (*_by_day(close), *_by_day(bench))
    out = _native.rrg_frame(*args) if _native is not None else _rrg_twin(*args)
    if out is None:
        return None
    days, ratio, mom = out
    index = pd.DatetimeIndex(days.astype("datetime64[D]"))
    return pd.DataFrame({"ratio": ratio, "mom": mom}, index=index)


def _by_day(s: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """(day numbers ascending, one per day, values) — what both engines expect.
    Yahoo's daily closes already are; anything else keeps each day's last value."""
    days = _day_numbers(s.index)
    vals = np.ascontiguousarray(s.to_numpy(dtype=np.float64))
    if len(days) > 1 and not np.all(days[1:] > days[:-1]):
        order = np.argsort(days, kind="stable")
        days, vals = days[order], vals[order]
        last = np.append(days[1:] != days[:-1], True)
        days, vals = np.ascontiguousarray(days[last]), np.ascontiguousarray(vals[last])
    return days, vals


def _trailing_mean(x: np.ndarray, w: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) < w:
        return out
    s = x[: len(x) - w + 1].copy()
    for j in range(1, w):
        s = s + x[j: len(x) - w + 1 + j]
    out[w - 1:] = s / w
    return out


def _rrg_twin(dc, vc, db, vb):
    common, ic, ib = np.intersect1d(dc, db, assume_unique=True, return_indices=True)
    c, b = vc[ic], vb[ib]
    ok = ~np.isnan(c) & ~np.isnan(b)
    days, c, b = common[ok], c[ok], b[ok]
    if len(days) < RRG_MIN_DAYS:
        return None
    weekday = (days + 3) % 7
    week_end = days + (4 - weekday) % 7
    closes_week = np.append(week_end[1:] != week_end[:-1], True)
    wl = days[closes_week]
    rs = c[closes_week] / b[closes_week]
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = 100.0 * rs / _trailing_mean(rs, RATIO_WINDOW)
        mom = 100.0 * ratio / _trailing_mean(ratio, MOM_WINDOW)
    keep = ~np.isnan(ratio) & ~np.isnan(mom)
    if not keep.any():
        return None
    return wl[keep], ratio[keep], mom[keep]
