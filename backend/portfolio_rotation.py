"""Portfolio rotation map — where the book's capital sat, week by week.

For every week-end (W-FRI) since the first entry, sum the entry cost of each
lot still open at that date and bucket it by theme, sector or account.

Redesigned 2026-12-09 into four lanes that share one time axis, because one
stacked area answered none of its questions: the size of the book drowned the
mix, the cut labels covered the plot, and nine colours could not be read.

- CAPITAL  `total` and `base`: what is open, with the static base (Thai legacy
           holdings, `is_base`) apart so it does not set the scale of the mix.
- MIX      `series`: the active (non-base) book per bucket; the chart reads it
           as each bucket's share of the active book that week.
- FLOW     `flows`: cost of lots opened (in) and closed (out) in each week,
           counted lot by lot so a lot bought and sold inside one week still
           shows; `switch` = money that moved between buckets rather than in
           or out of the book.
- OPTIONS  `options` (option_lane): premium of contracts opened each week,
           realized P&L of closes, delta notional at open where it was
           captured. Options were never in this map: nearly every option lot
           here opens and closes inside one week, so a week-end snapshot of
           open lots cannot see them — they are counted as flow.

Cost at entry FX, not market value — the chart tracks allocation decisions,
not price drift. A lot is open at week-end t when date_entry <= t and it has
no date_exit or date_exit > t. Lots marked W/L with no exit date have no known
close, so they are left out and counted in `excluded`.

The theme taxonomy started from research/graphs/portfolio-rotation-map
(2026-09-19): buckets along the AI build-out chain, then (2026-12-09) the
hedge / defensive side split by the view each holding expresses (THEME_VIEWS).
Explicit symbols win; then Thai-market lots → TH LEGACY, crypto → CRYPTO,
everything else → OTHER.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Callable, Iterable, Optional

# 2026-12-09: split so each row says what the owner is betting on. HEDGE
# (gold + T-bills + a world index) and DEFENSIVE (drugs + soft drinks) were
# three views each under one name; a leveraged / inverse ETF goes where its
# exposure points (SKHU = 2× SK Hynix → MEMORY, QID = −2× Nasdaq → SHORT NDX).
THEMES: dict[str, tuple[str, ...]] = {
    "PLATFORM": ("GOOGL", "GOOG", "MSFT", "MSFL", "ORCL", "NFLX", "DDOG"),
    "COMPUTE": ("NVDA", "AMD", "AVGO", "TSM", "INTC", "NBIS"),
    "MEMORY": ("MU", "SNDK", "SKHU", "KIOXIA23"),
    "POWER": ("GRID", "SMR", "OKLO", "DELTA", "GULF"),
    "SPACE": ("RKLB",),
    "HEALTH": ("UNH", "ABBV", "LLY", "EXEL", "BH"),
    "STAPLES": ("KO", "COST"),
    "PAYMENTS": ("V", "MA"),
    "INDEX": ("VT", "QQQ", "SPY", "VOO", "JEPQ"),
    "SHORT NDX": ("QID", "SQQQ", "PSQ"),
    "GOLD": ("GC=F", "GLD", "IAU"),
    "T-BILLS": ("SGOV", "BIL", "SHV"),
    "CRYPTO": ("BTC-USD", "BTC", "ETH-USD"),
}
# The view each row stands for — hover text on the chart, and the reason a
# symbol belongs where it is. One line each; it is what the row means.
THEME_VIEWS: dict[str, str] = {
    "TH LEGACY": "Thai stocks carried over, barely traded — the base, not a view",
    "PLATFORM": "AI demand lands on cloud / software platforms",
    "COMPUTE": "AI demand lands on chips and GPU cloud",
    "MEMORY": "the AI build-out runs short of memory (HBM / NAND)",
    "POWER": "AI data centres run short of power and grid",
    "SPACE": "launch / space infrastructure",
    "HEALTH": "health care — drugs, insurers, hospitals",
    "STAPLES": "defensive consumer — demand that holds in a slowdown",
    "PAYMENTS": "card networks — spending volume",
    "INDEX": "the market as a whole (beta, or index income)",
    "SHORT NDX": "Nasdaq falls — a bet against the market",
    "GOLD": "real rates fall / the dollar is debased",
    "T-BILLS": "cash parked at the bill rate — waiting, no view",
    "CRYPTO": "crypto",
    "OTHER": "not placed in a theme yet",
}
THEME_ORDER = ["TH LEGACY", "PLATFORM", "COMPUTE", "MEMORY", "POWER", "SPACE",
               "HEALTH", "STAPLES", "PAYMENTS", "INDEX", "SHORT NDX", "GOLD",
               "T-BILLS", "CRYPTO", "OTHER"]
BASE_THEME = "TH LEGACY"
_SYMBOL_THEME = {s: t for t, syms in THEMES.items() for s in syms}

# A week whose total open cost falls this much is a book-wide cut, not a trim.
CUT_THRESHOLD = 0.20
# ...but only when the book was this big (share of its peak) the week before:
# a −100% on a ฿10k book in its first month is not a decision worth marking.
CUT_MIN_SHARE_OF_PEAK = 0.10
# A flat opening run this long is placeholder-dated imports, not a book.
FLAT_TRIM_WEEKS = 8


def theme_of(trade: dict) -> str:
    sym = str(trade.get("symbol") or "").upper().removesuffix(".BK")
    if sym in _SYMBOL_THEME:
        return _SYMBOL_THEME[sym]
    market = str(trade.get("market") or "").upper()
    if market == "TH":
        return "TH LEGACY"
    if market == "CRYPTO":
        return "CRYPTO"
    return "OTHER"


# Sector view (2026-12-09): a wrapper — an ETF or a future — has no sector of
# its own (sector_map files it as "ETF"), which says nothing about the bet. On
# this chart it is bucketed by what it holds; everything else by its stored
# sector in GICS names, so the SET code HELTH and "Health Care" are one row.
EXPOSURE_SECTOR: dict[str, str] = {
    "SKHU": "Information Technology",   # 2× SK Hynix
    "MSFL": "Information Technology",   # 2× Microsoft
    "GRID": "Industrials",              # smart-grid infrastructure index
    "GC=F": "Gold", "GLD": "Gold", "IAU": "Gold",
    "SGOV": "T-Bills", "BIL": "T-Bills", "SHV": "T-Bills",
    "VT": "Index", "QQQ": "Index", "SPY": "Index", "VOO": "Index", "JEPQ": "Index",
    "QID": "Short Index", "SQQQ": "Short Index", "PSQ": "Short Index",
}


def sector_of(trade: dict) -> str:
    import sector_map
    sym = str(trade.get("symbol") or "").upper().removesuffix(".BK")
    if sym in EXPOSURE_SECTOR:
        return EXPOSURE_SECTOR[sym]
    raw = str(trade.get("sector") or "").strip()
    if not raw:
        return "UNKNOWN"
    return sector_map.to_gics(raw)


def is_legacy(trade: dict) -> bool:
    return theme_of(trade) == BASE_THEME


def _day(v) -> Optional[date]:
    if not v:
        return None
    try:
        return datetime.strptime(str(v)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _week_ends(start: date, end: date) -> list[date]:
    """Fridays from the one on/after `start` through the one on/after `end`,
    with the last capped at `end` so the current week reads as of today."""
    first = start + timedelta(days=(4 - start.weekday()) % 7)
    out = []
    d = first
    while d < end:
        out.append(d)
        d += timedelta(days=7)
    out.append(end)
    return out


def week_index(weeks: list[date], d: date) -> Optional[int]:
    """The week a dated event belongs to: the first week-end on or after it.
    None when it falls after the last week (the future)."""
    for i, w in enumerate(weeks):
        if d <= w:
            return i
    return None


def build_rotation(
    trades: Iterable[dict],
    key_of: Callable[[dict], str],
    cost_of: Callable[[dict], float],
    today: Optional[date] = None,
    order: Optional[list[str]] = None,
    is_base: Optional[Callable[[dict], bool]] = None,
) -> dict:
    """Weekly open cost per bucket + weekly flows. Pure — the router supplies FX
    via cost_of. Lots for which `is_base` is true go to `base`, not `series`."""
    today = today or date.today()
    lots = []
    excluded = 0
    for t in trades:
        entry = _day(t.get("date_entry"))
        exit_ = _day(t.get("date_exit"))
        if entry is None or (exit_ is None and t.get("win_loss") in ("W", "L")):
            excluded += 1
            continue
        cost = cost_of(t)
        if cost <= 0:
            excluded += 1
            continue
        base = bool(is_base and is_base(t))
        lots.append((entry, exit_, key_of(t), cost, str(t.get("symbol") or "").upper(), base))
    if not lots:
        return {"weeks": [], "series": [], "total": [], "base": [], "base_key": None,
                "flows": {"in": [], "out": [], "switch": []}, "markers": [],
                "excluded": excluded, "flat_since": None}

    weeks = _week_ends(min(e for e, *_ in lots), today)
    n = len(weeks)
    zeros = lambda: [0.0] * n  # noqa: E731
    by_key: dict[str, list[float]] = defaultdict(zeros)
    f_in: dict[str, list[float]] = defaultdict(zeros)
    f_out: dict[str, list[float]] = defaultdict(zeros)
    base_v, base_in, base_out = zeros(), zeros(), zeros()
    open_syms: dict[str, set[str]] = defaultdict(set)
    base_syms: set[str] = set()
    for entry, exit_, key, cost, sym, base in lots:
        vals = base_v if base else by_key[key]
        for i, w in enumerate(weeks):
            if entry <= w and (exit_ is None or exit_ > w):
                vals[i] += cost
        ie = week_index(weeks, entry)
        if ie is not None:
            (base_in if base else f_in[key])[ie] += cost
        if exit_ is not None:
            ix = week_index(weeks, exit_)
            if ix is not None:
                (base_out if base else f_out[key])[ix] += cost
        if exit_ is None:
            (base_syms if base else open_syms[key]).add(sym)

    total = [round(base_v[i] + sum(v[i] for v in by_key.values()), 2) for i in range(n)]
    markers = _markers(weeks, total)
    switch = _switch(n, [base_v, *by_key.values()])

    # Placeholder entry dates (bulk imports dated 2025-01-01) leave a long flat
    # run before the first real trade. Start one week before the book first
    # moves so the chart spends its width on decisions, not on a flat line.
    # Only a long run counts — a few quiet weeks after the first buy are history.
    first_move = next((i for i in range(1, n) if total[i] != total[0]), None)
    start = first_move - 1 if first_move is not None and first_move - 1 >= FLAT_TRIM_WEEKS else 0
    flat_since = weeks[0].isoformat() if start else None
    cut = lambda v: [round(x, 2) for x in v[start:]]  # noqa: E731
    weeks = weeks[start:]
    total = total[start:]
    markers = [m for m in markers if m["date"] >= weeks[0].isoformat()]
    rank = {k: i for i, k in enumerate(order or [])}
    keys = sorted(by_key, key=lambda k: (rank.get(k, len(rank)), -by_key[k][-1], k))
    series = []
    for k in keys:
        vals = cut(by_key[k])
        series.append({
            "key": k,
            "values": vals,
            "latest": vals[-1],
            "peak": max(vals),
            "in": cut(f_in[k]),
            "out": cut(f_out[k]),
            "open_symbols": sorted(open_syms.get(k, ())),
        })
    base_vals = cut(base_v)
    has_base = any(base_vals) or any(base_in) or any(base_out)
    flow_in = [base_in[i] + sum(f_in[k][i] for k in keys) for i in range(n)]
    flow_out = [base_out[i] + sum(f_out[k][i] for k in keys) for i in range(n)]
    return {
        "weeks": [w.isoformat() for w in weeks],
        "series": series,
        "total": total,
        "base": base_vals if has_base else [],
        "base_key": BASE_THEME if has_base else None,
        "base_open_symbols": sorted(base_syms),
        "flows": {"in": cut(flow_in), "out": cut(flow_out), "switch": cut(switch)},
        "markers": markers,
        "excluded": excluded,
        "flat_since": flat_since,
    }


def _switch(n: int, buckets: list[list[float]]) -> list[float]:
    """Money that moved between buckets in a week: the smaller of what the
    growing buckets gained and what the shrinking ones lost. Selling MU to buy
    SNDK stays inside MEMORY and is not a switch; selling MU to buy SGOV is."""
    out = [0.0] * n
    for i in range(1, n):
        up = down = 0.0
        for v in buckets:
            d = v[i] - v[i - 1]
            if d > 0:
                up += d
            else:
                down -= d
        out[i] = min(up, down)
    return out


def _markers(weeks, total) -> list[dict]:
    """Book-wide cuts only, and only on a book big enough to matter. Per-bucket
    "first money in" labels were dropped (2026-09-25): on the sector view they
    piled up and covered the chart."""
    peak = max(total) if total else 0.0
    out: list[dict] = []
    for i in range(1, len(weeks)):
        prev, cur = total[i - 1], total[i]
        if prev > 0 and prev >= CUT_MIN_SHARE_OF_PEAK * peak and (prev - cur) / prev >= CUT_THRESHOLD:
            pct = round((prev - cur) / prev * 100)
            out.append({"date": weeks[i].isoformat(), "kind": "cut", "pct": pct,
                        "from": round(prev, 2), "to": round(cur, 2),
                        "label": f"ลดพอร์ต −{pct:.0f}%"})
    return out


def option_lane(weeks: list[str], events: Iterable[dict]) -> dict:
    """Weekly option activity. Pure.

    `events`: one per option trade —
      {"date", "kind": "open"|"close", "key", "underlying",
       "premium": report-ccy premium paid (+) or received (−) on an open,
       "realized": report-ccy realized P&L of a close (None = unknown),
       "delta_notional": signed report-ccy delta × qty × mult × spot at an
                         open, None when no greeks were captured}
    Events before the first week (trimmed history) or after the last are
    dropped and counted in `outside`.
    """
    wk = [_day(w) for w in weeks]
    n = len(wk)
    z = lambda: [0.0] * n  # noqa: E731
    paid, received, realized = z(), z(), z()
    dn = z()
    opens, closes, dn_known = [0] * n, [0] * n, [0] * n
    keys: list[list[str]] = [[] for _ in range(n)]
    unders: list[list[str]] = [[] for _ in range(n)]
    outside = 0
    for e in events:
        d = _day(e.get("date"))
        i = week_index(wk, d) if d and wk else None
        if i is None or (i == 0 and n > 1 and d < wk[0] - timedelta(days=7)):
            outside += 1
            continue
        if e.get("kind") == "open":
            opens[i] += 1
            p = float(e.get("premium") or 0.0)
            if p >= 0:
                paid[i] += p
            else:
                received[i] -= p
            if e.get("delta_notional") is not None:
                dn[i] += float(e["delta_notional"])
                dn_known[i] += 1
        else:
            closes[i] += 1
            if e.get("realized") is not None:
                realized[i] += float(e["realized"])
        k, u = e.get("key"), e.get("underlying")
        if k and k not in keys[i]:
            keys[i].append(k)
        if u and u not in unders[i]:
            unders[i].append(u)
    r2 = lambda v: [round(x, 2) for x in v]  # noqa: E731
    return {
        "premium_paid": r2(paid),
        "premium_received": r2(received),
        "realized": r2(realized),
        "delta_notional": r2(dn),
        "delta_known": dn_known,
        "opens": opens,
        "closes": closes,
        "keys": keys,
        "underlyings": unders,
        "outside": outside,
    }
