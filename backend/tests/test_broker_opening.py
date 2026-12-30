"""Cash set from the broker (broker_opening.py): one set of data, the broker's
balance from the opening day on, the gap an adjustment and never a return.

Made-up accounts and amounts.
"""
import importlib
from datetime import date

import pytest

import book_summary
import nav_history
import portfolio_options
from routers import cash

O = "2026-06-01"        # Monday: the opening day
BEFORE = "2026-05-04"
AFTER = "2026-06-02"
LATER = "2026-06-03"
RATES = {"2026-01-05": 34.0, BEFORE: 33.0, O: 32.0, AFTER: 32.5, LATER: 33.0}
LIVE = 35.0


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "opening.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer()
    import portfolio_currency
    importlib.reload(portfolio_currency)
    import ledger_backfill
    importlib.reload(ledger_backfill)
    import ledger
    importlib.reload(ledger)
    import period_lock
    importlib.reload(period_lock)
    import broker_opening
    importlib.reload(broker_opening)
    import book_core
    importlib.reload(book_core)
    import routers.portfolio_v2 as pv2
    importlib.reload(pv2)
    monkeypatch.setattr(portfolio_currency, "_ensure_history_once", lambda conn=None: None)
    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: LIVE)
    monkeypatch.setattr(book_core, "live_usd_thb", lambda: LIVE)
    monkeypatch.setattr(pv2, "_get_thb_per_usd", lambda: LIVE)
    monkeypatch.setattr(book_summary, "live_usd_thb", lambda: LIVE)
    for module in (pv2, portfolio_options):
        monkeypatch.setattr(module, "open_option_positions", lambda *a, **k: [])
    monkeypatch.setattr(portfolio_options, "closed_option_positions", lambda *a, **k: [])
    with db.get_db() as c:
        c.execute("DELETE FROM fx_rates")
        for d, r in RATES.items():
            c.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,'USD','THB',?,'t')", (d, r))
            c.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,'THB','USD',?,'t')", (d, 1 / r))
        c.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('us','US','USD')")
        c.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('th','TH','THB')")
        c.execute("INSERT INTO cash_ledger (id, account_id, date, investment) VALUES ('d1','us','2026-01-05',340000)")
        c.execute("INSERT INTO cash_ledger (id, account_id, date, investment) VALUES ('d2','th','2026-01-05',50000)")
    # $1,000 of stock bought before the opening: derived cash 340,000 - 33,000.
    _buy(pv2, BEFORE, 10, 100)
    return db, ledger, pv2, broker_opening, book_core


def _buy(pv2, day, volume, price, account="us", symbol="AAPL"):
    return pv2.create_trade(pv2.TradeIn(account_id=account, symbol=symbol, date_entry=day, price_entry=price,
                                        volume=volume, currency="USD", market="US", fee_entry=0))["id"]


def _set(env, day=O, usd="9000", thb="5000", account="us"):
    db, _, _, B, _ = env
    with db.get_db() as c:
        return B.set_opening(c, account_id=account, as_of=day, source_ref="app screen", balances=[
            {"wallet": "USD", "currency": "USD", "balance": usd}, {"wallet": "SAVE", "currency": "THB", "balance": thb}])


def _account(pv2, base="THB", account="us"):
    return next(a for a in pv2.get_summary(base_currency=base)["accounts"] if a["account"]["id"] == account)


def _snapshots(db, rows, account="us", at=None):
    """(day, holdings, open cost, realized) as the observed layer keeps them,
    written down now or `at` a moment."""
    with db.get_db() as c:
        for day, value, cost, realized in rows:
            c.execute("""INSERT INTO portfolio_nav_snapshots (snapshot_date, account_id, total_value, open_cost_basis,
                         unrealized_pnl, realized_pnl, invested_capital, dividends, source, created_at)
                         VALUES (?,?,?,?,0,?,0,0,'live',COALESCE(?, datetime('now','+1 minute')))""",
                      (day, account, value, cost, realized, at))


def test_cash_starts_from_the_broker_and_moves_with_the_trades(env):
    db, L, pv2, B, _ = env
    assert _account(pv2)["cash_base"] == 340000 - 33000
    r = _set(env)
    assert r["cash_before_thb"] == 307000 and r["broker_total_thb"] == 9000 * 32 + 5000
    assert r["adjustment_thb"] == 293000 - 307000 and r["starts_journal"]
    a = _account(pv2)
    # Dollars stay dollars: 9,000 at today's rate, not at the opening's.
    assert a["cash_base"] == 9000 * LIVE + 5000 and a["cash_opening_day"] == O
    assert a["cash_base"] == pytest.approx(a["cash_derived_base"] + a["cash_adjustment_base"] + a["cash_fx_base"])
    assert _account(pv2, "USD")["cash_base"] == pytest.approx(9000 + 5000 / LIVE, abs=0.01)
    _buy(pv2, AFTER, 5, 200)
    assert _account(pv2)["cash_base"] == 8000 * LIVE + 5000
    with db.get_db() as c:
        c.execute("INSERT INTO cash_ledger (id, account_id, date, investment) VALUES ('d3','us',?,1000)", (LATER,))
    assert _account(pv2)["cash_base"] == 8000 * LIVE + 6000
    assert _account(pv2, account="th")["cash_base"] == 50000      # the other account is as it was


def test_history_before_is_unchanged_and_the_gap_is_not_a_return(env):
    db, _, pv2, _, _ = env
    # Holdings flat in dollars, 10 shares at 100, so any return is FX.
    _snapshots(db, [(BEFORE, 33000, 33000, 0), (O, 32000, 33000, 0), (AFTER, 32500, 33000, 0)])
    old = {r["snapshot_date"]: r["nav_with_cash"] for r in nav_history.history("us", 30, "observed")}
    _set(env)
    rows = nav_history.history("us", 30, "observed")
    new = {r["snapshot_date"]: r for r in rows}
    assert new[BEFORE]["nav_with_cash"] == old[BEFORE]
    assert new[O]["cash_balance"] == 293000 and new[O]["cash_adjustment"] == -14000
    assert new[AFTER]["cash_balance"] == 9000 * 32.5 + 5000
    pts = {p["date"]: p for p in nav_history.index("us", 30, "", "THB", "observed")["points"]}
    value, first = _index(pts[O]), _index(pts[BEFORE])
    # The day of the opening returns only what the shares did: -1,000 on 340,000.
    assert value / first == pytest.approx(1 - 1000 / 340000, abs=1e-4)


def _index(point):
    return next(v for k, v in point.items() if "index" in k and isinstance(v, (int, float)))


def _restated(db, rows, book="us"):
    with db.get_db() as c:
        for day, value, cost, realized in rows:
            c.execute("INSERT INTO nav_restated (book, snapshot_date, total_value, open_cost_basis, unrealized_pnl, "
                      "realized_pnl, unpriced_lots, built_at, trades_version, engine) VALUES (?,?,?,?,0,?,0,'','','t')",
                      (book, day, value, cost, realized))


@pytest.mark.parametrize("basis", ["observed", "restated"])
def test_a_later_buy_that_re_averages_an_old_lot_makes_no_return(env, monkeypatch, basis):
    """5 more shares at $200 lift the old lot's cost from 100 to 133.33 in
    `trades`, so a rebuilt history shows it dearer before the opening too."""
    db, _, pv2, _, _ = env
    import nav_pipeline
    monkeypatch.setattr(nav_pipeline, "restate_if_stale", lambda *a, **k: None)
    _set(env)
    _buy(pv2, AFTER, 5, 200)
    if basis == "observed":
        _snapshots(db, [(BEFORE, 33000, 33000, 0), (O, 32000, 33000, 0), (AFTER, 48750, 65500, 0)])
    else:
        cost = 4000 / 3 * 33
        _restated(db, [(BEFORE, 33000, cost, 0), (O, 32000, cost, 0), (AFTER, 48750, cost + 2000 / 3 * 32.5, 0)])
    rows = nav_history.history("us", 30, basis)
    assert [r["cash_balance"] for r in rows[1:]] == pytest.approx([293000, 8000 * 32.5 + 5000], abs=0.02)
    pts = {p["date"]: p for p in nav_history.index("us", 30, "", "THB", basis)["points"]}
    moved = _index(pts[O]) / _index(pts[BEFORE]) - 1
    assert moved == pytest.approx(-1000 / rows[0]["nav_with_cash"], abs=1e-5)


def test_a_trade_typed_after_the_days_nav_was_written_is_still_cash_in_it(env):
    """That day's snapshot has no such shares, so their price is still cash there."""
    db, _, pv2, _, _ = env
    _set(env)
    _buy(pv2, AFTER, 5, 200)               # typed today, long after 2 June
    with db.get_db() as c:                 # the journal has run since the opening day
        c.execute("UPDATE portfolio_accounts SET ledger_cutover_at = '2026-06-01 00:00:00' WHERE id='us'")
    _snapshots(db, [(O, 32000, 33000, 0), (AFTER, 32500, 33000, 0)], at=AFTER + " 17:05:00")
    assert nav_history.history("us", 30, "observed")[-1]["cash_balance"] == 9000 * 32.5 + 5000


def test_live_cash_equals_the_history_of_the_same_day(env):
    db, _, pv2, _, _ = env
    _set(env)
    _buy(pv2, AFTER, 5, 200)
    today = date.today().isoformat()
    with db.get_db() as c:
        c.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,'USD','THB',?,'t')", (today, LIVE))
    _snapshots(db, [(today, 0, 33000 + 32500, 0)])
    assert nav_history.history("us", 5, "observed")[-1]["cash_balance"] == _account(pv2)["cash_base"]
    # Restated or observed, one account or the book: the same gain is added.
    _snapshots(db, [(today, 0, 33000 + 32500, 0)], account="all")
    assert nav_history.history(None, 5, "observed")[-1]["cash_balance"] == _account(pv2)["cash_base"] + 50000


def test_a_lot_held_over_the_opening_keeps_its_cost_and_its_sale_is_later(env):
    db, _, pv2, _, _ = env
    _set(env)
    with db.get_db() as c:
        tid, cost = c.execute("SELECT id, price_entry FROM trades").fetchone()
    pv2.sell_position(pv2.SellIn(trade_id=tid, sell_volume=10, sell_price=130, sell_date=AFTER, commission=0))
    with db.get_db() as c:
        t = dict(c.execute("SELECT * FROM trades WHERE id = ?", (tid,)).fetchone())
    assert (t["price_entry"], t["date_entry"], t["date_exit"], t["pnl_amount"]) == (cost, BEFORE, AFTER, 300)
    assert _account(pv2)["cash_base"] == pytest.approx(10300 * LIVE + 5000)


def test_old_entries_are_locked_and_a_reason_does_not_book_them_today(env):
    db, L, pv2, B, _ = env
    _set(env)
    with pytest.raises(L.LedgerError) as e:
        _buy(pv2, BEFORE, 1, 50)
    assert e.value.code == "PERIOD_LOCKED"
    for reason in (None, "typed late"):
        with L.correction(reason), pytest.raises(L.LedgerError) as e:
            with db.get_db() as c:
                c.execute("INSERT INTO dividends (id, account_id, asset, pay_date, total_received, currency, created_at) "
                          "VALUES ('v1','us','AAPL',?,12,'USD','2999-01-01 00:00:00')", (BEFORE,))
        assert e.value.code == "PERIOD_LOCKED"
        with L.correction(reason), pytest.raises(L.LedgerError):
            _buy(pv2, BEFORE, 1, 50)
    assert _account(pv2)["cash_base"] == 9000 * LIVE + 5000


def test_unlock_fix_and_set_again(env):
    db, L, pv2, B, _ = env
    _set(env)
    with db.get_db() as c:
        B.unlock(c, account_id="us", reason="a buy was never typed")
        assert not B.overview(c)["accounts"][1]["locked"]
    _buy(pv2, BEFORE, 1, 500)
    assert _account(pv2)["cash_base"] == 9000 * LIVE + 5000     # the broker's figure already had it
    with db.get_db() as c:
        assert "L11_OPENING_NOT_AGREED" in {f["code"] for f in L.check(c, "us")["findings"]}
    r = _set(env)
    assert r["replaces"] and r["adjustment_thb"] == 293000 - (307000 - 16500)
    with db.get_db() as c:
        assert c.execute("SELECT COUNT(*) FROM cash_adjustments").fetchone()[0] == 1
        assert B.overview(c)["accounts"][1]["locked"]
        assert "L11_OPENING_NOT_AGREED" not in {f["code"] for f in L.check(c, "us")["findings"]}
    assert _account(pv2)["cash_base"] == 9000 * LIVE + 5000


def test_remove_puts_everything_back(env):
    db, L, pv2, B, _ = env
    _set(env)
    _buy(pv2, AFTER, 1, 100)
    with db.get_db() as c:
        B.remove(c, account_id="us", reason="wrong day")
        assert L.mode(c, "us") == "LEGACY" and B.openings(c, ["us"]) == {}
    a = _account(pv2)
    assert a["cash_base"] == 307000 - 3250 and a["cash_opening_day"] is None
    _buy(pv2, BEFORE, 1, 100)            # nothing is locked any more
    _set(env, day=AFTER, usd="8000")     # and another day can be used
    assert _account(pv2)["cash_base"] == 8000 * LIVE + 5000


def test_the_next_year_starts_from_the_first_ones_cash(env):
    db, _, pv2, B, _ = env
    _set(env)
    r = _set(env, day=LATER, usd="8990", thb="5000")
    assert r["cash_before_thb"] == 9000 * 33 + 5000 and r["adjustment_thb"] == -330
    assert not r["starts_journal"]
    assert _account(pv2)["cash_base"] == 8990 * LIVE + 5000
    with db.get_db() as c, pytest.raises(Exception, match="earlier day"):
        B.set_opening(c, account_id="us", as_of=O, source_ref="x", balances=[{"wallet": "USD", "balance": 1},
                                                                             {"wallet": "SAVE", "balance": 1}])


def test_journal_only_entries_a_deposit_is_a_flow_a_fee_and_a_conversion_are_not(env):
    db, L, pv2, _, _ = env
    _set(env)
    with db.get_db() as c:
        L.post_cash(c, account_id="us", type="DEPOSIT", amount=2000, trade_date=AFTER, currency="THB", wallet="SAVE")
        L.post_cash(c, account_id="us", type="FEE", amount=10, trade_date=AFTER, currency="USD")
        L.post_fx_convert(c, account_id="us", trade_date=AFTER, from_currency="THB", from_amount=3300,
                          to_currency="USD", to_amount=100, from_wallet="SAVE")
    a = _account(pv2)
    assert a["cash_base"] == 9090 * LIVE + 3700
    assert a["cash_adjustment_base"] == -14000 + 2000


def test_preview_writes_nothing_and_answers_the_same(env):
    db, L, pv2, B, _ = env
    args = {"account_id": "us", "as_of": O, "source_ref": "app", "balances": [
        {"wallet": "USD", "currency": "USD", "balance": "9000"}, {"wallet": "SAVE", "currency": "THB", "balance": "5000"}]}

    def everything(c):
        return [c.execute(f"SELECT * FROM {t}").fetchall().__len__() for t in (
            "ledger_events", "ledger_period_close", "cash_adjustments", "ledger_wallets", "ledger_dirty",
            "sync_tombstones", "audit_events")] + [L.mode(c, "us")]
    with db.get_db() as c:
        before = everything(c)
        seen = B.preview(c, **args)
        with pytest.raises(L.LedgerError):
            B.preview(c, **{**args, "source_ref": ""})
    with db.get_db() as c:
        assert everything(c) == before
        assert B.set_opening(c, **args) == seen


@pytest.mark.parametrize("change, code", [
    ({"as_of": "2999-01-01"}, "LEDGER_BAD_DATE"), ({"source_ref": " "}, "LEDGER_NEEDS_EVIDENCE"),
    ({"balances": []}, "OPENING_NEEDS_BALANCE"),
    ({"balances": [{"wallet": "USD", "currency": "USD", "balance": None}]}, "OPENING_NEEDS_BALANCE"),
    ({"balances": [{"wallet": "USD", "currency": "USD", "balance": "NaN"}]}, "OPENING_NEEDS_BALANCE"),
    ({"balances": [{"wallet": "EUR", "currency": "EUR", "balance": 1}]}, "OPENING_BAD_WALLET"),
    ({"balances": [{"wallet": "USD", "currency": "USD", "balance": 1}] * 2}, "OPENING_BAD_WALLET"),
])
def test_what_is_refused(env, change, code):
    db, L, _, B, _ = env
    args = {"account_id": "us", "as_of": O, "source_ref": "app",
            "balances": [{"wallet": "USD", "currency": "USD", "balance": 1}], **change}
    with db.get_db() as c, pytest.raises(L.LedgerError) as e:
        B.set_opening(c, **args)
    assert e.value.code == code


def test_every_known_wallet_has_to_be_stated(env):
    db, L, _, B, _ = env
    _set(env)
    with db.get_db() as c, pytest.raises(L.LedgerError, match="SAVE"):
        B.set_opening(c, account_id="us", as_of=LATER, source_ref="app",
                      balances=[{"wallet": "USD", "balance": "1"}])


def test_the_opening_is_not_undone_by_a_side_door(env):
    from fastapi import HTTPException
    db, L, pv2, _, _ = env
    _set(env)
    with db.get_db() as c:
        eid = c.execute("SELECT id FROM ledger_events WHERE category = ? LIMIT 1", (L.OPENING_CATEGORY,)).fetchone()[0]
        with pytest.raises(L.LedgerError):
            L.reverse(c, eid, "no")
        adj = c.execute("SELECT id FROM cash_adjustments").fetchone()[0]
    with pytest.raises(HTTPException):
        cash.delete_cash_adjustment(adj)
    with pytest.raises(HTTPException):
        cash.reconcile_cash(cash.CashReconcileIn(account_id="us", actual_balance=1, currency="THB", note="x",
                                               category="BROKER_OPENING"))


def test_the_kernel_and_its_twin_agree(env):
    db, _, pv2, B, book_core = env
    _set(env)
    _buy(pv2, AFTER, 5, 200)
    from portfolio_currency import convert_amount  # noqa: F401 — the reloaded module the twin uses
    with db.get_db() as c:
        anchors = B.openings(c, ["us"])["us"]
        days = ["2026-01-01", "2026-01-05", BEFORE, O, AFTER, "2026-06-06"]
        adj = [dict(r) for r in c.execute("SELECT account_id, date, amount, currency FROM cash_adjustments")]
        real_events = B._events
        # A trade typed three days after its date, and one inside the broker's balance typed later.
        B._events = lambda *a: [{**e, "typed": "2026-06-05 10:00:00"} if e["day"] == AFTER else e for e in real_events(*a)] + [
            {"day": BEFORE, "currency": "USD", "amount": -50.0, "typed": "2026-06-05 10:00:00"}]
        seen = [d + " 17:00:00" for d in days]
        fast = B._days_of(c, "us", days, anchors, adj, seen)
        real = book_core.cash_days
        book_core.cash_days = lambda *a, **k: real(*a, force_twin=True, **k)
        try:
            slow = B._days_of(c, "us", days, anchors, adj, seen)
        finally:
            book_core.cash_days, B._events = real, real_events
    for f, s in zip(fast, slow, strict=True):
        assert f["day"] == s["day"] and (f["wallet"] is None) == (s["wallet"] is None)
        assert [f["flows"], f["trades"], f["adjusted"], f["wallet"] or 0] == pytest.approx(
            [s["flows"], s["trades"], s["adjusted"], s["wallet"] or 0], abs=1e-9)
    assert [f["wallet"] for f in fast[:3]] == [None] * 3
    assert [f["wallet"] for f in fast[3:]] == pytest.approx(
        [9050 * 32 + 5000, 9050 * 32.5 + 5000, 8000 * 33 + 5000])


def test_year_end_reminder():
    import broker_opening as B
    assert B.year_end(date(2026, 12, 27), None) is None
    assert B.year_end(date(2026, 12, 28), None) == {"as_of": "2026-12-31", "state": "soon"}
    assert B.year_end(date(2027, 1, 1), "2026-11-30") == {"as_of": "2026-12-31", "state": "due"}
    assert B.year_end(date(2027, 1, 9), "2026-12-31") is None
    assert B.year_end(date(2027, 2, 1), None) is None


def test_routes_match_their_models(env):
    import api_schemas
    import routers.ledger as R
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    importlib.reload(R)
    app = FastAPI()
    app.include_router(R.router)
    client = TestClient(app)
    body = {"account_id": "us", "as_of": O, "source_ref": "app", "balances": [
        {"wallet": "USD", "currency": "USD", "balance": "9000"}, {"wallet": "SAVE", "currency": "THB", "balance": 5000}]}
    seen = client.post("/api/v2/ledger/broker-opening/preview", json=body)
    done = client.post("/api/v2/ledger/broker-opening", json=body)
    assert (seen.status_code, done.status_code) == (200, 201) and seen.json() == done.json()
    api_schemas.BrokerOpeningResult.model_validate(done.json())
    out = api_schemas.BrokerOpeningsOut.model_validate(client.get("/api/v2/ledger/broker-opening").json())
    us = next(a for a in out.accounts if a.account_id == "us")
    assert us.locked and us.openings[0].as_of == O
    assert client.post("/api/v2/ledger/broker-opening/unlock", json={"account_id": "us", "reason": "fix"}).json() == {
        "account_id": "us", "as_of": O, "locked": False}
    assert client.post("/api/v2/ledger/broker-opening/remove", json={"account_id": "us", "reason": "x"}).status_code == 200


# ── two machines (sync/oplog.py through a temp folder) ───────────────────────
@pytest.fixture()
def two(env, tmp_path, monkeypatch):
    """The same book on machines A and B. `on(m)` makes the app read that one."""
    from sync import oplog
    db, _, pv2, _, _ = env
    db.init_audit_layer(); db.init_oplog_layer()
    paths = {"A": db.DB_PATH, "B": tmp_path / "b.db"}
    a, b = db.connect(paths["A"]), db.connect(paths["B"])
    a.backup(b)
    a.close(); b.close()
    root = tmp_path / "cloud" / "oplog"
    root.mkdir(parents=True)

    def on(machine):
        monkeypatch.setattr(db, "DB_PATH", paths[machine])

    def sync():
        out = []
        for m in "ABAB":
            on(m)
            conn = db.connect(paths[m])
            try:
                out.append(oplog.sync_once(conn, m, root))
                state = (oplog.fingerprint(conn),
                         conn.execute("SELECT COUNT(*) FROM sync_conflicts WHERE resolved_at IS NULL").fetchone()[0])
            finally:
                conn.close()
            out[-1]["state"] = state
        assert not any(r["failed"] for r in out)
        return out[-2]["state"], out[-1]["state"]
    return on, sync


def _seen(on, env, machines="AB"):
    out = []
    for m in machines:
        on(m)
        a = _account(env[2])
        out.append((a["cash_base"], a["cash_opening_day"], a["cash_adjustment_base"]))
    return out


def test_an_opening_reaches_the_other_machine_and_so_does_what_follows(env, two):
    db, L, pv2, B, _ = env
    on, sync = two
    on("A"); _set(env)
    a, b = sync()
    assert a == b and a[1] == 0                       # same money tables, nothing to review
    x, y = _seen(on, env)
    assert x == y == (9000 * LIVE + 5000, O, -14000)
    on("B")                                           # locked there too, and it moves with B's own trades
    with pytest.raises(L.LedgerError) as e:
        _buy(pv2, BEFORE, 1, 50)
    assert e.value.code == "PERIOD_LOCKED"
    _buy(pv2, AFTER, 5, 200)
    a, b = sync()
    assert a == b and a[1] == 0
    x, y = _seen(on, env)
    assert x == y and x[0] == 8000 * LIVE + 5000
    on("B")
    with db.get_db() as c:                            # taken back on the machine that did not set it
        B.remove(c, account_id="us", reason="wrong")
    a, b = sync()
    assert a == b and a[1] == 0
    x, y = _seen(on, env)
    assert x == y and x[1:] == (None, 0)


def test_the_same_day_set_on_both_machines_is_not_counted_twice(env, two):
    on, sync = two
    on("A"); _set(env, usd="9000")
    on("B"); _set(env, usd="9100")
    a, b = sync()
    assert a[0] == b[0]
    x, y = _seen(on, env)
    assert x == y and x[0] == 9100 * LIVE + 5000      # the later figure, once
    assert a[1] and b[1]                              # and it is up for review on both
    db, L = env[0], env[1]
    with db.get_db() as c:
        assert "L11_OPENING_NOT_AGREED" in {f["code"] for f in L.check(c, "us")["findings"]}
    on("A"); _set(env, usd="9050")                    # setting it again settles it
    sync()
    x, y = _seen(on, env)
    assert x == y and x[0] == 9050 * LIVE + 5000
    for m in "AB":
        on(m)
        with db.get_db() as c:
            assert L.balance(c, "us", "USD", O) == 9050   # one entry in the journal, not three


def test_an_old_trade_typed_offline_on_the_other_machine_leaves_the_cash_alone(env, two):
    db, L, pv2, _, _ = env
    on, sync = two
    on("A"); _set(env)
    on("B"); _buy(pv2, BEFORE, 1, 50)                 # B has not heard of the opening
    a, b = sync()
    assert a[0] == b[0]
    x, y = _seen(on, env)
    assert x == y and x[0] == 9000 * LIVE + 5000      # the broker's figure already had it
