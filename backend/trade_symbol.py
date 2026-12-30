"""The provider's symbol of a trade row: what is asked of Yahoo for its price.

The one place it is worked out; a router or a job imports it from here, never
from another router. Python: text rules over a row, nothing to calculate.
"""
from __future__ import annotations

from typing import Optional


def yf_symbol(symbol: str, account_id: str) -> Optional[str]:
    """Convert trade symbol to yfinance-compatible format."""
    if not symbol:
        return None
    sym = symbol.strip().upper()
    # Options never resolve to an equity quote — they are valued from the
    # option chain in portfolio_options.py, not from this symbol path.
    if sym.startswith(("PUT_", "CALL_")):
        return None
    if account_id == "finansia":
        return f"{sym}.BK"
    if account_id == "innovestx":
        # Already yf-compatible: BTC-USD, BTC-THB, SOL-USD etc.
        if "-" in sym:
            return sym
        # BTCTHB → BTC-THB, SOLTHB → SOL-THB
        if sym.endswith("THB") and len(sym) > 3:
            base = sym[:-3]
            return f"{base}-THB"
        return None
    return sym  # Dime: US symbols as-is


def trade_yf_symbol(row: dict) -> Optional[str]:
    """Provider symbol for a trade row.

    Prefer the resolved_symbol persisted at entry time (symbol resolver,
    plans/port-redesign.md); fall back to the legacy account-id heuristic
    for rows created before the resolver existed (F06 transition path).
    """
    rs = row.get("resolved_symbol")
    if rs:
        return str(rs).strip().upper()
    return yf_symbol(row.get("symbol") or "", row.get("account_id") or "")
