"""PORT → CASH subscriptions: the charges, what they add up to, and the routes.

Every figure is worked out by Rust (`bt_native.acct.subscriptions`) and by the
Python twin, which must agree. All names and prices here are made up.
"""
import importlib
import random
import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

TODAY = date(2026, 12, 23)


class _Today(date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "subs.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()
    import portfolio_currency
    importlib.reload(portfolio_currency)
    import subscriptions as subs
    importlib.reload(subs)
    import routers.subscriptions as mod
    importlib.reload(mod)
    monkeypatch.setattr(portfolio_currency, "live_usd_thb", lambda: 33.0)
    monkeypatch.setattr(subs, "live_usd_thb", lambda: 33.0)
    monkeypatch.setattr(portfolio_currency, "_ensure_history_once", lambda conn=None: None)
    monkeypatch.setattr(mod, "date", _Today)
    with db.get_db() as conn:
        for day, rate in (("2026-01-02", 34.0), ("2026-10-01", 33.0), ("2026-12-01", 32.0)):
            conn.execute("INSERT INTO fx_rates (date, base, quote, rate) VALUES (?, 'USD', 'THB', ?)", (day, rate))
    api = FastAPI()
    api.include_router(mod.router)
    client = TestClient(api)
    client.db, client.subs = db, subs
    return client


URL = "/api/v2/portfolio/subscriptions"


def add(app, **over):
    body = {"name": "ข้อมูลตัวอย่าง", "price": 20, "currency": "USD", "cycle_months": 1,
            "start_date": "2026-10-28", **over}
    r = app.post(URL, json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def only(app):
    return app.get(URL).json()["items"][0]


def test_each_charge_is_converted_at_the_rate_of_its_own_day(app):
    add(app)
    row = only(app)
    # 28 Oct at 33.0, 28 Nov at 33.0 (the newest rate by then).
    assert (row["charges"], row["paid_thb"], row["next_date"], row["days_left"]) == (2, 1320.0, "2026-12-28", 5)
    assert row["per_month_thb"] == 640.0          # today's rate, 32.0


def test_a_yearly_plan_counts_in_full_when_paid_and_a_twelfth_a_month(app):
    add(app, price=6000, currency="THB", cycle_months=12, start_date="2025-03-10")
    body = app.get(URL).json()
    row, totals = body["items"][0], body["totals"]
    assert (row["paid_thb"], row["paid_this_year_thb"], row["per_month_thb"]) == (12000.0, 6000.0, 500.0)
    assert (totals["active"], totals["per_month_thb"], totals["per_year_thb"]) == (1, 500.0, 6000.0)


def test_paid_once_is_one_charge_that_never_comes_back(app):
    sid = add(app, price=100, cycle_months=0, start_date="2026-01-05", months=6)
    body = app.get(URL).json()
    row = body["items"][0]
    assert (row["status"], row["charges"], row["paid_thb"], row["months"]) == ("paid", 1, 3400.0, None)
    assert (row["per_month_thb"], row["next_date"], row["usable_until"]) == (0.0, None, None)
    assert (body["totals"]["active"], body["totals"]["per_year_thb"], body["totals"]["paid_thb"]) == (0, 0.0, 3400.0)
    assert app.post(f"{URL}/{sid}/cancel", json={}).status_code == 422
    # Bought later: nothing is counted yet.
    app.put(f"{URL}/{sid}", json={"name": "x", "price": 100, "cycle_months": 0, "start_date": "2027-01-05"})
    assert (only(app)["status"], only(app)["paid_thb"], only(app)["days_left"]) == ("upcoming", 0.0, 13)


def test_a_subscription_turned_into_a_single_payment_keeps_no_history(app):
    sid = add(app, price=100, currency="THB")
    edit = {"name": "x", "currency": "THB", "start_date": "2026-10-28"}
    app.put(f"{URL}/{sid}", json={**edit, "cycle_months": 1, "price": 150, "price_from": "2026-11-28"})
    app.post(f"{URL}/{sid}/cancel", json={})
    assert app.put(f"{URL}/{sid}", json={**edit, "cycle_months": 0, "price": 90}).status_code == 200
    row = only(app)
    assert (row["status"], row["paid_thb"], row["cancelled_on"], len(row["prices"])) == ("paid", 90.0, None, 1)


def test_a_term_ends_by_itself(app):
    add(app, price=500, currency="THB", start_date="2026-05-01", months=4)
    row = only(app)
    assert (row["status"], row["charges"], row["paid_thb"]) == ("ended", 4, 2000.0)
    assert (row["next_date"], row["usable_until"], row["per_month_thb"]) == (None, "2026-09-01", 0.0)


def test_cancel_keeps_what_was_paid_and_resume_undoes_it(app):
    sid = add(app, price=100, currency="THB")
    assert app.post(f"{URL}/{sid}/cancel", json={}).status_code == 200
    row = only(app)
    assert (row["status"], row["paid_thb"], row["next_date"], row["usable_until"]) == (
        "ended", 200.0, None, "2026-12-28")
    assert app.post(f"{URL}/{sid}/resume").status_code == 200
    assert only(app)["next_date"] == "2026-12-28"


def test_resume_is_refused_once_the_paid_time_is_over(app):
    # Clearing the date would count November and December as paid.
    sid = add(app, price=100, currency="THB")
    app.post(f"{URL}/{sid}/cancel", json={"on": "2026-11-01"})
    assert only(app)["paid_thb"] == 100.0
    assert app.post(f"{URL}/{sid}/resume").status_code == 409
    assert only(app)["paid_thb"] == 100.0


def test_a_term_waits_to_be_renewed_and_each_renewal_is_one_more_charge(app):
    sid = add(app, price=100, currency="THB", start_date="2026-10-10", months=1)
    row = only(app)
    assert (row["status"], row["charges"], row["paid_thb"]) == ("ended", 1, 100.0)
    assert (row["renew_on"], row["next_price"], row["days_left"]) == ("2026-11-10", 100.0, -43)
    renew = lambda **b: app.post(f"{URL}/{sid}/renew", json=b)
    assert renew(on="2026-11-10", price=100).status_code == 200
    assert (only(app)["paid_thb"], only(app)["renew_on"], len(only(app)["prices"])) == (200.0, "2026-12-10", 1)
    # Dearer from December on; October and November stay.
    assert renew(on="2026-12-10", price=130).status_code == 200
    row = only(app)
    assert (row["status"], row["paid_thb"], row["per_month_thb"], row["months"]) == ("active", 330.0, 130.0, 3)
    # Renewed before the day: not paid until it comes.
    assert (row["renew_on"], row["days_left"]) == ("2027-01-10", 18)
    assert renew(on="2027-01-10", price=130).status_code == 200
    row = only(app)
    assert (row["paid_thb"], row["next_date"], row["renew_on"]) == (330.0, "2027-01-10", None)


def test_renewing_twice_is_one_renewal(app):
    sid = add(app, price=100, currency="THB", start_date="2026-12-10", months=1)
    body = {"on": "2027-01-10", "price": 120}
    assert app.post(f"{URL}/{sid}/renew", json=body).json()["replayed"] is False
    assert app.post(f"{URL}/{sid}/renew", json=body).json()["replayed"] is True
    assert only(app)["months"] == 2
    # Another price for the same day, a day that is not a charge, a bad price.
    assert app.post(f"{URL}/{sid}/renew", json={**body, "price": 90}).status_code == 409
    assert app.post(f"{URL}/{sid}/renew", json={**body, "on": "2027-01-11"}).status_code == 409
    assert app.post(f"{URL}/{sid}/renew", json={**body, "price": 0}).status_code == 422
    assert only(app)["months"] == 2


def test_what_runs_until_cancelled_or_was_cancelled_is_not_renewed(app):
    sid = add(app, price=100, currency="THB")
    assert only(app)["renew_on"] is None
    assert app.post(f"{URL}/{sid}/renew", json={"on": "2026-11-28", "price": 100}).status_code == 409


def test_a_term_not_renewed_can_be_put_back(app):
    # Its term is over, so taking the cancel back adds no charge.
    sid = add(app, price=100, currency="THB", start_date="2026-09-10", months=1)
    app.post(f"{URL}/{sid}/cancel", json={})
    row = only(app)
    assert (row["renew_on"], row["can_resume"]) == (None, True)
    assert app.post(f"{URL}/{sid}/renew", json={"on": "2026-10-10", "price": 100}).status_code == 409
    assert app.post(f"{URL}/{sid}/resume").status_code == 200
    assert (only(app)["renew_on"], only(app)["paid_thb"]) == ("2026-10-10", 100.0)


def test_a_renewed_yearly_plan_with_a_term_off_its_cycle_gets_the_next_charge(app):
    sid = add(app, price=1000, currency="THB", cycle_months=12, start_date="2025-02-01", months=18)
    assert (only(app)["charges"], only(app)["renew_on"]) == (2, "2027-02-01")
    app.post(f"{URL}/{sid}/renew", json={"on": "2027-02-01", "price": 1000})
    assert (only(app)["months"], only(app)["next_date"]) == (36, "2027-02-01")


def test_a_price_rise_leaves_past_charges_and_a_correction_does_not(app):
    sid = add(app, price=100, currency="THB")
    edit = {"name": "x", "currency": "THB", "cycle_months": 1, "start_date": "2026-10-28"}
    assert app.put(f"{URL}/{sid}", json={**edit, "price": 150, "price_from": "2026-12-28"}).status_code == 200
    row = only(app)
    assert (row["paid_thb"], row["price"], row["next_price"]) == (200.0, 100.0, 150.0)
    # The last price typed was wrong: only it moves.
    app.put(f"{URL}/{sid}", json={**edit, "price": 160})
    assert (only(app)["paid_thb"], only(app)["next_price"]) == (200.0, 160.0)
    bad = app.put(f"{URL}/{sid}", json={**edit, "price": 170, "price_from": "2026-10-28"})
    assert bad.status_code == 422


def test_saving_twice_makes_one_row(app):
    rid = str(uuid.uuid4())
    add(app, request_id=rid)
    add(app, request_id=rid)
    assert len(app.get(URL).json()["items"]) == 1
    r = app.post(URL, json={"name": "other", "price": 1, "start_date": "2026-10-28", "request_id": rid})
    assert r.status_code == 409


@pytest.mark.parametrize("over", [
    {"name": " "}, {"price": 0}, {"currency": "EUR"}, {"cycle_months": 2}, {"months": 0},
    {"start_date": "28/10/2026"}, {"start_date": "0026-10-28"},
])
def test_a_bad_entry_is_refused_and_nothing_is_written(app, over):
    body = {"name": "x", "price": 1, "start_date": "2026-10-28", **over}
    assert app.post(URL, json=body).status_code == 422
    assert app.get(URL).json()["items"] == []


def test_preview_says_what_the_saved_row_will_and_writes_nothing(app):
    body = {"price": 20, "currency": "USD", "start_date": "2026-10-28"}
    seen = app.post(f"{URL}/preview", json=body).json()
    assert app.get(URL).json()["items"] == []
    add(app)
    row = only(app)
    assert {k: v for k, v in seen.items() if k != "id"} == {k: row[k] for k in seen if k != "id"}


def test_the_answers_match_their_model(app):
    import api_schemas
    sid = add(app)
    add(app, months=3)
    app.post(f"{URL}/{sid}/cancel", json={})
    out = api_schemas.SubscriptionsOut.model_validate(app.get(URL).json())
    assert len(out.items) == 2
    api_schemas.SubscriptionCostOut.model_validate(
        app.post(f"{URL}/preview", json={"price": 1, "start_date": "2026-10-28"}).json())


def test_rows_travel_to_the_other_machine_and_edits_are_logged(app):
    from sync.config import MONEY_TABLES, TABLE_PK
    assert TABLE_PK["subscriptions"] == ["id"] and "subscriptions" in MONEY_TABLES
    sid = add(app)
    app.delete(f"{URL}/{sid}")
    with app.db.get_db() as conn:
        triggers = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' "
                                "AND name LIKE 'trg_subscriptions_sync_%'").fetchone()[0]
        logged = conn.execute("SELECT COUNT(*) FROM audit_events WHERE table_name = 'subscriptions'").fetchone()[0]
    assert triggers == 3 and logged == 2
    assert app.delete(f"{URL}/{sid}").status_code == 404


def test_charge_days_are_on_the_calendar(app, monkeypatch):
    import calendar_feed
    monkeypatch.setattr(calendar_feed, "subscriptions", app.subs)
    monkeypatch.setattr(calendar_feed, "date", _Today)
    sid = add(app, name="ข่าวตัวอย่าง")
    with app.db.get_db() as conn:
        rows = calendar_feed.port_events(conn, {}, date(2026, 11, 1), date(2027, 1, 31))
    assert [(e["date"], e["done"]) for e in rows] == [
        ("2026-11-28", True), ("2026-12-28", False), ("2027-01-28", False)]
    assert rows[1]["id"] == f"sub:{sid}:2026-12-28" and rows[1]["kind"] == "RENEWAL"
    assert rows[1]["detail"] == "20.00 USD" and rows[1]["tag"] == "ข่าวตัวอย่าง"


def test_the_day_to_renew_is_on_the_calendar(app, monkeypatch):
    import calendar_feed
    monkeypatch.setattr(calendar_feed, "subscriptions", app.subs)
    monkeypatch.setattr(calendar_feed, "date", _Today)
    add(app, months=2)
    with app.db.get_db() as conn:
        rows = calendar_feed.port_events(conn, {}, date(2026, 11, 1), date(2027, 1, 31))
    assert [(e["date"], e["done"]) for e in rows] == [("2026-11-28", True), ("2026-12-28", False)]
    assert "ต่อสมาชิก" in rows[1]["title"] and rows[1]["tag"] == rows[0]["tag"]


def test_rust_and_python_agree(app):
    import nav_core
    if nav_core._native is None:
        pytest.skip(nav_core.ENGINE)
    rnd = random.Random(7)
    day = lambda lo, hi: (date(2023, 1, 1) + timedelta(days=rnd.randint(lo, hi))).isoformat()
    rows = []
    for i in range(400):
        start = day(0, 1500)
        prices = [{"from": start, "price": round(rnd.uniform(1, 900), 2)}]
        for d in sorted({day(0, 1500) for _ in range(rnd.randint(0, 2))}):
            if d > prices[-1]["from"]:
                prices.append({"from": d, "price": round(rnd.uniform(1, 900), 2)})
        rows.append({"id": str(i), "currency": rnd.choice(["THB", "USD"]), "start_date": start,
                     "cycle_months": rnd.choice([0, 1, 3, 6, 12]), "months": rnd.choice([None, None, 1, 5, 24]),
                     "cancelled_on": rnd.choice([None, None, day(0, 1500)]), "prices": prices})
    with app.db.get_db() as conn:
        for window in (None, (date(2026, 11, 1), date(2027, 6, 30))):
            rust = app.subs.compute(conn, rows, TODAY, window=window)
            twin = app.subs.compute(conn, rows, TODAY, window=window, force_twin=True)
            assert rust == twin
            assert {r["status"] for r in rust["items"]} == {"active", "ended", "upcoming", "paid"}
