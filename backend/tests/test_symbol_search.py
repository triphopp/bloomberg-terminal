"""The in-memory symbol search (symbol_search.py, symbol_listing.py) and how
/api/stock/search puts it ahead of Yahoo.

The Rust kernel (`bt_native.symsearch`) and the Python twin must give the same
rows in the same order. Result quality is pinned on 37 typed texts whose target
was fixed before any ranking was tried (2026-12-16): fixtures/symbol_search_rows.json
holds the targets and the listings that compete with them, sizes rounded.
"""
import gzip
import json
import random
import string
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

import native_ext
import routers.stock as st
import symbol_listing as sl
import symbol_search as ss

try:
    import bt_native as _installed
except ImportError:
    _installed = None

needs_build = pytest.mark.skipif(_installed is None, reason="bt_native not installed")
ROWS = json.loads((Path(__file__).parent / "fixtures" / "symbol_search_rows.json").read_text(encoding="utf-8"))

WANTED = {
    # part of a Thai ticker
    "pt": "PTT.BK", "ptte": "PTTEP.BK", "cpal": "CPALL.BK", "ao": "AOT.BK", "kban": "KBANK.BK",
    "sc": "SCB.BK", "gul": "GULF.BK", "adv": "ADVANC.BK", "delt": "DELTA.BK", "bdm": "BDMS.BK",
    # part of a US ticker
    "nv": "NVDA", "aap": "AAPL", "ms": "MSFT", "tsl": "TSLA", "am": "AMD", "goo": "GOOGL",
    "met": "META", "amz": "AMZN", "pl": "PLTR", "snd": "SNDK",
    # a name
    "apple": "AAPL", "micros": "MSFT", "nvidia": "NVDA", "tesla": "TSLA", "toyota": "7203.T",
    "sony": "6758.T", "airports of": "AOT.BK", "kasikorn": "KBANK.BK", "bangkok dusit": "BDMS.BK",
    "eli lilly": "LLY",
    # the whole ticker
    "bh": "BH.BK", "scc": "SCC.BK", "f": "F", "7203": "7203.T",
    # one typo
    "nvdia": "NVDA", "mircosoft": "MSFT", "telsa": "TSLA",
}


def row(symbol, name="", market="US", cap=0, **more):
    return {"symbol": symbol, "name": name, "market": market, "exchange": "NMS", "exch_disp": "NasdaqGS",
            "type": "Equity", "currency": "USD", "cap": cap, **more}


def symbols(listing, q, limit=8, market=""):
    return [r["symbol"] for r, _ in listing.search(q, limit, market)]


@pytest.fixture(scope="module", params=["python", pytest.param("rust", marks=needs_build)])
def engine(request):
    if request.param == "python":
        return ss._TwinIndex
    assert ss._native is not None, ss.NATIVE_STATUS
    return ss._native.SymbolIndex


@pytest.fixture(autouse=True)
def no_listing():
    ss.clear()
    yield
    ss.clear()


# ── build ─────────────────────────────────────────────────────────────────────

@needs_build
def test_installed_build_is_current_and_in_use():
    assert _installed.SOURCE_HASH == native_ext.source_hash(), native_ext.REBUILD_HINT
    assert ss.NATIVE_STATUS == "rust"


@needs_build
def test_rust_equals_twin():
    rust, twin = ss.Listing(ROWS, ss._native.SymbolIndex), ss.Listing(ROWS, ss._TwinIndex)
    rng = random.Random(5)
    texts = list(WANTED) + ["", " ", ".", "ptt.bk", "ptt.", "brk-b", "^gspc", "é", "a b c", "ไทย", "s&p 500"]
    texts += [r["symbol"][:rng.randint(1, 7)] for r in ROWS]
    texts += [w[:rng.randint(1, 8)] for r in ROWS for w in r["name"].split()[:2]]
    texts += ["".join(rng.choices(string.ascii_lowercase, k=rng.randint(2, 7))) for _ in range(150)]
    for q in texts:
        for market in ("", "TH", "US", "JP"):
            for limit in (1, 8, 500):
                assert rust.search(q, limit, market) == twin.search(q, limit, market), (q, market, limit)


def test_columns_of_unequal_length_are_refused(engine):
    with pytest.raises(ValueError):
        engine(["A"], ["A"], ["A"], [1.0, 2.0], [False], [False], b"\x01")


def test_empty_listing(engine):
    assert ss.Listing([], engine).search("a") == []


# ── order ─────────────────────────────────────────────────────────────────────

def test_wanted_symbols_are_in_the_first_five(engine):
    listing = ss.Listing(ROWS, engine)
    missed = {q: symbols(listing, q) for q, want in WANTED.items() if want not in symbols(listing, q)[:5]}
    assert not missed


def test_thai_listing_wins_a_clash_and_size_orders_the_rest(engine):
    listing = ss.Listing([
        row("SCC", "Small ETF", cap=9e12), row("SCC.BK", "Siam Cement", "TH", 2e11, currency="THB"),
        row("SCCZ", "Tiny", cap=1e6), row("SCCAAA", "Large", cap=1e12), row("SCC-R.BK", "Siam Cement", "TH", 2e11),
    ], engine)
    assert symbols(listing, "scc") == ["SCC.BK", "SCC", "SCCAAA", "SCCZ", "SCC-R.BK"]


def test_receipts_come_after_a_name_match(engine):
    listing = ss.Listing([row("SONY80.BK", "Receipt", "TH", 9e12), row("6758.T", "Sony Group", "JP", 1e9)], engine)
    assert symbols(listing, "sony") == ["6758.T", "SONY80.BK"]


def test_fund_assets_and_otc_lines_count_a_tenth():
    assert ss.size_usd(row("X", cap=100)) == 100
    assert ss.size_usd(row("X", cap=100, type="ETF")) == 10
    assert ss.size_usd(row("X", cap=100, exchange="PNK")) == 10
    assert ss.size_usd(row("X", cap=100, currency="???")) == 0


def test_every_typed_word_must_start_a_word_of_the_name(engine):
    listing = ss.Listing([row("AAA", "Bangkok Dusit Medical"), row("BBB", "Bangkok Bank")], engine)
    assert symbols(listing, "bang dus") == ["AAA"]
    assert symbols(listing, "gkok") == []                  # inside a word is no match


def test_accents_caret_suffix_and_alias(engine):
    listing = ss.Listing([row("HESAY", "Hermès International"), row("^GSPC", "S&P 500", "", 1e9, aliases=["SPX"]),
                          row("PTT.BK", "PTT", "TH")], engine)
    assert symbols(listing, "hermes") == symbols(listing, "HERMÈS") == ["HESAY"]
    assert symbols(listing, "^gspc") == symbols(listing, "gspc") == symbols(listing, "spx") == ["^GSPC"]
    assert symbols(listing, "ptt.bk") == symbols(listing, "ptt.") == ["PTT.BK"]


def test_typos_only_when_nothing_else_matches_and_from_four_letters(engine):
    listing = ss.Listing([row("NVDA", "NVIDIA Corporation", cap=5), row("NVDIX", "Other", cap=1)], engine)
    assert symbols(listing, "nvidai") == ["NVDA"]          # two letters swapped
    assert symbols(listing, "nvdi") == ["NVDIX"]           # a real match: no guesses beside it
    assert symbols(listing, "nvx") == []


def test_market_filter(engine):
    listing = ss.Listing(ROWS, engine)
    for market in ("TH", "US", "JP"):
        found = listing.search("s", 8, market)
        assert found and all(r["market"] == market for r, _ in found)


# ── the listing ───────────────────────────────────────────────────────────────

class Screener:
    """Yahoo's screener, trap included: past `reach` it repeats the last page."""

    def __init__(self, symbols_, reach=10_000):
        self.symbols, self.reach, self.calls = sorted(symbols_), reach, 0

    def __call__(self, part, offset, ascending):
        self.calls += 1
        items = self.symbols if ascending else self.symbols[::-1]
        offset = min(offset, self.reach - sl.PAGE)
        return {"total": len(items), "quotes": [{"symbol": s, "longName": s} for s in items[offset:offset + sl.PAGE]]}


def test_a_long_part_is_read_from_both_ends():
    names = [f"S{i:05d}" for i in range(15_100)]
    rows, total = sl.fetch_part("US OTC", Screener(names), pause=0)
    assert total == 15_100 and {r["symbol"] for r in rows} == set(names)


def test_a_short_part_costs_one_pass():
    screener = Screener([f"S{i:04d}" for i in range(600)])
    rows, _ = sl.fetch_part("TH shares", screener, pause=0)
    assert len(rows) == 600 and screener.calls == 3 and rows[0]["market"] == "TH"


@pytest.fixture
def listing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "PATH", tmp_path / "listing.json.gz")
    monkeypatch.setattr(sl, "_state", {**sl._state, "parts": {}})
    sl._fails.clear()
    sl._retry_at.clear()
    yield
    sl._fails.clear()
    sl._retry_at.clear()


def answer(n, total=None, **special):
    """A screener with n symbols in every part; special: part name with _ → (n, total) or an error."""
    asked = []

    def screen(part, offset, ascending):
        asked.append(part)
        what = special.get(part.replace(" ", "_"), (n, total))
        if isinstance(what, Exception):
            raise what
        have, says = what
        items = [f"{part}{i:05d}".replace(" ", "") for i in range(have)]
        items = items if ascending else items[::-1]
        return {"total": says or have, "quotes": [{"symbol": x} for x in items[offset:offset + sl.PAGE]]}

    screen.asked = asked
    return screen


def test_a_failed_part_keeps_its_rows_and_only_it_is_asked_again(listing_file):
    sl.refresh(answer(10), pause=0)
    first = sl.load_file()["parts"]
    assert ss.current() is not None and sl.due_parts({"parts": first}) == []

    week = time.time() + sl.MAX_AGE_S + 1
    assert sl.due_parts({"parts": first}, week) == list(sl.PARTS)

    status = sl.refresh(answer(11, JP_shares=RuntimeError("https://secret")), pause=0)
    parts = sl.load_file()["parts"]
    assert parts["JP shares"] == first["JP shares"] and parts["US listed"]["got"] == 11
    assert status["last_error"] == "JP shares: RuntimeError" and "secret" not in status["message"]
    assert status["running"] is False

    # A week after the first read only JP is old; the others were read since.
    parts["JP shares"]["fetched_at"] = 1
    assert sl.due_parts({"parts": parts}) == []            # waiting its hour
    assert sl.due_parts({"parts": parts}, time.time() + sl.RETRY_S + 1) == ["JP shares"]


def test_the_wait_doubles_and_a_success_ends_it(listing_file):
    sl.refresh(answer(10), pause=0)
    waits = []
    for _ in range(7):
        sl.refresh(answer(10, TH_ETFs=RuntimeError()), pause=0)
        waits.append(round((sl._retry_at["TH ETFs"] - time.time()) / 3600))
    assert waits == [1, 2, 4, 8, 16, 24, 24]
    sl.refresh(answer(10), pause=0)
    assert sl._fails == {} and sl._retry_at == {} and sl.status()["last_error"] is None


def test_due_only_asks_for_the_due_part_alone(listing_file):
    sl.refresh(answer(10), pause=0)
    doc = sl.load_file()
    doc["parts"]["TH shares"]["fetched_at"] = 1
    sl.PATH.write_bytes(gzip.compress(json.dumps(doc).encode()))
    screen = answer(12)
    sl.refresh(screen, pause=0, due_only=True)
    assert set(screen.asked) == {"TH shares"}
    assert sl.load_file()["parts"]["TH shares"]["got"] == 12
    screen = answer(12)
    sl.refresh(screen, pause=0, due_only=True)
    assert screen.asked == []


def test_an_incomplete_answer_never_replaces_a_fuller_one(listing_file):
    sl.refresh(answer(100), pause=0)
    sl.refresh(answer(100, US_listed=(60, 100)), pause=0)
    assert sl.load_file()["parts"]["US listed"]["got"] == 100
    assert "US listed: 60 of 100 rows" in sl.status()["message"]


def test_an_incomplete_first_answer_is_used_and_asked_for_again(listing_file):
    sl.refresh(answer(100, US_listed=(60, 100)), pause=0)
    part = sl.load_file()["parts"]["US listed"]
    assert part["got"] == 60 and part["fetched_at"] == 0
    later = time.time() + sl.RETRY_S + 1
    assert sl.due_parts(sl.load_file(), later) == ["US listed"]
    sl.refresh(answer(100, US_listed=(80, 100)), pause=0)   # more than before: taken
    assert sl.load_file()["parts"]["US listed"]["got"] == 80


def test_a_market_that_shrinks_is_believed_the_third_time(listing_file):
    sl.refresh(answer(100), pause=0)
    got = []
    for _ in range(3):
        sl.refresh(answer(100, US_OTC=(50, 50)), pause=0)
        got.append(sl.load_file()["parts"]["US OTC"]["got"])
    assert got == [100, 100, 50] and sl.status()["last_error"] is None


def test_nothing_fetched_leaves_the_file_alone(listing_file):
    sl.refresh(answer(10), pause=0)
    before = sl.PATH.read_bytes()
    sl.refresh(answer(10, **{p.replace(" ", "_"): RuntimeError() for p in sl.PARTS}), pause=0)
    assert sl.PATH.read_bytes() == before


def test_refresh_now(listing_file, monkeypatch):
    assert st.stock_search_listing_refresh() == {"started": False, "why": "SYMBOL_LISTING=off"}
    monkeypatch.setenv("SYMBOL_LISTING", "auto")
    gate = threading.Event()
    monkeypatch.setattr(sl, "refresh", lambda: (gate.wait(5), sl._state.update(running=False, message="done")))
    assert st.stock_search_listing_refresh() == {"started": True}
    assert st.stock_search_listing()["running"] is True
    assert st.stock_search_listing_refresh() == {"started": False, "why": "already running"}
    gate.set()
    for _ in range(100):
        if not sl._state["running"]:
            break
        time.sleep(0.02)
    assert st.stock_search_listing()["message"] == "done"


def test_the_message_can_be_cut_out_of_the_json_by_the_launcher(listing_file):
    """launcher.c takes the text between the quotes: ASCII, no quote, no backslash."""
    sl.refresh(answer(10, TH_shares=RuntimeError('a "b" \\')), pause=0)
    message = sl.status()["message"]
    assert message.isascii() and not set(message) & set('"\\')


def test_built_in_instruments_are_found_by_what_people_type():
    listing = ss.Listing(sl.built_in_rows())
    for q, want in {"gold": "GC=F", "oil": "CL=F", "btc": "BTC-USD", "bitcoin": "BTC-USD", "usdthb": "THB=X",
                    "vix": "^VIX", "spx": "^GSPC", "dxy": "DX-Y.NYB", "set": "^SET.BK"}.items():
        assert symbols(listing, q)[0] == want, q


# ── /api/stock/search ─────────────────────────────────────────────────────────

@pytest.fixture
def yahoo(monkeypatch):
    for c in (st._search_cache, st._search_last_good, st._search_down, st._probe_cache):
        c.clear()
    calls = []

    class Hit:
        def __init__(self, symbol):
            self.symbol, self.short_name, self.long_name = symbol, symbol, symbol
            self.exchange, self.quote_type = "X", "EQUITY"

    def search(q, max_results=10):
        calls.append(q)
        return [] if q.endswith(".BK") else [Hit("NVDA"), Hit("YAHOOONLY"), Hit("YAHOO.T")]

    monkeypatch.setattr(st.market_data, "search", search)
    import polymarket_perps
    monkeypatch.setattr(polymarket_perps, "search", lambda q, cached_only=False: [])
    return calls


def found(*args, **kw):
    return [r["symbol"] for r in st.stock_search(*args, **kw)]


def test_fast_answer_asks_yahoo_nothing_and_the_full_one_only_grows(yahoo):
    ss.install(ROWS)
    fast = found("nv", fast=True)
    assert "NVDA" in fast and yahoo == []
    full = found("nv")
    assert yahoo and full[:len(fast)] == fast
    assert full[len(fast):] == ["YAHOOONLY", "YAHOO.T"]    # NVDA is not repeated
    assert found("nv", fast=True) == full                  # Yahoo's rows are cached now


def test_yahoo_leads_when_the_listing_only_guessed(yahoo):
    ss.install(ROWS)
    assert found("nvdia", fast=True)[0] == "NVDA"          # our guess, until Yahoo answers
    assert found("nvdia")[:3] == ["NVDA", "YAHOOONLY", "YAHOO.T"]
    assert len(set(found("nvdia"))) == len(found("nvdia"))


def test_without_a_listing_the_search_is_yahoo_as_before(yahoo):
    assert found("nv", fast=True) == []
    assert found("nv") == ["NVDA", "YAHOOONLY", "YAHOO.T"]


def test_market_filter_covers_yahoo_rows_too(yahoo):
    ss.install(ROWS)
    rows = found("zzyy", market="jp")
    assert rows == ["YAHOO.T"]
    with pytest.raises(HTTPException) as err:
        st.stock_search("nv", market="XX")
    assert err.value.status_code == 422


def test_resolve_takes_thai_shares_from_the_listing_and_asks_yahoo_for_the_rest(yahoo, monkeypatch):
    ss.install(ROWS)
    assert [st.resolve_symbol(s) for s in ("scc", "ptt")] == ["SCC.BK", "PTT.BK"]
    assert yahoo == []
    assert st.resolve_symbol("NVDA") == "NVDA" and yahoo
    # A US ticker in the listing must not hide a Thai share the screener leaves out.
    monkeypatch.setattr(st, "_yahoo_rows", lambda key: [{"symbol": "F"}, {"symbol": "F.BK"}])
    assert "F" in ss.current().symbols and st.resolve_symbol("F") == "F.BK"
