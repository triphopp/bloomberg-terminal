"""PORT → CASH → Reserve: floors of what the shares have paid, what the jar has to hold, loan
payments made out of it, and the routes. Rust alone works it out (bt_core::reserve has its own fixed answers); here the
answers go through the binding, the files and SQLite. All names and amounts are made up.
"""
import importlib
import json
import math
import random
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import cash_reserve
import dividend_history
import native_ext
import nav_core
import reserve_alerts

TODAY = date(2026, 12, 23)
URL = "/api/v2/portfolio/reserve"
LOANS = "/api/v2/portfolio/loans"

pytestmark = pytest.mark.skipif(native_ext.load("acct", nav_core.KERNEL_VERSION)[0] is None, reason="bt_native not built")


class _Today(date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


def monthly(amounts, last="2026-12-05"):
    """One payment a month up to `last`."""
    y, m, d = map(int, last.split("-"))
    first = y * 12 + m - 1 - len(amounts) + 1
    return [[f"{(first + i) // 12}-{(first + i) % 12 + 1:02d}-{d:02d}", x] for i, x in enumerate(amounts)]


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "reserve.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()
    import book_guard
    importlib.reload(book_guard)
    import routers.loans as loans_route
    importlib.reload(loans_route)
    import routers.reserve as mod
    importlib.reload(mod)
    for m in (loans_route, mod, cash_reserve, reserve_alerts):
        monkeypatch.setattr(m, "date", _Today)
    api = FastAPI()
    api.include_router(loans_route.router)
    api.include_router(mod.router)
    client = TestClient(api)
    client.db = db
    client.profits = [{"month": "2026-12", "realized": 8000.0, "closed": 3}, {"month": "2026-11", "realized": -50.0, "closed": 1}]
    monkeypatch.setattr(cash_reserve, "profits", lambda today: client.profits)
    client.book = {"cash": 100_000.0, "shares": {
        "AAA.BK": {"name": "AAA", "units": 1000.0, "currency": "THB", "value": 50_000.0},
        "BILL": {"name": "BILL", "units": 10.0, "currency": "THB", "value": 20_000.0}}}
    client.paid = {"AAA.BK": {"rows": monthly([1.0] * 40), "error": None},
                   "BILL": {"rows": monthly([10.0] * 40), "error": None}}
    monkeypatch.setattr(cash_reserve, "book", lambda: client.book)
    monkeypatch.setattr(dividend_history, "history", lambda symbols, wait=0: (
        {s: client.paid[s] for s in symbols if s in client.paid}, [s for s in symbols if s not in client.paid]))
    return client


def loan(app, **over):
    body = {"name": "Example loan", "method": "ANNUITY", "term_months": 12, "rate": 0, "day_count": "MONTHLY",
            "draw": {"date": "2026-12-23", "amount": 60_000}, "confirmed": True, **over}
    r = app.post(LOANS, json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def read(app, **query):
    r = app.get(URL, params=query)
    assert r.status_code == 200, r.text
    api_schemas.ReserveOut.model_validate(r.json())
    return r.json()


def move(app, kind, amount, day="2026-12-20", **over):
    return app.post(f"{URL}/moves", json={"date": day, "kind": kind, "amount": amount, **over})


def test_nothing_borrowed_needs_nothing(app):
    r = read(app)
    assert (r["needed"], r["save"], r["working"], r["free"]) == (0, 0, None, 100_000)
    assert (r["covers"], r["payments"], r["profits"]) == (0, 0, app.profits)


def test_a_loan_is_met_by_the_floors_and_the_reserve(app):
    loan(app)       # 5,000 a month for a year
    r = read(app)
    # 1,000 shares × 1 baht and 10 × 10 baht, less 10% tax: 990 a month, 11,880 a year.
    # Month 12: 60,000 − 11,880; every month is short 4,010.
    assert (r["needed"], r["save"], r["runs_out"]) == (48_120, 4010, "2027-01-23")
    w = r["working"]
    assert w["loans"] == [{"id": r["loans"][0]["id"], "payments": 1, "each": 5000, "amount": 5000}]
    assert read(app, months=3)["needed"] == 12_030
    assert (r["covers"], r["payments"], w["income"], w["short"]) == (0, 12, 990, 4010)


@pytest.mark.parametrize("entry, says", [
    ({"rows": monthly([1.0] * 12), "error": None}, "young"),     # 11 whole months
    ({"rows": [], "error": "YFRateLimitError"}, "unread"),
    (None, "reading")])
def test_a_dividend_that_is_not_known_is_said_and_is_not_zero(app, entry, says):
    app.paid.pop("AAA.BK")
    if entry:
        app.paid["AAA.BK"] = entry
    loan(app)
    r = read(app)
    assert {k: r[k] for k in ("young", "unread", "reading")} == {"young": [], "unread": [], "reading": [], says: ["AAA.BK"]}
    assert r["working"]["income"] == 90                                      # the other one still counts
    app.paid.pop("BILL")
    assert read(app)["income_since"] is None


def test_shares_nobody_could_read_are_named(app):
    app.paid["AAA.BK"] = {"rows": [], "error": "ReadTimeout"}
    assert read(app)["unread"] == ["AAA.BK"]
    # No answer and no error, but the book has been paid by it: also not read.
    app.paid["AAA.BK"]["error"] = None
    assert read(app)["unread"] == []
    with app.db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('A1', 'Example', 'THB')")
        conn.execute("INSERT INTO dividends (id, account_id, asset, total_received) VALUES ('d', 'A1', 'AAA', 1)")
    assert read(app)["unread"] == ["AAA.BK"]


def test_which_loans_are_counted(app):
    first = loan(app)
    flexible = loan(app, name="Pay what I can", method="FLEXIBLE", term_months=None)
    planned = loan(app, name="Later", planned=True, draw={"date": "2027-01-10", "amount": 12_000})
    r = read(app)
    assert {x["id"]: x["state"] for x in r["loans"]} == {first: "counted", flexible: "no_plan", planned: "planned"}
    assert r["due"] == 60_000


def test_what_is_late_is_needed_now(app):
    loan(app, draw={"date": "2026-10-23", "amount": 60_000})    # November and December not paid
    r = read(app)
    assert (r["runs_out"], r["due"], r["covers"]) == (TODAY.isoformat(), 60_000, 0)


def test_money_put_in_taken_out_and_undone(app):
    loan(app)
    assert move(app, "SET_ASIDE", 48_120, note="From December").status_code == 201
    r = read(app)
    assert (r["set_aside"], r["missing"], r["save"], r["free"], r["runs_out"], r["covers"]) == (48_120, 0, 0, 51_880, None, 12)
    assert move(app, "RELEASED", 50_000).status_code == 409
    assert move(app, "RELEASED", 10, day="2026-12-19").status_code == 409     # before anything was there
    out = move(app, "RELEASED", 8120.5, day="2026-12-21").json()["id"]
    rows = read(app)["moves"]
    assert [(m["kind"], m["balance"], m["note"]) for m in rows] == [("SET_ASIDE", 48_120, "From December"), ("RELEASED", 39_999.5, "")]
    assert app.post(f"{URL}/moves/{rows[0]['id']}/reverse").status_code == 409     # some of it is gone
    assert app.post(f"{URL}/moves/{out}/reverse").status_code == 200
    assert app.post(f"{URL}/moves/{out}/reverse").status_code == 200              # twice is once
    r = read(app)
    assert (r["set_aside"], r["moves"][1]["reversed"], r["moves"][1]["balance"]) == (48_120, True, None)


def test_the_jar_is_kept_in_cash_and_in_shares_held(app):
    lid = loan(app, draw={"date": "2026-11-20", "amount": 60_000})
    assert (read(app)["in_cash"], [(h["name"], h["amount"], h["room"]) for h in read(app)["holdings"]]) == (
        0, [("AAA", 0, 50_000), ("BILL", 0, 20_000)])
    needed = read(app)["needed"]
    assert move(app, "SET_ASIDE", 20_000.01, held_in="BILL").status_code == 409       # worth less than that
    assert move(app, "SET_ASIDE", 5, held_in="ZZZ").status_code == 409                # not held
    assert move(app, "SET_ASIDE", 15_000, held_in="bill").status_code == 201
    assert move(app, "SET_ASIDE", 5000.01, held_in="BILL").status_code == 409
    move(app, "SET_ASIDE", 4000)
    r = read(app)
    bill = next(h for h in r["holdings"] if h["symbol"] == "BILL")
    assert (r["set_aside"], r["in_cash"], r["free"], bill["amount"], bill["room"]) == (19_000, 4000, 96_000, 15_000, 5000)
    assert (bill["units"], bill["units_left"]) == (7.5, 2.5)
    assert [m["held_in"] for m in r["moves"]] == ["BILL", ""]
    # 10 units × 10 baht less tax = 90 a month; three quarters of them are in the jar: 67.50 less
    # in each of the 10 months over by the last payment.
    assert r["needed"] - needed == pytest.approx(675)
    # A payment takes the cash first, then the share.
    app.post(f"{LOANS}/{lid}/paid", json={"due": "2026-12-20", "use_reserve": True})
    r = read(app)
    assert (r["set_aside"], r["in_cash"], r["free"]) == (14_000, 0, 100_000)
    # Sold: its money is in the cash now, and nothing is said to be missing.
    app.book["shares"].pop("BILL")
    app.book["cash"] = 114_000.0
    r = read(app)
    gone = next(h for h in r["holdings"] if h["symbol"] == "BILL")
    assert (r["set_aside"], r["in_cash"], r["free"], gone["amount"], gone["less"]) == (14_000, 14_000, 100_000, 0, 14_000)
    assert (gone["units"], gone["units_left"]) == (0, 0)


def test_a_share_without_a_price_takes_no_new_money(app):
    move(app, "SET_ASIDE", 1000, held_in="BILL")
    app.book["shares"]["BILL"]["value"] = None
    assert "no price" in move(app, "SET_ASIDE", 5, held_in="BILL").json()["detail"]
    r = read(app)
    assert (r["set_aside"], r["in_cash"]) == (1000, 0)


# ── a loan payment out of the jar ────────────────────────────────────────────

def loans_page(app):
    body = app.get(LOANS).json()
    api_schemas.LoansOut.model_validate(body)
    return body


def jar(app):
    return read(app)["set_aside"], [(m["kind"], m["amount"]) for m in read(app)["moves"] if not m["reversed"]]


def test_an_instalment_is_paid_from_the_jar_and_undone_with_it(app):
    lid = loan(app, draw={"date": "2026-11-20", "amount": 60_000})
    paid = lambda due, **b: app.post(f"{LOANS}/{lid}/paid", json={"due": due, **b})  # noqa: E731
    move(app, "SET_ASIDE", 7000)
    assert loans_page(app)["reserve"] == 7000
    first = paid("2026-12-20", use_reserve=True).json()
    assert (first["amount"], first["from_reserve"]) == (5000, 5000)
    assert paid("2026-12-20", use_reserve=True).json()["from_reserve"] == 5000        # pressed twice is once
    assert jar(app) == (2000, [("SET_ASIDE", 7000), ("USED", 5000)])
    # Less in the jar than the instalment: as far as it goes.
    second = paid("2027-01-20", use_reserve=True).json()
    assert (second["amount"], second["from_reserve"], loans_page(app)["reserve"]) == (5000, 2000, 0)
    assert paid("2027-02-20", use_reserve=True).status_code == 409                    # not asked for yet
    used = next(m["id"] for m in read(app)["moves"] if m["kind"] == "USED")
    assert "loan payment" in app.post(f"{URL}/moves/{used}/reverse").json()["detail"]
    for e in (first, second):
        assert app.post(f"{LOANS}/{lid}/events/{e['id']}/reverse").status_code == 200
        app.post(f"{LOANS}/{lid}/events/{e['id']}/reverse")
    assert jar(app) == (7000, [("SET_ASIDE", 7000)])
    assert paid("2026-12-20").json()["from_reserve"] == 0                             # not asked to: not touched
    assert jar(app)[0] == 7000


def test_a_payment_takes_what_was_typed_and_never_more_than_there_was(app):
    lid = loan(app, draw={"date": "2026-11-20", "amount": 60_000})
    move(app, "SET_ASIDE", 3000)
    pay = lambda **b: app.post(f"{LOANS}/{lid}/payment", json={"date": "2026-12-22", "amount": 5000, "confirmed": True, **b})  # noqa: E731
    assert pay(from_reserve=3000.01).status_code == 409
    assert pay(from_reserve=3000, date="2026-12-19").status_code == 409               # nothing was in it that day
    assert pay(from_reserve=6000).status_code == 422
    assert pay(from_reserve=-1).status_code == 422
    assert pay(from_reserve=10, kind="FEE").status_code == 422
    assert all(e["kind"] == "DRAW" for e in loans_page(app)["items"][0]["entries"])   # refused = nothing written
    same = {"request_id": "11111111-1111-4111-8111-111111111111", "from_reserve": 1200.5}
    assert pay(**same).status_code == 201
    assert pay(**same).json()["replayed"]
    assert pay(**{**same, "from_reserve": 5}).status_code == 409
    assert loans_page(app)["items"][0]["entries"][-1]["from_reserve"] == 1200.5
    assert jar(app) == (1799.5, [("SET_ASIDE", 3000), ("USED", 1200.5)])
    # What was put in cannot be undone under it.
    assert app.post(f"{URL}/moves/{read(app)['moves'][0]['id']}/reverse").status_code == 409


def test_a_corrected_payment_takes_the_jar_with_it(app):
    lid = loan(app, draw={"date": "2026-11-20", "amount": 60_000})
    move(app, "SET_ASIDE", 5000)
    eid = app.post(f"{LOANS}/{lid}/payment", json={"date": "2026-12-22", "amount": 5000, "from_reserve": 4000, "confirmed": True}).json()["id"]
    edit = lambda i, **b: app.post(f"{LOANS}/{lid}/events/{i}/replace", json={"date": "2026-12-22", "amount": 5000, "confirmed": True, **b})  # noqa: E731
    assert edit(eid, from_reserve=4000).json()["id"] == eid                           # nothing was changed
    assert edit(eid, from_reserve=5000.01, amount=6000).status_code == 409
    assert jar(app)[0] == 1000                                                        # refused = nothing changed
    new = edit(eid, amount=3000).json()["id"]                                         # not said: as it was, up to the payment
    assert jar(app) == (2000, [("SET_ASIDE", 5000), ("USED", 3000)])
    last = edit(new, amount=3000, from_reserve=0).json()["id"]
    assert last != new and jar(app) == (5000, [("SET_ASIDE", 5000)])


def test_the_loans_are_read_without_a_build(app, monkeypatch):
    loan(app)
    move(app, "SET_ASIDE", 5)

    def missing(kernel, version):
        raise native_ext.NativeUnavailable(kernel, "not installed")
    monkeypatch.setattr(native_ext, "require", missing)
    assert loans_page(app)["reserve"] is None


def test_an_entry_is_saved_once_and_never_changed(app):
    body = {"request_id": "11111111-2222", "note": "Savings"}
    assert not move(app, "SET_ASIDE", 100, **body).json()["replayed"]
    assert move(app, "SET_ASIDE", 100, **body).json()["replayed"]
    assert move(app, "SET_ASIDE", 200, **body).status_code == 409
    import sqlite3
    for sql in ("UPDATE reserve_moves SET amount_thb = 1", "DELETE FROM reserve_moves"):
        with pytest.raises(sqlite3.DatabaseError), app.db.get_db() as conn:
            conn.execute(sql)


@pytest.mark.parametrize("body", [
    {"kind": "SET_ASIDE", "amount": 0}, {"kind": "SET_ASIDE", "amount": -5}, {"kind": "SET_ASIDE", "amount": 0.001},
    {"kind": "REVERSAL", "amount": 5}, {"kind": "USED", "amount": 5}, {"kind": "SET_ASIDE", "amount": 5, "date": "2026-12-24"},
    {"kind": "SET_ASIDE", "amount": 5, "date": "2026-02-30"}, {"kind": "SET_ASIDE", "amount": 5, "request_id": "x' --"}])
def test_an_entry_that_makes_no_sense_is_refused(app, body):
    assert app.post(f"{URL}/moves", json={"date": "2026-12-20", **body}).status_code == 422
    assert read(app)["moves"] == []


def test_a_try_writes_nothing(app):
    loan(app)
    r = app.post(f"{URL}/preview", json={"months": 6, "move": {"date": "2026-12-23", "kind": "SET_ASIDE", "amount": 8020}})
    assert r.status_code == 200, r.text
    api_schemas.ReserveOut.model_validate(r.json())
    # Two instalments at 4,010 above the dividends of a month each; the third is met by none.
    assert (r.json()["set_aside"], r.json()["free"], r.json()["months_ahead"], r.json()["covers"]) == (8020, 91_980, 6, 2)
    after = read(app)
    assert (after["set_aside"], after["free"]) == (0, 100_000)


def test_no_build_says_so(app, monkeypatch):
    def missing(kernel, version):
        raise native_ext.NativeUnavailable(kernel, "not installed")
    monkeypatch.setattr(native_ext, "require", missing)
    with pytest.raises(native_ext.NativeUnavailable):
        app.get(URL)


def test_it_is_synced_and_append_only():
    from sync import config as sync_config
    assert "reserve_moves" in {t for t, _ in sync_config.SYNC_TABLES}
    assert "reserve_moves" in sync_config.MONEY_TABLES and "reserve_moves" in sync_config.APPEND_ONLY_TABLES


def test_the_day_the_cash_came():
    paid = [("2023-01-10", 1.0), ("2026-01-09", 2.0), ("2026-05-01", 3.0)]
    announced = [{"ex_date": "2026-01-08", "pay_date": "2026-01-20"}, {"ex_date": "2026-05-01", "pay_date": "2026-05-15"},
                 {"ex_date": "2026-08-01", "pay_date": None}]
    # Announced within 3 days, else the usual wait of the share (12 and 14 days: 13).
    assert dividend_history.cash_days("X.BK", paid, announced) == [["2023-01-23", 1.0], ["2026-01-20", 2.0], ["2026-05-15", 3.0]]
    assert dividend_history.cash_days("X.BK", paid[:1], []) == [["2023-01-30", 1.0]]
    assert dividend_history.cash_days("X", paid[:1], []) == [["2023-01-15", 1.0]]


def test_what_can_pay_a_dividend():
    assert all(map(dividend_history.pays, ("AAA.BK", "BRK-B", "7203.T", "SPY")))
    assert not any(map(dividend_history.pays, ("BTC-USD", "ES=F", "^VIX", "NVDA.PERP", "", None)))


# ── against the same rule written another way ────────────────────────────────

def _least_income(floors, k):
    """The least k months can bring: every way of cutting them into years, quarters and months."""
    m, q, y = floors
    return max(a * y + b * q + (k - 12 * a - 3 * b) * m for a in range(k // 12 + 1) for b in range((k - 12 * a) // 3 + 1))


def test_the_kernel_against_the_rule_written_another_way():
    rnd = random.Random(7)
    for _ in range(150):
        n = rnd.randint(1, 130)
        dues = [round(rnd.uniform(0, 20_000), 2) if rnd.random() > .1 else 0 for _ in range(n)]
        floors = []
        for _ in range(rnd.randint(0, 3)):
            m = rnd.choice([0, rnd.randint(0, 3000)])
            floors.append((m, rnd.randint(0, 12_000), rnd.randint(0, 60_000)))
        have = rnd.choice([0, rnd.randint(0, 200_000)])
        days = [f"{2027 + i // 12}-{i % 12 + 1:02d}-23" for i in range(n)]
        out = cash_reserve._kernel("cash_reserve", {
            "today": "2026-12-23", "months": None, "set_aside": have,
            "sources": [{"id": str(i), "month": f[0], "quarter": f[1], "year": f[2]} for i, f in enumerate(floors)],
            "loans": [{"id": "l", "late": 0, "dues": [{"date": d, "amount": x} for d, x in zip(days, dues)]}]})
        due = [k for k in range(1, n + 1) if dues[k - 1]]       # a month with nothing to pay asks for nothing
        short = {k: sum(dues[:k]) - sum(_least_income(f, k) for f in floors) for k in due}
        assert out["needed"] == pytest.approx(max([0, *short.values()]), abs=0.02)
        assert out["save"] == pytest.approx(max([0, *(math.ceil((s - have) / k - 1e-7) for k, s in short.items())]), abs=0.01)


def test_the_floors_against_the_rule_written_another_way():
    rnd = random.Random(11)
    for _ in range(100):
        n = rnd.randint(14, 90)
        rows, units = [], rnd.uniform(1, 5000)
        for i in range(n):
            for _ in range(rnd.choice([0, 1, 1, 2])):
                rows.append([(date(2026, 12, 5) - timedelta(days=30.4 * (n - 1 - i))).isoformat(), round(rnd.uniform(0, 3), 4)])
        rows.sort()
        by_month: dict[int, float] = {}
        for d, x in rows:
            by_month[int(d[:4]) * 12 + int(d[5:7]) - 1] = by_month.get(int(d[:4]) * 12 + int(d[5:7]) - 1, 0) + x * units * 34 * .85
        last = 2026 * 12 + 10
        first = min(by_month) + 1
        series = [by_month.get(m, 0.0) for m in range(first, last + 1)]
        out = cash_reserve._kernel("dividend_floors", {"today": "2026-12-23", "payers": [
            {"id": "x", "units": units, "rate": 34, "tax": 15, "payments": rows}]})
        if len(series) < 12:
            assert out["floors"] is None
            continue
        for key, w in (("month", 1), ("quarter", 3), ("year", 12)):
            assert out["floors"][key] == pytest.approx(min(sum(series[i:i + w]) for i in range(len(series) - w + 1)), abs=0.3)
            assert out["latest"][key] == pytest.approx(sum(series[-w:]), abs=0.3)


# ── reminders ────────────────────────────────────────────────────────────────

def standing(app):
    with app.db.get_db() as conn:
        return {r["rule_id"]: (r["bar_time"], json.loads(r["snapshot_json"])["detail"]) for r in conn.execute(
            "SELECT * FROM alert_events WHERE acked = 0 AND rule_id LIKE 'reserve:%'")}


def test_too_little_set_aside_is_said_once_a_month_until_it_is_there(app):
    loan(app)
    assert standing(app) == {"reserve:SHORT": (
        "2026-12", "฿48,120.00 more for the next 12 months of payments, ฿4,010.00 a month")}
    first = move(app, "SET_ASIDE", 8120).json()["id"]
    assert standing(app)["reserve:SHORT"][1].startswith("฿40,000.00 more")
    move(app, "SET_ASIDE", 40_000)
    assert standing(app) == {}
    # Undone: short again, but this month has been told.
    app.post(f"{URL}/moves/{first}/reverse")
    assert standing(app) == {}
    assert [r["bar_time"] for r in reserve_alerts.run_once(date(2027, 1, 2))] == ["2027-01"]


def test_money_set_aside_and_spent_is_said_with_or_without_a_loan(app):
    move(app, "SET_ASIDE", 60_000)
    assert standing(app) == {}
    app.book["cash"] = 45_000.0
    assert reserve_alerts.run_once(TODAY)[0]["rule_id"] == "reserve:SPENT"
    assert standing(app) == {"reserve:SPENT": ("2026-W52", "฿60,000.00 of it should be there in cash, ฿45,000.00 is")}
    move(app, "RELEASED", 20_000)
    assert standing(app) == {}


def test_what_is_only_planned_sends_no_reminder(app):
    loan(app, planned=True, draw={"date": "2027-01-05", "amount": 60_000})
    assert (read(app)["missing"], standing(app)) == (0, {})


def test_dividends_not_read_are_not_income_that_fell(app):
    loan(app)
    said = standing(app)
    app.paid["AAA.BK"] = {"rows": [], "error": "no answer"}
    assert reserve_alerts.run_once(date(2027, 2, 2)) == []
    assert standing(app) == said


def test_the_profit_of_a_month_is_what_analytics_counts(app, monkeypatch):
    from routers import trade_history
    asked = []
    monkeypatch.undo()
    monkeypatch.setattr(trade_history, "lot_stats", lambda **k: (asked.append(k), {"combined": {"realized_pnl": 5.5, "closed_lots": 1}})[1])
    assert cash_reserve.profits(date(2027, 1, 15)) == [{"month": "2027-01", "realized": 5.5, "closed": 1}, {"month": "2026-12", "realized": 5.5, "closed": 1}]
    assert [(k["date_from"], k["date_to"], k["base_currency"]) for k in asked] == [("2027-01-01", "2027-01-15", "THB"), ("2026-12-01", "2026-12-31", "THB")]


def test_reminders_never_stop_the_tick(app, monkeypatch):
    loan(app)

    def broken(**_):
        raise RuntimeError("no book")
    monkeypatch.setattr(cash_reserve, "build", broken)
    assert reserve_alerts.run_once(TODAY) == []

    def missing(**_):
        raise native_ext.NativeUnavailable("acct", "not built")
    monkeypatch.setattr(cash_reserve, "build", missing)
    assert reserve_alerts.run_once(TODAY) == []
    assert "reserve:SHORT" in standing(app)                     # what was said stays said
