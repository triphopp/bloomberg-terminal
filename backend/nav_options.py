"""Options in the RESTATED NAV: option trades as lots the replay already values.

The restatement used to read `trades` only, so an option was never bought,
held or sold in it: the SNDK call closed 2026-12-05 (+175k THB) and the open
INTC calls were missing from RESTATED while OBSERVED had them. Nothing new is
computed here — each option position becomes a lot for `nav_core.replay` (the
Rust engine and its twin), priced from a series of its own:

  * one lot per close↔open match (`v_option_realized`): exited on the close
    date with the match's realized P&L, fees of both legs included — the same
    number OBSERVED adds (`realized_option_pnl`, exit-date FX);
  * one lot per open remainder (`v_option_open_lots`): held, valued daily;
  * cost = entry premium × signed contracts × multiplier at entry-date FX, as
    `option_cost_base`; a short position's cost and value are negative.

What a day is worth needs the option's price that day, and Yahoo has no
history of option prices. The series of a position is what this machine knows:
the entry premium on the entry day, every mark `capture_daily_greeks` stored
(dated by the US session it was read in, from its UTC timestamp), and the
close price on each close day. Between known points the replay carries the last
one forward, so a held option with no stored mark is flat at its last known
price and its P&L lands on the day the next price is known (at the latest the
close). Marks exist only from 2026-09-09; before that an option shows at its
entry premium until it is closed.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

logger = logging.getLogger("nav_options")

#: Lots and series made here use this prefix. Not PUT_/CALL_: the replay skips
#: those (legacy option rows of `trades`).
KEY_PREFIX = "OPT:"

# Priority of a price on a day: a fill beats a stored mark at the close of the
# position (it is what was paid), a stored mark beats the entry premium (it is
# later in the day).
_ENTRY, _MARK, _EXIT = 0, 1, 2


def key_of(open_trade_id: str) -> str:
    """The price-series key of one opening fill (upper case, like
    `_trade_yf_symbol` returns a resolved symbol)."""
    return f"{KEY_PREFIX}{open_trade_id}".upper()


def _f(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _day(v) -> str:
    return str(v or "")[:10]


def mark_session(snapshot_date: str, stamp: Optional[str]) -> str:
    """The US session a stored mark was read in.

    `snapshot_date` is the Bangkok date of the capture; the UTC timestamp says
    more: read before 09:30 New York it still shows the previous session's
    close (weekends roll back to Friday). Without a usable timestamp the
    snapshot date stands."""
    if not stamp:
        return snapshot_date
    try:
        from zoneinfo import ZoneInfo
        t = datetime.fromisoformat(str(stamp).strip().replace(" ", "T")[:19])
        t = t.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("America/New_York"))
    except Exception as exc:  # noqa: BLE001 — a bad stamp falls back to the stored date
        logger.warning("bad mark stamp %r, the stored date used: %s", stamp, exc)
        return snapshot_date
    d: date = t.date()
    if t.time() < time(9, 30):
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def lots_and_marks(conn) -> tuple[list[dict], dict[str, list[tuple[str, Optional[float]]]]]:
    """(lots for nav_core.replay, price series keyed like their resolved_symbol)."""
    acc = {r[0]: r[1] for r in conn.execute(
        "SELECT id, currency FROM portfolio_accounts WHERE is_active = 1")}
    prices: dict[str, dict[str, tuple[int, float]]] = {}

    def put(key: str, day: str, px: Optional[float], prio: int) -> None:
        if not day or px is None:
            return
        cur = prices.setdefault(key, {}).get(day)
        if cur is None or prio >= cur[0]:
            prices[key][day] = (prio, px)

    def base(r: dict, key: str) -> dict:
        mult = _f(r.get("multiplier")) or 100.0
        return {
            "account_id": r["account_id"],
            "symbol": f"OPT {(r.get('occ_symbol') or r.get('underlying') or '').strip()}",
            "resolved_symbol": key,
            "currency": (r.get("currency") or "USD").upper(),
            "market": "US",
            "acc_currency": acc.get(r["account_id"]),
            "date_entry": _day(r.get("entry_date")),
            "price_entry": _f(r.get("entry_price")),
            "amount": None,
            # Fees are inside the match's realized P&L (both legs), so none
            # is charged again on entry.
            "fee_entry": None,
            # Converted at the entry / exit date, as OBSERVED does.
            "exchange_rate": None,
            "exit_exchange_rate": None,
            "_mult": mult,
        }

    lots: list[dict] = []
    for r in conn.execute("SELECT * FROM v_option_realized"):
        r = dict(r)
        if r["account_id"] not in acc:
            continue
        key = key_of(r["open_trade_id"])
        t = base(r, key)
        qty = (_f(r.get("quantity")) or 0.0) * (_f(r.get("direction")) or 1.0)
        pnl = _f(r.get("realized_pnl"))
        t.update({
            "id": f"opt:{r['close_trade_id']}:{r['open_trade_id']}",
            "date_exit": _day(r.get("exit_date")) or _day(r.get("expiry")),
            "win_loss": "W" if (pnl or 0.0) >= 0 else "L",
            "volume": qty * t.pop("_mult"),
            # NULL = the close price was never recorded: unknown is not a
            # result, so it adds nothing (realized_option_pnl does the same).
            "pnl_amount": pnl,
        })
        lots.append(t)
        put(key, t["date_entry"], t["price_entry"], _ENTRY)
        put(key, t["date_exit"], _f(r.get("exit_price")), _EXIT)

    for r in conn.execute("SELECT * FROM v_option_open_lots"):
        r = dict(r)
        if r["account_id"] not in acc:
            continue
        key = key_of(r["open_trade_id"])
        t = base(r, key)
        t.update({
            "id": f"opt:open:{r['lot_id']}",
            "date_exit": None,
            "win_loss": "P",
            # v_option_open_lots signs the remaining quantity already.
            "volume": (_f(r.get("quantity")) or 0.0) * t.pop("_mult"),
            "pnl_amount": None,
        })
        lots.append(t)
        put(key, t["date_entry"], t["price_entry"], _ENTRY)

    for pid, snap, mark, created, updated in conn.execute(
            """SELECT position_id, snapshot_date, mark, created_at, updated_at
               FROM option_greeks_snapshots WHERE mark IS NOT NULL
               ORDER BY COALESCE(updated_at, created_at)"""):   # the latest read of a session stands
        key = key_of(pid)
        if key in prices:  # only positions that are lots here
            put(key, mark_session(_day(snap), updated or created), _f(mark), _MARK)

    series = {k: [(d, v[1]) for d, v in sorted(days.items())] for k, days in prices.items()}
    return lots, series


def fingerprint(conn) -> str:
    """Changes whenever an option fill, a match or a stored mark does."""
    parts = []
    for table, sums in (("option_trades", ("quantity", "price", "fees")),
                        ("option_trade_matches", ("quantity", "realized_pnl")),
                        ("option_greeks_snapshots", ("mark",))):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if not cols:
            parts.append("-")
            continue
        exprs = ["COUNT(*)"] + [f"TOTAL({c})" for c in sums if c in cols]
        # Older schemas lack the stamps; the counts and sums still move.
        exprs += [f"COALESCE(MAX({c}), '')" for c in ("updated_at", "created_at") if c in cols]
        parts.append(":".join(str(x) for x in conn.execute(
            f"SELECT {', '.join(exprs)} FROM {table}").fetchone()))
    return "|".join(parts)
