"""Live check of the options pages against Yahoo, once per US session.

Saved sessions and scenarios (chain_store.py, scripts/chain_replay.py) prove that the code
reads chains it has met. They cannot prove that Yahoo still answers in that shape, that
quotes still arrive or that a re-read brings newer ones — and most work on this code is
done in the Thai morning, with the market shut. So the backend looks by itself:

    first look     from 10:15 ET: chain, American IV, SVI surface, term surface of SPY,
                   NVDA and one thin name, through the functions the routes call
    second look    a later pass of the loop: the same chain again must be newer, and the
                   session must have been filed by the store

Both passed → the code is `verified`. The result carries a hash of the files that make up
the options path, so an edit turns the state back to `pending_live` until the next session
has been looked at: "passes the replay, waiting for the live check" is read from
GET /api/health/options, not claimed. A failed look keeps its chain as a scenario.

Results: `_checks/<session>.<device>.json` beside the saved chains (both machines read both).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import chain_store
import us_session

logger = logging.getLogger(__name__)

CHECK_DIR = "_checks"
KEEP_RESULTS = 30
#: The second look needs the backend's 5-minute chain cache to have expired.
SECOND_LOOK_AFTER = timedelta(minutes=6)
RETRY_AFTER = timedelta(minutes=55)
MAX_LOOKS = 4
_RESULT = re.compile(r"^(\d{4}-\d{2}-\d{2})\.([A-Za-z0-9_-]{1,60})\.json$")
_BACKEND = Path(__file__).resolve().parent

#: The files an options answer is made by. A change to any of them needs a new live check.
CODE = (
    "routers/options.py", "chain_store.py", "chain_source.py", "chain_canary.py", "option_oi.py",
    "option_market_inputs.py", "providers/yahoo_options.py", "analytics/american_iv.py",
    "analytics/svi.py", "analytics/svi_surface.py", "analytics/sd_bands.py", "analytics/gex.py",
    "native/bt_native/src/iv.rs", "native/bt_native/src/svi.rs", "native/bt_native/src/gex.rs",
)


def code_hash() -> str:
    """Same on both machines whatever their line endings."""
    h = hashlib.sha256()
    for name in CODE:
        try:
            body = (_BACKEND / name).read_bytes().replace(b"\r\n", b"\n")
        except OSError:
            body = b""
        h.update(name.encode() + b"\0" + body + b"\0")
    return h.hexdigest()[:16]


#: The hash of what this process runs, not of what is on disk now.
LOADED = code_hash()


# ── the checks ────────────────────────────────────────────────────────────────

def _check(rows: list[dict], name: str, ok: bool, seen: Any) -> None:
    rows.append({"check": name, "ok": bool(ok), "seen": seen})


_FIELDS = ("strike", "bid", "ask", "volume", "openInterest", "impliedVolatility", "contractSymbol")


def look(symbol: str, thin: bool = False) -> dict:
    """Every options answer of one symbol, from Yahoo, with what is wrong with it."""
    from routers import options

    rows: list[dict] = []
    out: dict[str, Any] = {"symbol": symbol, "checks": rows}
    try:
        head = options.get_options_chain(symbol, None)
        _check(rows, "live, not a saved chain", head.get("saved") is None, (head.get("freshness") or {}).get("source"))
        _check(rows, "spot price", (head.get("spot") or 0) > 0, head.get("spot"))
        listed = head.get("expirations") or []
        _check(rows, "expiries listed", len(listed) >= 3, len(listed))
        missing = [f for f in _FIELDS if not all(f in r for r in (head["calls"] + head["puts"])[:50])]
        _check(rows, "contract fields", bool(head["calls"]) and bool(head["puts"]) and not missing, missing or "all")
        today = date.today()
        expiry = next((e for e in listed if (date.fromisoformat(e) - today).days >= 7), listed[-1])
        chain = options.get_options_chain(symbol, expiry)
        share = chain_store.records_share(chain["calls"], chain["puts"], chain["spot"])
        _check(rows, "quotes near the money", (share or 0) >= (0.2 if thin else chain_store.GOOD_QUOTES), share)
        out.update(expiry=expiry, fetchedAt=(chain.get("freshness") or {}).get("fetched_at"),
                   quotes=_near_quotes(chain))

        if not options.option_inputs.is_european(symbol):
            iv = options.american_iv(symbol, expiry, options.american_iv_engine.DEFAULT_STEPS)
            quoted = len(options._quoted(chain["calls"])) + len(options._quoted(chain["puts"]))
            _check(rows, "contracts with an IV", iv["priced"] >= (0.2 if thin else 0.5) * max(1, quoted), f"{iv['priced']} of {quoted}")
            _check(rows, "forward near spot", abs(iv["forward"] / chain["spot"] - 1) < 0.1, round(iv["forward"], 4))
            near = [c["ivMid"] for c in iv["contracts"]
                    if c["ivMid"] is not None and abs(c["strike"] / chain["spot"] - 1) <= 0.1]
            _check(rows, "IV within reason", bool(near) and all(0.01 < v < 6 for v in near),
                   [round(min(near), 4), round(max(near), 4)] if near else None)

        svi = options.iv_minimum(symbol, min_days=2, max_days=400, max_expiries=10, range_pct=30, include=None)
        fitted = svi.get("fitted") or 0
        _check(rows, "expiries fitted", fitted >= 5 or (thin and (fitted > 0 or too_few_strikes(svi))), fitted)
        worst = max((s["fit"]["rmseIvPct"] for s in svi["slices"] if s.get("fit") and s["status"] == "ok"), default=None)
        _check(rows, "fit error", (worst is not None or fitted == 0) and (worst or 0) < (25 if thin else 10), worst)

        term = options.get_options_surface(symbol)
        _check(rows, "term surface", len({p["expiry"] for p in term["surface"]}) >= min(3, len(listed)),
               len(term["surface"]))
    except Exception as exc:  # noqa: BLE001 — a crash is the finding
        _check(rows, "no exception", False, f"{type(exc).__name__}: {str(getattr(exc, 'detail', '') or exc)[:200]}")
    out["ok"] = all(r["ok"] for r in rows)
    return out


def too_few_strikes(svi: dict) -> bool:
    """No expiry fitted because the stock lists too few strikes (BULL at $5), not because
    something broke: every row says so."""
    rows = svi.get("slices") or []
    return bool(rows) and all("distinct usable strikes" in (s.get("reason") or "") for s in rows)


def _near_quotes(chain: dict) -> list[list[float]]:
    rows = [r for r in chain["calls"] if abs(r["strike"] / chain["spot"] - 1) <= 0.05]
    return [[r["strike"], r["bid"], r["ask"]] for r in rows][:40]


def look_again(first: dict, session: str) -> list[dict]:
    """A later read: newer, moved, and the day is on file."""
    from routers import options

    rows: list[dict] = []
    for was in first["symbols"]:
        symbol = was["symbol"]
        try:
            chain = options.get_options_chain(symbol, was.get("expiry"))
            at = (chain.get("freshness") or {}).get("fetched_at")
            _check(rows, f"{symbol} read again", bool(at) and str(at) > str(was.get("fetchedAt")), at)
            if symbol == "SPY":
                _check(rows, "SPY quotes moved", _near_quotes(chain) != was.get("quotes"), "compared near the money")
            doc = chain_store.load(symbol, session)
            _check(rows, f"{symbol} session filed", bool(doc) and (doc.get("quotedShare") or 0) >= 0.2,
                   doc.get("quotedShare") if doc else None)
        except Exception as exc:  # noqa: BLE001
            _check(rows, f"{symbol} read again", False,
                   f"{type(exc).__name__}: {str(getattr(exc, 'detail', '') or exc)[:200]}")
    return rows


# ── results ───────────────────────────────────────────────────────────────────

def _results() -> list[dict]:
    """Every result file, newest look first."""
    out: dict[str, dict] = {}
    for root in chain_store.roots():
        try:
            paths = [p for p in (root / CHECK_DIR).iterdir() if _RESULT.match(p.name)]
        except OSError:
            continue
        for p in paths:
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(doc, dict) and doc.get("at") and doc["at"] >= out.get(p.name, {}).get("at", ""):
                out[p.name] = doc
    return sorted(out.values(), key=lambda d: d["at"], reverse=True)


def _save(doc: dict) -> None:
    name = f"{doc['session']}.{re.sub(r'[^A-Za-z0-9_-]', '_', chain_store._device())[:60]}.json"
    for root in chain_store.roots():
        folder = root / CHECK_DIR
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f"{name}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, folder / name)
            for old in sorted(p for p in folder.iterdir() if _RESULT.match(p.name))[:-KEEP_RESULTS]:
                old.unlink()
        except OSError as exc:
            logger.warning("options live check: result not written (%s)", type(exc).__name__)


def _failures(doc: dict) -> list[str]:
    return [f"{s['symbol']}: {c['check']} ({c['seen']})" for s in doc.get("symbols", [])
            for c in s["checks"] if not c["ok"]] + [
        f"{c['check']} ({c['seen']})" for c in doc.get("second", []) if not c["ok"]]


def state() -> dict:
    """`verified` — this code passed both looks · `failed` — its last look found something ·
    `pending_live` — it has not been looked at since it changed."""
    results = _results()
    newest = next((r for r in results if r.get("codeHash") == LOADED), None)
    last_ok = next((r for r in results if r.get("state") == "verified"), None)
    status = newest["state"] if newest and newest["state"] in ("verified", "failed") else "pending_live"
    out = {"state": status, "codeHash": LOADED,
           "lastVerified": {"session": last_ok["session"], "at": last_ok["at"],
                            "sameCode": last_ok.get("codeHash") == LOADED} if last_ok else None}
    if newest:
        out.update(session=newest["session"], at=newest["at"], failed=_failures(newest))
    return out


def _held(session: str) -> Optional[dict]:
    """This code's result for the session, from either machine."""
    return next((r for r in _results() if r.get("codeHash") == LOADED and r.get("session") == session), None)


def run(now: Optional[datetime] = None) -> dict:
    """The look that is due now; files and returns the result."""
    now = now or datetime.now(timezone.utc)
    session = chain_store.session_of(now).isoformat()
    held = _held(session)
    if held and held["state"] == "first_look":
        doc = {**held, "at": chain_store.iso(now), "second": look_again(held, session)}
        doc["state"] = "verified" if all(c["ok"] for c in doc["second"]) else "failed"
    else:
        found = [look(s, thin=i >= 2) for i, s in enumerate(chain_store.sample_symbols())]
        doc = {"v": 1, "session": session, "device": chain_store._device(), "codeHash": LOADED,
               "at": chain_store.iso(now), "looks": (held or {}).get("looks", 0) + 1, "symbols": found,
               "state": "first_look" if all(f["ok"] for f in found) else "failed"}
        for f in found:
            saved = None if f["ok"] else chain_store.load(f["symbol"], session)
            if saved:
                why = "; ".join(f"{c['check']}: {c['seen']}" for c in f["checks"] if not c["ok"])
                chain_store.pin(saved, f"check-{session}-{f['symbol'].lower().strip('^')}",
                                f"live check failed — {why}")
    _save(doc)
    if doc["state"] == "failed":
        logger.warning("options live check %s failed: %s", session, "; ".join(_failures(doc))[:600])
    else:
        logger.info("options live check %s: %s", session, doc["state"])
    return doc


def run_if_due(now: Optional[datetime] = None) -> Optional[dict]:
    """Called by the chain store's loop (every 20 min)."""
    now = now or datetime.now(timezone.utc)
    if chain_store.mode() != "auto" or not chain_store.is_open(now):
        return None
    if now.astimezone(us_session.ET).time() < chain_store.QUOTES_READY:
        return None
    held = _held(chain_store.session_of(now).isoformat())
    if held:
        if held["state"] == "verified":
            return None
        first = held["state"] == "first_look"
        if now - (chain_store.parse(held["at"]) or now) < (SECOND_LOOK_AFTER if first else RETRY_AFTER):
            return None
        if not first and held.get("looks", 1) >= MAX_LOOKS:
            return None
    return run(now)
