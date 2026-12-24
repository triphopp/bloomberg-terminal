"""Signed order flow from recorded prints, and the dealer-hedging test.

The question
------------
GEX (analytics/gex.py) assumes dealers are long calls and short puts — open
interest does not say who holds what. If dealers carry net gamma Γ, keeping
delta-neutral makes them trade −Γ·ΔS after a move: against it when long gamma,
with it when short. That flow lands in the stock's tape after the move. So:

    f[k+1] = a + b · r[k] + c · f[k] + e        (day fixed effects)

r = the bar's log return (bp), f = the bar's signed volume ÷ its volume (−1…1).
`b` is how order flow in the next bar leans on the move just made. On days the
GEX convention calls long gamma, hedging pushes b down; on short-gamma days,
up. If b does not differ between the two groups, the convention's sign tells
nothing about this stock's tape — that is the finding, not a failure.

What it cannot do
-----------------
It cannot tell a hedge from any other order: momentum and stop orders lean the
same way as short gamma, leveraged-ETF rebalancing too (into the close), and
mean-reverting market making leans like long gamma. Index products are hedged
largely in futures, off this tape. It gives ONE number per stock (dealer gamma
near spot, as the tape sees it), never a sign per strike, and it needs many
days: below MIN_DAYS it reports what it has and says it is not enough. It is a
check on an assumption, never a direction or a trade.

Signing a print
---------------
Webull's side when it has one (B = buyer lifted the offer, S = seller hit the
bid); else the tick rule (up from the last different price = buy, down = sell,
unchanged = the last such sign). `flow="quote"` uses only Webull-sided prints;
`flow="all"` adds the tick-rule ones (INTC 2026-12-02: 93% unsided — quote-only
there is a thin sample).

Source (2026-12-18)
-------------------
`source="webull"` = the recorder's prints (tape_store.py: Webull's side, the
last ~1000 prints a pull, holes between pulls). `source="sip"` = every print of
the session from Alpaca's SIP (sip_prints.py: all venues, no holes, signed by the
NBBO quote rule — `quote` = the NBBO decided it, `tick` = the tick rule at the
midpoint or with no usable quote), on the days with a GEX reading (gex_log.py).
A SIP day not pulled yet is queued and left out until it is held. SIP bars are
whole minutes (bar_s a multiple of 60). `resolve_source("auto")` = SIP: the
recorder stopped on 2026-12-24 and its days are kept only to compare.

Engine
------
Signing and bars run in the Rust kernel `bt_native.tape` (src/tape.rs) when it
is built — the tick rule is a recursion over up to millions of prints a day —
else in the numpy twin `_bars_numpy`, same numbers (tests/test_tape_native.py).
The regression is over a few thousand bars: numpy.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timezone

import numpy as np

import sip_prints
import tape_store
import us_session
from native_ext import load_logged

#: Version of the `tape` kernel calls this module makes (native/bt_native/src/tape.rs).
TAPE_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("tape", TAPE_KERNEL_VERSION)

COLUMNS = ("open", "high", "low", "close", "volume", "buyQuote", "sellQuote",
           "buyTick", "sellTick", "unsigned", "count")
SESSION_MINUTES = 390
#: Days per group below which the test says it has too little to go on.
MIN_DAYS = 20
#: Bars a single day needs before its own slope is shown.
MIN_BARS_DAY = 60


def engine() -> str:
    return "rust" if _native is not None else "numpy"


SOURCES = ("sip", "webull")


def resolve_source(source: str = "auto") -> str:
    """auto → SIP. `webull` = the prints recorded until 2026-12-24 (tape_store.py)."""
    if source == "auto":
        return "sip"
    if source not in SOURCES:
        raise ValueError(f"source must be auto or one of {SOURCES}")
    return source


def days(symbol: str, source: str = "webull") -> list[str]:
    """The days a test can read: `webull` = the recorded ones; SIP = the days with a GEX
    reading whose session is held — the rest are queued for a pull."""
    if source == "webull":
        return tape_store.print_days(symbol)
    stored = tape_store.days(symbol)
    if not stored:
        return stored
    held, _ = sip_prints.sessions(symbol, [date.fromisoformat(d) for d in stored])
    have = {s.day.isoformat() for s in held}
    return [d for d in stored if d in have]


def sip_state(symbol: str) -> dict:
    """What the SIP source still has to pull for this symbol's days with a GEX reading."""
    stored = tape_store.days(symbol)
    if not stored:
        return {"pending": 0, "progress": [], "errors": []}
    _, state = sip_prints.sessions(symbol, [date.fromisoformat(d) for d in stored])
    return {"pending": state.get("pending", 0), "progress": state.get("progress", []),
            "errors": state.get("errors", [])}


# ── bars ──────────────────────────────────────────────────────────────────────

def _bars_numpy(t, price, size, side, origin_ms: int, bar_ms: int, n_bars: int) -> tuple:
    """The twin of bt_native.tape.bars: same columns, same order of summation."""
    t = np.asarray(t, dtype=np.int64)
    price = np.asarray(price, dtype=np.float64)
    size = np.asarray(size, dtype=np.float64)
    side = np.asarray(side, dtype=np.uint8)
    ok = np.isfinite(price) & (price > 0) & np.isfinite(size) & (size > 0)
    t, price, size, side = t[ok], price[ok], size[ok], side[ok]
    nan = np.full(n_bars, np.nan)
    if not len(t) or n_bars <= 0:
        return (nan, nan.copy(), nan.copy(), nan.copy(), *(np.zeros(n_bars) for _ in range(7)))

    # tick rule: direction of each change, carried over zero ticks
    move = np.zeros(len(price), dtype=np.int8)
    move[1:] = np.sign(np.diff(price)).astype(np.int8)
    last = np.where(move != 0, np.arange(len(move)), 0)
    np.maximum.accumulate(last, out=last)
    tick = move[last]

    end = origin_ms + bar_ms * n_bars
    inside = (t >= origin_ms) & (t < end)
    k = (t[inside] - origin_ms) // bar_ms
    p, s, sd, tk = price[inside], size[inside], side[inside], tick[inside]

    def total(weight):
        return np.bincount(k, weights=weight, minlength=n_bars).astype(np.float64)

    quote = (sd == 1) | (sd == 2)
    zero = np.zeros_like(s)
    volume = total(s)
    buy_quote = total(np.where(sd == 1, s, zero))
    sell_quote = total(np.where(sd == 2, s, zero))
    buy_tick = total(np.where(~quote & (tk == 1), s, zero))
    sell_tick = total(np.where(~quote & (tk == -1), s, zero))
    unsigned = total(np.where(~quote & (tk == 0), s, zero))
    count = np.bincount(k, minlength=n_bars).astype(np.float64)

    open_, high, low, close = nan.copy(), nan.copy(), nan.copy(), nan.copy()
    if len(k):
        uniq, first = np.unique(k, return_index=True)
        last_i = len(k) - 1 - np.unique(k[::-1], return_index=True)[1]
        open_[uniq] = p[first]
        close[uniq] = p[last_i]
        high[uniq] = -np.inf
        low[uniq] = np.inf
        np.maximum.at(high, k, p)
        np.minimum.at(low, k, p)
    return open_, high, low, close, volume, buy_quote, sell_quote, buy_tick, sell_tick, unsigned, count


def bars(t, price, size, side, origin_ms: int, bar_ms: int, n_bars: int) -> dict[str, np.ndarray]:
    t = np.ascontiguousarray(t, dtype=np.int64)
    price = np.ascontiguousarray(price, dtype=np.float64)
    size = np.ascontiguousarray(size, dtype=np.float64)
    side = np.ascontiguousarray(side, dtype=np.uint8)
    if _native is not None:
        cols = _native.bars(t, price, size, side, int(origin_ms), int(bar_ms), int(n_bars))
    else:
        cols = _bars_numpy(t, price, size, side, int(origin_ms), int(bar_ms), int(n_bars))
    return dict(zip(COLUMNS, cols))


def session_origin_ms(day: date) -> int:
    return int(datetime.combine(day, us_session.OPEN, us_session.ET).timestamp() * 1000)


@dataclass
class DayBars:
    day: str
    bar_s: int
    origin_ms: int
    cols: dict[str, np.ndarray]
    covered: np.ndarray          # bool per bar: wholly inside a stretch with no hole
    meta: dict


def _sip_tape_bars_numpy(minute, cols: list[np.ndarray], m: int, n: int) -> tuple:
    """Twin of bt_native.sip.tape_bars (same order of summation)."""
    o, h, lo, c, vol, prints, buy, sell, bq, sq = cols
    out = [np.full(n, np.nan) for _ in range(4)] + [np.zeros(n) for _ in range(7)]
    k = np.asarray(minute, np.int64) // m
    ok = (k >= 0) & (k < n)
    for j in np.nonzero(ok)[0]:   # ≤ 390 minutes
        b = int(k[j])
        if out[10][b] == 0.0:
            out[0][b], out[1][b], out[2][b] = o[j], h[j], lo[j]
        else:
            out[1][b] = max(out[1][b], h[j])
            out[2][b] = min(out[2][b], lo[j])
        out[3][b] = c[j]
        out[4][b] += vol[j]
        out[5][b] += bq[j]
        out[6][b] += sq[j]
        out[7][b] += buy[j] - bq[j]
        out[8][b] += sell[j] - sq[j]
        out[9][b] += vol[j] - buy[j] - sell[j]
        out[10][b] += prints[j]
    return tuple(out)


_SIP_COLS = ("open", "high", "low", "close", "volume", "prints", "buy", "sell", "buy_quote", "sell_quote")


def _sip_native():
    return getattr(sip_prints, "_native", None)


def sip_bars(sess, bar_s: int) -> dict[str, np.ndarray]:
    """A held SIP session in tape bars of bar_s (a multiple of 60)."""
    if bar_s % 60:
        raise ValueError("SIP bars are whole minutes: bar must be a multiple of 60")
    m, n = bar_s // 60, SESSION_MINUTES * 60 // bar_s
    cols = [np.ascontiguousarray(sess.bars[c], np.float64) for c in _SIP_COLS]
    minute = np.ascontiguousarray(sess.bar_minute, np.int16)
    k = _sip_native()
    out = k.tape_bars(minute, *cols, m, n) if k is not None else _sip_tape_bars_numpy(minute, cols, m, n)
    return dict(zip(COLUMNS, out))


def day_bars(symbol: str, day: str, bar_s: int = 60, source: str = "webull") -> DayBars:
    """The regular session (09:30–16:00 ET) of one stored day, in bars of bar_s."""
    if source == "sip":
        return _sip_day_bars(symbol, day, bar_s)
    d = date.fromisoformat(day)
    origin = session_origin_ms(d)
    bar_ms = bar_s * 1000
    n = SESSION_MINUTES * 60 // bar_s
    prints = tape_store.read_prints(symbol, day)
    cols = bars(prints["t"], prints["price"], prints["size"], prints["side"], origin, bar_ms, n)
    meta = tape_store.read_meta(symbol, day) or {}
    starts = origin + np.arange(n, dtype=np.int64) * bar_ms
    covered = np.zeros(n, dtype=bool)
    for lo, hi in meta.get("covered") or []:
        covered |= (starts >= lo) & (starts + bar_ms <= hi)
    return DayBars(day, bar_s, origin, cols, covered, meta)


def _sip_day_bars(symbol: str, day: str, bar_s: int) -> DayBars:
    d = date.fromisoformat(day)
    origin = session_origin_ms(d)
    held, _ = sip_prints.sessions(symbol, [d])
    if not held:
        raise LookupError(f"{symbol}: SIP session {day} not held yet")
    sess = held[-1]
    cols = sip_bars(sess, bar_s)
    n = len(cols["count"])
    bar_ms = bar_s * 1000
    until_ms = origin + SESSION_MINUTES * 60_000 if sess.complete else sess.until_ns // 1_000_000
    starts = origin + np.arange(n, dtype=np.int64) * bar_ms
    covered = starts + bar_ms <= until_ms
    meta = dict(tape_store.read_meta(symbol, day) or {})
    meta.update({"holes": [], "covered": [[origin, int(until_ms)]], "source": "sip",
                 "prints": sess.prints})
    return DayBars(day, bar_s, origin, cols, covered, meta)


def bars_payload(db: DayBars) -> dict:
    """JSON shape of one day's bars (NaN → None)."""
    def clean(a):
        return [None if not math.isfinite(x) else round(float(x), 6) for x in a]
    out = {k: clean(v) for k, v in db.cols.items()}
    return {"date": db.day, "barSeconds": db.bar_s, "originMs": db.origin_ms,
            "covered": db.covered.tolist(), "bars": out, "engine": engine()}


# ── the test ──────────────────────────────────────────────────────────────────

def _flow(cols: dict, kind: str) -> np.ndarray:
    buy, sell = cols["buyQuote"].copy(), cols["sellQuote"].copy()
    if kind == "all":
        buy += cols["buyTick"]
        sell += cols["sellTick"]
    base = buy + sell
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(base > 0, (buy - sell) / base, np.nan)


def day_rows(db: DayBars, kind: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(y = f[k+1], r[k] in bp, f[k]) over bars k−1, k, k+1 all covered and traded."""
    _, y, r, f = day_rows_at(db, kind)
    return y, r, f


def day_rows_at(db: DayBars, kind: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """day_rows with the bar index k of each row in front (k · bar_s = seconds after the open)."""
    close = db.cols["close"]
    f = _flow(db.cols, kind)
    ok = db.covered & (db.cols["count"] > 0) & np.isfinite(close) & np.isfinite(f)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.full(len(close), np.nan)
        r[1:] = np.log(close[1:] / close[:-1]) * 1e4
    k = np.arange(1, len(close) - 1)
    use = ok[k - 1] & ok[k] & ok[k + 1] & np.isfinite(r[k])
    k = k[use]
    return k, f[k + 1], r[k], f[k]


def ols_fe(groups: list[tuple[np.ndarray, np.ndarray, np.ndarray]]) -> dict | None:
    """y on (r, f) with a fixed effect per day; HC1 standard errors. None when
    there are too few rows."""
    ys, xs = [], []
    for y, r, f in groups:
        if len(y) < 3:
            continue
        ys.append(y - y.mean())
        xs.append(np.column_stack([r - r.mean(), f - f.mean()]))
    if not ys:
        return None
    y, x = np.concatenate(ys), np.vstack(xs)
    n, k = len(y), x.shape[1] + len(ys)          # the day means are parameters too
    if n <= k + 2:
        return None
    xtx = x.T @ x
    try:
        inv = np.linalg.inv(xtx)
    except np.linalg.LinAlgError:
        return None
    beta = inv @ x.T @ y
    e = y - x @ beta
    meat = (x * e[:, None]).T @ (x * e[:, None])
    cov = inv @ meat @ inv * n / (n - k)
    se = np.sqrt(np.diag(cov))
    return {"b": float(beta[0]), "seB": float(se[0]), "tB": float(beta[0] / se[0]) if se[0] > 0 else None,
            "c": float(beta[1]), "seC": float(se[1]), "bars": int(n), "days": len(ys)}


#: Which GEX groups the days: every expiry ≤ 60 days, or one expiry group
#: (analytics/dte_buckets.py — recorded per reading since 2026-12-04).
GEX_BY = ("all", "0-1", "30-45")


def _gex_of(meta: dict, by: str = "all") -> dict | None:
    """The day's first GEX reading — the OI the session opened with. With `by` an
    expiry group, the first reading that carries that group with an expiry listed
    (net, gross, the reading's spot); None when the day has none."""
    readings = [g for g in meta.get("gex") or [] if g.get("net") is not None]
    if by == "all":
        return readings[0] if readings else None
    for g in readings:
        b = (g.get("buckets") or {}).get(by)
        if b and b.get("expiries") and b.get("net") is not None:
            return {"net": b["net"], "gross": b.get("gross"), "spot": g.get("spot")}
    return None


def hedge_test(symbol: str, bar_s: int = 60, max_days: int = 60, kind: str = "all",
               gex_by: str = "all", source: str = "webull") -> dict:
    if gex_by not in GEX_BY:
        raise ValueError(f"gex_by must be one of {GEX_BY}")
    stored = days(symbol, source)[-max_days:]
    per_day, by_group = [], {"long": [], "short": [], "unknown": []}
    for day in stored:
        db = day_bars(symbol, day, bar_s, source)
        rows = day_rows(db, kind)
        gex = _gex_of(db.meta, gex_by)
        group = "unknown" if gex is None else ("long" if gex["net"] > 0 else "short")
        by_group[group].append(rows)
        y, r, _ = rows
        c = db.cols
        volume = float(c["volume"].sum())
        traded = np.isfinite(c["close"]) & db.covered
        rets = np.diff(np.log(c["close"][traded])) if traded.sum() > 2 else np.array([])
        own = ols_fe([rows]) if len(y) >= MIN_BARS_DAY else None
        hedge_shares = (gex["net"] / gex["spot"]) if gex and gex.get("spot") else None
        sided = float((c["buyQuote"] + c["sellQuote"]).sum())
        per_day.append({
            "date": day, "group": group,
            "gexNet": gex["net"] if gex else None, "gexGross": gex.get("gross") if gex else None,
            "spot": gex.get("spot") if gex else None,
            "rows": int(len(y)), "b": own["b"] if own else None, "seB": own["seB"] if own else None,
            "coveredShare": float(db.covered.mean()) if len(db.covered) else 0.0,
            "holes": len(db.meta.get("holes") or []), "prints": int(c["count"].sum()),
            "volume": volume, "quoteSidedShare": sided / volume if volume > 0 else None,
            "retAutocorr": (float(np.corrcoef(rets[:-1], rets[1:])[0, 1])
                            if len(rets) > 10 and rets[:-1].std() > 0 and rets[1:].std() > 0 else None),
            # shares dealers would trade per 1% move under the convention, vs the day's volume
            "hedgeSharesPer1Pct": hedge_shares,
            "hedgeShareOfVolume": abs(hedge_shares) / volume if hedge_shares and volume > 0 else None,
        })
    long_fit, short_fit = ols_fe(by_group["long"]), ols_fe(by_group["short"])
    diff = None
    if long_fit and short_fit:
        se = math.hypot(long_fit["seB"], short_fit["seB"])
        d = short_fit["b"] - long_fit["b"]
        diff = {"shortMinusLong": d, "se": se, "t": d / se if se > 0 else None}
    enough = bool(long_fit and short_fit and long_fit["days"] >= MIN_DAYS and short_fit["days"] >= MIN_DAYS)
    return {
        "symbol": symbol, "barSeconds": bar_s, "flow": kind, "gexBy": gex_by, "engine": engine(),
        "source": source, "daysStored": len(tape_store.days(symbol)), "daysUsed": len(stored),
        "groups": {"long": long_fit, "short": short_fit, "unknown": ols_fe(by_group["unknown"]),
                   "all": ols_fe(by_group["long"] + by_group["short"] + by_group["unknown"])},
        "difference": diff, "enough": enough, "minDays": MIN_DAYS,
        "days": per_day,
        "model": "f[k+1] = a_day + b·r[k] + c·f[k] + e — f = (buy − sell) ÷ (buy + sell) volume of the "
                 "bar (unsigned prints left out), r = the bar's log return in bp; HC1 standard errors.",
        "reading": (
            "Under the GEX convention, hedging pulls b down on long-gamma days and up on short-gamma "
            "days, so 'shortMinusLong' > 0 is what the convention predicts. A difference near 0 means the "
            "convention's sign does not show in this stock's tape. Momentum, stops and leveraged-ETF "
            "rebalancing lean like short gamma; mean-reverting market making like long gamma; index "
            "products hedge in futures. Context for how moves may behave — never a direction or a trade."
        ) + ("" if gex_by == "all" else (
            f" Days are grouped by the sign of the {gex_by} DTE expiries' GEX alone (OI at the open); a day "
            "with none of them listed, or recorded before groups were kept (2026-12-04), counts as unknown."
        )),
        "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
