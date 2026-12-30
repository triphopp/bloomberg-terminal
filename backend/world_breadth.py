"""How many of the world's stock markets are falling (TAIL → BACKDROP).

One US-listed country fund stands for each market. A market is

  down   its price is below BOTH its 50-day and its 200-day average
  up     above both
  mixed  anything else

counted twice: in the market's own currency (the fund's price divided by what that
currency costs in dollars) and in US dollars (the fund's price as it is). The two part
when the dollar moves: a share that rises at home can fall for somebody who counts in
dollars. Every market counts once, whatever its size.

This is our own count. BofA's global breadth rule reads MSCI country indices, is a net
figure and has a line at 88%; measured against the readings the press reported in 2026
ours ran 6–28 points apart, so it is not that rule, carries no line and says nothing
about buying or selling. It is not counted in the TAIL risk level.

The counting is Rust (`bt_native.breadth`, no Python twin: without a build the route
answers 503 `rust_build`). Python only pulls: yfinance, one batch of ~75 symbols after
each closed session. A request never waits on that pull — it runs on a daemon thread and
the last good answer is kept in `backend/cache/world_breadth.json`. Not a table.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

import native_ext
import price_bars
import upstream_cooldown as cooldown
from persist_cache import PersistentStore
from us_trading_days import last_trading_day

logger = logging.getLogger("world_breadth")

BREADTH_KERNEL_VERSION = 1

SHORT, LONG = 50, 200
CARRY = 5              # sessions a missing print is carried: a holiday, not a dead fund
HISTORY = 252          # sessions drawn
MIN_MARKETS = 38       # fewer funds with prices than this is a broken pull, not a reading
RETRY_S = 30 * 60      # a failed pull, or one Yahoo has not filled in yet
KEEP_S = 30 * 86400

#: fund → (market, dollars per unit of its currency; None = dollars, or pegged to them)
MARKETS: dict[str, tuple[str, str | None]] = {
    "SPY": ("United States", None), "EWC": ("Canada", "CADUSD=X"), "EWJ": ("Japan", "JPYUSD=X"),
    "EWU": ("United Kingdom", "GBPUSD=X"), "EWG": ("Germany", "EURUSD=X"), "EWQ": ("France", "EURUSD=X"),
    "EWN": ("Netherlands", "EURUSD=X"), "EWP": ("Spain", "EURUSD=X"), "EWI": ("Italy", "EURUSD=X"),
    "EFNL": ("Finland", "EURUSD=X"), "EWK": ("Belgium", "EURUSD=X"), "EWO": ("Austria", "EURUSD=X"),
    "EIRL": ("Ireland", "EURUSD=X"), "GREK": ("Greece", "EURUSD=X"), "EWL": ("Switzerland", "CHFUSD=X"),
    "EWD": ("Sweden", "SEKUSD=X"), "EDEN": ("Denmark", "DKKUSD=X"), "ENOR": ("Norway", "NOKUSD=X"),
    "EIS": ("Israel", "ILSUSD=X"), "EWA": ("Australia", "AUDUSD=X"), "ENZL": ("New Zealand", "NZDUSD=X"),
    "EWH": ("Hong Kong", None), "EWS": ("Singapore", "SGDUSD=X"), "MCHI": ("China", "CNYUSD=X"),
    "INDA": ("India", "INRUSD=X"), "EWY": ("South Korea", "KRWUSD=X"), "EWT": ("Taiwan", "TWDUSD=X"),
    "EWZ": ("Brazil", "BRLUSD=X"), "EWW": ("Mexico", "MXNUSD=X"), "ECH": ("Chile", "CLPUSD=X"),
    "EPU": ("Peru", "PENUSD=X"), "EZA": ("South Africa", "ZARUSD=X"), "KSA": ("Saudi Arabia", None),
    "QAT": ("Qatar", None), "UAE": ("UAE", None), "KWT": ("Kuwait", None),
    "TUR": ("Turkey", "TRYUSD=X"), "EPOL": ("Poland", "PLNUSD=X"), "THD": ("Thailand", "THBUSD=X"),
    "EIDO": ("Indonesia", "IDRUSD=X"), "EWM": ("Malaysia", "MYRUSD=X"), "EPHE": ("Philippines", "PHPUSD=X"),
}

_store = PersistentStore("world_breadth", max_age=KEEP_S, maxsize=4)
_KEY = "latest"
_lock = threading.Lock()
_running = False


def expected_session() -> str:
    """The newest US session whose closes and currency rates are both final (a currency's
    day ends at midnight in London, three hours after New York's bell)."""
    return last_trading_day(date.fromisoformat(price_bars.last_session(symbol="EURUSD=X"))).isoformat()


def _download(symbols: list[str], start: date, end_exclusive: date) -> pd.DataFrame:
    """Closes, one column a symbol, index = dates. Patched in tests."""
    import yahoo_gate  # noqa: F401 — installs the concurrency gate on yfinance
    import yfinance as yf

    df = yf.download(tickers=symbols, start=start.isoformat(), end=end_exclusive.isoformat(),
                     auto_adjust=False, progress=False, threads=True, ignore_tz=True)
    if df is None or df.empty:
        raise ValueError("Yahoo sent no prices")
    closes = df["Close"]
    closes.index = pd.DatetimeIndex(closes.index).normalize()
    return closes[~closes.index.duplicated(keep="last")].sort_index()


def build(closes: pd.DataFrame, session: str) -> dict:
    """Closes of the funds and the currencies, up to `session` → the counts."""
    kernel = native_ext.require("breadth", BREADTH_KERNEL_VERSION)
    held = [s for s in MARKETS if s in closes and closes[s].notna().any()]
    if "SPY" not in held:
        raise ValueError("no SPY closes: the sessions are not known")
    # A row is a US session: SPY has a close. Currencies also print on US holidays.
    days = closes.index[closes["SPY"].notna() & (closes.index <= pd.Timestamp(session))]
    if len(days) < LONG:
        raise ValueError(f"only {len(days)} sessions")
    frame = closes.loc[days]
    rates = pd.DataFrame({s: 1.0 if MARKETS[s][1] is None else frame.get(MARKETS[s][1], np.nan) for s in held},
                         index=days, dtype=float)

    price = np.ascontiguousarray(frame[held].to_numpy(dtype=np.float64))
    counted = {
        "usd": kernel.states(price, None, SHORT, LONG, CARRY),
        "local": kernel.states(price, np.ascontiguousarray(rates.to_numpy(dtype=np.float64)), SHORT, LONG, CARRY),
    }
    names = {kernel.DOWN: "down", kernel.MIXED: "mixed", kernel.UP: "up"}
    # A market is counted when both readings exist, so the two always speak of the same ones.
    last = {s: (names.get(int(u)), names.get(int(l)))
            for s, u, l in zip(held, counted["usd"]["last"], counted["local"]["last"])}
    known = {s: v for s, v in last.items() if None not in v}
    if len(known) < MIN_MARKETS:
        raise ValueError(f"prices for only {len(known)} of {len(MARKETS)} markets")

    def tally(i: int) -> dict:
        return {k: sum(v[i] == k for v in known.values()) for k in ("down", "mixed", "up")}

    tail = slice(-HISTORY, None)
    return {
        "as_of": days[-1].date().isoformat(),
        "total": len(known),
        "local": tally(1),
        "usd": tally(0),
        "markets": [{"symbol": s, "name": MARKETS[s][0], "local": v[1], "usd": v[0]} for s, v in known.items()],
        "missing": [MARKETS[s][0] for s in MARKETS if s not in known],
        "history": [{"date": d.date().isoformat(), "local": int(l), "usd": int(u)} for d, l, u in
                    zip(days[tail], counted["local"]["down"][tail], counted["usd"]["down"][tail])],
    }


def _pull_now() -> dict:
    until = cooldown.active(cooldown.YAHOO)
    if until:
        raise RuntimeError(f"Yahoo cooldown until {until}")
    session = expected_session()
    end = date.fromisoformat(session)
    # Sessions needed: the long average behind the first day drawn, and a margin for holidays.
    start = end - timedelta(days=int((LONG + HISTORY + 20) * 365 / 252))
    symbols = sorted({*MARKETS, *(fx for _, fx in MARKETS.values() if fx)})
    return build(_download(symbols, start, end + timedelta(days=1)), session)


def _pull() -> None:
    global _running
    try:
        now = time.time()
        prev = _store.get(_KEY) or {}
        try:
            data = _pull_now()
            _store.put(_KEY, {"data": data, "ts": now, "tried": now, "error": None})
        except Exception as exc:  # noqa: BLE001 - kept with the entry, retried on the clock
            from sources.errors import is_rate_limit

            if is_rate_limit(exc):
                cooldown.trip(cooldown.YAHOO, reason=str(exc)[:120], set_by="world_breadth")
            logger.warning("world breadth: %s: %s", type(exc).__name__, exc)
            held = prev.get("data")
            _store.put(_KEY, {"data": held, "ts": prev["ts"] if held else now, "tried": now,
                              "error": type(exc).__name__})
    finally:
        with _lock:
            _running = False


def _due(entry: dict | None, now: float) -> bool:
    if entry is None:
        return True
    behind = entry.get("error") or not entry.get("data") or entry["data"]["as_of"] < expected_session()
    if not behind:
        return False
    # Asked since the session closed and Yahoo had not filled it in: not again on every view.
    waited = now - entry.get("tried", 0)
    return waited > RETRY_S


def _schedule() -> None:
    global _running
    with _lock:
        if _running:
            return
        _running = True
    threading.Thread(target=_pull, daemon=True, name="world-breadth").start()


def snapshot(*, fetch: bool = True) -> dict:
    """What is held, at once; a due pull starts behind the answer."""
    native_ext.require("breadth", BREADTH_KERNEL_VERSION)  # no build → 503 that names the command
    entry = _store.get(_KEY)
    if fetch and _due(entry, time.time()):
        _schedule()
    held = (entry or {}).get("data")
    return {
        "breadth": held,
        "error": (entry or {}).get("error"),
        "pulled": datetime.fromtimestamp(entry["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if held else None,
        "pending": _running,
    }
