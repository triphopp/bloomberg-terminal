"""What a US listed option IS, told from its root symbol: how it may be exercised, and
the name Yahoo lists its underlying under.

The exercise style is a term of the contract, so it is stored with it
(`option_contracts.exercise_style`, 2026-12-23) and a held lot is priced by what is
stored; `exercise_style` is what a new row is given and what a chain page asks. Before,
every place tested for a leading `^` — an SPX lot booked from a slip carries the root
`SPX`, without one, and was taken for an American option.

A lookup table, so Python.
"""
from __future__ import annotations

import re

AMERICAN, EUROPEAN = "american", "european"

#: Cash-settled index options, root → the index on Yahoo. PM-settled series have a root of
#: their own (SPXW, NDXP, RUTW, VIXW) and sit in the index's one chain.
INDEX_ROOTS = {
    "SPX": "^SPX", "SPXW": "^SPX", "XSP": "^XSP",
    "NDX": "^NDX", "NDXP": "^NDX", "XND": "^XND",
    "RUT": "^RUT", "RUTW": "^RUT", "MRUT": "^MRUT",
    "VIX": "^VIX", "VIXW": "^VIX", "DJX": "^DJX",
    "OEX": "^OEX", "XEO": "^XEO",
}
#: The one US index option that can be exercised early; XEO is its European twin.
AMERICAN_INDEX = frozenset({"OEX"})


def exercise_style(underlying: str) -> str:
    """'european' for an index option, by root (SPXW) or by Yahoo's name (^SPX); else 'american'."""
    s = str(underlying or "").strip().upper()
    root = s.lstrip("^")
    index = s.startswith("^") or root in INDEX_ROOTS
    return EUROPEAN if index and root not in AMERICAN_INDEX else AMERICAN


def yahoo_symbol(underlying: str) -> str:
    """The symbol Yahoo has the price and the chain under."""
    s = str(underlying or "").strip().upper()
    return INDEX_ROOTS.get(s, s)


def in_series(underlying: str, contract_symbol: object) -> bool:
    """Does a row of Yahoo's chain belong to this root? SPX (morning-settled) and SPXW
    (afternoon) share a chain and an expiry date. Anything but an index root: always."""
    s = str(underlying or "").strip().upper()
    got = re.match(r"([A-Z]+)\d{6}[CP]", str(contract_symbol or ""))
    return s not in INDEX_ROOTS or got is None or got.group(1) == s
