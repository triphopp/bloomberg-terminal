"""The saved open book (book_last.py) and what makes a cold /open-positions quick."""
import threading

import pytest

import portfolio_options
import position_quotes
from routers import positions
from tests.test_fund_isolation import _call, book  # noqa: F401 (fixture)


@pytest.fixture()
def port(book, monkeypatch):  # noqa: F811
    prices = {"value": 40.0}
    monkeypatch.setattr(position_quotes, "batch_fetch_prices", lambda syms: {
        s: {"price": prices["value"], "prev_close": 39.0, "timezone": None, "exchange": None} for s in syms})
    return book, prices


def _live(book):
    return _call(positions.get_open_positions, base_currency="THB")


def _last(book):
    return _call(positions.get_open_positions_last, base_currency="THB")


def test_nothing_saved_answers_null(port):
    book, _ = port
    assert _last(book) == {"as_of": None, "payload": None}


def test_the_saved_book_is_the_live_one_without_its_day_figures(port):
    book, _ = port
    live = _live(book)
    last = _last(book)
    assert last["as_of"].endswith("+00:00")
    day = {"day_pnl", "day_pnl_thb", "day_pnl_base", "day_pct", "day_session_date", "day_stale", "prev_close"}
    assert live["positions"] and any(p["day_pnl"] is not None for p in live["positions"])
    for a, b in zip(live["positions"], last["payload"]["positions"], strict=True):
        assert {k: v for k, v in a.items() if k not in day} == {k: v for k, v in b.items() if k not in day}
        assert b["day_stale"] is True and all(b[k] is None for k in day - {"day_stale"})
    for part in ("book", "options", "thb_per_usd"):
        assert last["payload"][part] == live[part]


@pytest.mark.parametrize("sql", [
    "UPDATE trades SET volume = volume + 1",             # an edit in place, no new row
    "UPDATE cash_ledger SET investment = COALESCE(investment, 0) + 5",
    "DELETE FROM trades WHERE id = (SELECT MIN(id) FROM trades WHERE win_loss = 'P')",
])
def test_a_changed_book_is_never_served(port, sql):
    book, _ = port
    _live(book)
    import db
    with db.get_db() as conn:
        assert conn.execute(sql).rowcount
    assert _last(book)["payload"] is None


def test_a_reading_with_a_missing_price_does_not_replace_a_full_one(port):
    book, prices = port
    _live(book)
    prices["value"] = None
    _live(book)
    assert all(p["current_price"] == 40.0 for p in _last(book)["payload"]["positions"])


def test_an_older_shape_is_ignored(port):
    book, _ = port
    _live(book)
    import book_last
    for entry in book_last._store._data.values():
        entry["payload"]["book"].pop("nav")
    assert _last(book)["payload"] is None


def test_the_session_comes_from_the_batched_quote(monkeypatch):
    import market_session
    import market_snapshots
    market_session._probe_cache.clear()
    asked = []
    monkeypatch.setattr(market_snapshots, "_v7_fetch", lambda chunk: asked.append(chunk) or [
        {"symbol": s, "regularMarketPrice": 1.0, "regularMarketTime": 1798000000, "marketState": "CLOSED",
         "quoteType": "EQUITY", "exchangeTimezoneName": "America/New_York"} for s in chunk])
    monkeypatch.setattr(market_session.market_data, "get_info", lambda s: pytest.fail("asked .info"))
    market_snapshots.v7_quotes(["AAPL", "GLD"])   # what the price fetch does first
    out = market_session.probe_session("AAPL", "America/New_York", "NMS")
    market_session.probe_session("GLD", "America/New_York", "PCX")
    market_session._probe_cache.clear()
    assert out == {"session_date": "2026-12-22", "market_state": "CLOSED", "quote_type": "EQUITY"}
    assert asked == [["AAPL", "GLD"]]


def test_a_symbol_the_batch_does_not_answer_still_gets_its_session(monkeypatch):
    from types import SimpleNamespace

    import market_session
    market_session._probe_cache.clear()
    monkeypatch.setattr(market_session.market_data, "get_info", lambda s: SimpleNamespace(
        raw={"regularMarketTime": 1798000000, "exchangeTimezoneName": "Asia/Bangkok"}))
    out = market_session.probe_session("PTT.BK", "Asia/Bangkok", "SET")
    market_session._probe_cache.clear()
    assert out["session_date"] == "2026-12-23"


def test_prices_and_options_are_asked_for_together(port, monkeypatch):
    book, _ = port
    both = threading.Barrier(2, timeout=5)   # breaks if one waits for the other to finish
    fetch, lots = position_quotes.batch_fetch_prices, portfolio_options.open_option_positions
    first = threading.Event()

    def options(*a, **k):
        if not first.is_set():               # /summary values the options again, alone
            first.set()
            both.wait()
        return lots(*a, **k)

    monkeypatch.setattr(position_quotes, "batch_fetch_prices", lambda syms: (both.wait(), fetch(syms))[1])
    monkeypatch.setattr(portfolio_options, "open_option_positions", options)
    assert _live(book)["positions"]


def test_one_chain_pull_for_many_callers(monkeypatch):
    import portfolio_options as po
    calls, gate = [], threading.Event()

    def load(u, e):
        calls.append((u, e))
        gate.wait(5)
        return {}

    monkeypatch.setattr(po, "_load_chain_rows", load)
    po._chain_cache.clear()
    got = []
    threads = [threading.Thread(target=lambda: got.append(po._chain_rows("ZZZ", "2027-01-15"))) for _ in range(4)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(5)
    po._chain_cache.clear()
    assert got == [{}] * 4 and len(calls) == 1
