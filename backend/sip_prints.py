"""
SIP prints of one US regular session, signed and reduced — the store behind the
US footprint, the volume profile from every print and the off-exchange levels.

Source: Alpaca (`alpaca_client`), every venue of the consolidated tape. Off-
exchange prints (dark pools and wholesalers, reported to FINRA) carry exchange
code `D` (FINRA ADF) — 56 % of NVDA's volume in a minute measured 2026-12-18.

Signing — who was the aggressor (the tape does not say):
  quote rule  against the NBBO in force just before the print: at or above
              the offer = a buy, at or below the bid = a sell, else the side of
              the midpoint it is on (Lee–Ready)
  tick rule   a print at the midpoint, or with no usable quote, takes the sign
              of the last price change
  none        auction crosses (open / close / reopen) count in volume, not in
              either side
Off-exchange prints are reported up to ~10 s after they happen, so their sign
is the coarsest of all; they are signed the same way and kept apart (`off*`),
never mixed back in unseen.

Dropped (not a price at that moment): average-price, derivatively priced, QCT,
contingent, out-of-sequence, prior-reference, cash / next-day / seller, price-
variation, bunched-sold, Form T, the official open / close summaries, and
cancelled or erroneous prints.

What is kept for a session — not the prints (NVDA: ~2 M a day), but
  grid    volume per (minute of the session, price tick): buy, sell, unsigned,
          off-exchange (and its buy / sell)
  bars    one row per minute: OHLC, volume, prints, buy / sell / off, the
          running delta's low / high inside the minute, sweep volume
  blocks  prints worth ≥ $200k (time, price, size, side, venue)
  sweeps  intermarket-sweep prints (condition F) grouped into one event when
          they come within 20 ms on one side, ≥ $50k
Every interval of whole minutes, the day profile and the levels are sums of
these, exact. A file per session: `backend/cache/sip_prints/<SYM>/<day>.npz` —
a cache file, never a table, never committed. A closed session is final and is copied to
the shared Drive (sip_archive.py), where every machine reads it and 90 sessions stay; the
session in progress is read up to what the plan allows (now − 15 min on the
free plan) and topped up a whole minute at a time, so no minute is split. While
a chart watches a stock, `sip_stream.py` extends the same session from the
websocket instead (`live_source`), through the same `extend` / `commit`.

A range is read in time slices side by side (`_collect`): a page only says where
the next one starts, so one chain of them left two thirds of the call budget
unused (measured 2026-12-18: 12.1 s → 3.6 s for 12 minutes of NVDA quotes).

Engine: Python pulls (Alpaca, HTTP) and keeps the files; the work on what was
pulled — signing, the reduction, candles and their price levels — runs in the
Rust kernel `bt_native.sip` (src/sip.rs) when it is built, else in the numpy twins
(`_sign_numpy`, `_reduce_numpy`, `_minute_mids_numpy`, `_candles_numpy`,
`_levels_numpy`), bit for bit the same (tests/test_sip_native.py). CLAUDE.md:
Rust is the core (2026-12-18).
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
import zipfile
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

import alpaca_client
import call_origin
import config
import sip_archive
from native_ext import load_logged
from absent import warn_unless_absent

log = logging.getLogger(__name__)

#: Version of the `sip` kernel calls this module makes (native/bt_native/src/sip.rs).
SIP_KERNEL_VERSION = 5
_native, NATIVE_STATUS = load_logged("sip", SIP_KERNEL_VERSION)


def engine() -> str:
    return "rust" if _native is not None else "numpy"

ET = ZoneInfo("America/New_York")
CACHE_DIR = Path(__file__).resolve().parent / "cache" / "sip_prints"
FORMAT = 3   # 2: bars carry buy_quote / sell_quote · 3 (2026-12-18): NBBO mid at each minute end — older files are pulled again

#: Conditions that are not a price at the moment of the print.
EXCLUDE = frozenset("W47ZUPCNR9MQHVGT")
#: Auction crosses: volume, no side.
AUCTION = frozenset("O65")
OFF_EXCHANGE = "D"

SESSION_MINUTES = 390
BLOCK_KEEP = 200_000.0      # $ — prints kept as block candidates
SWEEP_KEEP = 50_000.0       # $ — sweep events kept
SWEEP_GAP_NS = 20_000_000   # prints of one sweep arrive within 20 ms
QUOTE_LEAD = timedelta(minutes=1)


# ── Session clock ─────────────────────────────────────────────────────────────

def session_bounds(day: date) -> tuple[datetime, datetime]:
    """09:30–16:00 ET of `day`, in UTC."""
    start = datetime.combine(day, dtime(9, 30), ET)
    return start.astimezone(timezone.utc), (start + timedelta(minutes=SESSION_MINUTES)).astimezone(timezone.utc)


def wall_ms(day: date, minute: np.ndarray | int) -> np.ndarray | int:
    """Exchange wall-clock time of a session minute, as if it were UTC ms —
    how the chart stamps intraday bars (`new Date("2026-12-17T09:30:00")`)."""
    base = int(datetime.combine(day, dtime(9, 30), timezone.utc).timestamp() * 1000)
    return base + np.asarray(minute, dtype=np.int64) * 60_000 if isinstance(minute, np.ndarray) else base + int(minute) * 60_000


def recent_sessions(n: int, now: datetime | None = None) -> list[date]:
    """The last `n` weekdays whose session has data under the plan, newest last.
    Holidays are not known here: such a day pulls empty and is skipped by readers."""
    now = now or datetime.now(timezone.utc)
    limit = alpaca_client.latest_end(now)
    d = limit.astimezone(ET).date()
    out: list[date] = []
    while len(out) < n:
        if d.weekday() < 5 and session_bounds(d)[0] < limit:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


# ── Parsing and signing (pure) ────────────────────────────────────────────────

def _ns(stamps: list[str]) -> np.ndarray:
    return np.array([s[:-1] if s.endswith("Z") else s for s in stamps], dtype="datetime64[ns]").astype(np.int64)


def parse_quotes(rows: list[dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(time ns, bid, ask) of the quotes with a two-sided, uncrossed market."""
    if not rows:
        e = np.empty(0)
        return e.astype(np.int64), e, e
    t = _ns([r["t"] for r in rows])
    bid = np.array([r.get("bp") or 0.0 for r in rows], dtype=float)
    ask = np.array([r.get("ap") or 0.0 for r in rows], dtype=float)
    ok = (bid > 0) & (ask > 0) & (ask >= bid)
    return t[ok], bid[ok], ask[ok]


@dataclass
class Prints:
    t: np.ndarray       # int64 ns UTC
    p: np.ndarray       # float64
    s: np.ndarray       # float64 shares
    off: np.ndarray     # bool — FINRA ADF / TRF
    sweep: np.ndarray   # bool — condition F
    auction: np.ndarray  # bool — open / close / reopen cross
    dropped: int = 0

    def _pick(self, ix) -> "Prints":
        return Prints(self.t[ix], self.p[ix], self.s[ix], self.off[ix], self.sweep[ix], self.auction[ix], self.dropped)

    def since(self, ns: int) -> "Prints":
        return self._pick(self.t >= ns)

    def sorted(self) -> "Prints":
        return self._pick(np.argsort(self.t, kind="stable"))


def parse_trades(rows: list[dict], end_ns: int | None = None) -> Prints:
    keep: list[dict] = []
    dropped = 0
    for r in rows:
        cond = r.get("c") or ()
        if r.get("u") in ("canceled", "incorrect") or any(c in EXCLUDE for c in cond):
            dropped += 1
            continue
        keep.append(r)
    if not keep:
        e = np.empty(0)
        b = np.empty(0, dtype=bool)
        return Prints(e.astype(np.int64), e, e, b, b, b, dropped)
    t = _ns([r["t"] for r in keep])
    pr = Prints(
        t=t,
        p=np.array([r["p"] for r in keep], dtype=float),
        s=np.array([r["s"] for r in keep], dtype=float),
        off=np.array([r.get("x") == OFF_EXCHANGE for r in keep]),
        sweep=np.array(["F" in (r.get("c") or ()) for r in keep]),
        auction=np.array([any(c in AUCTION for c in (r.get("c") or ())) for r in keep]),
        dropped=dropped,
    )
    if end_ns is not None:
        m = pr.t < end_ns
        if not m.all():
            pr = Prints(pr.t[m], pr.p[m], pr.s[m], pr.off[m], pr.sweep[m], pr.auction[m], pr.dropped)
    return pr


def tick_signs(p: np.ndarray, prev_price: float | None = None, prev_sign: int = 0) -> np.ndarray:  # twin
    """Sign of the last non-zero price change at each print (the tick rule)."""
    if len(p) == 0:
        return np.empty(0, dtype=np.int8)
    before = np.concatenate([[prev_price if prev_price is not None else p[0]], p[:-1]])
    step = np.sign(p - before).astype(np.int8)
    if prev_price is None:
        step[0] = 0
    idx = np.where(step != 0, np.arange(len(p)), -1)
    np.maximum.accumulate(idx, out=idx)
    out = np.where(idx >= 0, step[np.maximum(idx, 0)], prev_sign).astype(np.int8)
    return out


def sign(pr: Prints, qt: np.ndarray, bid: np.ndarray, ask: np.ndarray,
         prev_price: float | None = None, prev_sign: int = 0) -> np.ndarray:
    """+1 buyer-initiated, −1 seller-initiated, 0 unsigned (auction)."""
    return sign_prints(pr, qt, bid, ask, prev_price, prev_sign)[0]


def sign_prints(pr: Prints, qt: np.ndarray, bid: np.ndarray, ask: np.ndarray,
                prev_price: float | None = None, prev_sign: int = 0) -> tuple[np.ndarray, np.ndarray, int]:
    """(side, by_quote, last tick sign) — by_quote = 1 where the NBBO decided the side;
    the last tick sign carries the tick rule into the next part of the session."""
    args = (np.ascontiguousarray(pr.t, np.int64), np.ascontiguousarray(pr.p, np.float64),
            np.ascontiguousarray(pr.auction, np.uint8), np.ascontiguousarray(qt, np.int64),
            np.ascontiguousarray(bid, np.float64), np.ascontiguousarray(ask, np.float64),
            float("nan") if prev_price is None else float(prev_price), int(prev_sign))
    if _native is not None:
        side, q, last = _native.sign(*args)
        return side, q, int(last)
    return _sign_numpy(*args)


def _sign_numpy(t, p, auction, qt, bid, ask, prev_price: float, prev_sign: int):
    """Twin of bt_native.sip.sign."""
    n = len(t)
    side = np.zeros(n, dtype=np.int8)
    if n == 0:
        return side, np.zeros(0, np.uint8), int(prev_sign)
    pr = Prints(t, p, np.empty(0), np.empty(0, bool), np.empty(0, bool), auction.astype(bool))
    prev_price = None if math.isnan(prev_price) else prev_price
    i = np.searchsorted(qt, pr.t, side="left") - 1
    has = i >= 0
    ii = np.maximum(i, 0)
    b = np.where(has, bid[ii] if len(bid) else 0.0, np.nan)
    a = np.where(has, ask[ii] if len(ask) else 0.0, np.nan)
    mid = (a + b) / 2
    with np.errstate(invalid="ignore"):
        side[pr.p >= a] = 1
        side[pr.p <= b] = -1
        inside = (side == 0) & has
        side[inside & (pr.p > mid)] = 1
        side[inside & (pr.p < mid)] = -1
        locked = has & (a <= b)
    side[locked] = 0
    by_quote = (side != 0).astype(np.uint8)
    ticks = tick_signs(pr.p, prev_price, prev_sign)
    side = np.where(side == 0, ticks, side).astype(np.int8)
    side[pr.auction] = 0
    by_quote[pr.auction] = 0
    return side, by_quote, int(ticks[-1])


def minute_mids(qt: np.ndarray, bid: np.ndarray, ask: np.ndarray, start_ns: int,
                from_min: int, to_min: int) -> np.ndarray:
    """NBBO midpoint at the end of minutes from_min..to_min of the session."""
    args = (np.ascontiguousarray(qt, np.int64), np.ascontiguousarray(bid, np.float64),
            np.ascontiguousarray(ask, np.float64), int(start_ns), int(from_min), int(to_min))
    if _native is not None:
        return np.asarray(_native.minute_mids(*args))
    return _minute_mids_numpy(*args)


def _minute_mids_numpy(qt, bid, ask, start_ns: int, from_min: int, to_min: int) -> np.ndarray:
    """Twin of bt_native.sip.minute_mids."""
    m = np.arange(from_min, to_min, dtype=np.int64)
    j = np.searchsorted(qt, start_ns + (m + 1) * 60_000_000_000, side="left") - 1
    out = np.full(len(m), np.nan)
    ok = j >= 0
    if ok.any():
        b, a = bid[j[ok]], ask[j[ok]]
        out[ok] = np.where((b > 0) & (a > b), (a + b) / 2.0, np.nan)
    return out


def price_tick(prices: np.ndarray) -> float:
    """The grid prints are kept on: a cent, or 1/100 cent for a stock under $1."""
    return 0.0001 if len(prices) and float(np.median(prices)) < 1 else 0.01


# ── Reduction of one session (pure) ───────────────────────────────────────────

GRID_COLS = ("buy", "sell", "neutral", "off", "off_buy", "off_sell")
BAR_COLS = ("open", "high", "low", "close", "volume", "prints", "buy", "sell", "off",
            "min_delta", "max_delta", "sweep_buy", "sweep_sell", "buy_quote", "sell_quote")
BLOCK_COLS = ("t", "p", "s", "side", "off")
SWEEP_COLS = ("t", "side", "s", "notional", "p_low", "p_high", "prints")


@dataclass
class Session:
    """One session of one symbol, reduced. Arrays are sorted by minute."""
    symbol: str
    day: date
    tick: float
    until_ns: int
    complete: bool
    grid_minute: np.ndarray = field(default_factory=lambda: np.empty(0, np.int16))
    grid_k: np.ndarray = field(default_factory=lambda: np.empty(0, np.int64))
    grid: dict[str, np.ndarray] = field(default_factory=dict)
    bar_minute: np.ndarray = field(default_factory=lambda: np.empty(0, np.int16))
    bars: dict[str, np.ndarray] = field(default_factory=dict)
    blocks: dict[str, np.ndarray] = field(default_factory=dict)
    sweeps: dict[str, np.ndarray] = field(default_factory=dict)
    prints: int = 0
    dropped: int = 0
    quotes: int = 0
    last_price: float | None = None
    last_sign: int = 0
    #: NBBO midpoint at the end of each session minute (NaN = no two-sided quote / not read yet)
    mid: np.ndarray = field(default_factory=lambda: np.full(SESSION_MINUTES, np.nan))

    @property
    def empty(self) -> bool:
        return len(self.bar_minute) == 0


def _empty_cols(cols, dtype=float) -> dict[str, np.ndarray]:
    return {c: np.empty(0, dtype) for c in cols}


def reduce_prints(pr: Prints, side: np.ndarray, day: date, tick: float,
                  by_quote: np.ndarray | None = None) -> dict:
    """Signed prints of (part of) a session → grid, bars, blocks, sweeps."""
    start_ns = int(session_bounds(day)[0].timestamp() * 1e9)
    if by_quote is None:
        by_quote = np.zeros(len(pr.t), np.uint8)
    args = (np.ascontiguousarray(pr.t, np.int64), np.ascontiguousarray(pr.p, np.float64),
            np.ascontiguousarray(pr.s, np.float64), np.ascontiguousarray(pr.off, np.uint8),
            np.ascontiguousarray(pr.sweep, np.uint8), np.ascontiguousarray(side, np.int8),
            np.ascontiguousarray(by_quote, np.uint8), start_ns, float(tick))
    if _native is not None:
        r = _native.reduce(*args, SESSION_MINUTES, BLOCK_KEEP, SWEEP_KEEP, SWEEP_GAP_NS)
        blocks = {c: r[f"block_{c}"] for c in BLOCK_COLS}
        blocks["off"] = blocks["off"].astype(bool)
        return {"grid_minute": r["grid_minute"], "grid_k": r["grid_k"],
                "grid": {c: r[f"grid_{c}"] for c in GRID_COLS},
                "bar_minute": r["bar_minute"], "bars": {c: r[f"bar_{c}"] for c in BAR_COLS},
                "blocks": blocks, "sweeps": {c: r[f"sweep_{c}"] for c in SWEEP_COLS}}
    return _reduce_numpy(*args)


def _reduce_numpy(t, p, s, off, sw, sd, q, start_ns: int, tick: float) -> dict:
    """Twin of bt_native.sip.reduce."""
    off, sw, q = off.astype(bool), sw.astype(bool), q.astype(bool)
    order = np.argsort(t, kind="stable")
    t, p, s, off, sw, sd, q = t[order], p[order], s[order], off[order], sw[order], sd[order], q[order]
    minute = (t - start_ns) // 60_000_000_000
    m_ok = (minute >= 0) & (minute < SESSION_MINUTES)
    t, p, s, off, sw, sd, q, minute = (t[m_ok], p[m_ok], s[m_ok], off[m_ok], sw[m_ok], sd[m_ok],
                                       q[m_ok], minute[m_ok])
    out = {"grid_minute": np.empty(0, np.int16), "grid_k": np.empty(0, np.int64), "grid": _empty_cols(GRID_COLS),
           "bar_minute": np.empty(0, np.int16), "bars": _empty_cols(BAR_COLS),
           "blocks": {"t": np.empty(0, np.int64), "p": np.empty(0), "s": np.empty(0),
                      "side": np.empty(0, np.int8), "off": np.empty(0, bool)},
           "sweeps": {"t": np.empty(0, np.int64), "side": np.empty(0, np.int8), "s": np.empty(0),
                      "notional": np.empty(0), "p_low": np.empty(0), "p_high": np.empty(0),
                      "prints": np.empty(0, np.int32)}}
    if len(t) == 0:
        return out
    k = np.floor(p / tick + 1e-6).astype(np.int64)
    buy = np.where(sd > 0, s, 0.0)
    sell = np.where(sd < 0, s, 0.0)
    neutral = np.where(sd == 0, s, 0.0)
    offv = np.where(off, s, 0.0)

    # grid: (minute, k)
    k0 = int(k.min())
    span = int(k.max()) - k0 + 1
    key = minute.astype(np.int64) * span + (k - k0)
    ukey, inv = np.unique(key, return_inverse=True)
    out["grid_minute"] = (ukey // span).astype(np.int16)
    out["grid_k"] = (ukey % span + k0).astype(np.int64)
    out["grid"] = {
        "buy": np.bincount(inv, buy), "sell": np.bincount(inv, sell), "neutral": np.bincount(inv, neutral),
        "off": np.bincount(inv, offv), "off_buy": np.bincount(inv, np.where(off, buy, 0.0)),
        "off_sell": np.bincount(inv, np.where(off, sell, 0.0)),
    }

    # bars: one per minute
    um, starts = np.unique(minute, return_index=True)
    ends = np.append(starts[1:], len(t))
    signed = buy - sell
    cs = np.cumsum(signed)
    base = np.where(starts > 0, cs[np.maximum(starts - 1, 0)], 0.0)
    rel = cs - np.repeat(base, ends - starts)
    out["bar_minute"] = um.astype(np.int16)
    out["bars"] = {
        "open": p[starts], "close": p[ends - 1],
        "high": np.maximum.reduceat(p, starts), "low": np.minimum.reduceat(p, starts),
        "volume": np.add.reduceat(s, starts), "prints": (ends - starts).astype(float),
        "buy": np.add.reduceat(buy, starts), "sell": np.add.reduceat(sell, starts),
        "off": np.add.reduceat(offv, starts),
        "min_delta": np.minimum(np.minimum.reduceat(rel, starts), 0.0),
        "max_delta": np.maximum(np.maximum.reduceat(rel, starts), 0.0),
        "sweep_buy": np.add.reduceat(np.where(sw & (sd > 0), s, 0.0), starts),
        "sweep_sell": np.add.reduceat(np.where(sw & (sd < 0), s, 0.0), starts),
        "buy_quote": np.add.reduceat(np.where(q & (sd > 0), s, 0.0), starts),
        "sell_quote": np.add.reduceat(np.where(q & (sd < 0), s, 0.0), starts),
    }

    notional = p * s
    big = notional >= BLOCK_KEEP
    out["blocks"] = {"t": t[big], "p": p[big], "s": s[big], "side": sd[big], "off": off[big]}

    # sweeps: consecutive F prints on one side within SWEEP_GAP_NS
    si = np.nonzero(sw)[0]
    if len(si):
        st, ss, sp, sside = t[si], s[si], p[si], sd[si]
        new = np.ones(len(si), dtype=bool)
        new[1:] = (np.diff(st) > SWEEP_GAP_NS) | (sside[1:] != sside[:-1])
        g = np.cumsum(new) - 1
        gs = np.nonzero(new)[0]
        size = np.bincount(g, ss)
        notional_g = np.bincount(g, ss * sp)
        keep = notional_g >= SWEEP_KEEP
        out["sweeps"] = {
            "t": st[gs][keep], "side": sside[gs][keep], "s": size[keep], "notional": notional_g[keep],
            "p_low": np.minimum.reduceat(sp, gs)[keep], "p_high": np.maximum.reduceat(sp, gs)[keep],
            "prints": np.bincount(g)[keep].astype(np.int32),
        }
    return out


def _cat(a: dict, b: dict) -> dict:
    return {k: np.concatenate([a.get(k, np.empty(0, b[k].dtype)), b[k]]) for k in b}


def merge(sess: Session, part: dict) -> None:
    """Add a later part of the session (minutes after `sess.until_ns`)."""
    sess.grid_minute = np.concatenate([sess.grid_minute, part["grid_minute"]])
    sess.grid_k = np.concatenate([sess.grid_k, part["grid_k"]])
    sess.grid = _cat(sess.grid, part["grid"])
    sess.bar_minute = np.concatenate([sess.bar_minute, part["bar_minute"]])
    sess.bars = _cat(sess.bars, part["bars"])
    sess.blocks = _cat(sess.blocks, part["blocks"])
    sess.sweeps = _cat(sess.sweeps, part["sweeps"])


# ── Files ─────────────────────────────────────────────────────────────────────

def _path(symbol: str, day: date) -> Path:
    return CACHE_DIR / symbol.upper() / f"{day.isoformat()}.npz"


def save(sess: Session) -> None:
    path = _path(sess.symbol, sess.day)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {"format": FORMAT, "symbol": sess.symbol, "day": sess.day.isoformat(), "tick": sess.tick,
            "until_ns": sess.until_ns, "complete": sess.complete, "prints": sess.prints,
            "dropped": sess.dropped, "quotes": sess.quotes, "last_price": sess.last_price,
            "last_sign": sess.last_sign, "saved": time.time()}
    arrays = {"grid_minute": sess.grid_minute, "grid_k": sess.grid_k, "bar_minute": sess.bar_minute,
              "mid": sess.mid,
              **{f"g_{k}": v for k, v in sess.grid.items()}, **{f"b_{k}": v for k, v in sess.bars.items()},
              **{f"k_{k}": v for k, v in sess.blocks.items()}, **{f"w_{k}": v for k, v in sess.sweeps.items()}}
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, meta=np.array(json.dumps(meta)), **arrays)
    tmp.replace(path)
    if sess.complete:
        sip_archive.put(path, sess.symbol, sess.day)
    _prune(sess.symbol)


def read_header(path: Path) -> dict | None:
    """What a session file says of itself; None when missing, unreadable or of another FORMAT."""
    try:
        with np.load(path, allow_pickle=False) as z:
            meta = json.loads(str(z["meta"]))
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as exc:
        warn_unless_absent(log, exc, "saved session unreadable %s", path)
        return None
    return meta if meta.get("format") == FORMAT else None


def load(symbol: str, day: date) -> Session | None:
    """The session as filed: this machine's when it is whole, else the Drive's finished one,
    else what this machine has of it."""
    here = _read(_path(symbol, day))
    if here is not None and here.complete:
        return here
    if day.isoformat() in sip_archive.held_days(symbol):
        shared = sip_archive.path_of(symbol, day)
        there = _read(shared) if shared else None
        if there is not None and there.complete:
            return there
    return here


def _read(path: Path) -> Session | None:
    if not path.exists():
        return None
    try:
        with np.load(path, allow_pickle=False) as z:
            meta = json.loads(str(z["meta"]))
            if meta.get("format") != FORMAT:
                return None
            pick = lambda pre: {k[len(pre):]: z[k] for k in z.files if k.startswith(pre)}  # noqa: E731
            return Session(
                symbol=meta["symbol"], day=date.fromisoformat(meta["day"]), tick=float(meta["tick"]),
                until_ns=int(meta["until_ns"]), complete=bool(meta["complete"]),
                grid_minute=z["grid_minute"], grid_k=z["grid_k"], grid=pick("g_"),
                bar_minute=z["bar_minute"], bars=pick("b_"), blocks=pick("k_"), sweeps=pick("w_"),
                prints=int(meta["prints"]), dropped=int(meta["dropped"]), quotes=int(meta["quotes"]),
                last_price=meta.get("last_price"), last_sign=int(meta.get("last_sign") or 0),
                mid=z["mid"],
            )
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as exc:
        log.warning("sip_prints: unreadable %s (%s) — pulled again", path.name, exc)
        return None


def _prune(symbol: str) -> None:
    """With the Drive: SIP_KEEP_DAYS sessions here, and never one the Drive has not got.
    Without it this is the only copy, so it keeps what the Drive would."""
    folder = CACHE_DIR / symbol.upper()
    files = sorted(folder.glob("????-??-??.npz"))
    if sip_archive.root() is None:
        old_files = files[:-max(config.SIP_KEEP_DAYS, config.SIP_ARCHIVE_DAYS)]
    else:
        sent = sip_archive.held_days(symbol)
        old_files = [p for p in files[:-config.SIP_KEEP_DAYS] if p.stem in sent] + files[:-config.SIP_ARCHIVE_DAYS]
    for old in dict.fromkeys(old_files):
        try:
            old.unlink()
        except OSError:
            pass


# ── Pulling ───────────────────────────────────────────────────────────────────

#: Pages a slice should hold at the density of the first page, and its bounds in minutes.
SLICE_PAGES = 3
SLICE_MIN, SLICE_MAX = 2.0, 30.0
#: Slices of one range in flight at once, so a busy stock leaves room for the next job's.
SLICES_AHEAD = 6
_page_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="sip-page")
#: The session in progress has threads of its own.
_urgent_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sip-page-now")
_count_lock = threading.Lock()


def _to_ns(t: datetime) -> int:
    whole = t.replace(microsecond=0)
    return int(whole.timestamp()) * 1_000_000_000 + t.microsecond * 1000


def _trim(rows: list[dict], end_ns: int) -> list[dict]:
    """Rows before `end_ns` — the API's `end` is inclusive, ours is not."""
    n = len(rows)
    while n and int(_ns([rows[n - 1]["t"]])[0]) >= end_ns:
        n -= 1
    return rows if n == len(rows) else rows[:n]


def _cut(first: list[dict], start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """The rest of [start, end) after a full first page, as slices of about SLICE_PAGES."""
    last = datetime.fromtimestamp(int(_ns([first[-1]["t"]])[0]) // 1_000_000 / 1000, timezone.utc)
    if last <= start:
        return []
    size = (last - start) * SLICE_PAGES
    size = min(max(size, timedelta(minutes=SLICE_MIN)), timedelta(minutes=SLICE_MAX))
    out, a = [], last
    while a < end:
        b = min(a + size, end)
        out.append((a, b))
        a = b
    return out


def _collect(kind: str, symbol: str, start: datetime, end: datetime, job: dict, parse, urgent: bool) -> list:
    """Every row of [start, end) through `parse`, page by page, in time order. A range
    of more than one page is read in time slices side by side."""
    def read(rows: list[dict], end_ns: int):
        with _count_lock:
            job["pages"] += 1
            job["quotes" if kind == "quotes" else "prints"] += len(rows)
        return parse(_trim(rows, end_ns))

    def whole(a: datetime, b: datetime) -> list:
        return [read(rows, _to_ns(b)) for rows in alpaca_client.pages(kind, symbol, a, b, urgent=urgent)]

    chain = alpaca_client.pages(kind, symbol, start, end, urgent=urgent)
    first = next(chain, None)
    if first is None:
        return []
    slices = _cut(first, start, end) if len(first) >= alpaca_client.PAGE_LIMIT else []
    if len(slices) < 2:      # one page, or so little left that a chain is as good
        return [read(first, _to_ns(end))] + [read(rows, _to_ns(end)) for rows in chain]
    out = [read(first, _to_ns(slices[0][0]))]
    pool = _urgent_pool if urgent else _page_pool
    todo, flying = deque(slices), deque()
    while todo or flying:
        while todo and len(flying) < SLICES_AHEAD:
            flying.append(pool.submit(call_origin.carry(whole), *todo.popleft()))
        out += flying.popleft().result()
    return out


def _pull_quotes(symbol: str, start: datetime, end: datetime, job: dict,
                 urgent: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    parts = _collect("quotes", symbol, start, end, job, parse_quotes, urgent)
    if not parts:
        e = np.empty(0)
        return e.astype(np.int64), e, e
    return tuple(np.concatenate([q[i] for q in parts]) for i in range(3))  # type: ignore[return-value]


def extend(sess: Session, pr: Prints, qt: np.ndarray, bid: np.ndarray, ask: np.ndarray,
           end_ns: int, new_quotes: int | None = None) -> Session:
    """`sess` with the prints of [sess.until_ns, end_ns) added — a new object, so a
    reader holding the old one never sees half of it. `pr` sorted by time; the quotes
    start before the first print (the one in force then decides its side)."""
    s_start, s_end = session_bounds(sess.day)
    start_ns, from_ns = _to_ns(s_start), sess.until_ns
    out = replace(sess, mid=sess.mid.copy())
    if out.empty:
        out.tick = price_tick(pr.p)
    side, by_quote, last_tick = sign_prints(pr, qt, bid, ask, sess.last_price, sess.last_sign)
    merge(out, reduce_prints(pr, side, sess.day, out.tick, by_quote))
    m0 = max(0, (from_ns - start_ns) // 60_000_000_000)
    m1 = min(SESSION_MINUTES, (end_ns - start_ns) // 60_000_000_000)
    if m1 > m0:
        out.mid[m0:m1] = minute_mids(qt, bid, ask, start_ns, m0, m1)
    out.until_ns = end_ns
    out.complete = end_ns >= _to_ns(s_end)
    out.prints += len(pr.t)
    out.dropped += pr.dropped
    out.quotes += len(qt) if new_quotes is None else new_quotes
    if len(pr.p):
        out.last_price = float(pr.p[-1])
        out.last_sign = last_tick   # the tick rule's state, not the last side
    return out


def pull(symbol: str, day: date, job: dict | None = None, now: datetime | None = None) -> Session:
    """Read the session from Alpaca (or top up the part after what is stored)."""
    job = job if job is not None else {"pages": 0, "quotes": 0, "prints": 0}
    urgent = bool(job.get("current"))
    s_start, s_end = session_bounds(day)
    limit = alpaca_client.latest_end(now)
    # Whole minutes only, so a minute is never split between two pulls.
    end = min(s_end, limit.replace(second=0, microsecond=0))
    sess = load(symbol, day)
    if sess is not None and (sess.complete or sess.until_ns >= int(end.timestamp() * 1e9)):
        return sess
    frm = datetime.fromtimestamp(sess.until_ns / 1e9, timezone.utc) if sess else s_start
    if end <= frm:
        return sess or Session(symbol, day, 0.01, int(frm.timestamp() * 1e9), end >= s_end)
    # Quotes and trades are read side by side.
    quotes_f = _side_pool.submit(call_origin.carry(_pull_quotes), symbol, frm - QUOTE_LEAD, end, job, urgent)
    end_ns = int(end.timestamp() * 1e9)
    parts: list[Prints] = _collect("trades", symbol, frm, end, job, parse_trades, urgent)
    qt, bid, ask = quotes_f.result()
    pr = Prints(*(np.concatenate([getattr(x, f) for x in parts]) if parts else np.empty(0, dt)
                  for f, dt in (("t", np.int64), ("p", float), ("s", float), ("off", bool),
                                ("sweep", bool), ("auction", bool))),
                dropped=sum(x.dropped for x in parts)).sorted()
    if sess is None:
        sess = Session(symbol.upper(), day, 0.01, int(s_start.timestamp() * 1e9), False)
    sess = extend(sess, pr, qt, bid, ask, end_ns)
    commit(sess)
    return sess


# ── Background jobs ───────────────────────────────────────────────────────────

#: Sessions pulled at once. The session in progress goes first; then a symbol with
#: nothing running before a second session of one that has, then the symbol asked for
#: last — a busy stock (minutes a session) must not keep a quiet one (seconds)
#: waiting behind four of its days.
WORKERS = 3
#: Workers that take nothing but the session in progress: with every other one minutes
#: deep in an old session, today's top-up would wait for the first to finish.
CURRENT_WORKERS = 1
#: The quotes of each running session (one per worker).
_side_pool = ThreadPoolExecutor(max_workers=WORKERS + CURRENT_WORKERS, thread_name_prefix="sip-q")
_wake = threading.Condition()
_running_syms: Counter[str] = Counter()
_workers: list[threading.Thread] = []
_jobs: dict[tuple[str, date], dict] = {}
_lock = threading.Lock()
_mem: dict[tuple[str, date], Session] = {}
#: Sessions kept decoded (1–6 MB each), least recently used dropped first. Without a limit a
#: watchlist of 90-session studies would hold gigabytes.
MEM_SESSIONS = 160
#: A session in progress is topped up at most this often. Below the chart's 60 s poll:
#: at 60 the file was always a few seconds too young, and every second poll did nothing.
TOPUP_S = 45
#: Set by sip_stream.py: `covers(symbol, day)` and `view(symbol, day)`.
live_source = None
_save_lock = threading.Lock()
#: A failed pull waits this long before it is tried again.
RETRY_S = 300


def held(symbol: str, day: date) -> Session | None:
    """The session as stored (memory, then file), without asking for anything."""
    key = (symbol.upper(), day)
    with _lock:
        sess = _mem.pop(key, None)
        if sess is not None:
            _mem[key] = sess            # used now: last to be dropped
    if sess is None:
        sess = load(*key)
        if sess is not None:
            sess = _keep(sess)
    return sess


def _keep(sess: Session) -> Session:
    """Remember `sess` unless what is held already reaches further; the one held."""
    key = (sess.symbol.upper(), sess.day)
    with _lock:
        cur = _mem.get(key)
        if cur is not None and cur.until_ns >= sess.until_ns:
            return cur
        _mem.pop(key, None)
        _mem[key] = sess
        if len(_mem) > MEM_SESSIONS:    # one in progress stays: its file may be a minute behind
            for old in [k for k, s in _mem.items() if s.complete and k != key][: len(_mem) - MEM_SESSIONS]:
                del _mem[old]
        return sess


def commit(sess: Session) -> None:
    """Remember and file an extended session. REST and the stream may both extend one:
    the one that reaches further stays, and they never write the file at once."""
    with _save_lock:
        if _keep(sess) is sess:
            save(sess)


def in_progress(day: date, now: datetime | None = None) -> bool:
    """Is `day` the session under way, on the clock of what the plan may read?
    (With half an hour after the close, for its last minutes.)"""
    start, end = session_bounds(day)
    return start <= alpaca_client.latest_end(now) < end + timedelta(minutes=30)


def _next_job(current_only: bool = False) -> tuple[str, date, dict]:
    """The queued session to pull next: anything a page asked for before what is fetched
    ahead (`behind`); then the one in progress (a top-up before a first
    pull), then a symbol not being pulled, then the one asked for most recently, its
    newest day first."""
    with _wake:
        while True:
            with _lock:
                queued = [(k, j) for k, j in _jobs.items()
                          if j["state"] == "queued" and (j.get("current") or not current_only)]
            if queued:
                (sym, day), job = max(queued, key=lambda kj: (
                    not kj[1].get("behind"),
                    bool(kj[1].get("current")), bool(kj[1].get("topup")),
                    _running_syms[kj[0][0]] == 0, kj[1].get("asked", 0.0), kj[0][1]))
                job["state"] = "running"
                _running_syms[sym] += 1
                return sym, day, job
            _wake.wait(timeout=30)


def _worker(current_only: bool) -> None:
    while True:
        sym, day, job = _next_job(current_only)
        try:
            job["run"](sym, day, job)
        finally:
            with _wake:
                _running_syms[sym] -= 1
                _wake.notify_all()


def _ensure_workers() -> None:
    with _wake:
        while len(_workers) < WORKERS + CURRENT_WORKERS:
            t = threading.Thread(target=_worker, args=(len(_workers) < CURRENT_WORKERS,),
                                 name=f"sip-{len(_workers)}", daemon=True)
            _workers.append(t)
            t.start()


def _run(symbol: str, day: date, job: dict) -> None:
    job["state"] = "running"
    try:
        _keep(pull(symbol, day, job))
        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001 — the reason goes to the answer, never kills the pool
        job["state"] = "error"
        job["error"] = str(exc)[:300]
        log.warning("sip_prints: %s %s failed: %s", symbol, day, exc)
    finally:
        job["finished"] = time.time()


def _queue(key: tuple[str, date], now: float, topup: bool) -> tuple[dict | None, bool]:
    """Queue a pull unless one is queued, running or failed a moment ago → (job, running)."""
    with _lock:
        job = _jobs.get(key)
        running = job is not None and job["state"] in ("queued", "running")
        failed_recently = job is not None and job["state"] == "error" and now - job.get("finished", 0) < RETRY_S
        if not running and not failed_recently:
            job = {"state": "queued", "pages": 0, "quotes": 0, "prints": 0, "started": now,
                   "current": in_progress(key[1]), "topup": topup, "run": call_origin.carry(_run)}
            _jobs[key] = job
            running = True
        if job is not None and job["state"] == "queued":
            job["asked"] = now
            job.pop("behind", None)     # a page waits for it now
        return job, running


def pull_behind(symbol: str, day: date) -> dict:
    """Queue a session nobody is waiting for, after everything a page asks (sip_archive.py).
    Returns its job; `state` ends as done or error."""
    key, now = (symbol.upper(), day), time.time()
    with _lock:
        job = _jobs.get(key)
        if job is None or job["state"] not in ("queued", "running"):
            job = _jobs[key] = {"state": "queued", "pages": 0, "quotes": 0, "prints": 0, "started": now,
                                "asked": now, "current": False, "topup": False, "behind": True,
                                "run": call_origin.carry(_run)}
    _wake_workers()
    return job


def _wake_workers() -> None:
    _ensure_workers()
    with _wake:
        _wake.notify_all()


def top_up(symbol: str, day: date) -> None:
    """Pull what is missing of a session now (the stream asks, to close its seam)."""
    sym = symbol.upper()
    _queue((sym, day), time.time(), held(sym, day) is not None)
    _wake_workers()


def sessions(symbol: str, days: list[date], live: bool = False) -> tuple[list[Session], dict]:
    """The sessions already held (newest last) and the state of the rest; pulls
    what is missing or stale in the background, newest first. `live` adds the minute
    in progress when the stream has it — for drawing; a study wants whole minutes."""
    sym = symbol.upper()
    ready: list[Session] = []
    state = {"pending": 0, "errors": [], "progress": []}
    now = time.time()
    for day in sorted(days, reverse=True):
        key = (sym, day)
        sess = held(sym, day)
        streamed = live_source is not None and live_source.covers(sym, day)
        if streamed and live:
            sess = live_source.view(sym, day) or sess
        fresh = streamed or (sess is not None and (sess.complete or now - _saved_at(sess) < TOPUP_S))
        if sess is not None:
            ready.append(sess)
        if fresh:
            continue
        job, running = _queue(key, now, sess is not None)
        if job is not None and job["state"] == "error":
            state["errors"].append({"day": day.isoformat(), "error": job.get("error")})
        if running and sess is None:
            state["pending"] += 1
            state["progress"].append({"day": day.isoformat(), "pages": job["pages"], "prints": job["prints"]})
    if state["pending"] or any(j["state"] == "queued" for j in list(_jobs.values())):
        _wake_workers()
    ready.sort(key=lambda x: x.day)
    return [s for s in ready if not s.empty], state


def _saved_at(sess: Session) -> float:
    try:
        return _path(sess.symbol, sess.day).stat().st_mtime
    except OSError:
        return 0.0


def jobs_snapshot() -> list[dict]:
    with _lock:
        return [{"symbol": k[0], "day": k[1].isoformat(),
                 **{x: v for x, v in j.items() if x not in ("started", "run", "asked")}}
                for k, j in _jobs.items()]


# ── Readers (pure, over Sessions) ─────────────────────────────────────────────

def nice_step(raw: float, floor: float) -> float:
    """Largest 1-2-5 step not above `raw`, never below the tick."""
    if raw <= floor:
        return floor
    exp = math.floor(math.log10(raw))
    base = 10.0 ** exp
    for m in (5, 2, 1):
        if m * base <= raw * (1 + 1e-9):
            return max(round(m * base, 10), floor)
    return max(base, floor)


def _rebin(k: np.ndarray, tick: float, step: float) -> np.ndarray:
    ratio = max(1, int(round(step / tick)))
    return np.floor_divide(k, ratio)


#: Minute-bar columns a candle is made of, in the kernel's order …
CANDLE_IN = ("open", "high", "low", "close", "volume", "prints", "buy", "sell", "off",
             "sweep_buy", "sweep_sell", "min_delta", "max_delta")
#: … and the candle's columns: the same, then the NBBO mid at its close (NaN = unknown).
CANDLE_COLS = ("open", "high", "low", "close", "volume", "trades", "buy", "sell", "off",
               "sweepBuy", "sweepSell", "minDelta", "maxDelta", "mid")


def _candle_cols(sess: Session, interval_min: int) -> tuple[np.ndarray, list[np.ndarray]]:
    """Candles of one session: their number from 09:30, and CANDLE_COLS."""
    args = (np.ascontiguousarray(sess.bar_minute, np.int16),
            [np.ascontiguousarray(sess.bars[c], np.float64) for c in CANDLE_IN],
            np.ascontiguousarray(sess.mid, np.float64), int(interval_min))
    if _native is not None:
        return _native.candles(*args)
    return _candles_numpy(*args)


def _candles_numpy(minute, cols, mid, m: int) -> tuple[np.ndarray, list[np.ndarray]]:
    """Twin of bt_native.sip.candles."""
    if not len(minute):
        return np.empty(0, np.int64), [np.empty(0) for _ in CANDLE_COLS]
    ids, starts, inv = np.unique(minute.astype(np.int64) // m, return_index=True, return_inverse=True)
    ends = np.append(starts[1:], len(minute))
    c = dict(zip(CANDLE_IN, cols))
    # bincount adds in order, one by one, as the kernel does; .sum() does not.
    sums = [np.bincount(inv, c[n]) for n in CANDLE_IN[4:11]]
    delta = c["buy"] - c["sell"]
    before = np.concatenate([np.concatenate([[0.0], np.cumsum(delta[a:b])[:-1]]) for a, b in zip(starts, ends)])
    return ids, [c["open"][starts], np.maximum.reduceat(c["high"], starts), np.minimum.reduceat(c["low"], starts),
                 c["close"][ends - 1], *sums,
                 np.minimum.reduceat(before + c["min_delta"], starts),
                 np.maximum.reduceat(before + c["max_delta"], starts),
                 mid[np.minimum((ids + 1) * m, len(mid)) - 1]]


#: Grid columns a price level is made of, in the kernel's order. `neutral` = no side
#: (the auction crosses); the footprint leaves it out, the volume profile counts it.
LEVEL_IN = ("buy", "sell", "off", "neutral")


def _level_cols(sess: Session, from_min: int, interval_min: int, step: float) -> tuple[np.ndarray, list[np.ndarray]]:
    """Price levels of the candles from `from_min` on, sorted by candle then price: the
    candle of each, and priceLow, priceHigh, buyVol, sellVol, offVol, neutralVol (rounded)."""
    args = (np.ascontiguousarray(sess.grid_minute, np.int16), np.ascontiguousarray(sess.grid_k, np.int64),
            [np.ascontiguousarray(sess.grid[c], np.float64) for c in LEVEL_IN],
            int(from_min), int(interval_min), max(1, int(round(step / sess.tick))), float(step))
    if _native is not None:
        return _native.levels(*args)
    return _levels_numpy(*args)


def _levels_numpy(minute, k, cols, from_min: int, m: int, ratio: int, step: float) -> tuple[np.ndarray, list[np.ndarray]]:
    """Twin of bt_native.sip.levels."""
    a = int(np.searchsorted(minute, from_min, side="left"))
    if a == len(minute):
        return np.empty(0, np.int64), [np.empty(0) for _ in range(len(LEVEL_IN) + 2)]
    cid = minute[a:].astype(np.int64) // m
    kk = np.floor_divide(k[a:], ratio)
    k0 = int(kk.min())
    span = int(kk.max()) - k0 + 1
    ukey, inv = np.unique(cid * span + (kk - k0), return_inverse=True)
    lv = ukey % span + k0
    return ukey // span, [np.round(lv * step, 8), np.round((lv + 1) * step, 8),
                          *(np.round(np.bincount(inv, c[a:]), 4) for c in cols)]


#: Most an off-exchange print may stand from the exchanges' own range, as a share of the price.
STRAY_SHARE = 0.003


def without_strays(sess: Session) -> Session:
    """The session without off-exchange reports far from the market.

    A dealer may report a trade late or at a price agreed elsewhere; one minute had
    one 5 % above a stock that moved 0.2 %, and the candle got a wick to it. A trade on
    an exchange cannot leave the NBBO, so those are always kept. Measured 2026-12-23 on 23
    symbols (5,744 bars of 5 minutes) against Yahoo's: false wicks longer than a usual bar
    5.1 % → 1.0 % of the bars, no true high lost, 0.002 % of the volume off its price row.
    The bars' volume and sides stay whole; only prices and price rows change.
    """
    if sess.empty:
        return sess
    ohlc = ("open", "high", "low", "close")
    args = (np.ascontiguousarray(sess.grid_minute, np.int16), np.ascontiguousarray(sess.grid_k, np.int64),
            [np.ascontiguousarray(sess.grid[c], np.float64) for c in ("buy", "sell", "neutral", "off")],
            np.ascontiguousarray(sess.bar_minute, np.int16),
            [np.ascontiguousarray(sess.bars[c], np.float64) for c in ohlc], float(sess.tick))
    keep, prices = _native.clean(*args) if _native is not None else _clean_numpy(*args)
    keep = keep.astype(bool)
    if keep.all():
        return sess
    return replace(sess, grid_minute=sess.grid_minute[keep], grid_k=sess.grid_k[keep],
                   grid={c: v[keep] for c, v in sess.grid.items()}, bars={**sess.bars, **dict(zip(ohlc, prices))})


def _clean_numpy(minute, k, grid, bar_minute, bars, tick: float) -> tuple[np.ndarray, list[np.ndarray]]:
    """Twin of bt_native.sip.clean."""
    out = [b.copy() for b in bars]
    if not len(minute):
        return np.empty(0, np.uint8), out
    buy, sell, neutral, off = grid
    m = minute.astype(np.int64)
    n = int(m[-1]) + 1
    lit = buy + sell + neutral - off > 1e-6
    lo, hi = np.full(n + 2, np.inf), np.full(n + 2, -np.inf)
    np.minimum.at(lo, m[lit] + 1, k[lit])
    np.maximum.at(hi, m[lit] + 1, k[lit])
    a = np.minimum(np.minimum(lo[:-2], lo[1:-1]), lo[2:])
    z = np.maximum(np.maximum(hi[:-2], hi[1:-1]), hi[2:])
    known = a <= z
    usual = float(np.median(z[known] - a[known])) if known.any() else 0.0
    room = np.minimum(STRAY_SHARE * k.astype(np.float64), usual)
    keep = lit | ~known[m] | ((k >= a[m] - room) & (k <= z[m] + room))
    for b in np.flatnonzero(np.isin(bar_minute, minute[~keep])):
        r0, r1 = np.searchsorted(minute, bar_minute[b], "left"), np.searchsorted(minute, bar_minute[b], "right")
        held = np.flatnonzero(keep[r0:r1]) + r0
        if len(held):
            low = np.round(k[held[0]] * tick, 8) if held[0] > r0 else bars[2][b]
            high = np.round(k[held[-1]] * tick, 8) if held[-1] + 1 < r1 else bars[1][b]
        else:  # nothing but strays: the edge of the market nearest to them
            low = high = np.round(min(max(k[r0], a[m[r0]]), z[m[r0]]) * tick, 8)
        out[0][b] = min(max(bars[0][b], low), high)
        out[1][b], out[2][b] = high, low
        out[3][b] = min(max(bars[3][b], low), high)
    return keep.astype(np.uint8), out


def candles(sessions_: list[Session], interval_min: int) -> list[dict]:
    """Bars of `interval_min` minutes (aligned on 09:30) over the sessions."""
    out = []
    for sess in sessions_:
        ids, cols = _candle_cols(sess, interval_min)
        times = wall_ms(sess.day, np.asarray(ids) * interval_min).tolist()
        for cid, at, *row in zip(ids.tolist(), times, *(c.tolist() for c in cols)):
            c = {"session": sess, "cid": cid, "openTime": at, **dict(zip(CANDLE_COLS, row))}
            c["trades"] = int(c["trades"])
            out.append(c)
    return out


def footprint(sessions_: list[Session], interval_min: int, limit: int, buckets: int,
              tail: int | None = None) -> dict:
    """The crypto footprint's shape (`FootprintData`) from SIP sessions. `tail` = only the
    last candles, on the grid the whole set has (what the live stream sends)."""
    sessions_ = [without_strays(s) for s in sessions_]
    cs = candles(sessions_, interval_min)[-limit:]
    if not cs:
        return {"step": 0.0, "candles": []}
    tick = max(s.tick for s in sessions_)
    ranges = [c["high"] - c["low"] for c in cs if c["high"] > c["low"]]
    step = nice_step(float(np.median(ranges)) / (buckets * 2), tick) if ranges else tick
    if tail:
        cs = cs[-tail:]
    by_session: dict[date, dict[int, dict]] = {}
    for c in cs:
        by_session.setdefault(c["session"].day, {})[c["cid"]] = c
    for sess in sessions_:
        want = by_session.get(sess.day)      # the last candles, so from one minute to the end
        if not want:
            continue
        ids, cols = _level_cols(sess, min(want) * interval_min, interval_min, step)
        for cid, lo, hi, buy, sell, off, neutral in zip(ids.tolist(), *(c.tolist() for c in cols)):
            want[cid].setdefault("levels", []).append(
                {"priceLow": lo, "priceHigh": hi, "buyVol": buy, "sellVol": sell, "offVol": off,
                 "neutralVol": neutral})
    out = []
    for c in cs:
        vol = c["volume"]
        signed = c["buy"] + c["sell"]
        out.append({
            "openTime": c["openTime"], "open": c["open"], "high": c["high"], "low": c["low"], "close": c["close"],
            "volume": round(vol, 4), "trades": c["trades"], "levels": c.get("levels", []),
            "totalBuyVol": round(c["buy"], 4), "totalSellVol": round(c["sell"], 4),
            "offVol": round(c["off"], 4),
            "coverage": round(signed / vol, 4) if vol > 0 else None,
            "minDelta": round(c["minDelta"], 4), "maxDelta": round(c["maxDelta"], 4),
            "sweepBuyVol": round(c["sweepBuy"], 4), "sweepSellVol": round(c["sweepSell"], 4),
        })
    return {"step": step, "candles": out}


def profile(sess: Session) -> dict | None:
    """The session's volume by price from every print — the shape of
    `day_profile.build`, plus the off-exchange share per level."""
    import day_profile

    if sess.empty:
        return None
    b = sess.bars
    low, high = float(b["low"].min()), float(b["high"].max())
    step = max(day_profile.fine_step(low, high), sess.tick)
    kk = _rebin(sess.grid_k, sess.tick, step)
    k0 = int(kk.min())
    n = int(kk.max()) - k0 + 1
    tot = sess.grid["buy"] + sess.grid["sell"] + sess.grid["neutral"]
    vol = np.bincount(kk - k0, tot, minlength=n)
    off = np.bincount(kk - k0, sess.grid["off"], minlength=n)
    buy = np.bincount(kk - k0, sess.grid["buy"], minlength=n)
    sell = np.bincount(kk - k0, sess.grid["sell"], minlength=n)
    poc, lo, hi = day_profile.value_area(vol)
    total = float(vol.sum())
    # Exact VWAP: Σ price × size from the grid (price = the tick's low edge, ≤ 1 tick off).
    px = sess.grid_k * sess.tick
    vwap = float((px * tot).sum() / tot.sum()) if tot.sum() > 0 else float("nan")
    r = lambda x: round(float(x), 6)  # noqa: E731
    nz = np.nonzero(vol > 0)[0]
    edge = lambda i: (k0 + i) * step  # noqa: E731
    return {
        "step": step,
        "levels": [[r(edge(i)), round(float(vol[i]), 2)] for i in nz],
        "levelsSide": [[r(edge(i)), round(float(buy[i]), 2), round(float(sell[i]), 2), round(float(off[i]), 2)]
                       for i in nz],
        "poc": r(edge(poc)), "vah": r(edge(hi) + step), "val": r(edge(lo)), "vwap": r(vwap),
        "high": r(high), "low": r(low), "open": r(b["open"][0]), "last": r(b["close"][-1]),
        "total": round(total, 2), "offTotal": round(float(off.sum()), 2),
        "offShare": round(float(off.sum()) / total, 4) if total > 0 else None,
        "bars": int(len(sess.bar_minute)),
        "from": datetime.combine(sess.day, dtime(9, 30)).isoformat(),
        "to": (datetime.combine(sess.day, dtime(9, 30)) + timedelta(minutes=int(sess.bar_minute[-1]))).isoformat(),
    }


def dark(sessions_: list[Session], top: int, block_min: float, sweep_min: float, max_events: int = 300) -> dict:
    """Off-exchange volume by price over the sessions (the heaviest levels, kept
    apart from each other), and the block prints and sweeps above the floors."""
    if not sessions_:
        return {"step": 0.0, "levels": [], "blocks": [], "sweeps": [], "days": []}
    last = float(sessions_[-1].bars["close"][-1])
    tick = max(s.tick for s in sessions_)
    step = nice_step(last * 0.0005, tick)
    ks, offs, obuy, osell, day_of = [], [], [], [], []
    days_out = []
    for i, sess in enumerate(sessions_):
        g = sess.grid
        keep = g["off"] > 0
        ks.append(_rebin(sess.grid_k[keep], sess.tick, step))
        offs.append(g["off"][keep])
        obuy.append(g["off_buy"][keep])
        osell.append(g["off_sell"][keep])
        day_of.append(np.full(int(keep.sum()), i, dtype=np.int32))
        vol = float(sess.bars["volume"].sum())
        days_out.append({"day": sess.day.isoformat(), "volume": round(vol, 2),
                         "off": round(float(sess.bars["off"].sum()), 2),
                         "offShare": round(float(sess.bars["off"].sum()) / vol, 4) if vol > 0 else None,
                         "complete": sess.complete})
    k = np.concatenate(ks) if ks else np.empty(0, np.int64)
    levels = []
    if len(k):
        off_all = np.concatenate(offs)
        k0 = int(k.min())
        n = int(k.max()) - k0 + 1
        vol = np.bincount(k - k0, off_all, minlength=n)
        vb = np.bincount(k - k0, np.concatenate(obuy), minlength=n)
        vs = np.bincount(k - k0, np.concatenate(osell), minlength=n)
        di = np.concatenate(day_of)
        total = float(vol.sum())
        taken = np.zeros(n, dtype=bool)
        gap = 3
        for i in np.argsort(vol)[::-1]:
            if len(levels) >= top or vol[i] <= 0:
                break
            if taken[max(0, i - gap): i + gap + 1].any():
                continue
            taken[i] = True
            on_days = sorted({int(d) for d in np.unique(di[(k - k0) == i])})
            levels.append({
                "price": round((k0 + i + 0.5) * step, 6), "priceLow": round((k0 + i) * step, 6),
                "priceHigh": round((k0 + i + 1) * step, 6), "offVol": round(float(vol[i]), 2),
                "share": round(float(vol[i]) / total, 4) if total > 0 else None,
                "buyVol": round(float(vb[i]), 2), "sellVol": round(float(vs[i]), 2),
                "days": [sessions_[d].day.isoformat() for d in on_days],
            })
    blocks, sweeps = [], []
    for sess in sessions_:
        off_ns = _wall_offset_ns(sess.day)
        bk = sess.blocks
        notional = bk["p"] * bk["s"]
        for j in np.nonzero(notional >= block_min)[0]:
            blocks.append({"time": int((int(bk["t"][j]) + off_ns) // 1_000_000), "price": float(bk["p"][j]),
                           "size": float(bk["s"][j]), "notional": round(float(notional[j]), 2),
                           "side": int(bk["side"][j]), "off": bool(bk["off"][j])})
        sw = sess.sweeps
        for j in np.nonzero(sw["notional"] >= sweep_min)[0]:
            sweeps.append({"time": int((int(sw["t"][j]) + off_ns) // 1_000_000), "side": int(sw["side"][j]),
                           "size": float(sw["s"][j]), "notional": round(float(sw["notional"][j]), 2),
                           "priceLow": float(sw["p_low"][j]), "priceHigh": float(sw["p_high"][j]),
                           "prints": int(sw["prints"][j])})
    blocks = sorted(sorted(blocks, key=lambda x: -x["notional"])[:max_events], key=lambda x: x["time"])
    sweeps = sorted(sorted(sweeps, key=lambda x: -x["notional"])[:max_events], key=lambda x: x["time"])
    return {"step": step, "levels": levels, "blocks": blocks, "sweeps": sweeps, "days": days_out}


def _wall_offset_ns(day: date) -> int:
    """UTC ns → exchange wall clock ns (as if UTC) for `day`."""
    off = datetime.combine(day, dtime(12, 0), ET).utcoffset() or timedelta(0)
    return int(off.total_seconds() * 1e9)
