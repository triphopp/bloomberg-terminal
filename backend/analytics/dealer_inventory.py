"""Dealer position per option contract, estimated from signed flow — pure, no I/O.

The question
------------
GEX needs the dealers' position in each contract; open interest gives only its
size. The convention (analytics/gex.py) fills the sign in by assumption: dealers
long every call, short every put. This module replaces the assumption where the
chain's own record says otherwise, and keeps it where the record is silent.

The bookkeeping (one contract, one session D → the next session D+1)
--------------------------------------------------------------------
  ΔOI   = OI(D+1) − OI(D)            what day D's trades opened (+) or closed (−)
  q     = (buy − sell) / (buy + sell) customer side of day D's signed volume, −1…1
  φ     = signed volume / max(volume, |ΔOI|)   the share of day D the sides cover

  dealer += −q · φ · |ΔOI|           flow-signed part
  dealer += conv · (1 − φ) · ΔOI     the rest, by the convention (+1 call, −1 put)

Why −q·|ΔOI| holds for opening and closing alike: a customer buying (q > 0)
either opens a long (ΔOI > 0) or buys back a short (ΔOI < 0) — both raise the
customer's position by |ΔOI|, and the dealer on the other side loses as much.

A contract's first sighting is seeded by the convention (conv · OI) — its past
is unknown — unless it is first seen with OI 0 (listed while tracked), when it
starts flat and every contract of it is traced by flow. Days that are not
consecutive weekdays (a session with no capture between them) are applied by the
convention alone. The position is held inside ±OI.

`covered` counts the contracts whose side came from signed flow; covered / OI is
how much of a position rests on data rather than on the convention.

Engine
------
Each session depends on the one before (a recursion over ~70 days), but within a
session every contract is independent, so one `step` is a handful of numpy calls
over the whole chain — no Rust (CLAUDE.md: Rust only where numpy cannot take the
whole array at once). `State` is resumable: the route keeps the state after every
session but the newest and applies only the newest on each read (routers/options.py
`_flow_positions`). tests/test_option_flow.py holds `build` to the plain per-contract
loop it replaced.

Every input is a session log of option_flow.py; output is keyed like it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from option_flow import parse_key


def _next_weekday(day: str) -> str:
    d = date.fromisoformat(day) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


@dataclass
class State:
    """Positions after the sessions stepped so far. Arrays are indexed like `keys`;
    `dealer` NaN = not seen yet, or expired."""
    keys: list[str] = field(default_factory=list)
    index: dict[str, int] = field(default_factory=dict)
    expiry: np.ndarray = field(default_factory=lambda: np.empty(0, dtype="<U10"))
    conv: np.ndarray = field(default_factory=lambda: np.empty(0))
    dealer: np.ndarray = field(default_factory=lambda: np.empty(0))
    covered: np.ndarray = field(default_factory=lambda: np.empty(0))
    last_oi: np.ndarray = field(default_factory=lambda: np.empty(0))
    #: the last session stepped: (date, indices, buy, sell, unk) — its flows meet the next OI
    prev: tuple | None = None
    sessions: list[str] = field(default_factory=list)
    close_flags: list[bool] = field(default_factory=list)
    pairs: int = 0
    consecutive: int = 0
    volume: float = 0.0
    signed_volume: float = 0.0
    oi_moved: float = 0.0
    oi_signed: float = 0.0

    def _indices(self, keys: list[str]) -> np.ndarray:
        fresh = [k for k in keys if k not in self.index]
        if fresh:
            start = len(self.keys)
            for i, k in enumerate(fresh):
                self.index[k] = start + i
            self.keys.extend(fresh)
            parsed = [parse_key(k) for k in fresh]
            nan = np.full(len(fresh), np.nan)
            self.expiry = np.concatenate([self.expiry, np.array([p[0] for p in parsed], dtype="<U10")])
            self.conv = np.concatenate([self.conv, np.array([1.0 if p[1] else -1.0 for p in parsed])])
            self.dealer = np.concatenate([self.dealer, nan])
            self.covered = np.concatenate([self.covered, np.zeros(len(fresh))])
            self.last_oi = np.concatenate([self.last_oi, np.zeros(len(fresh))])
        return np.fromiter((self.index[k] for k in keys), dtype=np.int64, count=len(keys))


def step(st: State, day: dict) -> None:
    """Apply one session log (sessions in date order)."""
    session = day["sessionDate"]
    contracts = day.get("contracts") or {}
    idx = st._indices(list(contracts))
    vals = np.array([(c.get("oi") or 0.0, c.get("buy") or 0.0, c.get("sell") or 0.0, c.get("unk") or 0.0)
                     for c in contracts.values()], dtype=float).reshape(-1, 4)
    live = st.expiry[idx] >= session
    idx, vals = idx[live], vals[live]
    oi = vals[:, 0]

    linked = st.prev is not None and _next_weekday(st.prev[0]) == session
    if st.prev is not None:
        st.pairs += 1
        st.consecutive += int(linked)

    seen = ~np.isnan(st.dealer[idx])
    first = idx[~seen]
    st.dealer[first] = st.conv[first] * oi[~seen]
    st.covered[first] = 0.0
    st.last_oi[first] = oi[~seen]

    u, oi_u = idx[seen], oi[seen]
    d_oi = oi_u - st.last_oi[u]
    abs_d = np.abs(d_oi)
    q = np.zeros(len(u))
    phi = np.zeros(len(u))
    if linked:
        n = len(st.keys)
        has_f = np.zeros(n, dtype=bool)
        f = np.zeros((n, 3))
        p_idx = st.prev[1]
        has_f[p_idx] = True
        f[p_idx, 0], f[p_idx, 1], f[p_idx, 2] = st.prev[2], st.prev[3], st.prev[4]
        has = has_f[u]
        buy, sell, unk = f[u, 0], f[u, 1], f[u, 2]
        signed = buy + sell
        st.volume += float((signed + unk)[has].sum())
        st.signed_volume += float(signed[has].sum())
        ok = has & (signed > 0)
        q[ok] = (buy[ok] - sell[ok]) / signed[ok]
        phi[ok] = signed[ok] / np.maximum(signed[ok] + unk[ok], abs_d[ok])
    dealer = st.dealer[u] - q * phi * abs_d + st.conv[u] * (1 - phi) * d_oi
    st.dealer[u] = np.maximum(-oi_u, np.minimum(oi_u, dealer))
    st.covered[u] = np.minimum(oi_u, st.covered[u] + phi * abs_d)
    st.last_oi[u] = oi_u
    st.oi_moved += float(abs_d.sum())
    st.oi_signed += float((phi * abs_d).sum())

    st.dealer[st.expiry < session] = np.nan  # expired leave the book
    st.prev = (session, idx, vals[:, 1].copy(), vals[:, 2].copy(), vals[:, 3].copy())
    st.sessions.append(session)
    st.close_flags.append(bool(day.get("closeCaptured")))


def result(st: State) -> dict:
    """{"asOf", "positions": {key: {"dealer", "covered", "oi"}}, "stats": {...}}."""
    alive = np.flatnonzero(~np.isnan(st.dealer))
    return {
        "asOf": st.sessions[-1] if st.sessions else None,
        "positions": {st.keys[i]: {"dealer": float(st.dealer[i]), "covered": float(st.covered[i]),
                                   "oi": float(st.last_oi[i])} for i in alive},
        "stats": {
            "sessions": len(st.sessions),
            "firstSession": st.sessions[0] if st.sessions else None,
            "pairs": st.pairs,
            "consecutivePairs": st.consecutive,
            "volume": st.volume,
            "signedVolume": st.signed_volume,
            "oiMoved": st.oi_moved,
            "oiMovedSigned": st.oi_signed,
            "closeCaptured": sum(st.close_flags[:-1]),
        },
    }


def build(days: list[dict]) -> dict:
    """Positions at the start of the last session in `days` (oldest first)."""
    st = State()
    for day in days:
        step(st, day)
    return result(st)
