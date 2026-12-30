"""FX revaluation of foreign-currency cash in the THB NAV — the dated series and the live book.

`nav_history.history` derives cash in THB from dated amounts, each converted on its
own day: deposits (THB), realized P&L at the exit rate, open cost at the entry
rate, dividends at the pay date. That is the right THB figure on the day each
amount moved, but USD that then sits in a wallet is never revalued: the THB
NAV of an all-cash Dime book stayed flat to the baht through 2026-10-29 →
11-26 while USD/THB rose 1.04 %, so the TWR showed 0.00 % on a book that had
gained ~฿8.4k in baht terms — and the SPY line beside it, translated into THB
day by day, did carry the FX move.

The fix adds what is missing: Σ over foreign-currency wallets of
balance(end of previous day) × (rate today − rate yesterday), accumulated per
calendar day. An amount booked on day d enters the derived cash at d's rate
and earns FX from d on, so the sum equals revaluing every wallet at each day's
rate without re-deriving cash a second way (a second derivation would jump on
the day it took over and that jump would be read as a return).

Native wallet balances exist only in the cash ledger (`ledger_events`), i.e.
for accounts in SHADOW / PRIMARY mode and only from their cutover (the OPENING
events). Before that nothing records which currency the cash sat in — legacy
Dime deposits are THB and its trades USD with no conversion recorded
(gotchas: "Dime cash in the ledger") — so earlier days get no revaluation.

The live book (`/summary`, so POSITIONS, RISK, TRADE GUARD, MARGIN) adds the same
figure through `live_revaluation`, at the rate its holdings are valued at. Until
2026-12-23 only the series had it, and the two divided one position by two NAVs.

A reconcile is not counted twice: its offset is typed balance − cash on screen,
and the cash on screen now carries the revaluation.

Measured: a few hundred days × one or two wallets, the time is the dated FX
lookups (cached), not arithmetic — Python, not a kernel.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Callable, Iterable, Optional
import logging

logger = logging.getLogger(__name__)

#: Ledger modes whose events are the account's cash.
LEDGER_MODES = ("SHADOW", "PRIMARY")


def revaluation(
    events: Iterable[tuple[str, str, str, float]],
    days: Iterable[str],
    rate_of: Callable[[str, str], Optional[float]],
) -> dict[str, float]:
    """Cumulative THB FX gain of foreign cash on each of `days`.

    `events` = (wallet key, currency, book_date YYYY-MM-DD, net_cash in that
    currency); THB events are ignored. `rate_of(currency, day)` = THB per unit
    on that day (the latest rate on or before it), None when unknown — a day
    without a rate carries the previous one, so it moves nothing.

    Pure: every figure comes from the arguments.
    """
    by_day: dict[str, list[tuple[str, str, float]]] = defaultdict(list)
    for key, ccy, day, amount in events:
        ccy = str(ccy or "THB").upper()
        if ccy == "THB" or not day:
            continue
        by_day[str(day)[:10]].append((key, ccy, float(amount or 0.0)))
    wanted = sorted({str(d)[:10] for d in days if d})
    out = {d: 0.0 for d in wanted}
    if not by_day or not wanted:
        return out

    start = date.fromisoformat(min(by_day))
    end = date.fromisoformat(wanted[-1])
    balance: dict[tuple[str, str], float] = defaultdict(float)
    last_rate: dict[str, float] = {}
    total = 0.0
    want = iter(wanted)
    nxt = next(want, None)
    while nxt is not None and nxt < start.isoformat():
        nxt = next(want, None)
    d = start
    while d <= end:
        day = d.isoformat()
        # Yesterday's closing balances earn today's move first ...
        for ccy in {c for _, c in balance}:
            rate = rate_of(ccy, day)
            if rate is None:
                continue
            prev = last_rate.get(ccy)
            if prev is not None and rate != prev:
                total += sum(v for (_, c), v in balance.items() if c == ccy) * (rate - prev)
            last_rate[ccy] = rate
        # ... then today's events, booked at today's rate, join the balance.
        for key, ccy, amount in by_day.get(day, ()):
            balance[(key, ccy)] += amount
            if ccy not in last_rate:
                rate = rate_of(ccy, day)
                if rate is not None:
                    last_rate[ccy] = rate
        while nxt is not None and nxt == day:
            out[nxt] = round(total, 2)
            nxt = next(want, None)
        d += timedelta(days=1)
    return out


def ledger_events(conn, account_ids: Iterable[str]) -> list[tuple[str, str, str, float]]:
    """Foreign-currency ledger events of the ledger-mode accounts among `account_ids`."""
    ids = sorted({str(a) for a in account_ids if a})
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    modes = ",".join("?" * len(LEDGER_MODES))
    rows = conn.execute(
        f"""SELECT e.account_id, e.wallet, e.currency, e.book_date, e.net_cash
            FROM ledger_events e JOIN portfolio_accounts a ON a.id = e.account_id
            WHERE e.account_id IN ({marks}) AND a.ledger_mode IN ({modes})
              AND UPPER(COALESCE(e.currency, 'THB')) <> 'THB'""",
        [*ids, *LEDGER_MODES],
    ).fetchall()
    return [(f"{r['account_id']}/{r['wallet']}", r["currency"], str(r["book_date"] or "")[:10],
             float(r["net_cash"] or 0.0)) for r in rows]


def nav_revaluation(conn, account_ids: Iterable[str], days: Iterable[str],
                    live: Optional[tuple[str, float]] = None) -> dict[str, float]:
    """`revaluation` over the ledger of `account_ids`, rates from the FX history.

    `live` = (day, THB per USD): from that day on, USD is valued at this rate
    instead of the stored one."""
    from portfolio_currency import fx_rate

    def rate_of(ccy: str, day: str) -> Optional[float]:
        if live and ccy == "USD" and day >= live[0]:
            return live[1]
        try:
            return fx_rate(ccy, "THB", date=day, conn=conn)
        except ValueError:  # a currency the FX table does not carry
            logger.warning("cash_fx: no %s/THB rate — wallet left unrevalued", ccy)
            return None

    try:
        events = ledger_events(conn, account_ids)
    except Exception:  # noqa: BLE001 — no ledger tables on an old DB: nothing to add
        logger.warning("cash_fx: ledger unreadable; NAV cash not revalued", exc_info=True)
        return {str(d)[:10]: 0.0 for d in days if d}
    return revaluation(events, days, rate_of)


def live_revaluation(conn, account_ids: Iterable[str], base_currency: str,
                     thb_per_usd: float, today: Optional[str] = None) -> dict[str, float]:
    """FX gain of foreign cash up to now, per account, for the live book.

    THB only (another base answers 0). `/summary` asks for THB whatever its report
    is: cash is summed in THB and a USD report shows it at the live rate.
    """
    ids = sorted({str(a) for a in account_ids if a})
    if str(base_currency).upper() != "THB" or not thb_per_usd:
        return {a: 0.0 for a in ids}
    day = today or date.today().isoformat()
    return {a: nav_revaluation(conn, [a], [day], live=(day, float(thb_per_usd))).get(day, 0.0)
            for a in ids}
