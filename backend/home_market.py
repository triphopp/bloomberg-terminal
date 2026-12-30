"""Which market a holding moves with, and the one symbol that stands for it. Monte Carlo
(book_monte_carlo.py) lends a new listing its market's days; the stop simulator
(book_stop_sim.py) takes each holding's beta against it.

Python: a table of symbols; moved from routers/risk.py (2026-12-30).
"""
from __future__ import annotations

# Gold and crypto are their own market. Yahoo serves ^SET.BK as a single bar (2026-09-29),
# so the SET factor is the SET50 ETF TDEX.BK (THB, Thai calendar); THD (iShares Thailand,
# USD, US calendar) is the fallback when TDEX has no history.
FACTORS = {"US": "^GSPC", "TH": "TDEX.BK", "CRYPTO": "BTC-USD", "GOLD": "GC=F"}
TH_FALLBACK = "THD"
_LABEL = {"^GSPC": "S&P 500", "TDEX.BK": "SET50 (TDEX)", "THD": "Thailand (THD)",
          "BTC-USD": "BTC", "GC=F": "GOLD"}


def factor_for(yf_symbol: str) -> str:
    s = (yf_symbol or "").upper()
    if s.endswith(".BK"):
        return FACTORS["TH"]
    if s.endswith(("-USD", "-THB", "-USDT")):
        return FACTORS["CRYPTO"]
    if s in ("GC=F", "SI=F", "GLD", "IAU"):
        return FACTORS["GOLD"]
    return FACTORS["US"]


def label(factor: str) -> str:
    return _LABEL.get(factor, factor)
