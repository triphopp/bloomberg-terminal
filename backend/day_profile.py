"""
Volume profile of one session — where the day's volume piled up by price.

Built from the session's 1-minute bars (Yahoo: consolidated volume, every
venue — unlike the Webull prints, which are Nasdaq's and only the last ~1000).
Inside a minute the price path is unknown, so each bar's volume is spread
evenly over its low–high range (the usual approximation; a one-price bar puts
it all at that price). What this gives:

    POC   the price bin with the most volume
    VA    value area: the smallest run of bins around the POC holding 70%
    VWAP  Σ(typical price × volume) / Σ volume, typical = (H + L + C) / 3

Pure numpy, no I/O: `build(frame)` takes a bars DataFrame. The whole day is
one bars × bins overlap matrix (≤ 960 × 2000) — measured < 5 ms; the time is
Yahoo's answer, so this stays Python (CLAUDE.md "Rust first": I/O-bound).
Used by routers/volume_profile.py → MKT → STRUCTURE → DEPTH → VOL BY PRICE · DAY.
"""
from __future__ import annotations

from typing import Any

import numpy as np

# Round price steps; the finest that keeps the day within MAX_BINS is used.
STEPS = (0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 25, 50, 100)
MAX_BINS = 2000
VALUE_SHARE = 0.70


def fine_step(low: float, high: float, max_bins: int = MAX_BINS) -> float:
    span = max(high - low, 0.0)
    for s in STEPS:
        if span / s < max_bins:
            return s
    return STEPS[-1]


def spread(lows: np.ndarray, highs: np.ndarray, vols: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Volume per bin [edges[i], edges[i+1]) with each bar's volume spread evenly
    over its [low, high]; a bar with low == high puts it all in its bin."""
    n_bins = len(edges) - 1
    out = np.zeros(n_bins)
    width = highs - lows
    flat = width <= 0
    if flat.any():
        idx = np.clip(np.searchsorted(edges, lows[flat], side="right") - 1, 0, n_bins - 1)
        np.add.at(out, idx, vols[flat])
    ranged = ~flat
    if ranged.any():
        lo, hi, v, w = lows[ranged], highs[ranged], vols[ranged], width[ranged]
        # Share of each bar's range inside each bin: overlap / width.
        a = np.maximum(edges[None, :-1], lo[:, None])
        b = np.minimum(edges[None, 1:], hi[:, None])
        overlap = np.clip(b - a, 0.0, None)
        out += (overlap / w[:, None] * v[:, None]).sum(axis=0)
    return out


def value_area(vol: np.ndarray, share: float = VALUE_SHARE) -> tuple[int, int, int]:
    """(poc, lo, hi) bin indices: start at the POC, add whichever neighbour holds
    more until `share` of the total is inside (ties go up, as the panel does)."""
    poc = int(np.argmax(vol))
    total = float(vol.sum())
    lo = hi = poc
    held = float(vol[poc])
    while held < total * share and (lo > 0 or hi < len(vol) - 1):
        above = float(vol[hi + 1]) if hi < len(vol) - 1 else -1.0
        below = float(vol[lo - 1]) if lo > 0 else -1.0
        if above >= below:
            hi += 1
            held += above
        else:
            lo -= 1
            held += below
    return poc, lo, hi


def build(frame) -> dict[str, Any] | None:
    """Profile of the bars in `frame` (columns High, Low, Close, Volume), or None
    when no bar traded."""
    if frame is None or len(frame) == 0:
        return None
    f = frame[["High", "Low", "Close", "Volume"]].dropna()
    f = f[f["Volume"] > 0]
    if f.empty:
        return None
    highs = f["High"].to_numpy(dtype=float)
    lows = f["Low"].to_numpy(dtype=float)
    closes = f["Close"].to_numpy(dtype=float)
    vols = f["Volume"].to_numpy(dtype=float)
    low, high = float(lows.min()), float(highs.max())
    step = fine_step(low, high)
    start = np.floor(low / step) * step
    n = int(np.floor((high - start) / step + 1e-9)) + 1
    edges = start + step * np.arange(n + 1)
    vol = spread(lows, highs, vols, edges)
    poc, lo, hi = value_area(vol)
    total = float(vols.sum())
    typical = (highs + lows + closes) / 3
    nz = np.nonzero(vol > 0)[0]
    r = lambda x: round(float(x), 6)  # noqa: E731 — float noise off the bin edges
    return {
        "step": step,
        "levels": [[r(edges[i]), round(float(vol[i]), 2)] for i in nz],
        "poc": r(edges[poc]),
        "vah": r(edges[hi] + step),
        "val": r(edges[lo]),
        "vwap": r((typical * vols).sum() / total),
        "high": r(high),
        "low": r(low),
        "open": r(frame.loc[f.index[0], "Open"] if "Open" in frame else closes[0]),
        "last": r(closes[-1]),
        "total": round(total, 2),
        "bars": int(len(f)),
        "from": f.index[0].isoformat(),
        "to": f.index[-1].isoformat(),
    }
