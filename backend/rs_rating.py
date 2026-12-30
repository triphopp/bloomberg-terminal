"""RS Rating — IBD-style relative strength inside one market, computed once per session.

What it is
----------
How strongly a stock has moved against the market over the last year, as a
percentile 0–99 among the S&P 500 (99 = stronger than 99% of its members):

    S      = 0.4·R3M + 0.2·R6M + 0.2·R9M + 0.2·R12M      (63-session quarters)
    RS raw = (1 + S_stock) / (1 + S_SPY) × 100

Each market is a ranking of its own (`MARKETS`, 2026-12-21): the same formula, against
that market's own reference and among that market's own shares. A Thai RS and a US RS
are never in one list — 90 means "stronger than 90% of its own market".

    US   the S&P 500 members, against SPY
    TH   every share on the SET board (no property / infrastructure funds or REITs, no mai), against
         TDEX.BK, the SET50 ETF — Yahoo keeps no history for ^SET.BK (one bar), and
         TDEX is dividend-adjusted like the shares, as SPY is

The method follows the open-source skyte → Fred6725 → lssee003 "relative-strength"
project (Apache-2.0), reviewed 2026-12-12; this is our own code with the faults
found there fixed (also sent upstream as Fred6725/relative-strength #2–#4):

- the stock and SPY are measured over the SAME dates (windows start on SPY's
  session; a shorter history starts both at the stock's first close; a missing
  day uses the last close before) — upstream cut each series by candle count;
- the 52-week high comes from the same adjusted candles as the price;
- share classes with a dot (BRK.B) stay in;
- the session asked for is included (`end` is exclusive in yfinance).

Beside it: 12-1 momentum (12-month return skipping the last 21 sessions — the
last month tends to reverse), % from the 52-week high, average $ volume, and the
price on its own (2026-12-15): the 3-month return NOT against SPY (`ret3m`) and the
close against its 200-session average (`vs200`). RS is relative — a stock can rank
5 while it rose 8% in a market up 30% — so the FALL sort (RS dropping fastest) keeps
only names whose price is falling too (`price_falling`: ret3m < 0 and below the 200D).

RS is momentum: context, never a buy / sell call, never one term of a weighted
score. Momentum crashes after sharp rebounds (Daniel & Moskowitz 2016).

Where
-----
`<SYNC_DIR>/rs-rating/` (else backend/cache/rs_rating/) — files, no table:

    <session>.json.gz   one per US session: every ranked row + industries
    <session>.claim     which machine is computing it (heartbeat)
    members.json        the S&P 500 members used (SPY holdings, State Street), daily
    meta.json           Yahoo screener metadata (sector, industry, cap), weekly
    TH/                 the same session files and claims of the Thai market

US universe = the S&P 500, read from State Street's daily SPY holdings file (one
GET) — the user's call, 2026-12-12: index membership is accepted as a first
fundamental screen, and a whole-market run (~5,700 Yahoo history requests in
9 minutes) drew 146 rate-limit refusals on the rest of the app. A percentile
here ranks a stock against the other members only, not the whole market.

One machine computes a session; the other finds the claim or the file and reads.
A run is ~505 Yahoo history requests in batches of 100 with a pause, through
yahoo_gate (≤ YAHOO_MAX_CONCURRENT at once); it stops for an upstream_cooldown
and resumes. Compute is one numpy pass (milliseconds) — the
run is bound by the download, so there is no Rust kernel (CLAUDE.md "Rust first:
measure first").

TH: ~645 requests (35 s measured 2026-12-21). Members, industry group and sector are the
SET's own (`reference_data/set_sectors.tsv`, refreshed by hand — a share listed since is
not ranked until then); names and market caps come from the weekly symbol listing. The
SET has no holiday list here, so a run first asks five large shares for the last day
that really traded: no trade on the expected day = a holiday or Yahoo is late, and
nothing else is downloaded. Yahoo also serves days nobody traded and goes on printing
zero-volume candles for a suspended or merged share; `align` leaves both out.

Env: RS_RATING = auto (compute when nobody else does; default) · never (read
only) · off (no loop). RS_RATING_AFTER_ET = earliest New York time after a
session to start (default 17:00; the US run only — the SET's starts after 18:00 Bangkok).
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import os
import re
import threading
import time
import warnings
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
SUBDIR = "rs-rating"
REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_ROOT = Path(__file__).resolve().parent / "cache" / "rs_rating"
REFERENCE = "SPY"
UNIVERSE = {"id": "sp500", "name": "S&P 500", "source": "State Street SPY holdings"}


@dataclass(frozen=True)
class Market:
    """What differs between two markets; the method (RULES) does not."""
    key: str
    tz: ZoneInfo
    reference: str                     # the series every share is measured against
    reference_name: str
    currency: str                      # of price, market cap and traded value
    universe: dict
    liquid_mcap: float                 # liquid = market cap ≥ this …
    liquid_adv: float                  # … and average traded value (50) ≥ this
    folder: str = ""                   # under root(); "" = the root itself (US, as before)
    after: tuple[int, int] = (17, 0)   # local time a session's data should be out
    probes: tuple[str, ...] = ()       # no holiday list → who says the market traded


MARKETS: dict[str, Market] = {
    "US": Market("US", ET, REFERENCE, "SPY", "USD", UNIVERSE, 300e6, 2e6),
    "TH": Market("TH", ZoneInfo("Asia/Bangkok"), "TDEX.BK", "TDEX (SET50)", "THB",
                 {"id": "set", "name": "SET", "source": "SET sector composition, no funds / REITs"},
                 3e9, 10e6, folder="TH", after=(18, 0),
                 probes=("PTT.BK", "AOT.BK", "ADVANC.BK", "CPALL.BK", "KBANK.BK")),
}
PROBES_MIN = 3                         # probes that must have traded for the day to count
SESSION_SHARE = 0.5                    # a day counts when ≥ this share of the usual number of shares traded

RULES: dict[str, Any] = {
    "quarter": 63,                     # sessions per quarter
    "weights": [0.4, 0.2, 0.2, 0.2],   # R3M, R6M, R9M, R12M
    "month": 20,                       # sessions per "month" for the 1M/3M/6M-ago values
    "min_candles": 120,                # fewer → not ranked
    "min_candles_ago": 20,             # closes needed up to an ago-cut
    "stale_sessions": 10,              # last close older than this → delisted / halted, not ranked
    "mom_skip": 21,                    # 12-1 momentum: skip the last month
    "mom_span": 252,
    "high_span": 252,
    "ma_span": 200,                    # vs200: close against its 200-session average
    "adv_span": 50,
    "liquid_mcap": 300e6,              # US: liquid = market cap ≥ $300M …
    "liquid_adv": 2e6,                 # … and average $ volume (50) ≥ $2M (TH: MARKETS)
    "industry_min": 3,                 # members for an industry RS
    "history_months": 18,
}

BATCH = 100
BATCH_PAUSE_S = 2.0
RETRY_BATCH = 25
RETRY_PAUSE_S = 30
SCREEN_PAUSE_S = 0.5
META_MAX_AGE_D = 7
MEMBERS_MIN = 450                  # fewer rows than this = a broken holdings file
MEMBERS_MAX_AGE_D = 7              # a saved member list older than this is not used
SCREEN_MIN_CAP = 1e9               # metadata: the S&P 500 needs only names ≥ $1B
_TICKER = re.compile(r"^[A-Z]{1,5}(-[A-Z])?$")   # a placeholder row ("2602335D") is no ticker
CLAIM_STALE_S = 20 * 60
CHECK_EVERY_S = 600
STARTUP_DELAY_S = 120
KEEP_FILES = 400
EXCHANGES = ["NMS", "NYQ", "ASE", "NGM", "NCM", "BTS", "PCX"]

_lock = threading.RLock()
_run_lock = threading.Lock()
_started = False
# the run going on (one at a time, whatever the market) …
_state: dict[str, Any] = {"running": False, "market": None, "phase": None, "done": 0, "total": 0,
                          "session": None, "last_check": None, "waiting": None}
# … and how the last one of each market ended. `no_trade` = (expected session, when asked).
_last: dict[str, dict[str, Any]] = {k: {"last_error": None, "last_run": None, "no_trade": None} for k in MARKETS}
_file_cache: dict[tuple[str, str], tuple[float, dict]] = {}


# ── where + settings ──────────────────────────────────────────────────────────

def mode() -> str:
    value = os.getenv("RS_RATING", "auto").strip().lower()
    return value if value in ("auto", "never", "off") else "auto"


def after_et() -> tuple[int, int]:
    raw = os.getenv("RS_RATING_AFTER_ET", "17:00").strip()
    try:
        h, m = (int(x) for x in raw.split(":", 1))
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except ValueError:
        pass
    return 17, 0


def drive_root() -> Optional[Path]:
    """`<SYNC_DIR>/rs-rating` when this machine has the shared folder, else None."""
    try:
        from sync import config as sync_config
        base = sync_config.sync_dir()
    except Exception:  # noqa: BLE001
        return None
    if not base or not base.is_dir():
        return None
    folder = base / SUBDIR
    try:
        folder.resolve().relative_to(REPO_ROOT)
        return None                     # never inside the repository
    except (ValueError, OSError):
        return folder


def root(market: str = "US") -> Path:
    base = drive_root() or LOCAL_ROOT
    folder = MARKETS[market].folder
    return base / folder if folder else base


def market_of(symbol: str) -> str:
    """The market whose ranking a symbol belongs to, by its Yahoo suffix."""
    return "TH" if symbol.strip().upper().endswith(".BK") else "US"


def device() -> str:
    try:
        from sync import config as sync_config
        return sync_config.device_id()
    except Exception:  # noqa: BLE001
        return "device"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def error_label(exc: BaseException) -> str:
    """What failed, without the message (a URL could be in it)."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return type(exc).__name__ + (f" {status}" if status else "")


# ── sessions ──────────────────────────────────────────────────────────────────

def latest_closed_session(now: Optional[datetime] = None, market: str = "US") -> str:
    """The latest session whose data should be out: today after the market's hour
    (RS_RATING_AFTER_ET for the US) on a trading day, else the trading day before.
    For the SET a weekday is taken for a trading day; `traded_session` corrects it."""
    from us_trading_days import is_us_trading_day
    mk = MARKETS[market]
    is_day = is_us_trading_day if market == "US" else (lambda d: d.weekday() < 5)
    now = (now or datetime.now(mk.tz)).astimezone(mk.tz)
    d = now.date()
    if not (is_day(d) and (now.hour, now.minute) >= (after_et() if market == "US" else mk.after)):
        d -= timedelta(days=1)
        while not is_day(d):
            d -= timedelta(days=1)
    return d.isoformat()


def traded_session(expected: str, market: str) -> str:
    """The last day up to `expected` on which the market really traded: one small request
    per probe share. A market with no probes keeps its own calendar's answer."""
    mk = MARKETS[market]
    if not mk.probes:
        return expected
    end = date.fromisoformat(expected) + timedelta(days=1)
    _wait_cooldown()
    frames = _download(list(mk.probes), end - timedelta(days=21), end)
    votes: dict[str, int] = {}
    for f in frames.values():
        for d in f.index[f["volume"] > 0]:
            key = d.date().isoformat()
            votes[key] = votes.get(key, 0) + 1
    days = [d for d, n in votes.items() if n >= PROBES_MIN]
    if not days:
        raise RuntimeError(f"Yahoo has no {market} candles for the probe shares")
    return max(days)


# ── universe ──────────────────────────────────────────────────────────────────

def parse_members(content: bytes) -> dict:
    """State Street's SPY holdings .xlsx → {as_of, symbols} in Yahoo's spelling (BRK.B → BRK-B)."""
    import sector_membership as sm
    doc = sm.parse_ssga_holdings(content)
    syms = sorted({t for t in (sm.us_yahoo(r["ticker"]) for r in doc["rows"]) if _TICKER.match(t)})
    return {"as_of": doc.get("as_of"), "symbols": syms}


def load_members() -> Optional[dict]:
    try:
        return json.loads((root() / "members.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "members file unreadable")
        return None


def set_members() -> tuple[dict, dict]:
    """(members, metadata) of the SET board, from files on this machine: the SET's own
    composition, with the weekly symbol listing's names and market caps where it has them."""
    import sector_membership as sm
    import symbol_listing
    snap = sm.load_set_snapshot()
    parts = (symbol_listing.load_file() or {}).get("parts") or {}
    listed = {q["symbol"]: q for q in (parts.get("TH shares") or {}).get("rows") or []}
    meta: dict[str, dict] = {}
    for m in snap["members"]:
        if m["sector"] == "PF&REIT" or m["name"].endswith(" FUND") or " FUND (" in m["name"]:
            continue                    # DIF, TFFIF …: infrastructure funds sit in ordinary sectors
        sym = sm.th_yahoo(m["symbol"])
        q = listed.get(sym) or {}
        meta[sym] = {"name": q.get("name") or m["name"], "sector": sm.SET_INDUSTRIES[m["industry"]],
                     "industry": sm.SET_SECTORS[m["sector"]][1],
                     "mcap": q.get("cap") or (m["cap"] * 1e6) or None, "exch": "SET"}
    return ({"as_of": snap["as_of"], "symbols": sorted(meta)},
            {"fetched": snap["as_of"], "symbols": meta})


def ensure_members() -> dict:
    """Today's S&P 500 members; the saved list (≤ a week old) when State Street fails."""
    import requests  # observed by upstream_health
    import sector_membership as sm
    saved = load_members()
    try:
        r = requests.get(sm.SSGA_URL.format(t="spy"), timeout=60)
        r.raise_for_status()
        doc = parse_members(r.content)
        if len(doc["symbols"]) < MEMBERS_MIN:
            raise RuntimeError(f"SPY holdings too short ({len(doc['symbols'])} rows)")
    except Exception as exc:  # noqa: BLE001
        age = time.time() - float((saved or {}).get("fetched_at") or 0)
        if saved and age < MEMBERS_MAX_AGE_D * 86400:
            logger.warning("rs-rating: SPY holdings failed (%s) — keeping %s", error_label(exc), saved.get("as_of"))
            return saved
        raise
    doc.update(fetched=datetime.now(ET).isoformat(timespec="seconds"), fetched_at=time.time())
    _atomic_write(root() / "members.json", json.dumps(doc, separators=(",", ":")).encode("utf-8"))
    return doc


def _screener_industries() -> list[tuple[str, str]]:
    from yfinance.const import EQUITY_SCREENER_EQ_MAP
    out = []
    for sector, inds in EQUITY_SCREENER_EQ_MAP["industry"].items():
        for ind in sorted(inds):
            out.append((sector, ind))
    return out


def fetch_metadata(pause: float = SCREEN_PAUSE_S) -> dict[str, dict]:
    """Symbol → {name, sector, industry, mcap, exch} from Yahoo's screener, one
    query per industry (145), 250 a page. Weekly: these change slowly."""
    import yfinance as yf
    from yfinance import EquityQuery

    def screen(query, offset: int) -> dict:
        # A long-running process meets Yahoo's "Invalid Crumb" (401) on the screener's
        # POST; a fresh attempt gets a new crumb.
        for attempt in range(4):
            try:
                return yf.screen(query, sortField="intradaymarketcap", sortAsc=False, size=250, offset=offset)
            except Exception:  # noqa: BLE001
                if attempt == 3:
                    raise
                _wait_cooldown()
                time.sleep(2 * (attempt + 1))
        return {}

    meta: dict[str, dict] = {}
    pairs = _screener_industries()
    failed = 0
    for sector, industry in pairs:
        query = EquityQuery("and", [
            EquityQuery("eq", ["region", "us"]),
            EquityQuery("eq", ["industry", industry]),
            EquityQuery("is-in", ["exchange", *EXCHANGES]),
            EquityQuery("gt", ["intradaymarketcap", SCREEN_MIN_CAP]),
        ])
        offset = 0
        while True:
            try:
                res = screen(query, offset)
            except Exception as exc:  # noqa: BLE001 — one industry missing is not the run
                failed += 1
                logger.warning("rs-rating: screener %s failed (%s)", industry, error_label(exc))
                if failed > len(pairs) // 10:
                    raise RuntimeError(f"screener failing ({failed} industries, last {error_label(exc)})") from exc
                break
            quotes = res.get("quotes") or []
            for q in quotes:
                sym = q.get("symbol")
                if not sym or q.get("quoteType") not in (None, "EQUITY"):
                    continue
                meta[sym] = {
                    "name": q.get("shortName") or q.get("longName") or q.get("displayName"),
                    "sector": sector, "industry": industry,
                    "mcap": q.get("marketCap"), "exch": q.get("exchange"),
                }
            offset += len(quotes)
            total = int(res.get("total") or 0)
            time.sleep(pause)
            if not quotes or offset >= total:
                break
    if len(meta) < 1000:
        raise RuntimeError(f"screener returned too few names ({len(meta)})")
    return meta


def load_meta() -> Optional[dict]:
    try:
        return json.loads((root() / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "meta file unreadable")
        return None


def ensure_meta(force: bool = False) -> dict:
    doc = load_meta()
    fresh = doc and (time.time() - float(doc.get("fetched_at") or 0)) < META_MAX_AGE_D * 86400
    if fresh and not force:
        return doc
    _state["phase"] = "metadata"
    try:
        meta = fetch_metadata()
    except Exception:
        if doc:                          # last week's metadata is still good enough
            logger.warning("rs-rating: metadata refresh failed — keeping %s", doc.get("fetched"))
            return doc
        raise
    doc = {"fetched": datetime.now(ET).isoformat(timespec="seconds"), "fetched_at": time.time(),
           "device": device(), "symbols": meta}
    _atomic_write(root() / "meta.json", json.dumps(doc, separators=(",", ":")).encode("utf-8"))
    return doc


def universe(members: Iterable[str], reference: str = REFERENCE) -> list[str]:
    """The index members, without the reference itself."""
    return sorted(set(members) - {reference})


# ── download ──────────────────────────────────────────────────────────────────

def _wait_cooldown(max_wait_s: int = 3 * 3600) -> None:
    """Hold while Yahoo is cooling down after a 429 (upstream_cooldown)."""
    try:
        import upstream_cooldown
    except Exception:  # noqa: BLE001
        return
    waited = 0
    while True:
        until = upstream_cooldown.active(upstream_cooldown.YAHOO)
        if not until:
            _state["waiting"] = None
            return
        _state["waiting"] = f"Yahoo cooldown until {until}"
        if waited >= max_wait_s:
            raise RuntimeError("Yahoo cooldown did not end")
        time.sleep(60)
        waited += 60


def _download(symbols: list[str], start: date, end_exclusive: date) -> dict[str, pd.DataFrame]:
    import yfinance as yf
    df = yf.download(tickers=list(symbols), start=start.isoformat(), end=end_exclusive.isoformat(),
                     auto_adjust=True, progress=False, threads=True, ignore_tz=True)
    out: dict[str, pd.DataFrame] = {}
    if df is None or df.empty:
        return out
    for sym in symbols:
        try:
            part = pd.DataFrame({
                "close": df["Close"][sym], "high": df["High"][sym], "volume": df["Volume"][sym],
            }).dropna(subset=["close"])
        except KeyError:
            continue
        if not part.empty:
            part.index = pd.DatetimeIndex(part.index).normalize()
            out[sym] = part
    return out


def download_all(symbols: list[str], session: str, on_batch=None,
                 reference: str = REFERENCE) -> dict[str, pd.DataFrame]:
    """Daily candles of `symbols` + the reference up to and including `session`, in batches;
    the ones that came back empty are retried once in smaller batches."""
    end = date.fromisoformat(session) + timedelta(days=1)          # yfinance `end` is exclusive
    start = end - timedelta(days=int(RULES["history_months"] * 30.5))
    todo = [reference] + [s for s in symbols if s != reference]
    got: dict[str, pd.DataFrame] = {}
    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    _state.update(phase="prices", done=0, total=len(todo))
    for pass_no, size, pause in ((1, BATCH, BATCH_PAUSE_S), (2, RETRY_BATCH, BATCH_PAUSE_S)):
        if pass_no == 2:
            missing = [s for s in todo if s not in got]
            if not missing:
                break
            time.sleep(RETRY_PAUSE_S)
            batches = [missing[i:i + size] for i in range(0, len(missing), size)]
        for batch in batches:
            _wait_cooldown()
            try:
                got.update(_download(batch, start, end))
            except Exception as exc:  # noqa: BLE001 — the retry pass picks these up
                logger.warning("rs-rating: batch failed (%s)", error_label(exc))
            _state["done"] = len(got)
            if on_batch:
                on_batch()
            time.sleep(pause)
    return got


# ── compute (pure) ────────────────────────────────────────────────────────────

def traded_days(frames: dict[str, pd.DataFrame], symbols: list[str]) -> pd.DatetimeIndex:
    """The days a market really traded: at least SESSION_SHARE of the usual (median)
    number of `symbols` had volume. Yahoo has days on which nobody did."""
    vol = pd.DataFrame({s: frames[s]["volume"].loc[~frames[s].index.duplicated(keep="last")]
                        for s in symbols if s in frames})
    n = (vol > 0).sum(axis=1)
    return pd.DatetimeIndex(n.index[n >= SESSION_SHARE * n[n > 0].median()]).sort_values()


def drop_after_last_trade(frame: pd.DataFrame) -> pd.DataFrame:
    """A share suspended or merged away goes on as zero-volume candles at its last
    price: those are not closes, so it must read as stopped, not as flat."""
    traded = frame.index[frame["volume"] > 0]
    return frame.loc[: traded[-1]] if len(traded) else frame.iloc[:0]


def align(frames: dict[str, pd.DataFrame], symbols: list[str], reference: str = REFERENCE,
          own_calendar: bool = False) -> tuple[pd.DatetimeIndex, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The reference's sessions, and close / high / volume of `symbols` on them (NaN = no
    candle), plus the reference's close. Rows follow `symbols`.

    own_calendar: the sessions are the days the shares themselves traded (`traded_days`),
    the reference's close is carried over a day it lacks, and a share that stopped trading
    ends at its last trade."""
    ref = frames[reference]["close"]
    if own_calendar:
        ref = ref[~ref.index.duplicated(keep="last")]
        dates = traded_days(frames, symbols)
        dates = dates[dates >= ref.index[0]]
        ref = ref.reindex(dates.union(ref.index)).ffill().reindex(dates)
        frames = {s: drop_after_last_trade(frames[s]) for s in symbols if s in frames}
    dates = pd.DatetimeIndex(ref.index)
    n, L = len(symbols), len(dates)
    C = np.full((n, L), np.nan)
    H = np.full((n, L), np.nan)
    V = np.full((n, L), np.nan)
    for i, s in enumerate(symbols):
        f = frames.get(s)
        if f is None or f.empty:
            continue
        f = f[~f.index.duplicated(keep="last")].reindex(dates)
        C[i] = f["close"].to_numpy(dtype=float)
        H[i] = f["high"].to_numpy(dtype=float)
        V[i] = f["volume"].to_numpy(dtype=float)
    return dates, C, H, V, ref.to_numpy(dtype=float)


def _ffill(a: np.ndarray) -> np.ndarray:
    """Last value on or before each column, per row (NaN before the first)."""
    mask = np.isnan(a)
    idx = np.where(~mask, np.arange(a.shape[1]), 0)
    np.maximum.accumulate(idx, axis=1, out=idx)
    out = a[np.arange(a.shape[0])[:, None], idx]
    out[np.cumsum(~mask, axis=1) == 0] = np.nan
    return out


def rs_raw(C: np.ndarray, ref: np.ndarray, cut: int = 0, min_n: int | None = None) -> np.ndarray:
    """Raw RS of every row with the data cut `cut` sessions before the end.

    Quarter n starts at session e+1−n·63 (clamped to 0), as `tail(n*63)` did, or at the
    row's first close when later — the same start for the stock and SPY. NaN when the
    row has fewer than `min_n` closes up to the cut."""
    q, w = RULES["quarter"], RULES["weights"]
    if min_n is None:
        min_n = RULES["min_candles"]
    n, L = C.shape
    e = L - 1 - cut
    if e < 1:
        return np.full(n, np.nan)
    have = ~np.isnan(C[:, : e + 1])
    count = have.sum(axis=1)
    first = np.where(count > 0, have.argmax(axis=1), L)
    P = _ffill(C[:, : e + 1])
    rows = np.arange(n)
    end_px = P[:, e]
    s_stock = np.zeros(n)
    s_ref = np.zeros(n)
    for k, weight in enumerate(w, start=1):
        start = np.maximum(max(e + 1 - k * q, 0), np.minimum(first, e))
        s_stock += weight * (end_px / P[rows, start] - 1)
        s_ref += weight * (ref[e] / ref[start] - 1)
    out = (1 + s_stock) / (1 + s_ref) * 100
    out[(count < min_n) | ~np.isfinite(out)] = np.nan
    return out


def percentile(values: np.ndarray) -> np.ndarray:
    """0–99 rank among the finite values (equal-count buckets, as qcut(100)); NaN stays NaN."""
    out = np.full(values.shape, np.nan)
    ok = np.isfinite(values)
    m = int(ok.sum())
    if m == 0:
        return out
    order = np.argsort(values[ok], kind="mergesort")
    ranks = np.empty(m)
    ranks[order] = np.arange(m)
    out[ok] = np.floor(ranks * 100 / m)
    return out


def compute(symbols: list[str], C: np.ndarray, H: np.ndarray, V: np.ndarray, ref: np.ndarray,
            meta: dict[str, dict], market: str = "US") -> dict:
    """Every ranked row and the industry table. Pure: no I/O."""
    mk = MARKETS[market]
    n, L = C.shape
    month = RULES["month"]
    have = ~np.isnan(C)
    last_idx = np.where(have.any(axis=1), L - 1 - have[:, ::-1].argmax(axis=1), -1)
    alive = last_idx >= L - 1 - RULES["stale_sessions"]

    rs = rs_raw(C, ref, 0)
    rs[~alive] = np.nan
    ranked = np.isfinite(rs)
    keep = lambda a: np.where(ranked, a, np.nan)  # noqa: E731 — ago-values only for today's ranked names
    pct = percentile(rs)
    ago = {f"p{k}m": percentile(keep(rs_raw(C, ref, k * month, RULES["min_candles_ago"]))) for k in (1, 3, 6)}

    P = _ffill(C)
    span, skip = RULES["mom_span"], RULES["mom_skip"]
    first = np.where(have.any(axis=1), have.argmax(axis=1), L)
    mom = np.full(n, np.nan)
    if L > span:
        ok = first <= L - 1 - span
        mom[ok] = P[ok, L - 1 - skip] / P[ok, L - 1 - span] - 1
    mom = keep(mom)
    mom_pct = percentile(mom)

    # the price on its own (not against SPY): 3-month return and the close vs its 200-session
    # average, over the same forward-filled closes; NaN when the history is shorter than the span
    q = RULES["quarter"]
    ret3m = np.full(n, np.nan)
    if L > q:
        ok = first <= L - 1 - q
        ret3m[ok] = P[ok, L - 1] / P[ok, L - 1 - q] - 1
    ret3m = keep(ret3m)
    ma = RULES["ma_span"]
    vs200 = np.full(n, np.nan)
    if L >= ma:
        ok = first <= L - ma
        vs200[ok] = P[ok, L - 1] / P[ok, L - ma:].mean(axis=1) - 1
    vs200 = keep(vs200)

    hs = RULES["high_span"]
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # all-NaN rows of names not ranked
        hi = np.nanmax(np.fmax(H[:, -hs:], C[:, -hs:]), axis=1)
        last_close = P[:, -1]
        hi_pct = (last_close / hi - 1) * 100
        dv = (C * V)[:, -RULES["adv_span"]:]
        adv = np.nanmean(dv, axis=1)

    rows = []
    for i in np.flatnonzero(ranked):
        s = symbols[i]
        m = meta.get(s) or {}
        mcap = m.get("mcap")
        a = None if not np.isfinite(adv[i]) else float(adv[i])
        rows.append({
            "symbol": s, "name": m.get("name"), "sector": m.get("sector"), "industry": m.get("industry"),
            "exch": m.get("exch"), "mcap": mcap,
            "close": _num(last_close[i], 4), "rs_raw": _num(rs[i], 2), "rs": _int(pct[i]),
            "rs_1m": _int(ago["p1m"][i]), "rs_3m": _int(ago["p3m"][i]), "rs_6m": _int(ago["p6m"][i]),
            "mom12_1": _num(mom[i] * 100 if np.isfinite(mom[i]) else np.nan, 2), "mom_pct": _int(mom_pct[i]),
            "from_high": _num(hi_pct[i], 2),
            "ret3m": _num(ret3m[i] * 100, 2), "vs200": _num(vs200[i] * 100, 2),
            "adv50": _num(a, 0) if a is not None else None,
            "liquid": bool(mcap is not None and mcap >= mk.liquid_mcap and a is not None
                           and a >= mk.liquid_adv),
        })
    return {"rows": rows, "industries": industries(rows)}


def industries(rows: list[dict]) -> list[dict]:
    """Median member percentile per industry (≥ industry_min members), ranked 0–99."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("industry"):
            groups.setdefault(r["industry"], []).append(r)
    table = []
    for ind, members in groups.items():
        if len(members) < RULES["industry_min"]:
            continue
        p = [m["rs"] for m in members]
        p3 = [m["rs_3m"] for m in members if m["rs_3m"] is not None]
        top = sorted(members, key=lambda m: (-m["rs"], -(m["rs_raw"] or 0)))
        table.append({
            "industry": ind, "sector": members[0].get("sector"), "n": len(members),
            "median": float(np.median(p)), "median_3m": float(np.median(p3)) if p3 else None,
            "top": [m["symbol"] for m in top[:5]],
        })
    med = np.array([t["median"] for t in table], dtype=float)
    ranks = percentile(med)
    for t, r in zip(table, ranks):
        t["rs"] = _int(r)
    table.sort(key=lambda t: (-t["median"], t["industry"]))
    return table


def _num(x, nd: int):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return round(x, nd) if nd else int(round(x))


def _int(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return int(x) if math.isfinite(x) else None


# ── files ─────────────────────────────────────────────────────────────────────

def session_path(session: str, market: str = "US") -> Path:
    return root(market) / f"{session}.json.gz"


def sessions(market: str = "US") -> list[str]:
    try:
        return sorted(p.name[:10] for p in root(market).glob("????-??-??.json.gz"))
    except OSError:
        return []


def load_session(session: Optional[str] = None, market: str = "US") -> Optional[dict]:
    """One session's file (the latest when None), cached by mtime."""
    if session is None:
        have = sessions(market)
        if not have:
            return None
        session = have[-1]
    path = session_path(session, market)
    key = (session, market)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _lock:
        hit = _file_cache.get(key)
        if hit and hit[0] == mtime:
            return hit[1]
    try:
        doc = json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
    except (OSError, ValueError, EOFError) as exc:
        warn_unless_absent(logger, exc, "session unreadable %s", path.name)
        return None
    doc["_by_symbol"] = {r["symbol"]: r for r in doc.get("rows", [])}
    doc["_by_industry"] = {t["industry"]: t for t in doc.get("industries", [])}
    with _lock:
        _file_cache[key] = (mtime, doc)
        for old in sorted(_file_cache)[:-70 * len(MARKETS)]:
            _file_cache.pop(old, None)
    return doc


def write_session(session: str, payload: dict, market: str = "US") -> Path:
    path = session_path(session, market)
    _atomic_write(path, gzip.compress(json.dumps(payload, separators=(",", ":")).encode("utf-8")))
    return path


def prune(keep: int = KEEP_FILES, market: str = "US") -> int:
    have = sessions(market)
    gone = 0
    for s in have[:-keep] if len(have) > keep else []:
        try:
            session_path(s, market).unlink()
            gone += 1
        except OSError:
            pass
    return gone


# ── one machine computes ──────────────────────────────────────────────────────

def read_claim(session: str, market: str = "US") -> Optional[dict]:
    try:
        return json.loads((root(market) / f"{session}.claim").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "rs-rating: claim of %s not read", session)
        return None


def hold_claim(session: str, me: str, now: Optional[float] = None,
               market: str = "US") -> tuple[bool, Optional[dict]]:
    """(this machine may compute `session`, the claim as it stands). Takes a free or
    stale claim, renews its own, never takes a live one."""
    now = time.time() if now is None else now
    cur = read_claim(session, market)
    ours = cur is not None and cur.get("device") == me
    stale = cur is None or now - float(cur.get("heartbeat") or 0) > CLAIM_STALE_S
    if not ours and not stale:
        return False, cur
    claim = {"device": me, "heartbeat": now, "since": cur.get("since") if ours else now}
    _atomic_write(root(market) / f"{session}.claim", json.dumps(claim).encode("utf-8"))
    after = read_claim(session, market)          # two machines in the same second: the file says who won
    return (after or {}).get("device") == me, after


def drop_claim(session: str, market: str = "US") -> None:
    try:
        (root(market) / f"{session}.claim").unlink()
    except OSError:
        pass


# ── a run ─────────────────────────────────────────────────────────────────────

def _members_and_meta(market: str) -> tuple[dict, dict]:
    if market == "TH":
        return set_members()
    return ensure_members(), ensure_meta()


def run(session: Optional[str] = None, *, reason: str = "manual", market: str = "US") -> dict:
    """Compute one session of one market and write its file. Returns a short status dict."""
    mk = MARKETS[market]
    last = _last[market]
    expected = session or latest_closed_session(market=market)
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "why": "already running"}
    me = device()
    session = expected
    claimed = False
    try:
        started = time.time()
        _state.update(running=True, market=market, session=session, phase="session", done=0, total=0)
        session = traded_session(expected, market)
        if session != expected:
            last["no_trade"] = (expected, time.time())
            if _done(session, market):
                last["last_error"] = None
                return {"ok": False, "why": _no_trade_text(expected)}
        ok, claim = hold_claim(session, me, market=market)
        if not ok:
            return {"ok": False, "why": f"{(claim or {}).get('device')} is computing {session}"}
        claimed = True
        last["last_error"] = None
        _state.update(session=session, phase="universe")
        members, meta_doc = _members_and_meta(market)
        meta = meta_doc["symbols"]
        syms = universe(members["symbols"], mk.reference)
        frames = download_all(syms, session, on_batch=lambda: hold_claim(session, me, market=market),
                              reference=mk.reference)
        if mk.reference not in frames:
            raise RuntimeError(f"{mk.reference} could not be downloaded — no rankings this run")
        _state["phase"] = "compute"
        dates, C, H, V, ref = align(frames, syms, mk.reference, own_calendar=bool(mk.probes))
        got = dates[-1].date().isoformat() if len(dates) else None
        if got != session:
            who = "enough of its shares" if mk.probes else mk.reference
            raise RuntimeError(f"Yahoo has no {session} candle for {who} yet (last {got})")
        result = compute(syms, C, H, V, ref, meta, market)
        payload = {
            "session": session, "market": market,
            "computed_at": datetime.now(mk.tz).isoformat(timespec="seconds"),
            "device": me, "reason": reason, "took_s": round(time.time() - started),
            "universe": {**mk.universe, "as_of": members.get("as_of")},
            "counts": {"members": len(members["symbols"]), "universe": len(syms),
                       "downloaded": sum(s in frames for s in syms),
                       "ranked": len(result["rows"]),
                       "liquid": sum(r["liquid"] for r in result["rows"])},
            "meta_fetched": meta_doc.get("fetched"),
            "rules": {**RULES, "liquid_mcap": mk.liquid_mcap, "liquid_adv": mk.liquid_adv},
            "rows": result["rows"], "industries": result["industries"],
        }
        write_session(session, payload, market)
        prune(market=market)
        last["last_run"] = {"session": session, "at": payload["computed_at"], "ok": True,
                            "counts": payload["counts"], "took_s": payload["took_s"]}
        logger.info("rs-rating: %s %s ranked %d of %d (%ds)", market, session, len(result["rows"]),
                    len(syms), payload["took_s"])
        return {"ok": True, "session": session, "counts": payload["counts"]}
    except Exception as exc:  # noqa: BLE001
        label = error_label(exc) if not isinstance(exc, RuntimeError) else str(exc)
        label = f"{_state.get('phase') or 'start'}: {label}"
        last.update(last_error=label, last_run={"session": expected, "ok": False, "error": label,
                                                "at": datetime.now(mk.tz).isoformat(timespec="seconds")})
        logger.warning("rs-rating: %s %s failed (%s)", market, session, label)
        return {"ok": False, "why": label}
    finally:
        if claimed and (read_claim(session, market) or {}).get("device") == me:
            drop_claim(session, market)
        _state.update(running=False, market=None, phase=None, waiting=None)
        _run_lock.release()


def _no_trade_text(expected: str) -> str:
    return f"no trade on {expected} — a holiday, or Yahoo is late; asked again in an hour"


def _done(session: str, market: str = "US") -> bool:
    """The session's file exists and is of today's kind."""
    if not session_path(session, market).exists():
        return False
    done = load_session(session, market) or {}
    rows = done.get("rows") or []
    # a file ranked over another universe (the whole market until 2026-12-12), or one
    # computed before ret3m / vs200 existed (2026-12-15), is redone once
    return ((done.get("universe") or {}).get("id") == MARKETS[market].universe["id"]
            and (not rows or "ret3m" in rows[0]))


def due(session: Optional[str] = None, market: str = "US") -> tuple[bool, str]:
    """(a run should start here now, why not). Asks nobody: files and memory only."""
    if mode() != "auto":
        return False, f"RS_RATING={mode()}"
    session = session or latest_closed_session(market=market)
    if _done(session, market):
        return False, f"{session} done"
    claim = read_claim(session, market)
    if claim and claim.get("device") != device() and \
            time.time() - float(claim.get("heartbeat") or 0) <= CLAIM_STALE_S:
        return False, f"{claim.get('device')} is computing {session}"
    quiet = _last[market]["no_trade"]
    if quiet and quiet[0] == session and time.time() - quiet[1] < 3600:
        return False, _no_trade_text(session)
    last = _last[market]["last_run"] or {}
    if last.get("session") == session and not last.get("ok"):
        # a failed attempt: wait an hour before the next (Yahoo late, or throttled)
        try:
            at = datetime.fromisoformat(last["at"])
            if datetime.now(ET) - at < timedelta(hours=1):
                return False, "retry in an hour"
        except (KeyError, ValueError):
            pass
    return True, ""


def status(market: str = "US") -> dict:
    have = sessions(market)
    latest = load_session(have[-1], market) if have else None
    expected = latest_closed_session(market=market)
    # another market's run is not this one's progress, only a reason to wait
    running = bool(_state.get("running"))
    mine = running and _state.get("market") == market
    waiting = _state.get("waiting") if mine else \
        f"{_state.get('market')} is being computed first" if running else None
    return {
        **market_fields(market),
        "mode": mode(), "root": "drive" if drive_root() else "local", "device": device(),
        "expected_session": expected, "latest_session": have[-1] if have else None,
        "sessions": len(have), "universe": (latest or {}).get("universe"),
        "counts": (latest or {}).get("counts"),
        "computed_at": (latest or {}).get("computed_at"), "computed_by": (latest or {}).get("device"),
        "claim": read_claim(expected, market),
        "running": mine, "phase": _state.get("phase") if mine else None,
        "done": _state["done"] if mine else 0, "total": _state["total"] if mine else 0,
        "waiting": waiting, "last_error": _last[market]["last_error"],
        "last_run": _last[market]["last_run"], "last_check": _state.get("last_check"),
    }


def start_run_async(reason: str = "manual", market: str = "US") -> dict:
    if _state.get("running"):
        return {"started": False, "why": "already running"}
    threading.Thread(target=run, kwargs={"reason": reason, "market": market}, daemon=True,
                     name="rs-rating-run").start()
    return {"started": True}


def _loop() -> None:
    time.sleep(STARTUP_DELAY_S)
    while True:
        _state["last_check"] = datetime.now(ET).isoformat(timespec="seconds")
        for market in MARKETS:
            try:
                go, _why = due(market=market)
                if go:
                    run(reason="nightly", market=market)
            except Exception as exc:  # noqa: BLE001
                _last[market]["last_error"] = error_label(exc)
                logger.warning("rs-rating: %s check failed (%s)", market, error_label(exc))
        time.sleep(CHECK_EVERY_S)


def start_background() -> None:
    global _started
    if _started:
        return
    if mode() == "off":
        logger.info("rs-rating: off (RS_RATING=off)")
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="rs-rating").start()


# ── reads for the routes, CHECK and ASK ───────────────────────────────────────

SORTS = {
    "rs": lambda r: (-(r["rs"] if r["rs"] is not None else -1), -(r["rs_raw"] or 0)),
    "d3m": lambda r: (-((r["rs"] - r["rs_3m"]) if r["rs_3m"] is not None else -999), -(r["rs"] or 0)),
    "near_high": lambda r: (-(r["from_high"] if r["from_high"] is not None else -999), -(r["rs"] or 0)),
    "mom": lambda r: (-(r["mom_pct"] if r["mom_pct"] is not None else -1), -(r["mom12_1"] or 0)),
    # RS dropping fastest (RS now − 3M ago, most negative first), the weaker first on a tie
    "fall": lambda r: ((r["rs"] - r["rs_3m"]) if r["rs_3m"] is not None else 999,
                       r["rs"] if r["rs"] is not None else 999),
}


def price_falling(r: dict) -> Optional[bool]:
    """The price itself is falling: 3-month return < 0 AND the close below its 200-session
    average. False when either says it is not; None when one is unknown (under 200 / 63
    sessions of history, or a file computed before the fields existed)."""
    ret, v = r.get("ret3m"), r.get("vs200")
    if (ret is not None and ret >= 0) or (v is not None and v >= 0):
        return False
    if ret is None or v is None:
        return None
    return True


def market_fields(market: str) -> dict:
    """What a reader needs to name the market beside any answer."""
    mk = MARKETS[market]
    return {"market": market, "reference": mk.reference_name, "currency": mk.currency}


def listing(doc: dict, *, sort: str = "rs", liquid: bool = True, sector: str | None = None,
            industry: str | None = None, min_rs: int | None = None, limit: int = 50,
            offset: int = 0) -> dict:
    """Filtered, sorted page of one session's rows. Pure.

    sort=fall keeps only the names whose price is falling too (`price_falling` not False —
    unknown stays, marked by `falling: null`) and counts the ones it left out."""
    rows = doc.get("rows", [])
    price_fields = any("ret3m" in r for r in rows)
    if liquid:
        rows = [r for r in rows if r.get("liquid")]
    if sector:
        rows = [r for r in rows if (r.get("sector") or "").lower() == sector.lower()]
    if industry:
        rows = [r for r in rows if (r.get("industry") or "").lower() == industry.lower()]
    if min_rs is not None:
        rows = [r for r in rows if r["rs"] is not None and r["rs"] >= min_rs]
    not_falling = None
    if sort == "fall":
        kept = [r for r in rows if price_falling(r) is not False]
        not_falling = len(rows) - len(kept)
        rows = kept
    rows = sorted(rows, key=SORTS.get(sort, SORTS["rs"]))
    page = rows[offset:offset + limit]
    by_ind = doc.get("_by_industry") or {t["industry"]: t for t in doc.get("industries", [])}
    items = [{**r, "industry_rs": (by_ind.get(r.get("industry")) or {}).get("rs"),
              "falling": price_falling(r)} for r in page]
    return {"session": doc.get("session"), **market_fields(doc.get("market") or "US"),
            "computed_at": doc.get("computed_at"), "sort": sort,
            "liquid": liquid, "total_matching": len(rows), "returned": len(items), "offset": offset,
            "complete": offset + len(items) >= len(rows), "universe": doc.get("universe"),
            "counts": doc.get("counts"), "price_fields": price_fields, "not_falling": not_falling,
            "items": items}


def for_symbol(symbol: str, history_sessions: int = 0) -> Optional[dict]:
    """The latest row of one symbol in its own market's ranking, with its industry;
    None when that market has no file yet."""
    market = market_of(symbol)
    doc = load_session(market=market)
    if not doc:
        return None
    sym = symbol.strip().upper()
    if market == "US":
        sym = sym.replace(".", "-")
    row = (doc.get("_by_symbol") or {}).get(sym)
    out: dict[str, Any] = {"symbol": sym, **market_fields(market), "session": doc.get("session"), "computed_at": doc.get("computed_at"),
                           "ranked": row is not None, "universe": doc.get("universe"), "counts": doc.get("counts")}
    if row is None:
        return out
    ind = (doc.get("_by_industry") or {}).get(row.get("industry"))
    out.update({"row": row, "industry": ind})
    if history_sessions:
        hist = []
        for s in sessions(market)[-history_sessions:]:
            d = load_session(s, market)
            r = (d or {}).get("_by_symbol", {}).get(sym)
            if r:
                hist.append({"session": s, "rs": r["rs"], "rs_raw": r["rs_raw"]})
        out["history"] = hist
    return out
