"""Dime fee estimate. The schedule was fitted to order confirmations; the orders here are made up."""
import pytest

from broker_fees import estimate


def test_sndk_sell_confirmation():
    f = estimate("DIME_US", "SELL", 5.5755308, 1330.60)
    assert f["value"] == 7418.8
    assert f["commission"] == pytest.approx(11.13, abs=0.011)
    assert f["vat"] == 0.78
    assert f["sec_fee"] == 0.16
    assert f["taf_fee"] == 0.01
    assert f["total"] == pytest.approx(12.08, abs=0.011)


def test_mu_sell_confirmation():
    f = estimate("DIME_US", "SELL", 1.2051884, 992.4263)
    assert (f["commission"], f["vat"], f["sec_fee"], f["taf_fee"]) == (1.79, 0.13, 0.03, 0.01)


def test_buy_has_no_regulatory_fees_and_matches_order_amount():
    # order 7,999.91 bought 33.0654821 @ 241.5537 (7,987.09)
    f = estimate("DIME_US", "BUY", 33.0654821, 241.5537)
    assert f["sec_fee"] == f["taf_fee"] == 0
    assert f["total"] == pytest.approx(7999.91 - 7987.09, abs=0.011)


def test_taf_is_capped():
    assert estimate("DIME_US", "SELL", 100000, 10)["taf_fee"] == 8.30


@pytest.mark.parametrize("side,qty,price", [("HOLD", 1, 1), ("BUY", 0, 1), ("SELL", 1, -1)])
def test_invalid_orders_rejected(side, qty, price):
    with pytest.raises(ValueError):
        estimate("DIME_US", side, qty, price)
