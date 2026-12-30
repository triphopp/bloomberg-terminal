"""book_core: the Rust book engine (`bt_native.book`) and its Python twin.

Every case runs on both and must agree; what the figures mean is asserted once,
on whichever ran. All lots here are made up.
"""
import random
import sqlite3
from contextlib import contextmanager
from datetime import date

import pytest

import book_core
import greeks
import portfolio_currency
from analytics.option_payoff import LegPricing, leg_greeks

TODAY = date(2026, 12, 23)
LIVE = 32.5
RATE = 0.04


class _Today(date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


@pytest.fixture(autouse=True)
def fx(monkeypatch):
    """A small FX table and a fixed clock."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE fx_rates (date TEXT, base TEXT, quote TEXT, rate REAL, updated_at TEXT)")
    for day, rate in (("2026-01-02", 34.0), ("2026-06-01", 33.0), ("2026-12-01", 32.0)):
        conn.execute("INSERT INTO fx_rates VALUES (?, 'USD', 'THB', ?, '')", (day, rate))
        conn.execute("INSERT INTO fx_rates VALUES (?, 'THB', 'USD', ?, '')", (day, 1 / rate))

    @contextmanager
    def get_db():
        yield conn

    import db
    monkeypatch.setattr(db, "get_db", get_db)
    monkeypatch.setattr(portfolio_currency, "get_db", get_db)
    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: LIVE)
    monkeypatch.setattr(portfolio_currency, "_ensure_history_once", lambda conn=None: None)
    monkeypatch.setattr(book_core, "live_usd_thb", lambda: LIVE)
    monkeypatch.setattr(greeks, "date", _Today)
    portfolio_currency._dated_fx_cache.clear()
    yield
    portfolio_currency._dated_fx_cache.clear()


def same(a, b, path="", tol=1e-9):
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for k in a:
            same(a[k], b[k], f"{path}.{k}", tol)
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{path}[{i}]", tol)
    elif isinstance(a, float) and isinstance(b, (int, float)):
        assert a == pytest.approx(b, rel=tol, abs=tol), path
    else:
        assert a == b, path


def both(fn, *args, tol=1e-9, **kw):
    twin = fn(*args, force_twin=True, **kw)
    if book_core._native is not None:
        same(fn(*args, **kw), twin, tol=tol)
    return twin


def opt(**kw):
    return {"underlying": "XYZ", "expiry": "2027-03-19", "is_call": True, "strike": 100.0, "quantity": 1.0,
            "entry_price": 5.0, "multiplier": 100.0, "currency": "USD", "entry_date": "2026-06-10",
            "spot": 100.0, "quote": None, "american_iv": None, "pricing": None, **kw}


def price(*lots, pricings=(), base="THB", **kw):
    # Greeks are rounded to 4–6 dp and dollar greeks to cents; the two trees
    # agree to ~1e-12, so only a tie in the last digit could differ.
    return both(book_core.value_options, list(lots), list(pricings), base, TODAY, rate=RATE, tol=1e-6, **kw)


def stock(symbol="AAA", yf="AAA", px=110.0, **kw):
    row = {"id": "1", "account_id": "a", "symbol": symbol, "currency": "USD", "volume": 10, "price_entry": 100.0,
           "date_entry": "2026-06-10", **kw}
    return book_core.stock_json(row, yf, px, row.pop("prev", None), True)


# ── option lots ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("quote,want", [
    ({"last": 8.39, "bid": 5.0, "ask": 9.2}, (8.39, "last")),
    # A last trade outside the book is stale: the mid stands in.
    ({"last": 2.0, "bid": 4.0, "ask": 8.0}, (6.0, "mid")),
    ({"last": 12.0, "bid": 4.0, "ask": 8.0}, (6.0, "mid")),
    # One-sided or shut: the last is all there is.
    ({"last": 2.0, "bid": 0.0, "ask": 8.0}, (2.0, "last")),
    ({"last": 2.0, "bid": None, "ask": None}, (2.0, "last")),
    ({"last": None, "bid": 4.0, "ask": 6.0}, (5.0, "mid")),
    ({"last": 0.0, "bid": 0.0, "ask": 6.0}, (6.0, "ask")),
    (None, (5.0, "entry_cost")),
])
def test_the_mark_ladder(quote, want):
    (o,) = price(opt(quote=quote))
    assert (o["mark"], o["mark_source"]) == want
    assert o["mark_stale"] == (want[1] == "entry_cost")


def test_an_expired_lot_is_its_intrinsic_and_a_binary_delta():
    itm, otm, put = price(
        opt(expiry="2026-11-20", spot=110.0, quote={"last": 8.0, "bid": 7.0, "ask": 9.0}),
        opt(expiry="2026-11-20", spot=90.0),
        opt(expiry="2026-11-20", spot=90.0, is_call=False))
    assert (itm["mark"], itm["mark_source"], itm["delta"], itm["gamma"]) == (10.0, "intrinsic_expired", 1.0, None)
    assert (otm["mark"], otm["delta"]) == (0.0, 0.0)
    assert (put["mark"], put["delta"]) == (10.0, -1.0)


def test_iv_ladder():
    book = {"last": 5.0, "bid": 4.9, "ask": 5.1, "iv": 0.5}
    shut = {"last": 3.0, "bid": 0.0, "ask": 0.0, "iv": 0.0625}
    tree, yahoo, mark, none = price(
        opt(quote=book, american_iv=0.3), opt(quote=book), opt(quote=shut), opt(quote={**book, "iv": 0.001}))
    assert (tree["iv_source"], tree["implied_volatility"]) == ("crr_american", 0.3)
    assert (yahoo["iv_source"], yahoo["implied_volatility"]) == ("yahoo", 0.5)
    assert mark["iv_source"] == "mark" and mark["implied_volatility"] > 0.1 and mark["delta"] > 0.3
    # A placeholder is not a volatility: no greeks, never zero.
    assert none["implied_volatility"] is None and none["delta"] is None and none["delta_notional_base"] is None


def test_the_most_a_lot_can_lose():
    long_call, short_call, short_put = price(
        opt(quantity=2.0), opt(quantity=-1.0), opt(quantity=-1.0, is_call=False), base="USD")
    assert long_call["max_loss_usd"] == 1000.0
    assert short_call["max_loss_usd"] is None
    assert short_put["max_loss_usd"] == 10_000.0 - 500.0


def test_money_converts_cost_at_entry_and_value_live():
    (o,) = price(opt(quote={"last": 5.0, "bid": 4.9, "ask": 5.1}))
    assert o["cost_basis_base"] == 500 * 33.0 and o["market_value_base"] == 500 * LIVE
    assert o["unrealized_pnl"] == 0 and o["unrealized_pnl_base"] == -250.0


def test_a_usd_book_needs_no_fx_table(monkeypatch):
    import db

    def closed():
        raise AssertionError("no conversion, no database")
    monkeypatch.setattr(db, "get_db", closed)
    assert book_core.value_options([opt()], [], "USD", TODAY, rate=RATE)[0]["cost_basis_base"] == 500.0


def test_random_lots_agree_with_and_without_the_tree():
    rng = random.Random(7)
    pricings = [
        LegPricing(model="crr_american", rate=0.042, q=0.01, time_years=86.4 / 365, dividends=((0.1, 0.8),), steps=60),
        LegPricing(model="crr_american", rate=0.036, q=-0.02, time_years=0.9 / 365, steps=60),
        LegPricing(rate=0.03, time_years=0.5),
    ]
    lots = []
    for _ in range(60):
        k = rng.randrange(4)
        strike = rng.choice([70.0, 95.0, 100.0, 105.0, 140.0])
        lots.append(opt(
            expiry=["2027-03-19", "2026-12-24", "2027-06-18", "2027-01-15"][k], strike=strike,
            pricing=k if k < 3 else None, is_call=rng.random() < 0.5, quantity=float(rng.choice([-3, -1, 1, 2])),
            american_iv=rng.choice([None, 0.2, 0.9]), currency=rng.choice(["USD", "USD", "THB"]),
            quote={"last": rng.uniform(0.1, 40), "bid": rng.choice([0.0, 4.0]), "ask": rng.choice([0.0, 6.0]),
                   "iv": rng.choice([None, 0.001, 0.4])}))
    out = price(*lots, pricings=pricings)
    assert sum(o["greeks_model"] == "crr_american" for o in out) > 10
    assert price(*lots, pricings=pricings, base="USD", with_greeks=False)[0]["gamma"] is None


def test_the_greeks_are_the_payoff_models():
    p = LegPricing(model="crr_american", rate=0.042, time_years=86 / 365, dividends=((0.1, 1.0),), steps=150)
    (o,) = price(opt(is_call=False, strike=110.0, american_iv=0.4, pricing=0), pricings=[p])
    want = leg_greeks({"expiry": "2027-03-19", "strike": 110.0, "option_type": "put"}, 100.0, 0.4, p)
    assert o["delta"] == round(want["delta"], 4) and o["theta"] == round(want["theta"], 4)
    assert o["rho"] == round(want["rho"], 4)


def test_a_lot_without_a_tree_takes_the_rate_it_is_given():
    def rho_delta(rate):
        out = both(book_core.value_options, [opt(american_iv=0.3)], [], "USD", TODAY, rate=rate, tol=1e-6)[0]
        return out["delta"], out["rho"]
    (d_low, _), (d_high, rho) = rho_delta(0.01), rho_delta(0.06)
    assert d_high > d_low and rho > 0


# ── the book ──────────────────────────────────────────────────────────────────

def valued(**kw):
    return {"underlying": "aaa", "currency": "USD", "option_type": "call", "quantity": 1.0, "multiplier": 100.0,
            "market_value_base": 500.0, "cost_basis_base": 400.0, "cost_basis_native": 400.0,
            "cost_basis_usd": 400.0, "delta": 0.5, "delta_notional_base": 5500.0,
            "delta_exp_usd": 5500.0, "gamma_exp_usd": 110.0, "theta_exp_usd": -3.0, "vega_exp_usd": 12.0, **kw}


def test_premium_is_worth_and_delta_is_exposure():
    t = both(book_core.value_book, [stock()], [valued()], 400.0, "USD")["totals"]
    assert t["nav"] == 1100 + 400 + 500
    assert [(e["key"], e["stock"], e["options"], e["net"]) for e in t["exposure"]] == [("AAA", 1100, 5500, 6600)]
    assert t["leverage"] == {"stocks": 0.55, "options": 2.75, "total": 3.3}
    o = t["option_totals"]
    assert o["delta_notional_up1"] == pytest.approx(5500 * 1.01 + 110)
    assert o["net_delta"] == [{"underlying": "AAA", "shares": 50.0, "usd": 5500.0}]


def test_a_hedge_lowers_the_total():
    t = both(book_core.value_book, [stock()], [valued(option_type="put", delta=-0.5, delta_notional_base=-1100.0)],
             0.0, "USD")["totals"]
    assert t["gross"] == 0 and t["exposure"] == [] and t["options"] == 500
    # Out of the exposure, not out of the money: the shares are still owned.
    assert t["stocks"] == 1100 and t["nav"] == 1600


def test_unquoted_lots_are_carried_at_entry_and_counted():
    out = both(book_core.value_book, [stock(px=None), stock("BBB", None, None)], [], 0.0, "THB")
    assert out["totals"]["unpriced"] == 2 and out["totals"]["nav"] == 2 * 1000 * LIVE
    assert out["stocks"][0]["market_value_base"] is None
    assert [e["quoted"] for e in out["totals"]["exposure"]] == [True, False]


def test_unknown_cash_is_not_zero_and_a_worthless_book_divides_by_gross():
    t = both(book_core.value_book, [stock()], [], None, "USD")["totals"]
    assert not t["cash_known"] and t["leverage"] is None and t["nav"] == 1100
    t = both(book_core.value_book, [stock(), stock("BBB", "BBB", 10.0, volume=-40)], [], -1500.0, "USD")["totals"]
    assert t["nav"] == -800 and t["risk_nav"] == t["gross"] == 1500 and t["short"] == -400


def test_a_lot_without_greeks_is_counted_not_zeroed():
    o = both(book_core.value_book, [], [valued(), valued(
        underlying="BBB", quantity=-1.0, delta=None, delta_notional_base=None, delta_exp_usd=None,
        gamma_exp_usd=None, theta_exp_usd=None, vega_exp_usd=None)], 0.0, "USD")["totals"]["option_totals"]
    assert (o["no_greeks"], o["shorts"], o["short_calls"], o["theta_usd"]) == (1, 1, 1, -3.0)
    assert o["delta_notional_up1"] is None


def test_an_empty_book():
    t = both(book_core.value_book, [], [], None, "THB")["totals"]
    assert t["nav"] == 0 and t["option_totals"]["delta_notional"] is None
    assert t["accounts"] == [] and t["held"]["total"]["pnl_pct"] is None


def test_day_pnl_only_when_the_quote_is_todays():
    live = stock(prev=100.0)
    out = both(book_core.value_book, [live, {**live, "day_is_current": False}], [], 0.0, "THB")["stocks"]
    assert out[0]["day_pnl"] == 100.0 and out[0]["day_pnl_base"] == 100 * LIVE
    assert out[1]["day_pnl"] is None and out[1]["unrealized_pnl"] == 100.0


def adds_up(t):
    """What must hold in every book, whatever is in it."""
    near = lambda a, b: a == pytest.approx(b, rel=1e-9, abs=1e-6)  # noqa: E731
    held = t["held"]
    assert near(held["stocks"]["value"], t["stocks"]) and near(held["options"]["value"], t["options"])
    assert near(held["total"]["value"] + t["cash"], t["nav"])
    for h in [held[k] for k in held] + [a[k] for a in t["accounts"] for k in held]:
        assert near(h["cost"] + h["pnl"], h["value"])
        assert near(h["price_pnl"] + h["fx_pnl"], h["pnl"])
        assert (h["day_pnl"] is None) == (h["day_lots"] == 0) and h["day_lots"] <= h["lots"]
    for part in ("lots", "cost", "value", "pnl", "price_pnl", "fx_pnl", "day_prior"):
        assert near(held["stocks"][part] + held["options"][part], held["total"][part])
        for kind in held:
            assert near(sum(a[kind][part] for a in t["accounts"]), held[kind][part])


def test_the_pnl_of_a_sum_is_value_less_cost_for_shares_and_options_alike():
    # Bought at 33.0 THB per USD, 32.5 now: the currency costs both the same way.
    # What the lot alone was paid (`amount`) is not the cost: the average is.
    share = stock(amount=1010.0)
    option = valued(account_id="b", market_value_base=500 * LIVE, cost_basis_base=400 * 33.0)
    t = both(book_core.value_book, [share], [option], 0.0, "THB")["totals"]
    adds_up(t)
    s, o, total = (t["held"][k] for k in ("stocks", "options", "total"))
    assert (s["cost"], s["value"], s["pnl"]) == (1000 * 33.0, 1100 * LIVE, 1100 * LIVE - 1000 * 33.0)
    assert (s["price_pnl"], s["fx_pnl"]) == (100 * LIVE, 1000 * -0.5)
    assert (o["pnl"], o["price_pnl"], o["fx_pnl"]) == (500 * LIVE - 400 * 33.0, 100 * LIVE, 400 * -0.5)
    assert total["pnl"] == s["pnl"] + o["pnl"] and total["pnl_pct"] == pytest.approx(total["pnl"] / total["cost"] * 100)
    assert [(a["account_id"], a["total"]["pnl"]) for a in t["accounts"]] == [("a", s["pnl"]), ("b", o["pnl"])]


def test_the_sums_are_the_rows_the_api_serves():
    lots = [stock(), stock("BBB", "BBB", 80.0, amount=905.0, account_id="b")]
    out = both(book_core.value_book, lots, [], 0.0, "THB")
    h = out["totals"]["held"]["stocks"]
    for part, column in (("cost", "cost_basis_base"), ("value", "market_value_base")):
        assert h[part] == pytest.approx(sum(r[column] for r in out["stocks"]), abs=0.011)


def test_a_day_nobody_knows_is_not_a_flat_day():
    today, shut = stock(prev=100.0), {**stock("BBB", "BBB", prev=100.0), "day_is_current": False}
    t = both(book_core.value_book, [today, shut], [valued()], 0.0, "USD")["totals"]
    adds_up(t)
    total, options = t["held"]["total"], t["held"]["options"]
    assert (total["day_pnl"], total["day_prior"], total["day_lots"], total["lots"]) == (100.0, 1000.0, 1, 3)
    assert options["day_pnl"] is None and options["day_lots"] == 0


def test_an_unquoted_lot_makes_no_price_profit():
    h = both(book_core.value_book, [stock(px=None, prev=90.0)], [], 0.0, "THB")["totals"]["held"]["stocks"]
    assert h["price_pnl"] == 0 and h["day_pnl"] is None and h["pnl"] == 1000 * (LIVE - 33.0)


def test_an_option_without_its_cost_is_refused():
    row = valued()
    del row["cost_basis_base"]
    with pytest.raises(KeyError):
        book_core.value_book([], [row], 0.0, "USD")


def test_random_books_agree():
    rng = random.Random(3)
    for base in ("THB", "USD"):
        stocks = [book_core.stock_json(
            {"id": i, "account_id": rng.choice("abc"), "symbol": s, "currency": rng.choice(["USD", "THB", None]),
             "market": rng.choice(["US", "TH", None]), "acc_currency": "USD", "volume": rng.uniform(-50, 200),
             "price_entry": rng.choice([0, 3.21, 187.4]), "amount": rng.choice([None, 1234.5]),
             "exchange_rate": rng.choice([None, 1.0, 35.1]), "date_entry": rng.choice(["2026-03-03", "2026-12-20"])},
            rng.choice([s, None]), rng.choice([None, 12.3, 190.01]), rng.choice([None, 11.9]), rng.random() < 0.7)
            for i, s in enumerate(rng.choices(["AAA", "BBB", "CC.BK", "DOGE-USD"], k=40))]
        opts = [valued(underlying=rng.choice(["AAA", "ZZZ"]), quantity=rng.choice([-2.0, 1.0]),
                       account_id=rng.choice("cd"), currency=rng.choice(["USD", "THB"]),
                       cost_basis_base=rng.uniform(-9e3, 9e3), cost_basis_native=rng.uniform(-300, 300),
                       delta_notional_base=rng.uniform(-9e3, 9e3), delta_exp_usd=rng.uniform(-300, 300))
                for _ in range(8)]
        adds_up(both(book_core.value_book, stocks, opts, 12345.67, base)["totals"])


# ── the summary ───────────────────────────────────────────────────────────────

def account(i, ccy="THB", **kw):
    return {"id": i, "currency": ccy, "total_trades": 5, "open_count": 1, "wins": 2, "losses": 1, "ytd_closed": 1,
            "income_thb": 0.0, "invested_thb": 100_000.0, "cash_fx": 0.0, **kw}


def summary(accounts, base="THB", **kw):
    rows = {"closed": [], "opened": [], "dividends": [], "adjustments": [], "options_open": [], "options_closed": [],
            **kw}
    return both(book_core.summarize, accounts, base_currency=base, year_start="2026-01-01",
                **{"today": "2026-08-19", **rows})


def lot(acc="a", **kw):
    return {"id": "1", "account_id": acc, "symbol": "AAA", "currency": "THB", "acc_currency": "THB", "volume": 10,
            "price_entry": 100.0, "amount": None, "date_entry": "2025-06-10", "date_exit": None, "pnl_amount": None,
            "fee_entry": None, "win_loss": "P", **kw}


def test_the_cash_identity():
    out = summary(
        [account("a")],
        closed=[lot(win_loss="W", pnl_amount=300.0, date_exit="2025-12-01", fee_entry=5.0),
                lot(win_loss="W", pnl_amount=200.0, date_exit="2026-02-01")],
        opened=[lot(fee_entry=2.0, date_entry="2026-03-01")],
        dividends=[{"account_id": "a", "total_received": 40.0, "currency": None, "acc_currency": "THB",
                    "pay_date": None, "ex_date": "2026-04-01"}],
        adjustments=[{"account_id": "a", "amount": 7.0, "currency": "THB", "date": "2026-05-01"}])
    a = out["accounts"][0]
    assert a["pnl_base"] == 300 + 200 - 5 - 2
    assert a["ytd_realized_base"] == 200 - 2
    assert a["cash_base"] == 100_000 + 493 + 40 - 1000 + 7
    assert a["cash_reconciled_at"] == "2026-05-01" and out["totals"]["cash_is_estimate"] is False


def test_a_dividend_not_paid_yet_is_pending_and_not_cash():
    row = {"account_id": "a", "total_received": 40.0, "currency": "THB", "acc_currency": "THB",
           "ex_date": "2026-12-08", "pay_date": "2027-02-04"}
    for today, received, pending in (("2027-02-03", 0.0, 40.0), ("2027-02-04", 40.0, 0.0)):
        a = summary([account("a")], dividends=[row], today=today)["accounts"][0]
        assert (a["total_dividends_base"], a["pending_dividends_base"], a["pending_dividends"]) == (
            received, pending, pending)
        assert a["cash_base"] == 100_000 + received


def test_an_offset_in_dollars_is_worth_the_rate_of_its_own_day():
    # At today's rate the dollar's move would be counted again: it is in `cash_fx`.
    off = {"account_id": "a", "amount": -100.0, "currency": "USD"}
    dated = summary([account("a")], adjustments=[{**off, "date": "2026-06-05"}])["accounts"][0]
    assert dated["cash_adjustment_base"] == -100 * 33.0 and dated["cash_base"] == 100_000 - 3300
    undated = summary([account("a")], adjustments=[{**off, "date": None}])["accounts"][0]
    assert undated["cash_adjustment_base"] == -100 * LIVE


def test_a_dollar_report_shows_the_same_cash_as_the_baht_one():
    # Everything the account has was paid into one lot bought at another rate: nothing is left, in any currency.
    spent = lot(volume=1000, date_entry="2026-06-05")
    a = summary([account("a")], "USD", opened=[spent])["accounts"][0]
    assert a["open_cost_base"] == round(100_000 / 33.0, 2) != a["total_invested_base"]
    assert a["cash_base"] == 0
    assert a["cash_fx_base"] == pytest.approx(a["open_cost_base"] - a["total_invested_base"], abs=0.011)

    # And with every term there is: the option's cost, a paid and a pending dividend, fees, offsets, FX on a wallet.
    option = book_core.value_options([opt()], [], "THB", TODAY, rate=RATE)[0]
    option_usd = book_core.value_options([opt()], [], "USD", TODAY, rate=RATE)[0]
    named = {"account_id": "a", "currency": "USD", "entry_date": opt()["entry_date"]}
    pay = {"account_id": "a", "total_received": 40.0, "currency": "USD", "acc_currency": "THB", "ex_date": "2026-06-05"}
    rows = dict(
        closed=[lot(currency="USD", market="US", win_loss="W", pnl_amount=300.0, date_entry="2026-01-05",
                    date_exit="2026-06-05", fee_entry=5.0)],
        opened=[spent, lot(currency="USD", market="US", fee_entry=2.0, date_entry="2026-06-05")],
        dividends=[{**pay, "pay_date": "2026-06-20"}, {**pay, "pay_date": "2027-02-04"}],
        adjustments=[{"account_id": "a", "amount": -100.0, "currency": "USD", "date": "2026-06-05"},
                     {"account_id": "a", "amount": 7000.0, "currency": "THB", "date": "2026-06-05"}],
        options_closed=[{"account_id": "a", "currency": "USD", "realized_pnl": -12.5, "exit_date": "2026-06-05",
                         "expiry": "2026-07-17"}])
    accounts = [account("a", cash_fx=812.0), account("b", "USD", invested_thb=5000.0)]
    thb = summary(accounts, "THB", options_open=[{**option, **named}], **rows)
    usd = summary(accounts, "USD", options_open=[{**option_usd, **named}], **rows)
    for t, u in zip(thb["accounts"], usd["accounts"]):
        assert u["cash_base"] == pytest.approx(t["cash_base"] / LIVE, abs=0.011)
        assert u["cash_base"] == pytest.approx(
            u["cash_derived_base"] + u["cash_adjustment_base"] + u["cash_fx_base"], abs=0.021)
    assert thb["accounts"][0]["cash_fx_base"] == 812


def test_options_are_trades_and_an_unpriced_close_is_neither_win_nor_loss():
    closed = {"account_id": "a", "currency": "USD", "exit_date": "2026-06-05", "expiry": "2026-07-17"}
    out = summary([account("a")], options_closed=[
        {**closed, "realized_pnl": 10.0}, {**closed, "realized_pnl": -4.0}, {**closed, "realized_pnl": None}])
    a = out["accounts"][0]
    assert (a["wins"], a["losses"], a["total_trades"], a["ytd_closed"]) == (3, 2, 7, 3)
    assert a["options_realized_base"] == a["pnl_base"] == 6 * 33.0
    assert out["totals"]["global_win_rate"] == 60.0


def test_the_win_rate_keeps_two_decimals():
    closed = {"account_id": "a", "currency": "USD", "exit_date": "2026-06-05", "expiry": "2026-07-17"}
    out = summary([account("a")], options_closed=[{**closed, "realized_pnl": p} for p in (10.0, 5.0, -4.0, 3.0, -1.0, -2.0, 1.0)])
    a = out["accounts"][0]
    assert a["win_rate"] == out["totals"]["global_win_rate"] == round(a["wins"] / (a["wins"] + a["losses"]) * 100, 2)


def test_random_summaries_agree():
    rng = random.Random(11)

    def day():
        return rng.choice([None, "2025-11-03", "2026-01-02", "2026-08-19 10:00", "2026-12-22"])

    def trades(n, wl):
        return [lot(rng.choice("abz"), currency=rng.choice(["USD", "THB", None]), market=rng.choice(["US", "TH"]),
                    acc_currency=rng.choice(["USD", "THB", None, "USDT"]), volume=rng.uniform(0, 90),
                    price_entry=rng.uniform(1, 300), amount=rng.choice([None, 0, 999.99]),
                    fee_entry=rng.choice([None, 0, 1.07]), pnl_amount=rng.uniform(-500, 500),
                    exchange_rate=rng.choice([None, 1.0, 34.2]), exit_exchange_rate=rng.choice([None, 31.9]),
                    date_entry=day(), date_exit=day(), win_loss=wl) for _ in range(n)]

    for base in ("THB", "USD"):
        out = summary(
            [account("a", income_thb=321.0, cash_fx=-12.3), account("b", "USD")], base,
            closed=trades(80, "W"), opened=trades(30, "P"),
            dividends=[{"account_id": rng.choice("abz"), "total_received": rng.choice([None, 12.34]),
                        "currency": rng.choice([None, "USD"]), "acc_currency": rng.choice(["THB", "USD"]),
                        "pay_date": day(), "ex_date": "2026-02-02"} for _ in range(20)],
            adjustments=[{"account_id": rng.choice("ab"), "amount": rng.uniform(-99, 99),
                          "currency": rng.choice([None, "USD"]), "date": day()} for _ in range(9)],
            options_open=[{"account_id": "a", "market_value_base": 5.5, "cost_basis_base": 4.4,
                           "unrealized_pnl_base": 1.1, "delta_notional_base": None, "cost_basis_native": 0.13,
                           "currency": "USD", "entry_date": "2026-01-02"}],
            options_closed=[{"account_id": rng.choice("ab"), "realized_pnl": rng.uniform(-50, 50), "currency": "USD",
                             "exit_date": day(), "expiry": "2026-07-17"} for _ in range(12)])
        assert len(out["accounts"]) == 2   # account z is not in this book


@pytest.mark.skipif(book_core._native is None, reason="bt_native not built")
def test_a_refused_payload_falls_back_to_the_twin(monkeypatch, caplog):
    class Refuses:
        @staticmethod
        def value_book(_):
            raise ValueError("bad payload")
    monkeypatch.setattr(book_core, "_native", Refuses)
    assert book_core.value_book([stock()], [], 0.0, "USD")["totals"]["nav"] == 1100
    assert "the Python twin does" in caplog.text


def test_a_database_without_fx_rates_falls_back_to_the_twin(monkeypatch):
    import sqlite3
    from contextlib import contextmanager

    import db

    @contextmanager
    def empty_db():
        yield sqlite3.connect(":memory:")

    monkeypatch.setattr(db, "get_db", empty_db)
    lot = book_core.stock_json({"symbol": "AAA", "currency": "THB", "volume": 10, "price_entry": 90.0}, "AAA.BK", 100.0)
    assert book_core.value_book([lot], [], 500.0, "THB")["totals"]["nav"] == 1500
