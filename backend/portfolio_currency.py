"""Canonical instrument-currency and FX helpers for portfolio features.

``trades.currency`` is the authoritative native quote currency.  Symbol/market
inference exists only for legacy migration and NULL-row fallback.  FX rates use
the conventional ``base -> quote`` meaning (for example USD/THB = 32.50).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Mapping, NamedTuple, Optional

import request_lane
from cache import TTLCache
from db import get_db
from sources import market_data

logger = logging.getLogger("portfolio.currency")

SUPPORTED_REPORT_CURRENCIES = {"THB", "USD"}
USD_EQUIVALENTS = {"USD", "USDT"}

_live_fx_cache: TTLCache = TTLCache(ttl=120, maxsize=8)
_dated_fx_cache: TTLCache = TTLCache(ttl=3600, maxsize=2048)
_history_lock = threading.Lock()
_history_attempted = False


def normalize_currency(value: object, default: Optional[str] = None) -> Optional[str]:
    ccy = str(value or "").strip().upper()
    if ccy in {"THB", "USD", "USDT"}:
        return ccy
    return default


def report_currency(value: object) -> str:
    ccy = str(value or "THB").strip().upper()
    return ccy if ccy in SUPPORTED_REPORT_CURRENCIES else "THB"


def infer_instrument_currency(
    market: object = None,
    resolved_symbol: object = None,
    symbol: object = None,
    fallback: object = None,
) -> Optional[str]:
    """Infer legacy currency only from deterministic market/symbol evidence."""
    mk = str(market or "").strip().upper()
    rs = str(resolved_symbol or symbol or "").strip().upper()

    if mk == "TH":
        return "THB"
    if mk == "US":
        return "USD"
    if rs.endswith(".BK"):
        return "THB"
    if "-" in rs:
        quote = normalize_currency(rs.rsplit("-", 1)[-1])
        if quote:
            return quote
    return normalize_currency(fallback)


def trade_currency(row: Mapping[str, object]) -> str:
    """Return stored instrument currency; infer only when the column is absent."""
    stored = normalize_currency(row.get("currency"))
    if stored:
        return stored
    return infer_instrument_currency(
        row.get("market"),
        row.get("resolved_symbol"),
        row.get("symbol"),
        row.get("acc_currency"),
    ) or "THB"


def _rate_from_snapshot(snapshot: object) -> Optional[float]:
    if snapshot is None:
        return None
    if isinstance(snapshot, dict):
        raw = snapshot.get("last_price") or snapshot.get("regularMarketPrice")
    else:
        raw = getattr(snapshot, "last_price", None) or getattr(snapshot, "regular_market_price", None)
    try:
        value = float(raw)
        return value if value > 0 else None
    except (TypeError, ValueError):
        return None


class UsdThb(NamedTuple):
    """THB per USD now, and how far to trust it: "live"; "last" = Yahoo does not answer,
    the last rate known, of the day `as_of`; "assumed" = none was ever read here."""

    rate: float
    status: str
    as_of: Optional[str] = None


#: Only for a machine that never read a rate (no Yahoo answer, empty `fx_rates`).
ASSUMED_USD_THB = 33.5
#: One failed pull does not make a rate read minutes ago an old one.
LIVE_GRACE = timedelta(hours=1)
_last_live: Optional[tuple[datetime, float]] = None
#: A page waits this long for a first rate, then gets the last one known: Yahoo not
#: answering held the whole of PORT for 22-44 s (2026-12-28).
PAGE_WAIT_S = 4.0
#: What `usd_thb_quote` answered last, for `usd_thb_state`.
_served: Optional[UsdThb] = None


def _last_known_usd_thb() -> UsdThb:
    """The newer of the last live rate of this process and the last daily close stored."""
    now = datetime.now(timezone.utc)
    if _last_live and now - _last_live[0] <= LIVE_GRACE:
        return UsdThb(_last_live[1], "live")
    known = [(_last_live[0].date().isoformat(), _last_live[1])] if _last_live else []
    try:
        with get_db() as conn:
            row = _dated_row(conn, "USD", "THB", now.date().isoformat())
        if row:
            known.append((str(row["date"])[:10], round(float(row["rate"]), 6)))
    except Exception:
        logger.warning("stored USD/THB rate not read", exc_info=True)
    if known:
        day, rate = max(known, key=lambda k: k[0])
        logger.warning("live USD/THB not available, the rate of %s is used", day)
        return UsdThb(rate, "last", day)
    logger.warning("no USD/THB rate was ever read, %.2f is assumed", ASSUMED_USD_THB)
    return UsdThb(ASSUMED_USD_THB, "assumed")


def float_or_none(v) -> Optional[float]:
    """A number, or None for nothing, text and 0 (a price or amount left blank)."""
    try:
        f = float(v)
        return f if f != 0 else None
    except (TypeError, ValueError):
        return None


def to_float_or_zero(v) -> float:
    """A stored figure as a number; nothing, or what is not one, is 0."""
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def live_usd_thb() -> float:
    """THB per USD now, or the last rate known. Which of the two is said by /summary
    (`usd_thb_state`), and PORT shows it."""
    return usd_thb_quote().rate


def usd_thb_state() -> dict:
    """What a response says beside a rate it has just taken from here. Never asks Yahoo."""
    return {"thb_per_usd_status": _served.status if _served else "live",
            "thb_per_usd_as_of": _served.as_of if _served else None}


def usd_thb_quote() -> UsdThb:
    """A rate read within LIVE_GRACE is served to a page while it is read again; anything
    that writes, and every job, waits for the read."""
    global _served
    quote: Optional[UsdThb]
    if request_lane.reading():
        quote = _live_fx_cache.get_within("USD/THB", _read_usd_thb, PAGE_WAIT_S,
                                          max_stale=LIVE_GRACE.total_seconds())
    else:
        quote = _live_fx_cache.get_or_set("USD/THB", _read_usd_thb)
    if quote is None:                 # still being read
        quote = _last_known_usd_thb()
    _served = quote
    return quote


def _read_usd_thb() -> UsdThb:
    global _last_live
    rate: Optional[float] = None
    try:
        rate = _rate_from_snapshot(market_data.get_fast_info("THB=X"))
    except Exception:
        logger.warning("live USD/THB fetch via THB=X failed", exc_info=True)

    if not rate:
        try:
            inverse = _rate_from_snapshot(market_data.get_fast_info("THBUSD=X"))
            rate = (1.0 / inverse) if inverse else None
        except Exception:
            logger.warning("live USD/THB inverse fetch failed", exc_info=True)

    if rate:
        result = UsdThb(round(rate, 6), "live")
        _last_live = (datetime.now(timezone.utc), result.rate)
    else:
        result = _last_known_usd_thb()
    return result


def _upsert_fx_rows(conn, rows: list[tuple[str, str, str, float, str]]) -> int:
    if not rows:
        return 0
    before = conn.total_changes
    conn.executemany(
        """
        INSERT INTO fx_rates(date, base, quote, rate, source, updated_at)
        VALUES (?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(date, base, quote) DO UPDATE SET
            rate = excluded.rate,
            source = excluded.source,
            updated_at = datetime('now')
        """,
        rows,
    )
    return conn.total_changes - before


def backfill_fx_rates(period: str = "10y", conn=None) -> int:
    """Fetch daily USD/THB history through the provider registry and UPSERT it."""
    frame = market_data.get_history("THB=X", period=period, interval="1d")
    df = frame.df
    if df is None or df.empty or "Close" not in df.columns:
        return 0

    rows: list[tuple[str, str, str, float, str]] = []
    for idx, raw in df["Close"].items():
        try:
            rate = float(raw)
        except (TypeError, ValueError):
            continue
        if rate <= 0:
            continue
        date = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
        rows.append((date, "USD", "THB", rate, "market_data:THB=X"))
        rows.append((date, "THB", "USD", 1.0 / rate, "market_data:THB=X"))

    if conn is not None:
        return _upsert_fx_rows(conn, rows)
    with get_db() as owned:
        return _upsert_fx_rows(owned, rows)


def _lookup_dated_rate(conn, from_ccy: str, to_ccy: str, date: str) -> Optional[float]:
    row = conn.execute(
        """
        SELECT rate FROM fx_rates
        WHERE base = ? AND quote = ? AND date <= ?
        ORDER BY date DESC LIMIT 1
        """,
        (from_ccy, to_ccy, str(date)[:10]),
    ).fetchone()
    if not row:
        return None
    try:
        rate = float(row["rate"])
        return rate if rate > 0 else None
    except (TypeError, ValueError):
        return None


def _ensure_history_once(conn=None) -> None:
    global _history_attempted
    if _history_attempted:
        return
    with _history_lock:
        if _history_attempted:
            return
        try:
            backfill_fx_rates(conn=conn)
        except Exception:
            logger.warning("historical FX backfill failed", exc_info=True)
        finally:
            _history_attempted = True


# A rate frozen onto a trade must be that day's. The nearest prior row is fine
# across a weekend and a holiday; past this gap the series has stopped, and the
# old row would be stamped on every trade until someone noticed — USD trades
# carried the 2026-07-14 rate (33.51) for five months that way.
FX_MAX_GAP_DAYS = 5
_REFETCH_COOLDOWN_S = 600
_last_refetch = 0.0


def _dated_row(conn, base: str, quote: str, day: str):
    return conn.execute(
        "SELECT date, rate FROM fx_rates WHERE base = ? AND quote = ? AND date <= ? "
        "ORDER BY date DESC LIMIT 1",
        (base, quote, day),
    ).fetchone()


def _fresh(row, day: str) -> Optional[float]:
    if not row:
        return None
    from datetime import date as _date
    try:
        gap = (_date.fromisoformat(day) - _date.fromisoformat(str(row["date"])[:10])).days
        rate = float(row["rate"])
    except (TypeError, ValueError):
        return None
    return rate if rate > 0 and gap <= FX_MAX_GAP_DAYS else None


def booked_thb_rate(currency: object, date: Optional[str], conn=None) -> Optional[float]:
    """THB per one unit of `currency` to store on a trade dated `date`, or None.

    None when the history has no row within FX_MAX_GAP_DAYS of the date even
    after one refetch: the trade is then stored without a rate and read with a
    dated lookup later, instead of freezing a stale one into the row for good.
    """
    import time

    global _last_refetch
    ccy = normalize_currency(currency, "THB") or "THB"
    if ccy == "THB":
        return 1.0
    if ccy not in USD_EQUIVALENTS:
        return None
    day = str(date or "")[:10]
    if not day:
        return None

    def look() -> Optional[float]:
        if conn is not None:
            return _fresh(_dated_row(conn, "USD", "THB", day), day)
        with get_db() as owned:
            return _fresh(_dated_row(owned, "USD", "THB", day), day)

    rate = look()
    if rate is None and time.time() - _last_refetch > _REFETCH_COOLDOWN_S:
        _last_refetch = time.time()
        try:
            backfill_fx_rates(period="3mo", conn=conn)
        except Exception:
            logger.warning("FX refetch for %s failed", day, exc_info=True)
        rate = look()
    if rate is None:
        logger.warning("no USD/THB rate within %d days of %s — trade stored without a rate",
                       FX_MAX_GAP_DAYS, day)
    return rate


def fx_rate(from_ccy: object, to_ccy: object, date: Optional[str] = None, conn=None) -> float:
    """Return quote units per one base unit.

    Dated lookups use the requested day or the nearest prior trading day.  If a
    local history row is missing, history is fetched once lazily; live FX is the
    final fail-soft fallback.
    """
    src = normalize_currency(from_ccy, "THB") or "THB"
    dst = normalize_currency(to_ccy, "THB") or "THB"
    if src == dst or (src in USD_EQUIVALENTS and dst in USD_EQUIVALENTS):
        return 1.0

    src_db = "USD" if src in USD_EQUIVALENTS else src
    dst_db = "USD" if dst in USD_EQUIVALENTS else dst
    if {src_db, dst_db} != {"USD", "THB"}:
        raise ValueError(f"Unsupported FX pair: {src}/{dst}")

    if date:
        key = f"{src_db}/{dst_db}/{str(date)[:10]}"
        cached = _dated_fx_cache.get(key)
        if cached is not None:
            return float(cached)

        if conn is not None:
            rate = _lookup_dated_rate(conn, src_db, dst_db, str(date))
            if rate is None:
                _ensure_history_once(conn)
                rate = _lookup_dated_rate(conn, src_db, dst_db, str(date))
        else:
            with get_db() as owned:
                rate = _lookup_dated_rate(owned, src_db, dst_db, str(date))
            if rate is None:
                _ensure_history_once()
                with get_db() as owned:
                    rate = _lookup_dated_rate(owned, src_db, dst_db, str(date))
        if rate is not None:
            _dated_fx_cache.set(key, rate)
            return rate

    usd_thb = live_usd_thb()
    return usd_thb if (src_db, dst_db) == ("USD", "THB") else 1.0 / usd_thb


def convert_amount(
    amount: float,
    from_ccy: object,
    to_ccy: object,
    *,
    date: Optional[str] = None,
    stored_thb_rate: Optional[float] = None,
    conn=None,
) -> float:
    src = normalize_currency(from_ccy, "THB") or "THB"
    dst = normalize_currency(to_ccy, "THB") or "THB"
    if src == dst or (src in USD_EQUIVALENTS and dst in USD_EQUIVALENTS):
        return float(amount)

    # Existing trades may carry an exact THB-per-native rate.  It is valid only
    # for the native-USD -> THB direction; reciprocal use is safe for THB -> USD.
    try:
        stored = float(stored_thb_rate or 0)
    except (TypeError, ValueError):
        stored = 0.0
    if stored > 1 and {src, dst} <= {"THB", "USD"}:
        return float(amount) * stored if src == "USD" else float(amount) / stored

    return float(amount) * fx_rate(src, dst, date=date, conn=conn)


def trade_value_in_report(
    row: Mapping[str, object],
    amount: float,
    report_ccy: object,
    *,
    when: str,
    conn=None,
) -> float:
    ccy = trade_currency(row)
    if when == "entry":
        date = str(row.get("date_entry") or "")[:10] or None
        stored = row.get("exchange_rate")
    elif when == "exit":
        date = str(row.get("date_exit") or "")[:10] or None
        stored = row.get("exit_exchange_rate")
    else:  # live mark-to-market
        date = None
        stored = None
    return convert_amount(
        amount,
        ccy,
        report_currency(report_ccy),
        date=date,
        stored_thb_rate=stored,
        conn=conn,
    )


def realized_pnl_in_report(
    row: Mapping[str, object],
    report_ccy: object,
    *,
    conn=None,
) -> float:
    """Convert realized trading P&L at the exit-date FX rate.

    ``pnl_amount`` is already the instrument's native trading profit/loss.
    Applying entry/exit FX to the full principal would add currency movement
    on invested capital and materially overstate the portfolio's REALIZED P&L.
    Principal FX attribution belongs in a separate metric.
    """
    pnl_native = float(row.get("pnl_amount") or 0)
    return trade_value_in_report(
        row, pnl_native, report_ccy, when="exit", conn=conn
    )


def entry_fee_in_report(row: Mapping[str, object], report_ccy: object, *, conn=None) -> float:
    """Buy-side broker fee (commission + VAT) in the report currency, at entry FX.

    It is not in the cost basis (brokers report cost as qty x price), so every
    cash identity charges it to realized P&L on the buy date. The sale's fees
    are already inside pnl_amount.
    """
    fee = float(row.get("fee_entry") or 0)
    if not fee:
        return 0.0
    return trade_value_in_report(row, fee, report_ccy, when="entry", conn=conn)


def lot_cost(row: Mapping[str, object]) -> float:
    """What a `trades` row cost in its own currency: average × quantity.

    `price_entry` is the average of the lot's whole pool (avco_replay writes the same
    one on every lot of it), so the lots add up to what the pool cost. `amount` is what
    this lot alone was paid: a pool where some rows answered with it and the others with
    the average counted part of the cost twice. It is used only when no price was written.
    The one rule for every reader; the Rust side is `bt_core::Lot::cost_native`.
    """
    def num(key: str) -> float:
        try:
            v = float(row.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0
        return v if v == v else 0.0

    return num("price_entry") * num("volume") or num("amount")


def dated_cost_thb(row: Mapping[str, object], *, conn=None) -> tuple[float, float]:
    """What the lot adds to the open cost of a PAST day, in THB: (while held, from its sale on).

    Today's average on an earlier day would let a later buy change what that day cost. A
    lot comes in at the price it was bought at (`lot_price`); its sale takes out the
    average of that day (`price_entry` of a closed row), and the rest stays with the shares
    still open. Over a pool that is the running average, and today it equals `lot_cost`.
    THB lots only: a pool bought at several FX rates does not close to the same THB, and
    history must end at today's figure. Rust: `FxTable::dated_cost_thb`.
    """
    average = trade_value_in_report(row, lot_cost(row), "THB", when="entry", conn=conn)
    paid = float(row.get("lot_price") or 0) * float(row.get("volume") or 0)
    if paid and trade_currency(row) == "THB":
        return paid, paid - average
    return average, 0.0


def realized_economic_pnl_in_report(
    row: Mapping[str, object],
    report_ccy: object,
    *,
    conn=None,
) -> float:
    """Return closed-trade P&L including principal FX attribution.

    This is the two-leg base-currency view:

    ``(entry cost + native P&L) at exit FX - entry cost at entry FX``.

    It is useful as an economic attribution metric, but it is deliberately
    separate from broker-style REALIZED P&L because it includes FX movement on
    the original principal.
    """
    cost_native = lot_cost(row)
    pnl_native = float(row.get("pnl_amount") or 0)
    exit_value_native = cost_native + pnl_native
    exit_value = trade_value_in_report(
        row, exit_value_native, report_ccy, when="exit", conn=conn
    )
    entry_value = trade_value_in_report(
        row, cost_native, report_ccy, when="entry", conn=conn
    )
    return exit_value - entry_value


def backfill_currency_columns(conn) -> dict[str, int]:
    """Idempotently correct deterministic trade currencies and seed dividends."""
    trade_updates = 0
    rows = conn.execute(
        """
        SELECT t.id, t.currency, t.market, t.resolved_symbol, t.symbol,
               a.currency acc_currency
        FROM trades t LEFT JOIN portfolio_accounts a ON a.id = t.account_id
        """
    ).fetchall()
    for raw in rows:
        row = dict(raw)
        inferred = infer_instrument_currency(
            row.get("market"), row.get("resolved_symbol"), row.get("symbol"), None
        )
        if inferred and normalize_currency(row.get("currency")) != inferred:
            conn.execute("UPDATE trades SET currency = ? WHERE id = ?", (inferred, row["id"]))
            trade_updates += 1

    dividend_updates = 0
    divs = conn.execute(
        """
        SELECT d.id, d.currency, d.account_id, d.asset, a.currency acc_currency
        FROM dividends d LEFT JOIN portfolio_accounts a ON a.id = d.account_id
        """
    ).fetchall()
    for raw in divs:
        row = dict(raw)
        if normalize_currency(row.get("currency")):
            continue
        trade = conn.execute(
            """
            SELECT currency, market, resolved_symbol, symbol
            FROM trades
            WHERE account_id = ? AND upper(symbol) = upper(?)
            ORDER BY date_entry DESC LIMIT 1
            """,
            (row["account_id"], row["asset"]),
        ).fetchone()
        if trade:
            ccy = trade_currency({**dict(trade), "acc_currency": row.get("acc_currency")})
        else:
            ccy = normalize_currency(row.get("acc_currency"), "THB") or "THB"
        conn.execute("UPDATE dividends SET currency = ? WHERE id = ?", (ccy, row["id"]))
        dividend_updates += 1

    return {"trades": trade_updates, "dividends": dividend_updates}
