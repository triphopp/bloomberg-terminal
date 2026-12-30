"""
Quote-cache behaviour behind DAY P&L and the pre-market column.

Two bugs motivated these:

  * DAY P&L kept showing yesterday's move after midnight. The stale-while-
    revalidate layer never expired, so the first request of a new day was
    answered with yesterday's (price, prev_close) pair — whose difference is,
    by construction, yesterday's day move.

  * The pre-market column dropped symbols at random. A failed `.info` call
    returned {} and that {} was written into a 30s TTL cache, so one transient
    error blanked the row on every poll for the next 30 seconds.
"""

import position_quotes
import session_quotes


def _clear_caches():
    position_quotes._stale_quotes.clear()
    session_quotes._last_good.clear()
    position_quotes._price_cache.clear()
    position_quotes._prev_cache.clear()


# ── Stale-while-revalidate must not cross a day boundary ────────────────────

def test_stale_quote_from_today_is_served():
    _clear_caches()
    position_quotes._store_quote("AAPL", 190.0, 188.0)
    # Subset check, not equality: the cache also carries timezone/exchange
    # (added for session-freshness detection) that this test doesn't concern.
    fresh = position_quotes._get_fresh_stale("AAPL")
    assert fresh["price"] == 190.0
    assert fresh["prev_close"] == 188.0


def test_stale_quote_from_yesterday_is_dropped():
    """The regression: a yesterday-stamped pair must not be served."""
    _clear_caches()
    position_quotes._stale_quotes["AAPL"] = {"price": 190.0, "prev_close": 188.0, "day": "2020-01-01"}
    assert position_quotes._get_fresh_stale("AAPL") is None
    # and it is evicted, so it cannot be handed out later either
    assert "AAPL" not in position_quotes._stale_quotes


def test_batch_fetch_treats_yesterday_stale_as_cold(monkeypatch):
    """A stale-but-yesterday symbol must trigger a real fetch, not be served."""
    _clear_caches()
    position_quotes._stale_quotes["MSFT"] = {"price": 100.0, "prev_close": 99.0, "day": "2020-01-01"}

    fetched: list[list[str]] = []

    def fake_fetch_now(syms):
        fetched.append(list(syms))
        return {s: {"price": 420.0, "prev_close": 410.0} for s in syms}

    monkeypatch.setattr(position_quotes, "_fetch_symbols_now", fake_fetch_now)
    out = position_quotes.batch_fetch_prices(["MSFT"])

    assert fetched == [["MSFT"]], "yesterday's stale value should force a blocking fetch"
    assert out["MSFT"] == {"price": 420.0, "prev_close": 410.0}


def test_day_pnl_would_be_todays_move_not_yesterdays(monkeypatch):
    """End-to-end arithmetic: the served pair must produce today's move."""
    _clear_caches()
    # Yesterday: closed at 188 after opening from 180 → yesterday's move = +8
    position_quotes._stale_quotes["AAPL"] = {"price": 188.0, "prev_close": 180.0, "day": "2020-01-01"}

    monkeypatch.setattr(
        position_quotes, "_fetch_symbols_now",
        lambda syms: {s: {"price": 191.0, "prev_close": 188.0} for s in syms},
    )
    q = position_quotes.batch_fetch_prices(["AAPL"])["AAPL"]
    day_move = q["price"] - q["prev_close"]

    assert day_move == 3.0, "should be today's move (191-188), not yesterday's (188-180)"


# ── Per-symbol fallback must fill a missing prev_close ──────────────────────

def test_fallback_runs_when_only_prev_close_is_missing(monkeypatch):
    """Price present but prev_close absent still means no DAY P&L — so refetch."""
    _clear_caches()

    class _Snap:
        last_price = 50.0
        previous_close = None

    class _Batch:
        quotes = {"XYZ": _Snap()}

    monkeypatch.setattr(session_quotes.market_data, "download_quotes", lambda syms: _Batch())
    monkeypatch.setattr(position_quotes, "_fetch_one_quote", lambda s: {"price": None, "prev_close": 48.0})

    out = position_quotes._fetch_symbols_now(["XYZ"])
    # Merged, not replaced: batch supplied the price, the fallback the prev_close.
    # Subset check — the result also carries timezone/exchange now.
    assert out["XYZ"]["price"] == 50.0
    assert out["XYZ"]["prev_close"] == 48.0


# ── Session quotes: a failed fetch must not blank a known symbol ────────────

def test_session_quote_falls_back_to_last_good_on_exception(monkeypatch):
    _clear_caches()
    good = {
        "market_state": "PRE", "regular_price": 100.0,
        "pre_price": 101.0, "pre_change": 1.0, "pre_change_pct": 1.0,
        "post_price": None, "post_change": None, "post_change_pct": None,
    }
    session_quotes._last_good["AAPL"] = {**good, "day": position_quotes.today_key()}

    def boom(_sym):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(session_quotes.market_data, "get_info", boom)
    assert session_quotes._fetch("AAPL") == good


def test_session_quote_falls_back_when_info_is_a_husk(monkeypatch):
    """yfinance sometimes returns a dict with no marketState — not a real quote."""
    _clear_caches()
    good = {
        "market_state": "REGULAR", "regular_price": 100.0,
        "pre_price": None, "pre_change": None, "pre_change_pct": None,
        "post_price": None, "post_change": None, "post_change_pct": None,
    }
    session_quotes._last_good["AAPL"] = {**good, "day": position_quotes.today_key()}

    class _Info:
        raw = {"someUnrelatedField": 1}

    monkeypatch.setattr(session_quotes.market_data, "get_info", lambda s: _Info())
    assert session_quotes._fetch("AAPL") == good


def test_session_quote_returns_empty_when_never_seen(monkeypatch):
    """No last-good value → {} so the caller knows not to cache it."""
    _clear_caches()

    def boom(_sym):
        raise RuntimeError("nope")

    monkeypatch.setattr(session_quotes.market_data, "get_info", boom)
    assert session_quotes._fetch("NEVERSEEN") == {}


def _book(monkeypatch, symbols, underlyings=()):
    from contextlib import contextmanager

    class _Conn:
        def execute(self, *_a):
            return self

        def fetchall(self):
            return [{"symbol": s, "resolved_symbol": s, "market": "US", "account_id": "a"}
                    for s in symbols]

    @contextmanager
    def fake_db(*_a, **_k):
        yield _Conn()

    monkeypatch.setattr(session_quotes, "get_db", fake_db)
    monkeypatch.setattr(session_quotes, "trade_yf_symbol", lambda pos: pos["symbol"])
    monkeypatch.setattr(session_quotes.overnight_quotes, "quotes", lambda _syms: {})
    monkeypatch.setattr(session_quotes.portfolio_options, "open_underlyings", lambda _acc=None: list(underlyings))


def test_premarket_reads_the_whole_book_in_one_request(monkeypatch):
    """One batched quote for every position; `.info` only for what it did not answer."""
    import time

    import market_snapshots as ms
    _clear_caches()
    now = int(time.time())
    batches, singles = [], []

    def fetch(chunk):
        batches.append(sorted(chunk))
        return [{"symbol": s, "regularMarketPrice": 100.0, "marketState": "PRE",
                 "exchangeTimezoneName": "America/New_York",
                 "preMarketPrice": 102.0, "preMarketChange": 2.0, "preMarketTime": now}
                for s in chunk if s != "ODD"]

    class _Info:
        raw = {"marketState": "CLOSED", "regularMarketPrice": 5.0}

    monkeypatch.setattr(ms, "_v7_fetch", fetch)
    monkeypatch.setattr(session_quotes.market_data, "get_info", lambda s: singles.append(s) or _Info())
    _book(monkeypatch, ["AAA", "BBB", "ODD"])
    quotes = session_quotes.of_book(account_id=None)["quotes"]
    assert batches == [["AAA", "BBB", "ODD"]] and singles == ["ODD"]
    assert quotes["AAA"]["pre_price"] == 102.0 and quotes["AAA"]["pre_change_pct"] == 2.0
    assert quotes["AAA"]["market_state"] == "PRE"
    assert quotes["ODD"]["regular_price"] == 5.0
    session_quotes.of_book(account_id=None)
    assert len(batches) == 1 and singles == ["ODD"]


def test_premarket_carries_the_stocks_behind_the_options(monkeypatch):
    """An underlying that is not held gets its session quote in the same request, in a
    map of its own: the Thai OR and the US OR are two stocks."""
    import time

    import api_schemas
    import market_snapshots as ms
    _clear_caches()
    now = int(time.time())
    batches = []

    def fetch(chunk):
        batches.append(sorted(chunk))
        return [{"symbol": s, "regularMarketPrice": 100.0, "marketState": "PRE",
                 "exchangeTimezoneName": "America/New_York",
                 "preMarketPrice": 101.0 if s == "OR" else 102.0,
                 "preMarketChange": 1.0 if s == "OR" else 2.0, "preMarketTime": now} for s in chunk]

    monkeypatch.setattr(ms, "_v7_fetch", fetch)
    _book(monkeypatch, ["OR"], underlyings=["OR", "ZZZ"])
    monkeypatch.setattr(session_quotes, "trade_yf_symbol", lambda pos: pos["symbol"] + ".BK")
    monkeypatch.setattr(session_quotes.overnight_quotes, "quotes",
                        lambda _s: {"ZZZ": {"overnightPrice": 103.0, "overnightChange": 3.0,
                                            "overnightChangePercent": 3.0}})
    body = session_quotes.of_book(account_id=None)
    api_schemas.PremarketOut.model_validate(body)
    assert batches == [["OR", "OR.BK", "ZZZ"]]
    assert list(body["quotes"]) == ["OR"] and body["quotes"]["OR"]["pre_price"] == 102.0
    assert body["underlyings"]["OR"]["pre_price"] == 101.0 and body["underlyings"]["OR"]["ovn_price"] is None
    assert body["underlyings"]["ZZZ"]["ovn_price"] == 103.0


def test_session_last_good_expires_next_day(monkeypatch):
    _clear_caches()
    session_quotes._last_good["AAPL"] = {"market_state": "PRE", "day": "2020-01-01"}
    assert session_quotes._last_good_get("AAPL") is None
