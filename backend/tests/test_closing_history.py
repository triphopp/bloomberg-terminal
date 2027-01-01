"""The history of the closes (closing_history.py): every close, unlock and take-back
stays readable, and saying what a gap was made of moves no cash.

Made-up accounts and amounts.
"""
import importlib

import pytest

from sub_port import gap_note, split_cash_note, split_gap_note
from tests.test_broker_opening import AFTER, BEFORE, LIVE, O, _account, _buy, _set, env, two  # noqa: F401

A, B2 = "1000001", "1000002"


@pytest.fixture()
def H(env):  # noqa: F811
    import closing_history
    env[0].init_audit_layer()
    return importlib.reload(closing_history)


def _entries(env, H, account="us"):  # noqa: F811
    with env[0].get_db() as c:
        return H.history(c, account)["entries"]


def test_one_close(env, H):  # noqa: F811
    _set(env)
    [e] = _entries(env, H)
    assert (e["kind"], e["day"], e["state"], e["source_ref"], e["reason"]) == ("CLOSE", O, "locked", "app screen", "")
    assert {b["wallet"]: (b["balance"], b["before"]) for b in e["balances"]} == {
        "USD": ("9000", None), "SAVE": ("5000", None)}
    assert e["gap"] == {"broker_total_thb": 293000, "cash_before_thb": 307000, "adjustment_thb": -14000,
                        "explained": [], "unexplained_thb": -14000, "sub_balances": None}
    assert e["changed"] is None and e["at"].endswith("Z") and "T" in e["at"]


def test_unlock_fix_and_close_again_keeps_both(env, H):  # noqa: F811
    db, _, pv2, B, _ = env
    _set(env)
    with db.get_db() as c:
        B.unlock(c, account_id="us", reason="a buy was never typed")
    assert [(e["kind"], e["state"]) for e in _entries(env, H)] == [("UNLOCK", None), ("CLOSE", "unlocked")]
    _buy(pv2, BEFORE, 1, 500)
    _set(env, usd="9010")
    new, unlock, old = _entries(env, H)
    assert (new["state"], old["state"]) == ("locked", "replaced")
    assert (unlock["kind"], unlock["day"], unlock["reason"]) == ("UNLOCK", O, "a buy was never typed")
    assert old["gap"]["adjustment_thb"] == -14000           # what the first close found is not lost
    assert new["gap"]["broker_total_thb"] == 9010 * 32 + 5000
    usd = next(b for b in new["balances"] if b["wallet"] == "USD")
    assert (usd["before"], usd["balance"]) == ("9000", "9010")
    [x] = new["changed"]["entries"]
    assert (x["action"], x["table"], x["day"], x["label"]) == ("INSERT", "trades", BEFORE, "AAPL 1 @ 500")
    assert new["changed"]["count"] == 1
    a = _account(pv2)
    assert a["cash_base"] == 9010 * LIVE + 5000             # the kept row is in no figure
    assert a["cash_adjustment_base"] == new["gap"]["adjustment_thb"]


def test_what_was_changed_between_two_closes(env, H):  # noqa: F811
    db, _, pv2, B, _ = env
    _set(env)
    later = _buy(pv2, AFTER, 2, 120)                        # after the close: not one of its entries
    with db.get_db() as c:
        B.unlock(c, account_id="us", reason="fix")
        c.execute("UPDATE cash_ledger SET investment = 341000 WHERE id = 'd1'")
        c.execute("UPDATE cash_ledger SET note = 'words only' WHERE id = 'd1'")
        c.execute("INSERT INTO dividends (id, account_id, asset, ex_date, pay_date, total_received, currency) "
                  "VALUES ('v1','us','AAPL',?,?,12.5,'USD')", (BEFORE, O))
        c.execute("INSERT INTO dividends (id, account_id, asset, ex_date, pay_date, total_received, currency) "
                  "VALUES ('v2','us','AAPL',?,?,12.5,'USD')", (BEFORE, AFTER))
        c.execute("DELETE FROM dividends WHERE id = 'v1'")
        c.execute("UPDATE trades SET price_entry = 101 WHERE date_entry = ?", (BEFORE,))   # re-averaged
        c.execute("UPDATE trades SET volume = 3 WHERE id = ?", (later,))
    _set(env)
    got = _entries(env, H)[0]["changed"]
    assert [(x["action"], x["table"], x["day"], x["label"]) for x in got["entries"]] == [
        ("UPDATE", "cash_ledger", "2026-01-05", "+341,000.00 THB"),
        ("INSERT", "dividends", O, "AAPL 12.50 USD"), ("DELETE", "dividends", O, "AAPL 12.50 USD")]
    [f] = got["entries"][0]["fields"]
    assert f["field"] == "investment" and (float(f["old"]), float(f["new"])) == (340000, 341000)


def test_an_option_trade_is_named_by_its_contract(env, H):  # noqa: F811
    db = env[0]
    row = {"contract_id": "c1", "action": "BUY", "quantity": 10.0, "price": 2.5}
    with db.get_db() as c:
        c.execute("INSERT INTO option_contracts (contract_id, occ_symbol, underlying, expiry, strike, option_type) "
                  "VALUES ('c1','X','AAPL','2026-07-17',200,'call')")
        assert H._label(c, "option_trades", row) == "BUY AAPL 2026-07-17 200 call 10 @ 2.5"
        assert H._label(c, "option_trades", {**row, "contract_id": "gone"}) == "BUY gone 10 @ 2.5"


def test_closing_again_without_an_unlock_shows_no_unlock(env, H):  # noqa: F811
    _set(env); _set(env, usd="9100"); _set(env, usd="9200")
    rows = _entries(env, H)
    assert [(e["kind"], e["state"]) for e in rows] == [("CLOSE", "locked"), ("CLOSE", "replaced"), ("CLOSE", "replaced")]
    assert [e["gap"]["broker_total_thb"] for e in rows] == [9200 * 32 + 5000, 9100 * 32 + 5000, 9000 * 32 + 5000]


@pytest.mark.parametrize("unlocked_first", [False, True])
def test_a_close_taken_back(env, H, unlocked_first):  # noqa: F811
    db, _, pv2, B, _ = env
    _set(env)
    with db.get_db() as c:
        if unlocked_first:
            B.unlock(c, account_id="us", reason="look")
    with db.get_db() as c:
        B.remove(c, account_id="us", reason="wrong: account")
    rows = _entries(env, H)
    assert [e["kind"] for e in rows] == ["TAKE_BACK", *(["UNLOCK"] if unlocked_first else []), "CLOSE"]
    assert rows[0]["reason"] == "wrong: account" and rows[-1]["state"] == "taken_back"
    assert rows[-1]["gap"]["adjustment_thb"] == -14000
    assert _account(pv2)["cash_base"] == 307000
    _set(env)                                               # the same day, set once more
    assert [(e["kind"], e["state"]) for e in _entries(env, H)][0] == ("CLOSE", "locked")
    assert _entries(env, H)[-1]["state"] == "taken_back"


def test_a_row_replaced_before_it_was_kept_has_no_gap(env, H):  # noqa: F811
    _set(env); _set(env, usd="9100")
    with env[0].get_db() as c:
        c.execute("DELETE FROM cash_adjustments WHERE id LIKE '%:was:%'")
    new, old = _entries(env, H)
    assert new["gap"]["broker_total_thb"] == 9100 * 32 + 5000 and old["gap"] is None


def test_explaining_the_gap_moves_no_cash_and_needs_no_unlock(env, H):  # noqa: F811
    db, _, pv2, _, _ = env
    _set(env)
    before = _account(pv2)
    with db.get_db() as c:
        got = H.set_details(c, account_id="us", as_of=O, explained=[
            {"label": " a fee  never typed ", "amount_thb": -15000.10}, {"label": "interest (Q2) | 1%", "amount_thb": "900"}])
    assert got["explained"] == [{"label": "a fee never typed", "amount_thb": -15000.1},
                                {"label": "interest (Q2) | 1%", "amount_thb": 900}]
    assert got["unexplained_thb"] == 100.1
    assert _account(pv2) == before
    assert _entries(env, H)[0]["gap"] == got
    _set(env, usd="9100")                                   # a new gap: the old words stay with the old close
    new, old = _entries(env, H)
    assert new["gap"]["explained"] == [] and old["gap"] == got
    with db.get_db() as c:
        assert H.set_details(c, account_id="us", as_of=O, explained=[])["explained"] == []


@pytest.mark.parametrize("item", [{"label": "", "amount_thb": 1}, {"label": "x", "amount_thb": 0},
                                  {"label": "x", "amount_thb": None}, {"label": "x", "amount_thb": "nan"},
                                  {"label": "x" * 201, "amount_thb": 1}])
def test_a_line_needs_words_and_an_amount(env, H, item):  # noqa: F811
    db, L, _, _, _ = env
    _set(env)
    with db.get_db() as c, pytest.raises(L.LedgerError) as e:
        H.set_details(c, account_id="us", as_of=O, explained=[item])
    assert e.value.code == "CLOSING_BAD_ITEM"


def test_only_a_close_that_stands_can_be_explained(env, H):  # noqa: F811
    db, L, _, _, _ = env
    with db.get_db() as c, pytest.raises(L.LedgerError) as e:
        H.set_details(c, account_id="us", as_of=O, explained=[])
    assert e.value.code == "CLOSING_UNKNOWN"


def test_the_note_is_read_back_as_written():
    items = [("dividend = 90% [net]", "4000"), ("fee", "-250.25")]
    note = f"[1=5.00~1.00; 2=6.00~2.00] {gap_note('set from the broker: app', items)}"
    subs, text = split_cash_note(note)
    assert set(subs) == {"1", "2"}
    assert split_gap_note(text) == ("set from the broker: app", [(items[0][0], "4000.00"), items[1]])
    assert split_gap_note("Gap: none") == ("Gap: none", []) and gap_note("x", []) == "x"


# ── sub-accounts ─────────────────────────────────────────────────────────────
def _thai(env):  # noqa: F811
    """Two sub-accounts with one lot each, one sold and one bought after O."""
    db, _, pv2, _, _ = env

    def buy(sub, day, volume, price, symbol):
        return pv2.create_trade(pv2.TradeIn(account_id="th", symbol=symbol, date_entry=day, price_entry=price, volume=volume,
                                            currency="THB", market="TH", fee_entry=0, note=f"TH ({sub})"))["id"]
    buy(A, BEFORE, 100, 50, "PTT"); buy(B2, BEFORE, 100, 20, "AOT")
    return buy


def _close(env, H, **kw):  # noqa: F811
    db, _, _, B, _ = env
    with db.get_db() as c:
        return B.set_opening(c, account_id="th", as_of=O, source_ref="app",
                             balances=[{"wallet": "THB", "currency": "THB", "balance": "43100"}], **kw)


def test_sub_account_balances_start_at_the_close_and_move_with_later_entries(env, H):  # noqa: F811
    db, _, pv2, _, _ = env
    buy = _thai(env)
    _close(env, H)
    buy(A, AFTER, 10, 50, "PTT")                            # typed before the split is stated
    with db.get_db() as c:
        got = H.set_details(c, account_id="th", as_of=O, sub_balances={A: 43000, B2: 100})
    assert got["sub_balances"] == {A: 43000, B2: 100}
    cash = _account(pv2, account="th")["sub_cash"]
    assert cash["balances"] == {A: 42500, B2: 100} and cash["unassigned"] == 0 and cash["day"] == O
    with db.get_db() as c:                                  # explaining it later leaves the split alone
        H.set_details(c, account_id="th", as_of=O, explained=[{"label": "fee", "amount_thb": -5}])
    assert _account(pv2, account="th")["sub_cash"] == cash
    buy(B2, AFTER, 1, 20, "AOT")
    assert _account(pv2, account="th")["sub_cash"]["balances"] == {A: 42500, B2: 80}


def test_sub_balances_go_in_with_the_close_and_leave_with_it(env, H):  # noqa: F811
    db, _, pv2, B, _ = env
    _thai(env)
    _close(env, H, sub_balances={A: 43000, B2: 100})
    assert _account(pv2, account="th")["sub_cash"]["balances"] == {A: 43000, B2: 100}
    from routers import cash
    assert len(cash.list_cash_adjustments(account_id="th")) == 1
    _close(env, H, sub_balances={A: 42000, B2: 1100})
    assert len(cash.list_cash_adjustments(account_id="th")) == 1     # the replaced one is not an edit
    assert _account(pv2, account="th")["sub_cash"]["balances"] == {A: 42000, B2: 1100}
    with db.get_db() as c:
        B.remove(c, account_id="th", reason="x")
    assert _account(pv2, account="th")["sub_cash"] is None


@pytest.mark.parametrize("subs", [{A: 43100}, {A: 43000, B2: 99}, {A: 43000, "9": 100}, {A: float("nan"), B2: 1}])
def test_sub_balances_name_every_one_and_add_up(env, H, subs):  # noqa: F811
    _thai(env)
    with pytest.raises(env[1].LedgerError) as e:
        _close(env, H, sub_balances=subs)
    assert e.value.code == "OPENING_BAD_SUBS"


def test_the_other_machine_reads_the_same_history(env, H, two):  # noqa: F811
    on, sync = two
    on("A"); _set(env); _set(env, usd="9100")
    with env[0].get_db() as c:
        H.set_details(c, account_id="us", as_of=O, explained=[{"label": "fee", "amount_thb": -7}])
    a, b = sync()
    assert a == b and a[1] == 0
    on("A"); x = _entries(env, H)
    on("B"); y = _entries(env, H)
    assert x == y and [e["state"] for e in x] == ["locked", "replaced"]


def test_routes_match_their_models(env, H):  # noqa: F811
    import api_schemas
    import routers.ledger as R
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    importlib.reload(R)
    app = FastAPI()
    app.include_router(R.router)
    client = TestClient(app)
    _set(env); _buy(env[2], AFTER, 1, 10); _set(env, usd="9100")
    url = "/api/v2/ledger/broker-opening"
    seen = client.put(f"{url}/details", json={"account_id": "us", "as_of": O,
                                              "explained": [{"label": "fee", "amount_thb": -7}]})
    assert seen.status_code == 200
    api_schemas.ClosingGap.model_validate(seen.json())
    out = api_schemas.ClosingHistoryOut.model_validate(client.get(f"{url}/history?account_id=us").json())
    assert len(out.entries) == 2
