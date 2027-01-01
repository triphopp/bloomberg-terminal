"""What each sub-account of an account holds in cash, from the last cash EDIT on.

An account's trades say which sub-account they belong to (sub_port.py), its
history of deposits and transfers mostly does not, so a sub-account's cash
cannot be worked out from nothing. The user states it once (CASH → Adjust cash,
or Set from broker) and it is kept the way the account's own offset is:

    offset = stated balance − what the entries of that sub-account come to
    cash   = what they come to now + offset

so a trade, deposit or dividend entered later moves it, whatever its date, just
as it moves the account. Whose an entry is:

  trades                the tag at the head of the note
  deposits, transfers   the same tag, picked on the form
  dividends             whoever held the stock on the ex-date; a row that pays
                        several sub-accounts is cut by the units each held

What nobody can be named for is `unassigned` = the account's cash − the sum of
its sub-accounts. It is shown, never spread over them.

Python because it is SQLite reads; the arithmetic is bt_core::summary, asked
with one "account" per sub-account. Options are not in it: they carry no tag.
"""
from __future__ import annotations

from typing import Optional

import book_core
from dividend_check import held_on
from sub_port import account_sub_ports, split_cash_note, sub_port_of

#: A row and the units held agree within this share of the units.
_TOL = 0.005
#: What a row can be of the gross dividend: all of it, or after 10 % Thai tax.
_PAID = (1.0, 0.9)


def _asset(name: object) -> str:
    return str(name or "").strip().upper().removesuffix(".BK")


def dividend_shares(row: dict, lots: list[dict]) -> dict[str, float]:
    """{sub-port: its share of the row}, adding up to 1. "" = no one can be named."""
    held: dict[str, float] = {}
    for sub in {sub_port_of(lot.get("note")) for lot in lots}:
        units = held_on([lot for lot in lots if sub_port_of(lot.get("note")) == sub], row.get("ex_date") or "")
        if units > 0:
            held[sub] = units
    if len(held) == 1:
        return {next(iter(held)): 1.0}
    per_unit = float(row.get("amount_per_unit") or 0)
    if not held or per_unit <= 0:
        return {"": 1.0}
    paid = float(row.get("total_received") or 0) / per_unit

    def covers(units: float) -> bool:
        return any(abs(paid - units * part) <= units * _TOL for part in _PAID)

    whole = sum(held.values())
    if covers(whole):
        return {sub: units / whole for sub, units in held.items()}
    one = [sub for sub, units in held.items() if covers(units)]
    return {one[0]: 1.0} if len(one) == 1 else {"": 1.0}


def _as_of(lots: list[dict], day: str) -> list[dict]:
    """The lots as they were at the end of `day`: later buys gone, later sales undone."""
    return [lot if lot["win_loss"] == "P" or (lot["date_exit"] or "")[:10] <= day else {**lot, "win_loss": "P"}
            for lot in lots if (lot["date_entry"] or "")[:10] <= day]


def derived(conn, account_id: str, thb_per_usd: float, through: Optional[str] = None) -> dict[str, float]:
    """{sub-port: what its own entries come to, in THB}, for every sub-port; with
    `through`, the entries up to the end of that day only."""
    subs = account_sub_ports(conn, account_id)
    if len(subs) < 2:
        return {}
    currency = conn.execute("SELECT currency FROM portfolio_accounts WHERE id = ?", (account_id,)).fetchone()[0]
    lots = [{**dict(r), "acc_currency": currency} for r in
            conn.execute("SELECT * FROM trades WHERE account_id = ?", (account_id,))]
    if through:
        lots = _as_of(lots, through)
    invested = dict.fromkeys(subs, 0.0)
    for r in conn.execute("SELECT note, investment FROM cash_ledger WHERE account_id = ? AND (? IS NULL OR date <= ?)",
                          (account_id, through, through)):
        if (sub := sub_port_of(r["note"])) in invested:
            invested[sub] += float(r["investment"] or 0)
    by_asset: dict[str, list[dict]] = {}
    for lot in lots:
        by_asset.setdefault(_asset(lot["symbol"]), []).append(lot)
    dividends = []
    for r in conn.execute("SELECT * FROM dividends WHERE account_id = ?", (account_id,)):
        row = {**dict(r), "acc_currency": currency}
        for sub, share in dividend_shares(row, by_asset.get(_asset(row["asset"]), [])).items():
            dividends.append({**row, "account_id": sub, "total_received": float(row["total_received"] or 0) * share})
    tagged = [{**lot, "account_id": sub_port_of(lot["note"])} for lot in lots]
    out = book_core.summarize(
        [{"id": sub, "currency": currency, "total_trades": 0, "open_count": 0, "wins": 0, "losses": 0,
          "ytd_closed": 0, "income_thb": 0.0, "invested_thb": invested[sub], "cash_fx": 0.0, "wallets": None}
         for sub in subs],
        closed=[t for t in tagged if t["win_loss"] != "P"], opened=[t for t in tagged if t["win_loss"] == "P"],
        dividends=dividends, adjustments=[], options_open=[], options_closed=[],
        base_currency="THB", year_start="9999-01-01", thb_per_usd=thb_per_usd, today=through)
    return {sub: row["cash_derived_base"] for sub, row in zip(subs, out["accounts"])}


def last_split(conn, account_id: str) -> Optional[dict]:
    """The latest EDIT or close that stated the sub-accounts: {day, offsets {sub-port: THB}}.
    A close that was set again or taken back (broker_opening.WAS) no longer says."""
    for r in conn.execute("SELECT date, note FROM cash_adjustments WHERE account_id = ? AND id NOT LIKE '%:was:%' "
                          "ORDER BY created_at DESC, date DESC", (account_id,)):
        split, _ = split_cash_note(r["note"])
        if split:
            return {"day": r["date"], "offsets": {sub: offset for sub, (_, offset) in split.items()}}
    return None


def live(conn, account_id: str, cash_base: float, base_currency: str, thb_per_usd: float) -> Optional[dict]:
    """The `sub_cash` of one account of /summary; None until its sub-accounts were stated."""
    split = last_split(conn, account_id)
    if not split:
        return None
    rate = 1.0 if base_currency == "THB" else thb_per_usd
    # A sub-account opened after the EDIT has no offset: its entries are all there is.
    held = {sub: round((thb + split["offsets"].get(sub, 0.0)) / rate, 2)
            for sub, thb in derived(conn, account_id, thb_per_usd).items()}
    return {"day": split["day"], "balances": held, "unassigned": round(cash_base - sum(held.values()), 2)}
