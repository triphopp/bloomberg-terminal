"""Raw option chains of the last US sessions, kept as files.

Why this exists
---------------
Yahoo answers an option chain with bid / ask 0 and placeholder IVs for much of the time
the US market is shut — the Thai morning — so the IV smile, the vol surface and the term
structure had nothing to show, and work on them could not be checked. Yahoo has no
history to ask for either: a session nobody kept is gone. (2026-12-18: at 07:18 Thai time
88 of 90 symbols had no usable quote; two hours later most had them back.)

What is kept is the chain as read (quotes, volume, OI, Yahoo's IV, the price of the
underlying, the short rate and the dividends known then), never a computed surface: a
changed model can be run again over an old day.

Layout, under `<SYNC_DIR>/options-chain/` with a twin in `backend/cache/options_chain/`:

    <SYM>/<session>.<slot>.json.gz     one file per symbol, US session and slot
    _scenarios/<name>.json.gz          pinned cases, never rotated (scripts/chain_replay.py)

Slots: `last` = the newest good quotes of the session (every symbol). `open` (the first
read, before quotes fill in) and `mid` (after 12:00 ET) are kept for `sample_symbols()`
only — they are what a closing file cannot show.

Every expiry carries its own time and spot: the far ones are read less often, and an IV is
only right with the clock and the price of the moment its quotes were read. A read after
the close shows the closing quotes, so it is stamped with the close, not with the hour it
was made.

Files, no table: thousands of rows a day are not op-log material. `OPTIONS_CHAIN_STORE` =
auto | read (never write) | off · `OPTIONS_CHAIN_KEEP` sessions (default 20) ·
`OPTIONS_CHAIN_SAMPLES`.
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
from datetime import date, datetime, time as clock, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import us_session
from us_trading_days import is_half_day, is_us_trading_day, last_trading_day
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

SUBDIR = "options-chain"
REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_ROOT = Path(__file__).resolve().parent / "cache" / "options_chain"
#: Scenarios that travel with the code (numbers altered: the repository is public).
REPO_SCENARIOS = Path(__file__).resolve().parent / "tests" / "fixtures" / "option_chains"
SCENARIO_DIR = "_scenarios"
VERSION = 1

SLOTS = ("last", "open", "mid")
DEFAULT_KEEP = 20
#: SPY = an ETF with daily expiries, NVDA = a liquid stock, BULL = a thin one.
DEFAULT_SAMPLES = ("SPY", "NVDA", "BULL")
#: Share of near-the-money contracts with a two-sided quote from which a read is usable.
GOOD_QUOTES = 0.5
#: |strike / spot − 1| that counts as near the money for that share.
NEAR_BAND = 0.15
#: From here (ET) a session's chains normally carry quotes (iv_scheduler.QUOTES_READY).
QUOTES_READY = clock(10, 15)
MID_FROM = clock(12, 0)
#: Expiries past option_oi.MAX_DTE are read again when their quotes are older than this.
FAR_REFRESH_S = 3 * 3600
#: A `last` file read this close to the bell needs no second look after it.
CLOSE_WINDOW = timedelta(minutes=20)
LOOP_S = 20 * 60
STARTUP_DELAY_S = 150
#: Full reads of one symbol after one close that came back without quotes.
MAX_CATCHUP_TRIES = 3

_SYMBOL = re.compile(r"^[A-Z0-9.^=\-]{1,20}$")
_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.(last|open|mid)\.json\.gz$")
_SAVED = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:\.(last|open|mid))?$")
_SCENARIO = re.compile(r"^scenario:([a-z0-9][a-z0-9-]{0,60})$")

#: stored name ← chain column. Order is the file's column order.
COLUMNS = {
    "strike": "strike", "bid": "bid", "ask": "ask", "last": "lastPrice", "iv": "impliedVolatility",
    "oi": "openInterest", "volume": "volume", "change": "change", "pct": "percentChange",
}

_lock = threading.Lock()             # the read cache; held for a moment only
_write_lock = threading.Lock()       # one writer at a time: a merge reads, then replaces
_docs: dict[str, tuple[tuple, dict]] = {}
_started = False


# ── settings and places ───────────────────────────────────────────────────────

def mode() -> str:
    value = os.getenv("OPTIONS_CHAIN_STORE", "auto").strip().lower()
    return value if value in ("auto", "read", "off") else "auto"


def keep_sessions() -> int:
    try:
        return max(1, int(os.getenv("OPTIONS_CHAIN_KEEP", "").strip() or DEFAULT_KEEP))
    except ValueError:
        return DEFAULT_KEEP


def sample_symbols() -> list[str]:
    raw = os.getenv("OPTIONS_CHAIN_SAMPLES", "").strip()
    return [s.strip().upper() for s in raw.split(",") if s.strip()] if raw else list(DEFAULT_SAMPLES)


def drive_root() -> Optional[Path]:
    """`<SYNC_DIR>/options-chain` when this machine has the shared folder, else None."""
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


def roots() -> list[Path]:
    """Where files are read and written: this machine first (fast, always there), then the Drive."""
    shared = drive_root()
    return [LOCAL_ROOT, shared] if shared else [LOCAL_ROOT]


def _folder(symbol: str) -> str:
    symbol = symbol.upper()
    if not _SYMBOL.match(symbol):
        raise ValueError(f"bad symbol {symbol!r}")
    return symbol.replace("^", "_")


def _write(path: Path, doc: dict) -> None:
    data = gzip.compress(json.dumps(doc, separators=(",", ":")).encode("utf-8"), mtime=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def read_file(path: Path) -> Optional[dict]:
    """The document of a file, None when unreadable. Cached on (mtime, size): shared, never mutate."""
    try:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        with _lock:
            held = _docs.get(str(path))
        if held and held[0] == stamp:
            return held[1]
        doc = json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, ValueError, EOFError) as exc:
        warn_unless_absent(logger, exc, "saved chain unreadable %s", path.name)
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("slices"), list):
        return None
    with _lock:
        _docs[str(path)] = (stamp, doc)
        while len(_docs) > 24:
            _docs.pop(next(iter(_docs)))
    return doc


# ── sessions ──────────────────────────────────────────────────────────────────

def close_at(session: date) -> datetime:
    """The closing bell of a session, UTC (13:00 ET on a half day)."""
    t = clock(13, 0) if is_half_day(session) else us_session.CLOSE
    return datetime.combine(session, t, us_session.ET).astimezone(timezone.utc)


def session_of(now: datetime) -> date:
    """The US session whose quotes a read at `now` shows — exchange holidays included,
    which us_session.session_date leaves out on purpose."""
    return last_trading_day(us_session.session_date(now))


def is_open(now: datetime) -> bool:
    et = now.astimezone(us_session.ET)
    return (is_us_trading_day(et.date()) and et.time() >= us_session.OPEN
            and now < close_at(et.date()))


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(stamp: Optional[str]) -> Optional[datetime]:
    if not stamp:
        return None
    try:
        dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ── chain ↔ stored columns ────────────────────────────────────────────────────

def _number(value: Any, digits: int = 6) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    return int(v) if v.is_integer() and abs(v) < 2 ** 53 else round(v, digits)


def pack_side(df) -> dict:
    """One side of a chain (a DataFrame) as columns; a value Yahoo left out stays null."""
    out: dict[str, Any] = {}
    for name, column in COLUMNS.items():
        if column in df.columns:
            out[name] = [_number(v) for v in df[column].tolist()]
    if "contractSymbol" in df.columns:
        out["contract"] = [None if v is None else str(v) for v in df["contractSymbol"].tolist()]
        # Normally the OCC code rebuilt from the strike: then one root stands for the column.
        roots_seen = {m.group(1) for c in out["contract"] if (m := re.match(r"^([A-Z0-9]+?)\d{6}[CP]\d{8}$", c or ""))}
        if len(roots_seen) == 1:
            out["root"] = roots_seen.pop()
    return out


def _occ(root: str, expiry: str, call: bool, strike: float) -> str:
    return f"{root}{expiry[2:4]}{expiry[5:7]}{expiry[8:10]}{'C' if call else 'P'}{round(strike * 1000):08d}"


def pack_slice(expiry: str, chain, at: datetime, spot: float) -> dict:
    row = {"expiry": expiry, "at": iso(at), "spot": _number(spot)}
    for key, call, df in (("calls", True, chain.calls), ("puts", False, chain.puts)):
        side = pack_side(df)
        root = side.get("root")
        if root and side.get("contract") == [_occ(root, expiry, call, k or 0) for k in side.get("strike", [])]:
            del side["contract"]
        else:
            side.pop("root", None)
        row[key] = side
    return row


def unpack_side(row: dict, call: bool):
    """The stored side as the DataFrame yfinance would have returned."""
    import pandas as pd

    side = row["calls" if call else "puts"]
    data = {column: side[name] for name, column in COLUMNS.items() if name in side}
    strikes = side.get("strike") or []
    if "contract" in side:
        data["contractSymbol"] = side["contract"]
    elif side.get("root"):
        data["contractSymbol"] = [_occ(side["root"], row["expiry"], call, k) for k in strikes]
    spot = float(row.get("spot") or 0)
    data["inTheMoney"] = [(k < spot) if call else (k > spot) for k in strikes]
    return pd.DataFrame(data)


# ── quality of the quotes ─────────────────────────────────────────────────────

def near_quoted(strikes, bids, asks, spot: float) -> tuple[int, int]:
    """(quoted, all) among the contracts within NEAR_BAND of spot — the deep wings of a
    healthy chain have no bid either, so a share over everything says little. A coarse
    grid with under 6 contracts in the band is read on its 6 nearest."""
    rows = [(abs(k / spot - 1), (b or 0) > 0 and (a or 0) > 0)
            for k, b, a in zip(strikes, bids, asks) if k and spot > 0]
    near = [q for d, q in rows if d <= NEAR_BAND]
    if len(near) < 6:
        near = [q for _, q in sorted(rows, key=lambda r: r[0])[:6]]
    return sum(near), len(near)


def slice_quoted(row: dict) -> tuple[int, int]:
    q = n = 0
    for key in ("calls", "puts"):
        s = row[key]
        strikes = s.get("strike") or []
        a, b = near_quoted(strikes, s.get("bid") or [0] * len(strikes),
                           s.get("ask") or [0] * len(strikes), float(row.get("spot") or 0))
        q, n = q + a, n + b
    return q, n


def quoted_share(slices: list[dict]) -> Optional[float]:
    q = n = 0
    for row in slices:
        a, b = slice_quoted(row)
        q, n = q + a, n + b
    return round(q / n, 4) if n else None


def records_share(calls: list[dict], puts: list[dict], spot: float) -> Optional[float]:
    """The same share for a chain in the API's shape (lists of contracts)."""
    q = n = 0
    for rows in (calls, puts):
        a, b = near_quoted([r.get("strike") for r in rows], [r.get("bid") for r in rows],
                           [r.get("ask") for r in rows], spot)
        q, n = q + a, n + b
    return round(q / n, 4) if n else None


# ── reading ───────────────────────────────────────────────────────────────────

def load(symbol: str, session: str, slot: str = "last") -> Optional[dict]:
    """The newest copy of one file over this machine and the Drive."""
    if slot not in SLOTS:
        return None
    found = [d for root in roots()
             if (d := read_file(root / _folder(symbol) / f"{session}.{slot}.json.gz"))]
    return max(found, key=lambda d: (d.get("at") or "", d.get("readAt") or "")) if found else None


def sessions(symbol: str) -> dict[str, list[str]]:
    """session → its slots, newest session first."""
    out: dict[str, set[str]] = {}
    for root in roots():
        try:
            names = [p.name for p in (root / _folder(symbol)).iterdir()]
        except OSError:
            continue
        for name in names:
            if m := _FILE.match(name):
                out.setdefault(m.group(1), set()).add(m.group(2))
    return {s: [k for k in SLOTS if k in out[s]] for s in sorted(out, reverse=True)}


def latest(symbol: str) -> Optional[dict]:
    """The newest session with usable quotes; a thin one only when there is nothing better."""
    thin = None
    for session in sessions(symbol):
        doc = load(symbol, session, "last")
        if not doc:
            continue
        if (doc.get("quotedShare") or 0) >= GOOD_QUOTES:
            return doc
        thin = thin or doc
    return thin


def scenario_dirs() -> list[Path]:
    return [REPO_SCENARIOS, *(r / SCENARIO_DIR for r in roots())]


def scenario_path(name: str) -> Optional[Path]:
    for folder in scenario_dirs():
        path = folder / f"{name}.json.gz"
        if path.is_file():
            return path
    return None


def scenarios() -> list[tuple[str, Path]]:
    out: dict[str, Path] = {}
    for folder in scenario_dirs():
        if folder.is_dir():
            for p in sorted(folder.glob("*.json.gz")):
                name = p.name[: -len(".json.gz")]
                if not name.endswith(".expected") and _SCENARIO.match(f"scenario:{name}"):
                    out.setdefault(name, p)
    return sorted(out.items())


_scenario_symbols: dict[tuple[str, int], str] = {}


def scenarios_of(symbol: str) -> list[tuple[str, dict]]:
    """The pinned cases of one symbol. Whose a file is gets remembered, so a page that asks
    does not unpack every scenario each time."""
    out = []
    for name, path in scenarios():
        try:
            key = (str(path), path.stat().st_mtime_ns)
        except OSError:
            continue
        if key not in _scenario_symbols:
            _scenario_symbols[key] = (read_file(path) or {}).get("symbol", "")
        if _scenario_symbols[key] == symbol.upper() and (doc := read_file(path)):
            out.append((name, doc))
    return out


def valid_saved(value: str) -> bool:
    return value in ("auto", "off") or bool(_SAVED.match(value) or _SCENARIO.match(value))


def resolve(symbol: str, saved: str) -> Optional[dict]:
    """The document a `saved=` value names (a session, or `scenario:<name>`)."""
    if m := _SCENARIO.match(saved):
        path = scenario_path(m.group(1))
        doc = read_file(path) if path else None
        return doc if doc and doc.get("symbol") == symbol.upper() else None
    if m := _SAVED.match(saved):
        return load(symbol, m.group(1), m.group(2) or "last")
    return None


def pin(doc: dict, name: str, why: str, folder: Optional[Path] = None) -> Path:
    """Keep a chain as a scenario: never rotated, replayed by scripts/chain_replay.py."""
    if not _SCENARIO.match(f"scenario:{name}"):
        raise ValueError(f"bad scenario name {name!r}: lower case letters, digits and dashes")
    target = (folder or roots()[-1] / SCENARIO_DIR) / f"{name}.json.gz"
    _write(target, {**doc, "scenario": name, "why": why})
    return target


def slice_for(doc: dict, expiry: str) -> Optional[dict]:
    return next((s for s in doc["slices"] if s["expiry"] == expiry), None)


def expirations(doc: dict) -> list[str]:
    """What the chain listed, including the expiries that could not be read."""
    return sorted({*(s["expiry"] for s in doc["slices"]), *(doc.get("failed") or [])})


def as_oi_snapshot(doc: dict) -> dict:
    """A saved session in the shape of option_oi's snapshot (GEX, 0DTE buckets)."""
    import option_oi

    session, spot = date.fromisoformat(doc["session"]), float(doc["spot"])
    lo, hi = spot * (1 - option_oi.MONEYNESS_BAND), spot * (1 + option_oi.MONEYNESS_BAND)
    contracts, outer, near, far = [], [], [], []
    for row in doc["slices"]:
        dte = (date.fromisoformat(row["expiry"]) - session).days
        is_near = 0 <= dte <= option_oi.MAX_DTE
        (near if is_near else far).append(row["expiry"])
        for key, call in (("calls", True), ("puts", False)):
            s = row[key]
            blank = [None] * len(s.get("strike") or [])
            for k, oi, iv, bid, ask, vol in zip(s.get("strike") or [], s.get("oi") or blank, s.get("iv") or blank,
                                                s.get("bid") or blank, s.get("ask") or blank, s.get("volume") or blank):
                if not oi or oi <= 0:
                    continue
                if is_near and lo <= k <= hi:
                    contracts.append({"expiry": row["expiry"], "strike": float(k), "call": call, "oi": float(oi),
                                      "iv": float(iv or 0), "bid": float(bid or 0), "ask": float(ask or 0),
                                      "volume": float(vol or 0)})
                else:
                    outer.append({"expiry": row["expiry"], "strike": float(k), "call": call, "oi": float(oi)})
    stamp = (parse(doc.get("at")) or close_at(session)).strftime("%Y-%m-%d %H:%M:%S")
    return {"symbol": doc["symbol"], "sessionDate": doc["session"], "capturedAt": stamp, "spot": spot,
            "maxDte": option_oi.MAX_DTE, "expiries": near, "contracts": contracts,
            "outerExpiries": far, "outerCapturedAt": stamp, "outer": outer}


# ── writing ───────────────────────────────────────────────────────────────────

def _inputs(symbol: str) -> dict:
    """The short rate and the dividends known now: an old IV must not be solved with
    tomorrow's. A part that cannot be had is left out and said so when the day is read."""
    import option_market_inputs

    out: dict[str, Any] = {}
    try:
        import risk_free
        out["rate"] = risk_free.short_rate("USD")
    except Exception as exc:  # noqa: BLE001
        logger.warning("chain store %s: no short rate (%s)", symbol, type(exc).__name__)
    if not option_market_inputs.is_european(symbol):
        try:
            from routers.stock import stock_dividends
            d = stock_dividends(symbol)
            out["dividends"] = {"dividends": (d.get("dividends") or [])[-12:],
                                "upcomingDividends": d.get("upcomingDividends") or []}
        except Exception as exc:  # noqa: BLE001
            logger.warning("chain store %s: no dividends (%s)", symbol, type(exc).__name__)
    return out


def _merge(prior: list[dict], fresh: list[dict]) -> list[dict]:
    """Per expiry the fresh read, unless it lost the quotes the kept one had."""
    rows = {r["expiry"]: r for r in prior}
    for r in fresh:
        old = rows.get(r["expiry"])
        if old is not None:
            (q, n), (oq, on) = slice_quoted(r), slice_quoted(old)
            share, kept = (q / n if n else 0.0), (oq / on if on else 0.0)
            if share < GOOD_QUOTES and share < kept:
                continue
        rows[r["expiry"]] = r
    return [rows[e] for e in sorted(rows)]


def build_doc(symbol: str, session: date, slot: str, slices: list[dict], failed: list[str],
              read_at: datetime, inputs: dict, device: Optional[str] = None) -> dict:
    newest = max(slices, key=lambda s: s["at"])
    have = {s["expiry"] for s in slices}
    doc = {
        "v": VERSION, "symbol": symbol.upper(), "session": session.isoformat(), "slot": slot,
        "at": newest["at"], "readAt": iso(read_at), "spot": newest["spot"],
        "quotedShare": quoted_share(slices), "failed": sorted(set(failed) - have),
        **inputs, "slices": slices,
    }
    if device:
        doc["device"] = device
    return doc


def _device() -> str:
    try:
        from sync import config as sync_config
        return sync_config.device_id()
    except Exception:  # noqa: BLE001
        return "device"


def _save(doc: dict) -> None:
    name = f"{doc['session']}.{doc['slot']}.json.gz"
    for root in roots():
        try:
            _write(root / _folder(doc["symbol"]) / name, doc)
        except OSError as exc:          # an unmounted Drive must not cost the local copy
            logger.warning("chain store %s: %s not written (%s)", doc["symbol"],
                           "local file" if root == LOCAL_ROOT else "Drive file", type(exc).__name__)


def prune(symbol: str) -> int:
    """Drop the sessions past `keep_sessions()`. Only files of our own naming are touched."""
    drop = set(list(sessions(symbol))[keep_sessions():])
    gone = 0
    for root in roots():
        for session in drop:
            for slot in SLOTS:
                try:
                    (root / _folder(symbol) / f"{session}.{slot}.json.gz").unlink()
                    gone += 1
                except OSError:
                    pass
    return gone


def record(symbol: str, spot: float, chains: dict, failed: list[str] | tuple = (),
           now: Optional[datetime] = None) -> Optional[dict]:
    """File a read of the chains ({expiry: chain}). Returns the `last` document, or None
    when nothing was written. The caller's work must never fail because of this."""
    if mode() != "auto" or not chains or not spot or spot <= 0:
        return None
    now = now or datetime.now(timezone.utc)
    symbol = symbol.upper()
    today = now.astimezone(us_session.ET).date()
    if is_us_trading_day(today) is False and us_session.session_date(now) == today:
        return None                     # a weekday holiday: the chain is the last session's, already filed
    session = session_of(now)
    at = min(now, close_at(session))
    # An expiry settled at this close has no time left to price.
    fresh = [pack_slice(e, c, at, spot) for e, c in sorted(chains.items())
             if e > session.isoformat() or (e == session.isoformat() and at < close_at(session))]
    if not fresh:
        return None
    with _write_lock:
        prior = load(symbol, session.isoformat())
        slices = _merge(prior["slices"] if prior else [], fresh)
        share = quoted_share(fresh) or 0.0
        if not prior and share == 0 and at >= close_at(session):
            return None                 # a blank chain after the bell: there is nothing to keep
        inputs = {k: prior[k] for k in ("rate", "dividends") if prior and k in prior}
        if len(inputs) < 2:
            inputs = {**_inputs(symbol), **inputs}
        device = _device()
        failed = [e for e in failed if e >= session.isoformat()]
        doc = build_doc(symbol, session, "last", slices, failed, now, inputs, device)
        _save(doc)
        if symbol in sample_symbols() and is_open(now):
            et = now.astimezone(us_session.ET).time()
            slot = "open" if et < QUOTES_READY else "mid" if et >= MID_FROM and share >= GOOD_QUOTES else None
            if slot and not load(symbol, session.isoformat(), slot):
                rows = fresh if slot == "open" else slices
                _save(build_doc(symbol, session, slot, rows, failed, now, inputs, device))
        prune(symbol)
        return doc


def far_due(symbol: str, expiries: list[str], now: Optional[datetime] = None) -> set[str]:
    """Which far expiries an OI capture should read again for their quotes: never read this
    session, read before quotes were there, or older than FAR_REFRESH_S."""
    if mode() != "auto" or not expiries:
        return set()
    now = now or datetime.now(timezone.utc)
    if not is_open(now):
        return set()
    ready = now.astimezone(us_session.ET).time() >= QUOTES_READY
    doc = load(symbol, session_of(now).isoformat())
    due = set()
    for e in expiries:
        row = slice_for(doc, e) if doc else None
        if row is None:
            due.add(e)
            continue
        at = parse(row["at"]) or datetime.fromtimestamp(0, timezone.utc)
        q, n = slice_quoted(row)
        thin = n > 0 and q / n < GOOD_QUOTES
        ready_at = datetime.combine(now.astimezone(us_session.ET).date(), QUOTES_READY, us_session.ET)
        if now - at >= timedelta(seconds=FAR_REFRESH_S) or (thin and ready and at < ready_at):
            due.add(e)
    return due


# ── after the close ───────────────────────────────────────────────────────────

def targets() -> list[str]:
    import option_oi
    return sorted({*option_oi.target_symbols(), *sample_symbols()})


def _tries_path() -> Path:
    return LOCAL_ROOT / "catchup.json"


def _tries(session: str) -> dict[str, int]:
    """Full reads per symbol since this close. On disk: kept in memory they would start
    again at every backend restart (iv_scheduler learnt that at ~94 symbols a restart)."""
    try:
        data = json.loads(_tries_path().read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "chain store: tries not read")
        return {}
    return data.get("symbols", {}) if data.get("session") == session else {}


def _save_tries(session: str, tries: dict[str, int]) -> None:
    path = _tries_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"session": session, "symbols": tries}), encoding="utf-8")
    os.replace(tmp, path)


def pending_after_close(now: datetime) -> list[str]:
    """Symbols whose kept file stops short of the close, or is missing."""
    session = session_of(now)
    enough = close_at(session) - CLOSE_WINDOW
    tries = _tries(session.isoformat())
    out = []
    for symbol in targets():
        if tries.get(symbol, 0) >= MAX_CATCHUP_TRIES:
            continue
        doc = load(symbol, session.isoformat())
        at = parse(doc["at"]) if doc else None
        if at is None or at < enough or (doc.get("quotedShare") or 0) < GOOD_QUOTES:
            out.append(symbol)
    return out


def _read_all(symbol: str, probe_only: bool = False) -> tuple[float, dict, list[str]]:
    """(spot, chains, failed) of every listed expiry — or of one a week or more out."""
    import option_oi
    from sources import market_data

    ticker = market_data.get_ticker(symbol)
    listed = list(ticker.options or [])
    if not listed:
        raise LookupError(f"No options available for {symbol}")
    if probe_only:
        today = date.today()
        listed = [next((e for e in listed if (date.fromisoformat(e) - today).days >= 7), listed[-1])]
    info, chains = option_oi._read_chains(ticker, symbol, listed)
    spot = float(info.get("regularMarketPrice") or info.get("currentPrice") or 0)
    return spot, chains, [e for e in listed if e not in chains]


def catch_up(now: Optional[datetime] = None) -> list[str]:
    """After the bell: Yahoo blanks the quotes and, some nights, brings them back. One
    chain is asked first; only when it carries quotes are the symbols that stop short of
    the close read in full. Returns what was filed."""
    if mode() != "auto":
        return []
    now = now or datetime.now(timezone.utc)
    if is_open(now):
        return []
    session = session_of(now).isoformat()
    waiting = pending_after_close(now)
    if not waiting:
        return []
    probe = "SPY" if "SPY" in waiting else waiting[0]
    try:
        spot, chains, _ = _read_all(probe, probe_only=True)
        blank = not chains or (quoted_share([pack_slice(e, c, now, spot) for e, c in chains.items()]) or 0) < GOOD_QUOTES
    except Exception as exc:  # noqa: BLE001
        logger.warning("chain store: after-close probe %s failed (%s)", probe, type(exc).__name__)
        return []
    if blank:
        return []
    done, tries = [], _tries(session)
    for symbol in waiting:
        if is_open(datetime.now(timezone.utc)):
            break                       # the next session has opened: its captures take over
        tries[symbol] = tries.get(symbol, 0) + 1
        try:
            spot, chains, failed = _read_all(symbol)
            if record(symbol, spot, chains, failed, now):
                done.append(symbol)
        except Exception as exc:  # noqa: BLE001 — one symbol must not stop the rest
            logger.warning("chain store: after-close %s failed (%s)", symbol, type(exc).__name__)
            if type(exc).__name__ in ("UpstreamRateLimited", "YFRateLimitError"):
                break
        finally:
            _save_tries(session, tries)
    return done


def _loop() -> None:
    time.sleep(STARTUP_DELAY_S)
    while True:
        try:
            if done := catch_up():
                logger.info("chain store: after-close chains of %d symbols kept", len(done))
        except Exception as exc:  # noqa: BLE001
            logger.warning("chain store pass failed: %s", type(exc).__name__)
        try:
            import chain_canary
            chain_canary.run_if_due()
        except Exception as exc:  # noqa: BLE001
            logger.warning("options live check failed to run: %s", type(exc).__name__)
        time.sleep(LOOP_S)


def start_background() -> None:
    global _started
    if _started or mode() != "auto":
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="options-chain-store").start()


def status() -> dict:
    """What is kept, from file names only (no request, no file opened)."""
    per = {}
    for root in roots():
        try:
            folders = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_s")]
        except OSError:
            continue
        for f in folders:
            days = {m.group(1) for p in f.iterdir() if (m := _FILE.match(p.name))}
            if days:
                per[f.name] = per.get(f.name, set()) | days
    every = set().union(*per.values()) if per else set()
    return {"mode": mode(), "shared": drive_root() is not None, "keepSessions": keep_sessions(),
            "symbols": len(per), "sessions": len(every), "newest": max(every, default=None),
            "oldest": min(every, default=None), "scenarios": [n for n, _ in scenarios()]}
