"""Sub-portfolio of a trade row, read from its note.

A broker account can hold several sub-accounts (Finansia 1000001 / 1000002 /
1000003). The sub-port lives in the note's leading segment —
"Finansia (1000002) | free text | VAT: 7" — written by the ENTRY form
(views/portfolio/helpers.ts `composeNote`). Closed rows get "\\n[SOLD …]"
appended straight after it, so lines split segments too.

Average cost is pooled per (account, symbol, sub-port): two sub-accounts that
hold the same stock are two positions at the broker, each with its own average.
Rows with no sub-port share the "" pool — every account without sub-accounts.

Mirrors `splitNote` / `subPortLabel` in views/portfolio/helpers.ts.
"""
from __future__ import annotations

import re
from typing import Optional

# "<account name> (<id>)" — a name with no ; ( ) so a free-text note that
# happens to end in a parenthesis ("… (price-match; was 2026-06-06)") is not
# taken for a sub-port.
_SEG_RE = re.compile(r"[^();|\n]+\s\(([^()]+)\)")


def sub_port_segment(note: Optional[str]) -> str:
    """The whole tag, e.g. "Finansia (1000002)", or "". Only the FIRST segment
    counts — composeNote always writes the tag first."""
    first = next((p.strip() for p in re.split(r" \| |\n", note or "") if p.strip()), "")
    return first if _SEG_RE.fullmatch(first) and not first.startswith("VAT:") else ""


def sub_port_of(note: Optional[str]) -> str:
    """The sub-port id, e.g. "1000002", or "" when the row has none."""
    m = _SEG_RE.fullmatch(sub_port_segment(note))
    return m.group(1) if m else ""


def is_own_tag(conn, account_id: str, tag: str) -> bool:
    """`tag` is "<this account's name or id> (<number>)", as the forms write it."""
    row = conn.execute("SELECT name FROM portfolio_accounts WHERE id = ?", (account_id,)).fetchone()
    return (sub_port_segment(tag) == tag != "" and row is not None
            and tag.rsplit(" (", 1)[0].casefold() in (account_id.casefold(), str(row[0]).casefold()))


def account_tags(conn, account_id: str) -> list[str]:
    """The sub-port tags of one account, sorted: ["Finansia (1000001)", …] — those its
    trades carry, and those of its deposits (a sub-account that holds only cash). A
    cash note is free text more often, so there the name must be the account's."""
    def tags(table: str) -> set[str]:
        return {tag for r in conn.execute(
            f"SELECT DISTINCT note FROM {table} WHERE account_id = ? AND note LIKE '%(%)%'", (account_id,))
            if (tag := sub_port_segment(r[0]))}
    return sorted(tags("trades") | {t for t in tags("cash_ledger") if is_own_tag(conn, account_id, t)})


def account_sub_ports(conn, account_id: str) -> list[str]:
    """Their ids, sorted."""
    return sorted({sub_port_of(tag) for tag in account_tags(conn, account_id)})


# A cash EDIT of an account with sub-accounts says what each of them held and how
# far that is from its own entries, in THB (sub_cash.py):
# "[1000001=0.00~12.50; 1000002=6165.22~-300.00] free text" at the head of the
# row's note. In the note, not a column: a peer on older code drops a column.
_NUM = r"-?\d+\.\d\d"
_ONE = rf"[^\[\]]+={_NUM}~{_NUM}"
_CASH_RE = re.compile(rf"\[({_ONE}(?:; {_ONE})*)\]\s*")


def cash_note(balances: dict[str, float], offsets: dict[str, float], note: str = "") -> str:
    """The note with the balance and offset of each sub-port in front of it."""
    head = "; ".join(f"{sub}={amount:.2f}~{offsets[sub]:.2f}" for sub, amount in sorted(balances.items()))
    return f"[{head}] {note}".strip()


def split_cash_note(note: Optional[str]) -> tuple[Optional[dict[str, tuple[float, float]]], str]:
    """({sub-port: (balance, offset)}, the free text) — None when the note has no split."""
    m = _CASH_RE.match(note or "")
    if not m:
        return None, note or ""
    out = {}
    for part in m.group(1).split("; "):
        sub, figures = part.rsplit("=", 1)
        balance, offset = figures.split("~")
        out[sub] = (float(balance), float(offset))
    return out, (note or "")[m.end():]


# What the gap of a close was made of (closing_history.py), at the end of the same note:
# "set from the broker: statement\nGap:\n+4000.00 dividend not in it\n-250.25 fee"
_GAP_RE = re.compile(r"(?:^|\n)Gap:((?:\n[+-]\d+\.\d\d [^\n]+)+)\s*$")


def gap_note(text: str, items: list[tuple[str, str]]) -> str:
    """`text` with (label, amount) lines after it; the amount is a decimal string."""
    lines = "".join(f"\n{float(amount):+.2f} {label}" for label, amount in items)
    return f"{text}\nGap:{lines}".strip() if items else text


def split_gap_note(note: str) -> tuple[str, list[tuple[str, str]]]:
    """(the text without them, [(label, amount)])."""
    m = _GAP_RE.search(note)
    if not m:
        return note, []
    rows = [line.split(" ", 1) for line in m.group(1).strip().split("\n")]
    return note[:m.start()], [(label, amount.lstrip("+")) for amount, label in rows]


def split_accounts(conn) -> set[str]:
    """Accounts whose trades carry two or more sub-ports — only those pool
    average cost per sub-port. One tag on an account ("Dime (TH DIME)" on a
    single row) is a label, not a second position: splitting on it would move
    that row out of its symbol's pool."""
    seen: dict[str, set[str]] = {}
    for r in conn.execute("SELECT account_id, note FROM trades WHERE note LIKE '%(%)%'"):
        sp = sub_port_of(r[1])
        if sp:
            seen.setdefault(r[0], set()).add(sp)
    return {a for a, subs in seen.items() if len(subs) >= 2}


def pool_of(conn, account_id: str, note: Optional[str],
            split: Optional[set[str]] = None) -> str:
    """The AVCO pool a row belongs to within its (account, symbol)."""
    split = split_accounts(conn) if split is None else split
    return sub_port_of(note) if account_id in split else ""
