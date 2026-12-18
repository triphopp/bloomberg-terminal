"""Symbol search in memory: what a typed text names, best first, without Yahoo.

The search box used to ask Yahoo for every new text (~700 ms) and show Yahoo's
own order, which never lists PTT for "pt" — a Thai listing scores near the
floor there, and only an exactly typed ticker is lifted. The listing
(`symbol_listing.py`: Thai, US and Japanese shares and ETFs, plus the indices,
FX, crypto and futures this app uses) is searched here instead, and Yahoo fills
in behind (`routers/stock.py`).

Engine: Rust `bt_native.symsearch` (sorted arrays + binary search), or the twin
`_TwinIndex` below — same rows in the same order (tests/test_symbol_search.py).
Text is normalised here, once, for both.

Order: the ticker typed whole first (the Thai listing wins a clash — house rule
2026-09-30), then tickers that start with it, then names; inside each by company
size, with a Thai NVDR / depositary receipt last. Size, not the shortest ticker:
on 37 typed texts with a known target the shortest-first order put 18 targets in
the first five, size 34, Yahoo 28 (2026-12-16; the texts are in the test).
"""
from __future__ import annotations

import re
import threading
import unicodedata
from bisect import bisect_left
from typing import Any, Iterable, Optional

import symbol_names
from native_ext import load_logged

SYMSEARCH_KERNEL_VERSION = 1
_native, NATIVE_STATUS = load_logged("symsearch", SYMSEARCH_KERNEL_VERSION)

EXACT, TICKER, NAME, TYPO, TYPO_START = range(5)
TYPO_MIN_LEN = 4

# Market codes of the index; 0 = everything that is no share of these markets.
MARKETS = {"US": 1, "TH": 2, "JP": 3}

# Rough rates to USD. They only place companies of different markets beside each
# other in a list, so a stale one is harmless; never show a value made with them.
_TO_USD = {"USD": 1.0, "THB": 1 / 33, "JPY": 1 / 150, "EUR": 1.1, "GBP": 1.3, "CAD": 0.72,
           "AUD": 0.65, "HKD": 1 / 7.8, "CNY": 1 / 7.2, "SGD": 0.75, "CHF": 1.15}

_OTC = {"PNK", "OQB", "OQX", "OEM", "OID"}
_THAI_RECEIPT = re.compile(r"[A-Z]\d{2}$")     # NVDA80, AAPL01: depositary receipts
_WORD = re.compile(r"[^\W_]+")


# ── text ──────────────────────────────────────────────────────────────────────

def fold(text: str) -> str:
    """Upper case without accents: "Hermès" → "HERMES"."""
    flat = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in flat if not unicodedata.combining(c)).upper()


def words_of(text: str) -> list[str]:
    return _WORD.findall(fold(text))


def key_of(symbol: str) -> str:
    """Ticker without caret and exchange suffix: PTT.BK → PTT, ^GSPC → GSPC."""
    sym = symbol.upper().lstrip("^")
    return sym.rsplit(".", 1)[0] if "." in sym else sym


def normalise_query(q: str) -> str:
    return " ".join(fold(q).split()).lstrip("^")


def is_secondary(symbol: str, market: str) -> bool:
    """A Thai NVDR, foreign board or depositary receipt of something listed elsewhere."""
    if market != "TH":
        return False
    key = key_of(symbol)
    return key.endswith(("-R", "-F")) or bool(_THAI_RECEIPT.search(key))


def size_usd(row: dict) -> float:
    """Where a row stands among the others. A fund's assets are not a company's
    size (Schwab's ETFs would bury SCB under "sc"), and an OTC line repeats a
    company whose own listing should come first but may be its only one here
    (Hermès): both count a tenth."""
    size = float(row.get("cap") or 0) * _TO_USD.get(row.get("currency") or "USD", 0.0)
    return size / 10 if row.get("type") == "ETF" or row.get("exchange") in _OTC else size


# ── engine ────────────────────────────────────────────────────────────────────

def _one_edit(a: bytes, b: bytes) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    i, n = 0, min(len(a), len(b))
    while i < n and a[i] == b[i]:
        i += 1
    x, y = a[i:], b[i:]
    if not x or not y:
        return True
    return (x[1:] == y[1:] or x[1:] == y or x == y[1:]
            or (len(x) > 1 and len(y) > 1 and x[0] == y[1] and x[1] == y[0] and x[2:] == y[2:]))


def _typo_class(q: bytes, w: bytes) -> Optional[int]:
    if _one_edit(q, w):
        return TYPO
    n = len(q)
    if any(k < len(w) and _one_edit(q, w[:k]) for k in (n - 1, n, n + 1)):
        return TYPO_START
    return None


class _TwinIndex:
    """`bt_native.symsearch.SymbolIndex` in Python: same arguments, same answers."""

    def __init__(self, keys, symbols, names, caps, low, home, market):
        n = len(keys)
        if any(len(c) != n for c in (symbols, names, caps, low, home, market)):
            raise ValueError("every column must have the same length")
        self._low, self._home, self._market = list(low), list(home), list(market)
        self._symbols = [s.encode() for s in symbols]
        kb = [k.encode() for k in keys]
        self._key_row = sorted(range(n), key=lambda r: (kb[r], self._symbols[r]))
        self._keys = [kb[r] for r in self._key_row]
        size = [c if 0 < c < float("inf") else 0.0 for c in caps]
        self._rank = [0] * n
        for place, r in enumerate(sorted(range(n), key=lambda r: (-size[r], len(kb[r]), kb[r], self._symbols[r]))):
            self._rank[r] = place
        uses: dict[bytes, list[int]] = {}
        for r, name in enumerate(names):
            for w in {w for w in name.split(" ") if w}:
                uses.setdefault(w.encode(), []).append(r)
        self._words = sorted(uses)
        self._rows = [uses[w] for w in self._words]

    def __len__(self) -> int:
        return len(self._key_row)

    @staticmethod
    def _range(items: list[bytes], q: bytes) -> tuple[int, int]:
        lo = bisect_left(items, q)
        return lo, bisect_left(items, q + b"\xff", lo)    # 0xFF is in no UTF-8 text

    def _by_name(self, words: Iterable[str]) -> set[int]:
        hit: Optional[set[int]] = None
        for w in words:
            lo, hi = self._range(self._words, w.encode())
            rows = {r for rs in self._rows[lo:hi] for r in rs}
            hit = rows if hit is None else hit & rows
            if not hit:
                return set()
        return hit or set()

    def _order(self, row: int, cls: int) -> tuple:
        if cls == EXACT:
            return (0, not self._home[row], self._low[row], 0, self._rank[row])
        return (1 + self._low[row], False, False, cls, self._rank[row])

    def search(self, q: str, words: list[str], limit: int, market: Optional[int] = None) -> list[tuple[int, int]]:
        if not q or limit <= 0:
            return []
        best: dict[int, int] = {}

        def add(row: int, cls: int) -> None:
            if (market is None or self._market[row] == market) and cls < best.get(row, 99):
                best[row] = cls

        qb = q.encode()
        if "." in q:
            key = q.rsplit(".", 1)[0].encode()
            lo, hi = self._range(self._keys, key)
            for i in range(lo, hi):
                row = self._key_row[i]
                if self._keys[i] == key and self._symbols[row].startswith(qb):
                    add(row, EXACT if self._symbols[row] == qb else TICKER)
        else:
            lo, hi = self._range(self._keys, qb)
            for i in range(lo, hi):
                add(self._key_row[i], EXACT if self._keys[i] == qb else TICKER)

        if sum(c == EXACT or not self._low[r] for r, c in best.items()) < limit:
            for r in self._by_name(words):
                add(r, NAME)
        if not best and len(words) == 1 and len(words[0].encode()) >= TYPO_MIN_LEN:
            w = words[0].encode()
            for i, k in enumerate(self._keys):
                cls = _typo_class(w, k)
                if cls is not None:
                    add(self._key_row[i], cls)
            for i, k in enumerate(self._words):
                cls = _typo_class(w, k)
                if cls is not None:
                    for r in self._rows[i]:
                        add(r, cls)
        return sorted(best.items(), key=lambda rc: self._order(*rc))[:limit]


# ── the index in use ──────────────────────────────────────────────────────────

class Listing:
    """Rows as `symbol_listing` keeps them + the engine over them. Row = dict
    with symbol, name, market, exchange, exch_disp, type, currency, cap, and for
    a few `aliases`: other tickers people type for it (OIL → CL=F), each an entry
    of its own in the index that leads to the same row."""

    def __init__(self, rows: list[dict], engine: Optional[type] = None):
        seen: set[str] = set()
        self.rows = [r for r in rows if r["symbol"] not in seen and not seen.add(r["symbol"])]
        self._entries = [(i, None) for i in range(len(self.rows))]
        self._entries += [(i, a) for i, r in enumerate(self.rows) for a in r.get("aliases") or ()]
        cols = columns(self.rows, self._entries)
        cls = engine or (_native.SymbolIndex if _native is not None else _TwinIndex)
        self.index = cls(*cols)
        self.symbols = seen
        self.by_market = {m: sum(r["market"] == m for r in self.rows) for m in MARKETS}

    def search(self, q: str, limit: int = 10, market: str = "") -> list[tuple[dict, int]]:
        text = normalise_query(q)
        if not text:
            return []
        # A row can be found by its ticker and by an alias: ask for a few more, keep the best.
        hits = self.index.search(text, words_of(text), limit + 8, MARKETS.get(market))
        out: dict[int, int] = {}
        for entry, cls in hits:
            out.setdefault(self._entries[entry][0], cls)
        return [(self.rows[i], cls) for i, cls in out.items()][:limit]


def columns(rows: list[dict], entries: Optional[list[tuple[int, Optional[str]]]] = None) -> tuple:
    """The engine's arguments: one entry per (row, alias or None)."""
    if entries is None:
        entries = [(i, None) for i in range(len(rows))]
    of = [(rows[i], alias) for i, alias in entries]
    return (
        [alias or key_of(r["symbol"]) for r, alias in of],
        [r["symbol"].upper().lstrip("^") for r, _ in of],
        ["" if alias else " ".join(words_of(r["name"])) for r, alias in of],
        [size_usd(r) for r, _ in of],
        [is_secondary(r["symbol"], r["market"]) for r, _ in of],
        [r["market"] == "TH" for r, _ in of],
        bytes(MARKETS.get(r["market"], 0) for r, _ in of),
    )


_lock = threading.Lock()
_current: Optional[Listing] = None


def install(rows: list[dict]) -> Listing:
    """Build the index over `rows` and put it in use."""
    global _current
    listing = Listing(rows)
    with _lock:
        _current = listing
    return listing


def clear() -> None:
    global _current
    with _lock:
        _current = None


def current() -> Optional[Listing]:
    return _current


def market_of(symbol: str) -> str:
    """US / TH / JP of a Yahoo symbol, "" for anything else."""
    sym = symbol.upper()
    if sym.endswith(".BK") and not sym.startswith("^"):
        return "TH"
    if sym.endswith(".T"):
        return "JP"
    return "US" if re.fullmatch(r"[A-Z]{1,5}(-[A-Z]{1,3})?", sym) else ""


def search(q: str, limit: int = 8, market: str = "") -> tuple[list[dict], bool]:
    """(rows in the shape of /api/stock/search, whether they are only typo guesses)."""
    listing = _current
    if listing is None:
        return [], False
    hits = listing.search(q, limit, market)
    out = []
    for row, _cls in hits:
        sym, name = row["symbol"], row["name"]
        out.append({
            "symbol": sym, "shortname": name, "longname": name,
            "exchDisp": row.get("exch_disp") or "", "typeDisp": row.get("type") or "",
            "display_symbol": symbol_names.display_symbol(sym),
            "display_name": symbol_names.display_name(sym, name),
        })
    return out, bool(hits) and hits[0][1] >= TYPO


def thai_listing(ticker: str) -> Optional[str]:
    """CPALL → CPALL.BK when the listing has it. None is no proof there is none:
    Yahoo's screener leaves out a few Thai shares (FE, TR — 2026-12-17), so the
    caller asks Yahoo before taking FE for FirstEnergy."""
    listing = _current
    sym = f"{ticker.upper()}.BK"
    return sym if listing is not None and sym in listing.symbols else None


def status() -> dict[str, Any]:
    listing = _current
    return {"engine": "rust" if _native is not None else "python", "engine_status": NATIVE_STATUS,
            "loaded": listing is not None, "rows": len(listing.rows) if listing else 0,
            "by_market": listing.by_market if listing else {}}
