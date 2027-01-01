"""
Cash reconciliation: idle cash stays DERIVED from the trade log, and a user's
EDIT is stored as an offset so later trades keep moving the balance.

The bug this guards: NAV charted holdings only, so every sale looked like money
vanishing and every buy like it came back.
"""
import importlib

import pytest

import book_returns
import book_summary
import nav_history
import portfolio_currency
import portfolio_options
import position_quotes
from routers import cash, positions


@pytest.fixture()
def pv2(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "cash.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer()
    import portfolio_currency
    importlib.reload(portfolio_currency)
    import routers.portfolio_v2 as mod
    importlib.reload(mod)
    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: 35.0)
    monkeypatch.setattr(portfolio_options, "open_option_positions", lambda *a, **k: [])
    monkeypatch.setattr(portfolio_options, "closed_option_positions", lambda *a, **k: [])
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO portfolio_accounts (id, name, currency) VALUES ('acc', 'ACC', 'THB')"
        )
        # 100k deposited, one open lot costing 30k → derived cash 70k.
        conn.execute(
            "INSERT INTO cash_ledger (id, account_id, date, investment) "
            "VALUES ('c1', 'acc', '2026-01-01', 100000)"
        )
        conn.execute(
            """INSERT INTO trades (id, account_id, symbol, date_entry, price_entry, volume,
                                   amount, currency, win_loss, market)
               VALUES ('t1', 'acc', 'PTT', '2026-01-02', 30, 1000, 30000, 'THB', 'P', 'TH')"""
        )
    return mod, db


def _acct(summary):
    return summary["accounts"][0]


def test_derived_cash_without_adjustment(pv2):
    mod, _ = pv2
    s = book_summary.summary(base_currency="THB")
    assert _acct(s)["cash_base"] == 70000
    assert _acct(s)["cash_adjustment_base"] == 0
    assert _acct(s)["cash_reconciled_at"] is None
    assert s["cash_is_estimate"] is True


def test_reconcile_stores_offset_and_keeps_deriving(pv2):
    mod, db = pv2
    res = cash.reconcile_cash(cash.CashReconcileIn(
        account_id="acc", actual_balance=69500, currency="THB", date="2026-02-01", note="fees",
    ))
    assert res["amount"] == -500
    s = book_summary.summary(base_currency="THB")
    assert _acct(s)["cash_base"] == 69500
    assert _acct(s)["cash_derived_base"] == 70000
    assert _acct(s)["cash_reconciled_at"] == "2026-02-01"
    assert s["cash_is_estimate"] is False

    # Selling the lot for 33k: cash must rise by the proceeds, offset preserved.
    with db.get_db() as conn:
        conn.execute(
            "UPDATE trades SET win_loss='W', date_exit='2026-03-01', price_exit=33, "
            "pnl_amount=3000 WHERE id='t1'"
        )
    s = book_summary.summary(base_currency="THB")
    assert _acct(s)["cash_base"] == pytest.approx(102500)

    # A second reconcile stacks on the first rather than replacing it.
    res = cash.reconcile_cash(cash.CashReconcileIn(
        account_id="acc", actual_balance=102000, currency="THB",
    ))
    assert res["amount"] == -500
    assert book_summary.summary(base_currency="THB")["accounts"][0]["cash_base"] == 102000

    # Undo restores the previous balance.
    cash.delete_cash_adjustment(res["id"])
    assert book_summary.summary(base_currency="THB")["accounts"][0]["cash_base"] == 102500


def _store_rates(conn, rates):
    """Both directions, from before the first lot: with a rate missing, the Python twin fetches the real history."""
    conn.executemany("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,?,?,?,'t')",
                     [row for day, r in rates for row in ((day, "USD", "THB", r), (day, "THB", "USD", 1 / r))])


def test_reconcile_in_usd_converts(pv2):
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute("DELETE FROM fx_rates")
        _store_rates(conn, [("2026-01-01", 35.0)])
    # The baht cash at the live rate, though the lot was bought at another one.
    assert _acct(book_summary.summary(base_currency="USD"))["cash_base"] == 2000
    res = cash.reconcile_cash(cash.CashReconcileIn(
        account_id="acc", actual_balance=1990, currency="USD",
    ))
    assert res["amount"] == -10
    assert _acct(book_summary.summary(base_currency="USD"))["cash_base"] == 1990
    # Seen from THB the offset is worth amount x the rate of its day.
    assert _acct(book_summary.summary(base_currency="THB"))["cash_adjustment_base"] == -350


@pytest.mark.parametrize("day, booked_at", [("2026-02-02", 32.0), (None, 34.0)])
def test_a_dollar_reconcile_lands_in_both_views_and_stays(pv2, monkeypatch, day, booked_at):
    # The offset is held at the rate of its own day, the screen is at the live one (35).
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute("DELETE FROM fx_rates")
        _store_rates(conn, [("2026-01-01", 35.0), ("2026-02-02", 32.0), ("2026-03-02", 34.0)])
    cash.reconcile_cash(cash.CashReconcileIn(account_id="acc", actual_balance=1990, currency="USD", date=day))
    thb, usd = (_acct(book_summary.summary(base_currency=c)) for c in ("THB", "USD"))
    assert usd["cash_base"] == pytest.approx(1990, abs=0.01)
    assert thb["cash_base"] == pytest.approx(1990 * 35, abs=0.35)
    with db.get_db() as conn:
        amount = conn.execute("SELECT amount FROM cash_adjustments").fetchone()[0]
    assert thb["cash_adjustment_base"] == pytest.approx(amount * booked_at, abs=0.01)
    # The dollar moves: the baht cash of an account without a dollar wallet does not.
    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: 36.0)
    assert _acct(book_summary.summary(base_currency="THB"))["cash_base"] == thb["cash_base"]


def test_nav_history_adds_cash_so_a_sale_is_flat(pv2):
    mod, db = pv2
    with db.get_db() as conn:
        rows = [
            # Holding: 30k cost, marked at 33k, 70k idle cash.
            ("acc", "2026-02-27", 33000, 30000, 3000, 0, 100000, 0),
            # Sold at 33k: holdings gone, realized +3k.
            ("acc", "2026-03-02", 0, 0, 0, 3000, 100000, 0),
        ]
        conn.executemany(
            """INSERT INTO portfolio_nav_snapshots
                   (account_id, snapshot_date, total_value, open_cost_basis,
                    unrealized_pnl, realized_pnl, invested_capital, dividends)
               VALUES (?,?,?,?,?,?,?,?)""",
            rows,
        )
        conn.execute(
            "INSERT INTO cash_adjustments (id, account_id, date, amount, currency) "
            "VALUES ('a1', 'acc', '2026-03-01', -500, 'THB')"
        )
    hist = nav_history.history(account_id="acc", days=30)
    assert [h["nav_with_cash"] for h in hist] == [103000, 102500]
    # Adjustment applies only from its effective date forward.
    assert hist[0]["cash_balance"] == 70000
    assert hist[1]["cash_balance"] == 102500


def test_withdrawal_after_capture_still_shows_on_its_date(pv2):
    """The snapshot froze invested capital on capture day. A withdrawal typed in
    afterwards (or backdated) must still land on its own date — as a flow, not
    a loss — and a cash EDIT offset must not be reported as a deposit."""
    mod, db = pv2
    with db.get_db() as conn:
        # Both snapshots were captured BEFORE the withdrawal was recorded:
        # invested_capital is 100k in each.
        conn.executemany(
            """INSERT INTO portfolio_nav_snapshots
                   (account_id, snapshot_date, total_value, open_cost_basis,
                    unrealized_pnl, realized_pnl, invested_capital, dividends)
               VALUES (?,?,?,?,?,?,?,?)""",
            [("acc", "2026-03-01", 30000, 30000, 0, 0, 100000, 0),
             ("acc", "2026-03-02", 30000, 30000, 0, 0, 100000, 0),
             ("acc", "2026-03-03", 30000, 30000, 0, 0, 100000, 0)],
        )
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, investment, entry_type) "
                     "VALUES ('w1', 'acc', '2026-03-02', -20000, 'WITHDRAW')")
        conn.execute("INSERT INTO cash_adjustments (id, account_id, date, amount, currency) "
                     "VALUES ('a1', 'acc', '2026-03-03', -500, 'THB')")
    hist = nav_history.history(account_id="acc", days=30)
    assert [h["invested_capital"] for h in hist] == [100000, 80000, 80000]
    assert hist[1]["invested_stored"] == 100000

    idx = nav_history.index(account_id="acc", days=30, benchmark="SPY", base_currency="THB")
    pts = idx["points"]
    assert [p["capital_flow"] for p in pts] == [0, -20000, 0]
    assert [p["adjustment_flow"] for p in pts] == [0, 0, -500]
    # Neither the withdrawal nor the offset is performance.
    assert idx["port_twr_pct"] == 0
    assert idx["net_capital_flow"] == -20000


def test_backfilled_days_are_marked_estimated(pv2):
    mod, db = pv2
    with db.get_db() as conn:
        conn.executemany(
            """INSERT INTO portfolio_nav_snapshots
                   (account_id, snapshot_date, total_value, open_cost_basis,
                    unrealized_pnl, realized_pnl, invested_capital, dividends, source)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            [("acc", "2026-03-01", 30000, 30000, 0, 0, 0, 0, "backfill"),
             ("acc", "2026-03-02", 30000, 30000, 0, 0, 0, 0, "backfill"),
             ("acc", "2026-03-03", 30000, 30000, 0, 0, 100000, 0, "live")],
        )
    idx = nav_history.index(account_id="acc", days=30, benchmark="SPY", base_currency="THB")
    assert [p["estimated"] for p in idx["points"]] == [True, True, False]
    assert idx["estimated_until"] == "2026-03-02"


def _returns(mod, monkeypatch):
    monkeypatch.setattr(position_quotes, "batch_fetch_prices", lambda syms: {})
    return book_returns.returns(account_id=None, base_currency="THB")


def test_xirr_flags_dividends_before_the_first_buy(pv2, monkeypatch):
    """Dime 2026-09-25: 2025 dividends from holdings whose buys were never
    recorded made trade XIRR +276%. The rate is kept but flagged."""
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute(
            """INSERT INTO dividends (id, account_id, asset, pay_date, total_received, currency)
               VALUES ('d1', 'acc', 'PTT', '2025-06-01', 5000, 'THB')"""
        )
    r = _returns(mod, monkeypatch)
    assert r["total"]["xirr_flag"] == "inflow_before_outflow"


def test_capital_xirr_uses_deposits_and_nav(pv2, monkeypatch):
    mod, db = pv2
    from datetime import datetime, timedelta
    today = datetime.now().strftime("%Y-%m-%d")
    with db.get_db() as conn:
        # 100k deposited 2026-01-01 (fixture); NAV today = 30k holdings + 70k cash.
        conn.execute(
            """INSERT INTO portfolio_nav_snapshots
                   (account_id, snapshot_date, total_value, open_cost_basis,
                    unrealized_pnl, realized_pnl, invested_capital, dividends)
               VALUES ('all', ?, 30000, 30000, 0, 0, 100000, 0)""", (today,))
    r = _returns(mod, monkeypatch)["total"]
    assert r["net_deposited"] == 100000
    assert r["nav_now"] == 100000
    assert abs(r["xirr_capital_pct"]) < 0.01          # flat money → 0%
    assert r["xirr_capital_flag"] is None


def test_capital_xirr_notes_an_opening_balance(pv2, monkeypatch):
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute("UPDATE cash_ledger SET note = 'Finansia opening balance - was 2026-02-08'")
        conn.execute(
            """INSERT INTO portfolio_nav_snapshots
                   (account_id, snapshot_date, total_value, open_cost_basis,
                    unrealized_pnl, realized_pnl, invested_capital, dividends)
               VALUES ('all', date('now'), 30000, 30000, 0, 0, 100000, 0)""")
    assert _returns(mod, monkeypatch)["total"]["xirr_capital_flag"] == "opening_balance_at_cost"


def _row(d, nav, inv=0.0, adj=0.0, source="live"):
    return {"snapshot_date": d, "nav_with_cash": nav, "invested_capital": inv,
            "cash_adjustment": adj, "source": source}


def test_period_returns_start_from_prior_year_end_and_net_flows(pv2):
    mod, _ = pv2
    rows = [
        _row("2025-12-31", 100_000, inv=100_000, source="backfill"),
        _row("2026-03-01", 110_000, inv=100_000),
        _row("2026-03-02", 160_000, inv=150_000),     # +50k deposit, no gain
        _row("2026-06-30", 160_000, inv=150_000, adj=-5_000),  # EDIT offset, not a loss
    ]
    p = {x["period"]: x for x in book_returns._period_returns(rows, "THB", today="2026-09-25")}
    y = p["2026"]
    assert y["start"] == "2025-12-31" and y["ytd"] is True
    assert y["net_flow"] == 45_000
    # 100k grew 10% on money that was there; the deposit and the offset are flows
    assert 9 < y["period_pct"] < 11.5
    assert y["estimated"] is True              # starts on a rebuilt day
    assert "2025" not in p                     # one snapshot → no span to measure


def test_period_returns_ignore_history_before_the_period(pv2):
    """Dime: dividends before the first recorded buy broke all-time XIRR; a
    period starting from NAV cannot see them."""
    mod, _ = pv2
    rows = [_row("2027-01-01", 200_000, inv=150_000), _row("2027-07-01", 210_000, inv=150_000)]
    y = book_returns._period_returns(rows, "THB", today="2027-07-02")[0]
    assert y["flag"] is None and round(y["period_pct"], 2) == 5.0


def test_capital_xirr_treats_edit_offsets_as_flows(pv2, monkeypatch):
    """Same policy as GROWTH/periods: an EDIT that lifts cash to the broker's
    figure is not a gain (2026-09-25: ฿266K of offsets made capital XIRR look
    ~12 points better than it was)."""
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute("INSERT INTO cash_adjustments (id, account_id, date, amount, currency) "
                     "VALUES ('a1', 'acc', '2026-01-02', 20000, 'THB')")
        conn.execute(
            """INSERT INTO portfolio_nav_snapshots
                   (account_id, snapshot_date, total_value, open_cost_basis,
                    unrealized_pnl, realized_pnl, invested_capital, dividends)
               VALUES ('all', date('now'), 30000, 30000, 0, 0, 100000, 0)""")
    r = _returns(mod, monkeypatch)["total"]
    assert r["nav_now"] == 120000          # 30k holdings + 70k cash + 20k offset
    assert r["net_deposited"] == 120000
    assert abs(r["xirr_capital_pct"]) < 0.01


# ── foreign cash at today's rate (cash_fx.py) ────────────────────────────────


def _dollars_in_a_wallet(db, amount=1000.0):
    """The account keeps a cash ledger: `amount` USD since 2026-02-02, booked at 34; the rate is 35 now."""
    with db.get_db() as conn:
        conn.execute("DELETE FROM fx_rates")
        conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES ('2026-02-02','USD','THB',34,'t')")
        conn.execute("UPDATE portfolio_accounts SET ledger_mode='SHADOW' WHERE id='acc'")
    import cash_fx

    return cash_fx, [("acc/USD", "USD", "2026-02-02", amount)]


def test_live_cash_counts_the_fx_gain_and_a_reconcile_does_not_double_it(pv2, monkeypatch):
    mod, db = pv2
    cash_fx, events = _dollars_in_a_wallet(db)
    monkeypatch.setattr(cash_fx, "ledger_events", lambda conn, ids: events if "acc" in ids else [])
    s = book_summary.summary(base_currency="THB")
    assert _acct(s)["cash_fx_base"] == 1000          # 1,000 USD x (35 - 34)
    assert _acct(s)["cash_base"] == 71000 == s["total_cash_base"]
    assert _acct(s)["cash_derived_base"] == 70000

    # The offset is typed balance - cash on screen, so the gain is in it once.
    res = cash.reconcile_cash(cash.CashReconcileIn(account_id="acc", actual_balance=71500, currency="THB"))
    assert res["amount"] == 500
    assert _acct(book_summary.summary(base_currency="THB"))["cash_base"] == 71500
    # The dollar moves on: only the new move is added.
    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: 35.5)
    assert _acct(book_summary.summary(base_currency="THB"))["cash_base"] == 72000


def test_live_cash_equals_the_restated_history(pv2, monkeypatch):
    from datetime import date

    mod, db = pv2
    cash_fx, events = _dollars_in_a_wallet(db)
    monkeypatch.setattr(cash_fx, "ledger_events", lambda conn, ids: events if "acc" in ids else [])
    today = date.today().isoformat()
    with db.get_db() as conn:
        conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,'USD','THB',35,'t')", (today,))
        conn.execute(
            """INSERT INTO portfolio_nav_snapshots
                   (snapshot_date, account_id, total_value, open_cost_basis, unrealized_pnl,
                    realized_pnl, invested_capital, dividends, source)
               VALUES (?, 'acc', 30000, 30000, 0, 0, 100000, 0, 'live')""", (today,))
    last = nav_history.history(account_id="acc", days=5)[-1]
    assert last["cash_fx_reval"] == 1000
    assert last["cash_balance"] == _acct(book_summary.summary(base_currency="THB"))["cash_base"] == 71000


def test_summary_answer_matches_its_model(pv2):
    import api_schemas
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(positions.router)
    route = next(r for r in positions.router.routes if r.path.endswith("/summary"))
    body = TestClient(app).get(route.path).json()
    assert api_schemas.PortfolioSummaryOut.model_validate(body).accounts
    assert route.responses[200]["model"] is api_schemas.PortfolioSummaryOut


# ── an account with sub-accounts ─────────────────────────────────────────────

@pytest.fixture()
def split_book(pv2):
    """`acc` with two sub-accounts: same 70k of derived cash."""
    mod, db = pv2
    with db.get_db() as conn:
        conn.execute("UPDATE trades SET note = 'ACC (1000001)' WHERE id = 't1'")
        conn.execute(
            """INSERT INTO trades (id, account_id, symbol, date_entry, date_exit, price_entry, price_exit, volume,
                                   amount, pnl_amount, currency, win_loss, market, note)
               VALUES ('t2', 'acc', 'AOT', '2026-01-02', '2026-01-03', 60, 60, 100, 6000, 0, 'THB', 'W', 'TH',
                       'ACC (1000002) | x')""")
    return mod, db


def _edit(mod, total, subs, **kw):
    return cash.reconcile_cash(cash.CashReconcileIn(
        account_id="acc", actual_balance=total, date="2026-02-01", sub_balances=subs, **kw))


def test_an_edit_keeps_what_each_sub_account_held(split_book):
    import api_schemas
    mod, _ = split_book
    res = _edit(mod, 65000, {"1000001": 60000, "1000002": 5000}, note="stmt (Feb)", category="FEE")
    assert res["amount"] == -5000
    assert _acct(book_summary.summary(base_currency="THB"))["cash_base"] == 65000
    row, = cash.list_cash_adjustments(account_id="acc")
    assert row["sub_balances"] == {"1000001": 60000, "1000002": 5000} and row["note"] == "stmt (Feb)"
    api_schemas.CashAdjustmentOut.model_validate(row)


def test_a_split_of_an_unchanged_total_is_kept_and_moves_nothing(split_book):
    import ledger_backfill
    mod, db = split_book
    before = _acct(book_summary.summary(base_currency="THB"))
    res = _edit(mod, 70000, {"1000001": 70000.5, "1000002": -0.5}, category="DATA_FIX")
    assert res["id"] and res["amount"] == 0
    after = _acct(book_summary.summary(base_currency="THB"))
    assert after["cash_base"] == before["cash_base"] and after["cash_adjustment_base"] == 0
    assert cash.list_cash_adjustments(account_id="acc")[0]["sub_balances"]["1000002"] == -0.5
    with db.get_db() as conn:
        events, _ = ledger_backfill.build_events(conn)
    assert not [e for e in events if e.type == "ADJUST"]


@pytest.mark.parametrize("total, subs", [
    (70000, {"1000001": 70000}),                               # one left out
    (70000, {"1000001": 1, "1000002": 2}),                     # does not add up
    (70000, {"1000001": 70000, "1000002": 0, "9": 0}),         # not one of them
])
def test_a_split_that_is_not_whole_is_refused(split_book, total, subs):
    from fastapi import HTTPException
    mod, _ = split_book
    with pytest.raises(HTTPException) as e:
        _edit(mod, total, subs)
    assert e.value.status_code == 422 and cash.list_cash_adjustments(account_id="acc") == []


def test_an_account_without_sub_accounts_takes_no_split(pv2):
    from fastapi import HTTPException
    mod, _ = pv2
    with pytest.raises(HTTPException):
        _edit(mod, 70000, {"1000001": 70000})


def test_an_ordinary_note_is_not_read_as_a_split():
    from sub_port import split_cash_note
    for note in ("", None, "[x] y", "fee [1=2.00~0.00]", "[1000001=5] y", "[1000001=5.00] y"):
        assert split_cash_note(note) == (None, note or "")


def test_years_before_the_first_capture_come_from_the_rebuilt_days():
    def rows(source, navs):
        return [{"snapshot_date": d, "nav_with_cash": v, "invested_capital": 1000.0, "source": source}
                for d, v in navs]

    rebuilt = rows("restated", [("2025-01-02", 1000.0), ("2025-12-31", 1100.0), ("2026-12-31", 5000.0)])
    captured = rows("live", [("2026-01-02", 1100.0), ("2026-12-31", 1210.0)])
    got = {p["period"]: p for p in book_returns._all_periods(captured, rebuilt, "THB", today="2027-01-01")}
    assert list(got) == ["2025", "2026"]
    assert (got["2025"]["period_pct"], got["2025"]["estimated"]) == (10.0, True)
    assert (got["2026"]["period_pct"], got["2026"]["estimated"]) == (10.0, False)      # the capture, not the rebuild
    assert [p["period"] for p in book_returns._all_periods([], rebuilt, "THB", today="2027-01-01")] == ["2025", "2026"]
