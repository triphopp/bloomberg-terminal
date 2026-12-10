"""polymarket_perps — symbol map, resting funding rate, detail shape (no network)."""
import pytest

import polymarket_perps as perps


def _ins(iid, base, category, **kw):
    return {"instrument_id": iid, "symbol": f"{base}-USD", "base_asset": base, "category": category,
            "funding_interval": "1h", "close_only": False, **kw}


INSTRUMENTS = [
    _ins(1, "SP500", "index"),
    _ins(6, "BTC", "crypto"),
    _ins(7, "ETH", "crypto"),
    _ins(17, "GOOGL", "equity"),
    _ins(19, "NVDA", "equity"),
    _ins(20, "META", "equity"),
    _ins(14, "SKHYNIX", "equity"),
    _ins(99, "H100", "commodity"),
    _ins(2, "GOLD", "commodity"),
    _ins(102, "OPENAI", "pre_ipo"),
    _ins(50, "OLDCO", "equity", close_only=True),
]


def test_map_rule_and_aliases():
    m = perps.build_map(INSTRUMENTS)
    assert m["NVDA"]["instrument_id"] == 19
    assert m["BTC-USD"]["instrument_id"] == 6
    assert m["^GSPC"]["instrument_id"] == 1 and m["ES=F"]["instrument_id"] == 1
    assert m["GOOG"]["instrument_id"] == 17 and m["GOOGL"]["instrument_id"] == 17
    assert m["000660.KS"]["instrument_id"] == 14
    assert m["GC=F"]["instrument_id"] == 2


def test_map_leaves_out_what_is_not_the_same_asset():
    m = perps.build_map(INSTRUMENTS)
    assert "H100" not in m          # GPU rental price, not a ticker
    assert "OPENAI" not in m        # private company
    assert "OLDCO" not in m         # close-only
    assert "BTC" not in m           # crypto only as <base>-USD
    assert "SKHYNIX" not in m


def test_num_parses_strings_with_trailing_zeros():
    assert perps.num("459.05920000000000000000000000") == pytest.approx(459.0592)
    assert perps.num("") is None and perps.num(None) is None and perps.num("x") is None


def test_interval_hours():
    assert perps.interval_hours("1h") == 1
    assert perps.interval_hours("8h") == 8
    assert perps.interval_hours("30m") == 0.5
    assert perps.interval_hours(None) is None


def test_baseline_is_the_rate_most_of_a_category_shares():
    by_id = {i["instrument_id"]: i for i in INSTRUMENTS}
    tickers = [
        {"instrument_id": 19, "funding_rate": "0.00000625"},
        {"instrument_id": 20, "funding_rate": "0.0000062500"},   # same rate, other spelling
        {"instrument_id": 17, "funding_rate": "0.00001421"},
        {"instrument_id": 6, "funding_rate": "0.0000125"},        # one crypto alone: no baseline
    ]
    base = perps.baseline_rates(tickers, by_id)
    assert base["equity"] == pytest.approx(0.00000625)
    assert "crypto" not in base


def test_no_baseline_without_a_majority():
    by_id = {i["instrument_id"]: i for i in INSTRUMENTS}
    tickers = [{"instrument_id": 19, "funding_rate": "0.1"}, {"instrument_id": 20, "funding_rate": "0.2"},
               {"instrument_id": 17, "funding_rate": "0.3"}]
    assert perps.baseline_rates(tickers, by_id) == {}


def test_day_stats_from_hourly_bars():
    now = 100 * 3_600_000
    bars = [
        [now - 30 * 3_600_000, "90", "91", "89", "90", "1", 1],   # older than 24h: ignored
        [now - 23 * 3_600_000, "100", "105", "99", "104", "2", 3],
        [now - 3_600_000, "104", "112", "103", "110", "1", 4],
    ]
    d = perps.day_stats(bars, now)
    assert d["change_pct"] == pytest.approx(10.0)
    assert d["high"] == 112 and d["low"] == 99
    assert d["volume_usd"] == pytest.approx(2 * 104 + 1 * 110)
    assert d["trades"] == 7
    assert perps.day_stats([], now)["change_pct"] is None


def test_detail_shape():
    ins = _ins(19, "NVDA", "equity", max_leverage=10)
    ticker = {"instrument_id": 19, "mark_price": "101", "index_price": "100", "last_price": "101",
              "mid_price": "101", "open_interest": "50", "long_count": 7, "short_count": 3,
              "funding_rate": "0.00000625", "next_funding": 5, "timestamp": 4}
    funding = [{"funding_rate": "0.00000625", "timestamp": 20}, {"funding_rate": "0.00001", "timestamp": 10}]
    d = perps.detail_from("NVDA", ins, ticker, {"equity": 0.00000625}, funding, [], 0)
    q = d["quote"]
    assert d["listed"] is True and d["perp"]["symbol"] == "NVDA-USD"
    assert q["basis_pct"] == pytest.approx(1.0)
    assert q["funding_apr_pct"] == pytest.approx(0.00000625 * 8760 * 100)
    assert q["funding_at_baseline"] is True
    assert q["open_interest_usd"] == pytest.approx(5050)
    assert [r["t"] for r in d["funding_history"]] == [10, 20]       # oldest first


def test_unlisted_symbol(monkeypatch):
    monkeypatch.setattr(perps, "instruments", lambda: INSTRUMENTS)
    assert perps.perp_detail("zzzz") == {"symbol": "ZZZZ", "listed": False, "source": perps.SOURCE}


def test_failed_pull_is_negative_cached_and_serves_last_good(monkeypatch):
    calls = {"n": 0}

    class Resp:
        def __init__(self, ok):
            self.ok = ok

        def raise_for_status(self):
            if not self.ok:
                raise perps.requests.HTTPError("503")

        def json(self):
            return [{"instrument_id": 1}]

    def fake_get(url, params=None, timeout=None):
        calls["n"] += 1
        return Resp(calls["n"] == 1)

    monkeypatch.setattr(perps._SESSION, "get", fake_get)
    monkeypatch.setattr(perps, "_cache", perps.TTLCache(ttl=1, maxsize=8))
    monkeypatch.setattr(perps, "_last_good", {})
    monkeypatch.setattr(perps, "_fail_until", {})
    assert perps._get("/x", ttl=1) == [{"instrument_id": 1}]
    perps._cache._store.clear()
    assert perps._get("/x", ttl=1) == [{"instrument_id": 1}]   # failed → last good
    assert perps._get("/x", ttl=1) == [{"instrument_id": 1}]   # cooling down: no new call
    assert calls["n"] == 2
    monkeypatch.setattr(perps, "_last_good", {})
    with pytest.raises(perps.PerpsUnavailable):
        perps._get("/x", ttl=1)


# ── .PERP symbols: search, history, quote (2026-12-10) ───────────────────────

def test_perp_symbol_round_trip():
    ins = _ins(19, "NVDA", "equity")
    assert perps.perp_symbol_of(ins) == "NVDA.PERP"
    assert perps.is_perp_symbol("nvda-usd.perp") and not perps.is_perp_symbol("NVDA")
    assert perps.find_perp("NVDA.PERP", INSTRUMENTS)["instrument_id"] == 19
    assert perps.find_perp("NVDA", INSTRUMENTS) is None
    assert perps.find_perp("nvda-usd.perp", INSTRUMENTS)["instrument_id"] == 19   # first form still opens
    assert perps.perp_symbol_of({"symbol": "GOOG-USD", "base_asset": "GOOGL"}) == "GOOGL.PERP"


def test_search_rows():
    assert [r["symbol"] for r in perps.search_rows("nvda", INSTRUMENTS)] == ["NVDA.PERP"]
    assert [r["symbol"] for r in perps.search_rows("^GSPC", INSTRUMENTS)] == ["SP500.PERP"]
    assert [r["symbol"] for r in perps.search_rows("NVDA.PERP", INSTRUMENTS)] == ["NVDA.PERP"]
    assert perps.search_rows("N", INSTRUMENTS) == []              # one letter: exact base only
    assert perps.search_rows("OLDCO", INSTRUMENTS) == []          # close-only
    row = perps.search_rows("nv", INSTRUMENTS)[0]
    assert row["typeDisp"] == "PERP" and row["exchDisp"] == "Polymarket"


def test_period_start():
    now = 1_796_878_000_000
    assert perps.period_start_ms("max", now) == 0
    assert perps.period_start_ms("5d", now) == now - 5 * 86_400_000
    ytd = perps.period_start_ms("ytd", now)
    assert ytd < now and (now - ytd) < 366 * 86_400_000


def test_history_pages_until_done(monkeypatch):
    step = 3_600_000
    pages = {
        0: {"data": [[i * step, "1", "2", "0.5", "1.5", "3", 1] for i in range(3)], "more": True},
        3 * step: {"data": [[i * step, "1", "2", "0.5", "1.5", "3", 1] for i in range(2, 5)], "more": False},
    }
    calls = []

    def fake_get(path, params=None, *, ttl, keep=True):
        calls.append(params["start_timestamp"])
        return pages[params["start_timestamp"]]

    monkeypatch.setattr(perps, "instruments", lambda: INSTRUMENTS)
    monkeypatch.setattr(perps, "_get", fake_get)
    bars = perps.history_bars("NVDA.PERP", "max", "1h", now_ms=10 * step)
    assert [b[0] for b in bars] == [0, step, 2 * step, 3 * step, 4 * step]   # overlap dropped
    assert calls == [0, 3 * step]
    with pytest.raises(ValueError):
        perps.history_bars("NVDA.PERP", "max", "2h", now_ms=10 * step)
    with pytest.raises(perps.PerpsUnknown):
        perps.history_bars("ZZZ.PERP", "max", "1h")


def test_history_frame_is_utc_ohlcv(monkeypatch):
    monkeypatch.setattr(perps, "history_bars", lambda *a, **k: [[0, "1", "2", "0.5", "1.5", "0.04", 1]])
    f = perps.history_frame("NVDA.PERP", "1d", "1h")
    assert list(f.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert str(f.index.tz) == "UTC" and f["Volume"].iloc[0] == pytest.approx(0.04)


def test_quote_from_uses_the_utc_day():
    ins = _ins(19, "NVDA", "equity")
    ticker = {"last_price": "110", "mark_price": "110.1", "index_price": "110", "timestamp": 86_400_000 + 5}
    day = [86_400_000, "100", "112", "99", "110", "7", 3]
    q = perps.quote_from("NVDA.PERP", ins, ticker, day, [day, [0, "90", "95", "80", "100", "1", 1]], 0)
    assert q["regularMarketPrice"] == 110 and q["regularMarketPreviousClose"] == 100
    assert q["regularMarketChangePercent"] == pytest.approx(10.0)
    assert q["marketState"] == "REGULAR" and q["currency"] == "USD"
    assert q["fiftyTwoWeekHigh"] == 112 and q["fiftyTwoWeekLow"] == 80
    assert q["quoteDate"] == "1970-01-02"


def test_trade_row_side_is_the_takers():
    assert perps.trade_row({"ts": 5, "p": "10", "qty": "2", "side": "long"}) == {"t": 5, "price": 10.0, "size": 2.0, "side": "B"}
    assert perps.trade_row({"timestamp": 5, "price": "10", "quantity": "2", "side": "short"})["side"] == "S"
