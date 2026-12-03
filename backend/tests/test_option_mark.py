"""`portfolio_options._mark_for` — which price values an open option lot."""

from portfolio_options import _mark_for

ROW = {"option_type": "call", "strike": 100.0, "expiry": "2099-12-31", "entry_price": 5.0}


def test_last_inside_the_book_is_the_mark():
    assert _mark_for(ROW, {"last": 8.39, "bid": 5.0, "ask": 9.2}, 90.0) == (8.39, "last")


def test_last_outside_the_book_gives_way_to_the_mid():
    # A thin contract: last 2.35 from five days earlier, book 4.60 / 9.40.
    assert _mark_for(ROW, {"last": 2.35, "bid": 4.6, "ask": 9.4}, 90.0) == (7.0, "mid")
    assert _mark_for(ROW, {"last": 12.0, "bid": 4.6, "ask": 9.4}, 90.0) == (7.0, "mid")


def test_one_sided_or_empty_book_keeps_the_last():
    assert _mark_for(ROW, {"last": 2.35, "bid": 0, "ask": 9.4}, 90.0) == (2.35, "last")
    assert _mark_for(ROW, {"last": 2.35, "bid": None, "ask": None}, 90.0) == (2.35, "last")


def test_no_last_falls_to_mid_then_ask_then_cost():
    assert _mark_for(ROW, {"last": None, "bid": 4.0, "ask": 6.0}, 90.0) == (5.0, "mid")
    assert _mark_for(ROW, {"last": 0, "bid": 0, "ask": 6.0}, 90.0) == (6.0, "ask")
    assert _mark_for(ROW, None, 90.0) == (5.0, "entry_cost")


def test_expired_is_intrinsic_whatever_the_quote():
    row = {**ROW, "expiry": "2000-01-21"}
    assert _mark_for(row, {"last": 8.0, "bid": 7.0, "ask": 9.0}, 110.0) == (10.0, "intrinsic_expired")
