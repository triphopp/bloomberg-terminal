"""Reversal patterns × order flow — data, statistics and figures for
`01_reversal_orderflow.ipynb`.

Division of labour (CLAUDE.md, "Rust is the core"):
  * Python fetches: the SIP sessions held by `backend/sip_prints.py` (pulled from
    Alpaca, signed by the NBBO quote rule, NBBO mid at each minute's end), built
    into 5- or 15-minute bars by `sip_prints.candles`.
  * Rust computes: patterns, bar features, profiles around events and the
    session-clustered statistics — `bt_native.evstudy` through
    `backend/analytics/evstudy.py` (Python twin when the kernel is not built).
  * This file shapes the answer (tables, window averages of the kernel's
    profiles) and draws it.

Research only: no costs, no entries, nothing here is a trading signal.
"""
from __future__ import annotations

import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BACKEND / ".env")      # Alpaca keys for pull=True; never printed

import sip_prints  # noqa: E402
from analytics import evstudy as es  # noqa: E402

PATTERNS = es.PATTERNS
# Categorical slots 1–5 of the reference palette (validated, adjacent pairs, light surface).
COLORS = {"PIVOT": "#257de0", "DOUBLE": "#f47230", "KEY": "#00b894", "CLIMAX": "#f2a600", "FAILED": "#ee7fac"}
BASELINE = "#8c8c8c"
BUY, SELL = "#257de0", "#f47230"
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"

FEATURE_LABEL = {
    "lmid": "price (NBBO mid), bp from the anchor",
    "delta": "bar delta  (buy − sell) ÷ (buy + sell)",
    "cvd": "cumulative delta from the anchor, in mean bars of volume",
    "sweep": "sweep imbalance  (sweep buy − sweep sell) ÷ volume",
    "off": "off-exchange share of volume",
    "rvol": "relative volume (bar ÷ session mean so far)",
}
SHORT_LABEL = {"lmid": "price", "delta": "bar delta", "cvd": "cumulative delta", "sweep": "sweep imbalance",
               "off": "off-exchange share", "rvol": "relative volume"}
#: a pattern with fewer events is left out of the averaged figures (its band would
#: swamp the axis); it stays in the tables and the examples
MIN_N_PLOT = 30
#: features read relative to the anchor (paths) vs as levels
RELATIVE = {"lmid": True, "cvd": True, "delta": False, "sweep": False, "off": False, "rvol": False}
#: signed by the reversal's direction (positive = the way price is expected to turn);
#: off-exchange share and relative volume have no direction, so they are not signed
SIGNED = {"lmid": True, "cvd": True, "delta": True, "sweep": True, "off": False, "rvol": False}


# ── data ─────────────────────────────────────────────────────────────────────

def held_sessions(symbol: str, n_days: int, pull: bool = False) -> list:
    """The last `n_days` complete sessions of `symbol` held on disk (oldest first).
    pull=True reads missing ones from Alpaca first — slow (≈10 min a session for a
    busy stock on the free plan) and it shares the 200 calls/min budget with a
    running backend, so leave it off while the app is pulling."""
    days = sip_prints.recent_sessions(n_days + 1)          # today is never complete
    out = []
    for d in days:
        s = sip_prints.load(symbol, d)
        if (s is None or not s.complete) and pull:
            s = sip_prints.pull(symbol, d)
        if s is not None and s.complete and not s.empty:
            out.append(s)
    return sorted(out, key=lambda s: s.day)[-n_days:]


@dataclass
class Dataset:
    symbols: list[str]
    interval: int
    params: es.Params
    horizons: tuple[int, ...]
    day: np.ndarray                       # global session id per bar (non-decreasing)
    sym: np.ndarray                       # index into symbols per bar
    time: np.ndarray                      # bar open, ms (exchange wall clock as UTC)
    session: list = field(default_factory=list)   # (symbol, date) per session id
    bars: dict[str, np.ndarray] = field(default_factory=dict)
    feat: dict[str, np.ndarray] = field(default_factory=dict)
    ev: dict[str, np.ndarray] = field(default_factory=dict)
    engine: str = ""
    cleaned: int = 0                      # bars whose wick was cut back (see clean_wicks)

    @property
    def n_sessions(self) -> int:
        return len(self.session)


BAR_KEYS = ("open", "high", "low", "close", "mid", "volume", "buy", "sell", "off", "sweepBuy", "sweepSell")

#: a wick longer than this many times the session's median bar range is a stray print
WICK_CAP = 8.0


def clean_wicks(day: np.ndarray, bars: dict[str, np.ndarray], cap: float = WICK_CAP) -> int:
    """Cut a wick made by one stray print back to the bar's body, in place.

    The SIP carries off-exchange prints at prices far from the market that no
    condition code marks (LLY 2026-12-16 14:55: one odd-lot TRF print at 1,439.75
    with the market at 1,334, codes ' ', 'I'). One such print makes a high that no
    one could trade, and with it a false pivot. Rule: a wick longer than `cap` ×
    the session's median bar range is cut to the body. Open / close are left alone.
    Returns the number of bars changed; the raw values stay in high_raw / low_raw."""
    hi, lo = bars["high"].copy(), bars["low"].copy()
    bars["high_raw"], bars["low_raw"] = hi.copy(), lo.copy()
    top = np.maximum(bars["open"], bars["close"])
    bot = np.minimum(bars["open"], bars["close"])
    changed = np.zeros(len(day), bool)
    edges = np.flatnonzero(np.diff(day)) + 1
    for a, b in zip(np.r_[0, edges], np.r_[edges, len(day)]):
        r = np.median(hi[a:b] - lo[a:b])
        if not np.isfinite(r) or r <= 0:
            continue
        up = hi[a:b] - top[a:b] > cap * r
        dn = bot[a:b] - lo[a:b] > cap * r
        hi[a:b][up] = top[a:b][up]
        lo[a:b][dn] = bot[a:b][dn]
        changed[a:b] |= up | dn
    bars["high"], bars["low"] = hi, lo
    return int(changed.sum())


def build(symbols: list[str], interval: int = 5, n_days: int = 20, params: es.Params = es.Params(),
          horizons=(1, 3, 6, 12), pull: bool = False) -> Dataset:
    cols = {k: [] for k in BAR_KEYS}
    day, sym, time, session = [], [], [], []
    for si, symbol in enumerate(symbols):
        held = held_sessions(symbol, n_days, pull)
        for c in sip_prints.candles(held, interval):
            key = (symbol, c["session"].day)
            if not session or session[-1] != key:
                session.append(key)
            day.append(len(session) - 1)
            sym.append(si)
            time.append(c["openTime"])
            for k in BAR_KEYS:
                cols[k].append(c[k])
    bars = {k: np.asarray(v, np.float64) for k, v in cols.items()}
    ds = Dataset(list(symbols), interval, params, tuple(horizons), np.asarray(day, np.int32),
                 np.asarray(sym, np.int32), np.asarray(time, np.int64), session, bars, engine=es.engine())
    if len(ds.day) == 0:
        return ds
    ds.cleaned = clean_wicks(ds.day, bars)
    ds.feat = es.features(ds.day, bars["mid"], bars["volume"], bars["buy"], bars["sell"], bars["off"],
                          bars["sweepBuy"], bars["sweepSell"])
    ds.ev = es.events(ds.day, bars["high"], bars["low"], bars["close"], bars["mid"], bars["volume"],
                      params, horizons)
    ds.ev["day"] = ds.day[ds.ev["anchor"]]
    return ds


def random_anchors(ds: Dataset, n: int, seed: int = 7, margin: int = 12) -> tuple[np.ndarray, np.ndarray]:
    """A baseline: `n` bars drawn at random away from session edges, random direction,
    sorted (so their sessions stay in order). The same profile read there shows what
    a bar looks like when no pattern fired."""
    rng = np.random.default_rng(seed)
    ok = np.zeros(len(ds.day), bool)
    for s in range(ds.n_sessions):
        idx = np.flatnonzero(ds.day == s)
        if len(idx) > 2 * margin:
            ok[idx[margin:-margin]] = True
    pool = np.flatnonzero(ok)
    a = np.sort(rng.choice(pool, size=min(n, len(pool)), replace=False)).astype(np.int64)
    d = rng.choice(np.array([-1, 1], np.int8), size=len(a))
    return a, d


# ── statistics ───────────────────────────────────────────────────────────────

def pattern_mask(ds: Dataset, name: str) -> np.ndarray:
    return ds.ev["pattern"] == PATTERNS.index(name)


def profile_of(ds: Dataset, feature: str, anchor, dir_, before: int = 12, after: int = 12) -> np.ndarray:
    d = dir_ if SIGNED[feature] else np.ones(len(dir_), np.int8)
    return es.profile(ds.day, anchor, d, ds.feat[feature], before, after, RELATIVE[feature])


def mean_profile(day_of_event: np.ndarray, prof: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Mean and session-clustered SE per offset (kernel `cluster_diff`, one call per column)."""
    m = np.full(prof.shape[1], np.nan)
    se = np.full(prof.shape[1], np.nan)
    for c in range(prof.shape[1]):
        r = es.cluster_mean(day_of_event, prof[:, c])
        m[c] = np.nan if r["mean"] is None else r["mean"]
        se[c] = np.nan if r["se"] is None else r["se"]
    return m, se, len(prof)


def summary_table(ds: Dataset) -> list[dict]:
    """Per pattern: events, tops / bottoms, sessions, forward return per horizon (bp, the
    reversal's way, from the entry, on the mid) with its clustered SE, and the share > 0."""
    rows = []
    for name in PATTERNS:
        m = pattern_mask(ds, name)
        d = ds.ev["day"][m]
        row = {"pattern": name, "events": int(m.sum()), "tops": int((ds.ev["dir"][m] < 0).sum()),
               "bottoms": int((ds.ev["dir"][m] > 0).sum()), "sessions": int(len(np.unique(d)))}
        for hi, h in enumerate(ds.horizons):
            x = ds.ev["fwd"][m, hi]
            r = es.cluster_mean(d, x)
            row[f"fwd{h}"] = r["mean"]
            row[f"se{h}"] = r["se"]
            row[f"t{h}"] = (r["mean"] / r["se"]) if r["mean"] is not None and r["se"] else None
            fin = x[np.isfinite(x)]
            row[f"up{h}"] = float((fin > 0).mean()) if len(fin) else None
        rows.append(row)
    return rows


def window_change(ds: Dataset, feature: str, anchor, dir_, day_of_event, pre=(-6, -1), post=(1, 6),
                  before: int = 12, after: int = 12) -> dict:
    """Per event: mean of the feature over `post` offsets minus over `pre` offsets
    (both around the anchor), then the clustered mean of that change."""
    p = profile_of(ds, feature, anchor, dir_, before, after)
    cols = lambda a, b: slice(a + before, b + before + 1)  # noqa: E731
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)      # an event with no bars in a window → NaN
        pre_m = np.nanmean(p[:, cols(*pre)], axis=1)
        post_m = np.nanmean(p[:, cols(*post)], axis=1)
    ch = post_m - pre_m
    r = es.cluster_mean(day_of_event, ch)
    rp = es.cluster_mean(day_of_event, pre_m)
    rq = es.cluster_mean(day_of_event, post_m)
    t = r["mean"] / r["se"] if r["mean"] is not None and r["se"] else None
    tt = lambda q: q["mean"] / q["se"] if q["mean"] is not None and q["se"] else None  # noqa: E731
    return {"pre": rp["mean"], "pre_t": tt(rp), "post": rq["mean"], "post_t": tt(rq), "change": r["mean"],
            "se": r["se"], "t": t, "n": r["n"], "days": r["days"]}


def divergence_split(ds: Dataset, name: str, lookback: int = 6, h: int = 6) -> dict:
    """Did flow push with the prior move into the extreme (cvd over the last
    `lookback` bars, signed against the reversal) — or diverge from it? Forward
    return from the entry, split by that: flag 1 = divergence (net flow against the
    prior move), 0 = flow confirmed the move, 2 = no reading."""
    m = pattern_mask(ds, name)
    a, d, day = ds.ev["anchor"][m], ds.ev["dir"][m], ds.ev["day"][m]
    p = profile_of(ds, "cvd", a, d, lookback, 0)[:, 0]   # (cvd[a−L] − cvd[a]) × dir
    flag = np.full(len(p), 2, np.uint8)
    ok = np.isfinite(p)
    flag[ok & (p < 0)] = 1
    flag[ok & (p > 0)] = 0
    x = ds.ev["fwd"][m, list(ds.horizons).index(h)]
    return es.cluster_diff(day, x, flag)


def flip_split(ds: Dataset, name: str, h: int = 6) -> dict:
    """Forward return from the entry split by the entry bar's own delta: flag 1 =
    the entry bar's flow already leans the reversal's way, 0 = it does not."""
    m = pattern_mask(ds, name)
    e, d, day = ds.ev["entry"][m], ds.ev["dir"][m], ds.ev["day"][m]
    x = ds.feat["delta"][e] * d
    flag = np.full(len(x), 2, np.uint8)
    flag[np.isfinite(x) & (x > 0)] = 1
    flag[np.isfinite(x) & (x < 0)] = 0
    return es.cluster_diff(day, ds.ev["fwd"][m, list(ds.horizons).index(h)], flag)


# ── figures ──────────────────────────────────────────────────────────────────

def plotted(ds: Dataset) -> list[str]:
    return [n for n in PATTERNS if pattern_mask(ds, n).sum() >= MIN_N_PLOT]


def left_out(ds: Dataset) -> str:
    out = [f"{n} (n={int(pattern_mask(ds, n).sum())})" for n in PATTERNS if n not in plotted(ds)]
    return f" · left out, n < {MIN_N_PLOT}: {', '.join(out)}" if out else ""


def _end_labels(ax, ends: list[tuple[float, float, str]]):
    """Direct labels at line ends, pushed apart vertically so they never overlap."""
    if not ends:
        return
    lo, hi = ax.get_ylim()
    gap = (hi - lo) * 0.045
    ends = sorted(ends, key=lambda e: e[1])
    ys = [e[1] for e in ends]
    for k in range(1, len(ys)):
        ys[k] = max(ys[k], ys[k - 1] + gap)
    shift = max(0.0, ys[-1] - (hi - gap / 2))
    ys = [y - shift for y in ys]
    for (x, _, name), y in zip(ends, ys):
        ax.annotate(name, (x, y), xytext=(6, 0), textcoords="offset points", fontsize=7, color=TEXT,
                    va="center", annotation_clip=False)


def _style(ax, title=None, ylabel=None):
    ax.set_facecolor("white")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=TEXT2, labelsize=8, length=0)
    ax.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    if title:
        ax.set_title(title, fontsize=9, color=TEXT, loc="left")
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=8, color=TEXT2)


def plot_profiles(ds: Dataset, features=("lmid", "delta", "cvd", "sweep", "off", "rvol"),
                  before: int = 12, after: int = 12, baseline_n: int = 3000):
    """One panel per feature, one line per pattern (mean ± 1.96 clustered SE), the
    random-bar baseline dashed grey. x = bars from the anchor (0 = the extreme bar)."""
    import matplotlib.pyplot as plt

    x = np.arange(-before, after + 1)
    ra, rd = random_anchors(ds, baseline_n)
    rday = ds.day[ra]
    fig, axes = plt.subplots(3, 2, figsize=(12, 11), constrained_layout=True)
    for ax, f in zip(axes.ravel(), features):
        _style(ax, FEATURE_LABEL[f])
        base, bse, _ = mean_profile(rday, profile_of(ds, f, ra, rd, before, after))
        ax.plot(x, base, color=BASELINE, linewidth=1.5, linestyle="--", label="random bar")
        ends = []
        for name in plotted(ds):
            m = pattern_mask(ds, name)
            mu, se, n = mean_profile(ds.ev["day"][m], profile_of(ds, f, ds.ev["anchor"][m], ds.ev["dir"][m],
                                                                 before, after))
            ax.plot(x, mu, color=COLORS[name], linewidth=2, label=f"{name} (n={n})")
            ax.fill_between(x, mu - 1.96 * se, mu + 1.96 * se, color=COLORS[name], alpha=0.12, linewidth=0)
            last = np.flatnonzero(np.isfinite(mu))
            if len(last):
                ends.append((x[last[-1]], mu[last[-1]], name))
        _end_labels(ax, ends)
        ax.axvline(0, color=TEXT2, linewidth=0.8)
        ax.axhline(0 if f not in ("off", "rvol") else np.nanmean(base), color=GRID, linewidth=1)
        ax.set_xlabel("bars from the anchor (0 = extreme / signal bar)", fontsize=8, color=TEXT2)
    axes[0, 0].legend(fontsize=7, frameon=False, loc="upper left")
    fig.suptitle(f"Order flow around reversal patterns — {', '.join(ds.symbols)}, {ds.interval}-min bars, "
                 f"{ds.n_sessions} sessions\nsigned so the reversal's way is up (off / rvol unsigned)"
                 f"{left_out(ds)}",
                 fontsize=10, color=TEXT, x=0.01, ha="left")
    return fig


def plot_delta_heatmap(ds: Dataset, before: int = 12, after: int = 12):
    """Mean signed bar delta, pattern × offset — diverging: orange = flow against
    the reversal, blue = with it, grey = balanced."""
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    cmap = LinearSegmentedColormap.from_list("div", [SELL, "#f2f2f2", BUY])
    names = plotted(ds)
    rows = []
    for name in names:
        m = pattern_mask(ds, name)
        mu, _, _ = mean_profile(ds.ev["day"][m], profile_of(ds, "delta", ds.ev["anchor"][m], ds.ev["dir"][m],
                                                            before, after))
        rows.append(mu)
    z = np.vstack(rows)
    lim = np.nanmax(np.abs(z)) if np.isfinite(z).any() else 1.0
    fig, ax = plt.subplots(figsize=(12, 3.2), constrained_layout=True)
    im = ax.imshow(z, aspect="auto", cmap=cmap, vmin=-lim, vmax=lim,
                   extent=(-before - 0.5, after + 0.5, len(names) - 0.5, -0.5))
    ax.set_yticks(range(len(names)), names, fontsize=8, color=TEXT)
    ax.axvline(-0.5, color=TEXT, linewidth=0.6)
    ax.axvline(0.5, color=TEXT, linewidth=0.6)
    ax.tick_params(colors=TEXT2, labelsize=8, length=0)
    ax.set_xlabel("bars from the anchor", fontsize=8, color=TEXT2)
    cb = fig.colorbar(im, ax=ax, shrink=0.9)
    cb.set_label("mean bar delta × direction", fontsize=8, color=TEXT2)
    cb.ax.tick_params(labelsize=7, colors=TEXT2)
    ax.set_title("Bar delta around each pattern (blue = flow the reversal's way)" + left_out(ds), fontsize=9,
                 color=TEXT, loc="left")
    return fig


def plot_window_change(ds: Dataset, features=("delta", "sweep", "off", "rvol")):
    """Pre (−6…−1) vs post (+1…+6) change per pattern and feature, ± 1.96 clustered SE,
    with the random-bar baseline as a grey bar."""
    import matplotlib.pyplot as plt

    ra, rd = random_anchors(ds, 3000)
    fig, axes = plt.subplots(1, len(features), figsize=(13, 3.6), constrained_layout=True)
    names = plotted(ds) + ["random"]
    for ax, f in zip(axes, features):
        _style(ax, SHORT_LABEL[f], "post − pre")
        vals, errs, cols = [], [], []
        for name in names:
            if name == "random":
                r = window_change(ds, f, ra, rd, ds.day[ra])
                cols.append(BASELINE)
            else:
                m = pattern_mask(ds, name)
                r = window_change(ds, f, ds.ev["anchor"][m], ds.ev["dir"][m], ds.ev["day"][m])
                cols.append(COLORS[name])
            vals.append(np.nan if r["change"] is None else r["change"])
            errs.append(np.nan if r["se"] is None else 1.96 * r["se"])
        ax.bar(range(len(names)), vals, color=cols, width=0.7, edgecolor="white", linewidth=2)
        ax.errorbar(range(len(names)), vals, yerr=errs, fmt="none", ecolor=TEXT, elinewidth=1, capsize=2)
        ax.axhline(0, color=TEXT2, linewidth=0.8)
        ax.set_xticks(range(len(names)), names, rotation=45, fontsize=7, color=TEXT)
    fig.suptitle("How order flow changes across the reversal: mean over bars +1…+6 minus −6…−1 around the anchor"
                 + left_out(ds),
                 fontsize=10, color=TEXT, x=0.01, ha="left")
    return fig


def plot_splits(ds: Dataset, h: int = 6):
    """Forward return (bp, from the entry) split by (a) divergence into the extreme
    and (b) the entry bar's delta, per pattern, ± 1.96 clustered SE."""
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(12, 3.8), constrained_layout=True)
    for ax, (fn, title, l1, l0) in zip(axes, (
            (divergence_split, "Divergence into the extreme (cvd, last 6 bars)", "diverged", "confirmed"),
            (flip_split, "Entry bar delta", "with reversal", "against"))):
        _style(ax, f"{title} → return {h} bars after entry", "bp, the reversal's way")
        names = plotted(ds)
        xs = np.arange(len(names))
        for k, (side, lab, shade) in enumerate(((1, l1, 1.0), (0, l0, 0.45))):
            mus, ses = [], []
            for name in names:
                r = fn(ds, name, h=h)
                mu, se = (r["m1"], r["se1"]) if side == 1 else (r["m0"], r["se0"])
                mus.append(np.nan if mu is None else mu)
                ses.append(np.nan if se is None else 1.96 * se)
            pos = xs + (k - 0.5) * 0.36
            ax.bar(pos, mus, width=0.34, color=[COLORS[n] for n in names], alpha=shade,
                   edgecolor="white", linewidth=2, label=lab)
            ax.errorbar(pos, mus, yerr=ses, fmt="none", ecolor=TEXT, elinewidth=1, capsize=2)
        ax.axhline(0, color=TEXT2, linewidth=0.8)
        ax.set_xticks(xs, names, fontsize=8, color=TEXT)
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(color=TEXT2, label=l1), Patch(color=TEXT2, alpha=0.45, label=l0)],
                  fontsize=7, frameon=False)
    fig.suptitle("Forward return split by order flow" + left_out(ds), fontsize=10, color=TEXT, x=0.01, ha="left")
    return fig


def example_event(ds: Dataset, name: str, rank: int = 0) -> int | None:
    """The most recent event of a pattern with a full ±20-bar window in its session
    (rank 1 = the one before, …). Chosen by date, not by outcome."""
    m = np.flatnonzero(pattern_mask(ds, name))
    good = [i for i in m[::-1] if ds.day[max(ds.ev["anchor"][i] - 20, 0)] == ds.ev["day"][i]
            and ds.ev["anchor"][i] + 20 < len(ds.day) and ds.day[ds.ev["anchor"][i] + 20] == ds.ev["day"][i]]
    return int(good[rank]) if len(good) > rank else None


def plot_example(ds: Dataset, i: int, before: int = 20, after: int = 20):
    """One event: candles (trade OHLC) with the NBBO mid, anchor / entry marked;
    bar delta; cumulative delta; sweep imbalance and off-exchange share."""
    import matplotlib.pyplot as plt
    from datetime import datetime, timezone

    a, e = int(ds.ev["anchor"][i]), int(ds.ev["entry"][i])
    lo, hi = a - before, a + after + 1
    idx = np.arange(lo, hi)
    b, f = ds.bars, ds.feat
    name = PATTERNS[int(ds.ev["pattern"][i])]
    d = int(ds.ev["dir"][i])
    sym, day = ds.session[int(ds.ev["day"][i])]
    fig, axes = plt.subplots(4, 1, figsize=(12, 8.5), sharex=True, constrained_layout=True,
                             gridspec_kw={"height_ratios": [3, 1.2, 1.2, 1.2]})
    ax = axes[0]
    kind = {"FAILED": ("failed breakout", "failed breakdown")}.get(name, ("top", "bottom"))[0 if d < 0 else 1]
    _style(ax, f"{name}: {kind}, expected {'down' if d < 0 else 'up'} — {sym} {day} · {ds.interval}-min bars "
               f"(illustration: the most recent event with a full window, not picked by outcome)", "price")
    for k in idx:
        o, c = b["open"][k], b["close"][k]
        col = BUY if c >= o else SELL
        ax.vlines(k, b["low"][k], b["high"][k], color=col, linewidth=1)
        ax.add_patch(plt.Rectangle((k - 0.32, min(o, c)), 0.64, max(abs(c - o), 1e-9), color=col))
    ax.plot(idx, b["mid"][idx], color=TEXT2, linewidth=1, label="NBBO mid at close")
    ax.axvline(a, color=COLORS[name], linewidth=1.5, label="anchor (extreme)")
    if e != a:
        ax.axvline(e, color=COLORS[name], linewidth=1.5, linestyle=":", label="entry (pattern known)")
    ax.legend(fontsize=7, frameon=False, loc="best")

    ax = axes[1]
    _style(ax, "bar delta", "(buy − sell) ÷ (buy + sell)")
    dv = f["delta"][idx]
    ax.bar(idx, dv, color=[BUY if v >= 0 else SELL for v in np.nan_to_num(dv)], width=0.7)
    ax.axhline(0, color=TEXT2, linewidth=0.6)
    ax = axes[2]
    _style(ax, "cumulative delta since the open", "mean bars of volume")
    ax.plot(idx, f["cvd"][idx], color=TEXT, linewidth=1.5)
    ax = axes[3]
    _style(ax, "sweep imbalance (bars) · off-exchange share (line)", "share of volume")
    sv = f["sweep"][idx]
    ax.bar(idx, sv, color=[BUY if v >= 0 else SELL for v in np.nan_to_num(sv)], width=0.7)
    ax.plot(idx, f["off"][idx], color=BASELINE, linewidth=1.2)
    for axx in axes:
        axx.axvline(a, color=COLORS[name], linewidth=0.8, alpha=0.6)
    ticks = idx[::5]
    axes[-1].set_xticks(ticks, [datetime.fromtimestamp(ds.time[k] / 1000, timezone.utc).strftime("%H:%M")
                                for k in ticks], fontsize=7)
    return fig
