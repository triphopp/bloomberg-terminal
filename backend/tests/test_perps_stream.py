"""perps_stream — what to subscribe, and the payloads the browser reads (no network)."""
import perps_stream as ps


def test_wanted_keeps_listened_and_lingering():
    listeners = {"tickers::1": {object()}, "book::1::50": set()}
    released = {"trades::1": 100.0, "tickers::9": 50.0}
    assert ps.wanted_channels(listeners, released, now=110.0, linger=20) == {"tickers::1", "trades::1"}


def test_plan_diffs_and_caps():
    assert ps.plan({"a", "b"}, {"b", "c"}) == (["c"], ["a"])
    add, drop = ps.plan({"a"}, {"a", "b", "c", "d"}, cap=3)
    assert add == ["b", "c"] and drop == []
    assert ps.plan(set(), set()) == ([], [])


def test_tick_payload():
    t = ps.tick_payload("BTC.PERP", {"last": "48900", "mark": "48901", "idx": "48910", "oi": "84",
                                         "fr": "0.0000125", "nxf": 5}, 7)
    assert t == {"symbol": "BTC.PERP", "price": 48900.0, "mark": 48901.0, "index": 48910.0,
                 "open_interest": 84.0, "funding_rate": 0.0000125, "next_funding": 5, "ts": 7}
    assert ps.tick_payload("X.PERP", {"last": None, "mark": "3"}, 1)["price"] == 3.0
    assert ps.tick_payload("X.PERP", {}, 1) is None


def test_book_payload_is_a_depth_book():
    b = ps.book_payload("BTC.PERP", {"b": [["100", "1.5"], ["99", "2"]], "a": [["101", "0.5"]]}, 0, 50)
    assert b["bids"] == [{"price": 100.0, "size": 1.5, "count": None}, {"price": 99.0, "size": 2.0, "count": None}]
    assert b["asks"] == [{"price": 101.0, "size": 0.5, "count": None}]
    assert b["levels"] == 2 and b["depth_requested"] == 50 and b["has_counts"] is False
    assert b["quote_time"].startswith("1970-01-01T00:00:00")


def test_listeners_add_remove_release():
    hub = ps.PerpsHub()
    hub._ensure_thread = lambda: None   # no network in a test
    cb = lambda *a: None                # noqa: E731
    hub.add(["tickers::1"], cb)
    assert hub.status()["listening"] == {"tickers::1": 1}
    hub.remove(["tickers::1"], cb)
    assert hub.status()["listening"] == {}
    assert "tickers::1" in hub._wanted()      # lingers
