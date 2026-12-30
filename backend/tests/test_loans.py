"""PORT → CASH loans: interest, the split of a payment, what is left, and the routes.

Every figure is worked out by Rust (`bt_native.acct.loans`) and by the Python twin,
which must agree. All names and amounts here are made up.
"""
import importlib
import random
import uuid
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas

TODAY = date(2026, 12, 23)
URL = "/api/v2/portfolio/loans"
CASH = "/api/v2/portfolio/cash"


class _Today(date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "loans.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer(); db.init_audit_layer()
    import book_guard
    importlib.reload(book_guard)
    import loans
    importlib.reload(loans)
    import routers.portfolio_v2 as pv2
    importlib.reload(pv2)
    import routers.cash as cash
    import routers.loans as mod
    importlib.reload(mod)
    monkeypatch.setattr(mod, "date", _Today)
    # Reads the whole book and Yahoo: held by test_cash_reserve.py.
    monkeypatch.setattr(mod.reserve_alerts, "run_once", lambda: [])
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('A1', 'Example', 'THB')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES ('F1', 'Fund', 'THB', 'f')")
    api = FastAPI()
    api.include_router(mod.router)
    api.include_router(cash.router)
    client = TestClient(api)
    client.db, client.loans = db, loans
    return client


def terms(**over):
    draw = {"date": "2026-01-10", "amount": 500_000, **over.pop("draw", {})}
    return {"name": "Example loan", "method": "ANNUITY", "term_months": 60, "rate": 7, "day_count": "MONTHLY",
            "draw": draw, "confirmed": True, **over}


def add(app, **over):
    r = app.post(URL, json=terms(**over))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def pay(app, loan_id, day, amount, **over):
    return app.post(f"{URL}/{loan_id}/payment", json={"date": day, "amount": amount, "confirmed": True, **over})


def only(app):
    body = app.get(URL).json()
    api_schemas.LoansOut.model_validate(body)
    return body["items"][0]


# ── the arithmetic ───────────────────────────────────────────────────────────

def _random_loan(r):
    start = date(2024, 1, 1) + timedelta(days=r.randrange(900))
    today = start + timedelta(days=r.randrange(-40, 900))
    method, every = r.choice(("ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "BULLET", "FLEXIBLE")), r.choice((1, 1, 3, 6, 12))
    ends = method == "BULLET" or (method == "FLEXIBLE" and r.random() < .4)

    def event(i, day, kind, amount):
        return {"id": str(i), "date": day.isoformat(), "kind": kind, "amount": round(amount, 2),
                "fee": r.choice((0, 500.5)) if kind == "DRAW" else 0, "reversed": r.random() < .1 and i > 0,
                "statement_interest": r.choice((None, 12.34)) if kind == "CHECK" else None,
                "prepay_effect": r.choice((None, "SMALLER")), "book_flow": round(amount * r.choice((0, .4, 1)), 2)}

    events, day = [event(0, start, "DRAW", r.uniform(1e4, 1e6))], start
    for i in range(1, r.randrange(1, 14)):
        day += timedelta(days=r.randrange(0, 50))
        if day > today:
            break
        kind = r.choice(["PAYMENT"] * 7 + ["FEE", "CHECK", "DRAW"])
        events.append(event(i, day, kind, r.uniform(0, 5e5 if kind == "CHECK" else 3e4)))
    rates = [{"from": start.isoformat(), "rate": r.choice((0, 3.5, 7, 18))}]
    if r.random() < .3:
        rates.append({"from": (start + timedelta(days=r.randrange(1, 700))).isoformat(), "rate": 9.25})
    return today, {
        "id": "x", "method": method, "frequency_months": every, "term_months": every * r.randrange(1, 25),
        "first_payment": r.choice((None, (start + timedelta(days=25)).isoformat())), "rates": rates,
        "rate_basis": r.choice(("REDUCING", "REDUCING", "FLAT")), "day_count": r.choice(("ACTUAL", "MONTHLY")),
        "compound_unpaid": r.random() < .2, "installment": r.choice((None, None, 5000.0)),
        "min_payment": r.choice((None, 1500.0)), "credit_limit": r.choice((None, 8e5)),
        "due_date": (start + timedelta(days=r.randrange(60, 2000))).isoformat() if ends else None, "events": events}


def test_rust_and_the_twin_agree_on_any_loan():
    import loans
    import nav_core
    if nav_core._native is None:
        pytest.skip("bt_native not installed")
    r = random.Random(11)
    for _ in range(250):
        today, row = _random_loan(r)
        native = loans.compute([row], today)
        assert native == loans.compute([row], today, force_twin=True), (today, row)
        cost = native["items"][0]
        # What the instalments are short of is what is late.
        short = sum(i["left"] for i in cost["installments"] if i["date"] < today.isoformat())
        if row["method"] != "FLEXIBLE" and cost["schedule"]:
            assert min(short, cost["owed"]) == pytest.approx(cost["arrears"], abs=0.01), (today, row)
        assert all((i["left"] == 0) == (i["paid_on"] is not None) for i in cost["installments"])
        # Whatever happened, a plan that ends pays off exactly what is owed plus the interest to come.
        if cost["payoff_date"] and cost["status"] in ("open", "overdue"):
            assert sum(p["amount"] for p in cost["schedule"]) == pytest.approx(cost["owed"] + cost["interest_left"], abs=0.01)
            assert cost["schedule"][-1]["balance"] == 0


def test_rust_and_the_twin_agree_on_what_could_be_done():
    import loans
    import nav_core
    if nav_core._native is None:
        pytest.skip("bt_native not installed")
    r = random.Random(5)
    for _ in range(60):
        today, row = _random_loan(r)
        cases = [{"once": r.uniform(0, 2e5), "smaller": r.random() < .5, "penalty": r.choice((0, 3))},
                 {"each": round(r.uniform(100, 9000), 2)}, {"close": True, "penalty": 1.5}, {"rate_change": r.choice((-1, 2))}]
        native = loans.what_if(row, cases, today)
        assert native == loans.what_if(row, cases, today, force_twin=True), (today, row, cases)
        cost = loans.compute([row], today)["items"][0]
        if cost["status"] in ("open", "overdue"):
            close = native[3]
            assert (close["payments"], close["interest"], close["paid_now"]) == (
                0, 0, pytest.approx(cost["owed"] + close["penalty"], abs=.001))


@pytest.mark.parametrize("twin", [False, True])
def test_known_loans(twin):
    import loans
    base = {"id": "x", "frequency_months": 1, "term_months": 60, "first_payment": None, "rate_basis": "REDUCING",
            "rates": [{"from": "2026-01-10", "rate": 7}], "day_count": "MONTHLY", "compound_unpaid": 0,
            "installment": None, "min_payment": None, "credit_limit": None, "due_date": None}

    def cost(method, today="2026-01-10", fee=0, events=(), **over):
        draw = {"id": "d", "date": "2026-01-10", "kind": "DRAW", "amount": 500_000, "fee": fee}
        rows = [{"statement_interest": None, "prepay_effect": None, "reversed": False, "fee": 0, **e} for e in (draw, *events)]
        return loans.compute([{**base, "method": method, "events": rows, **over}], date.fromisoformat(today),
                             force_twin=twin)["items"][0]

    r = cost("ANNUITY")
    assert (r["installment"], r["effective_rate"], r["payoff_date"]) == (9900.60, 7.0, "2031-01-10")
    assert r["interest_left"] == pytest.approx(94_035.96, abs=0.5)
    # A flat 5% over five years is 9.15%; the interest is 5 × 5% of the whole.
    r = cost("ANNUITY", rate_basis="FLAT", rates=[{"from": "2026-01-10", "rate": 5}])
    assert (r["effective_rate"], round(r["interest_left"])) == (9.15, 125_000)
    # A fee kept back makes the money dearer than the rate says.
    assert cost("ANNUITY", fee=10_000)["effective_rate"] > 7.5
    r = cost("EQUAL_PRINCIPAL")
    assert (r["schedule"][0]["principal"], r["schedule"][0]["interest"]) == (8333.33, 2916.67)
    r = cost("INTEREST_ONLY", term_months=12)
    assert (r["schedule"][0]["amount"], r["schedule"][-1]["amount"]) == (2916.67, 502_916.67)
    r = cost("BULLET", due_date="2027-01-10")
    assert [(p["date"], p["amount"]) for p in r["schedule"]] == [("2027-01-10", 535_000.0)]
    # Actual days: 31 days of a 365-day year.
    r = cost("BULLET", today="2026-02-10", due_date="2027-01-10", day_count="ACTUAL")
    assert r["interest_due"] == round(500_000 * .07 * 31 / 365, 2)


def test_a_flexible_loan_says_what_keeps_the_debt_from_growing(app):
    lid = add(app, method="FLEXIBLE", term_months=None, draw={"date": "2026-08-23"})
    row = only(app)
    assert (row["interest_month"], row["arrears"], row["next_date"], row["status"]) == (2916.67, 0, None, "open")
    assert row["paid_this_month"] == 0
    assert (row["pace"], row["payoff_date"]) == (0, None)      # four months, nothing paid: it never ends
    pay(app, lid, "2026-09-23", 10_000)
    first = only(app)["entries"][1]
    assert (first["interest"], first["principal"], first["balance"]) == (2916.67, 7083.33, 492_916.67)
    for day in ("2026-10-23", "2026-11-23", "2026-12-23"):
        pay(app, lid, day, 30_000)
    row = only(app)
    assert (row["pace"], row["paid_this_month"]) == (25_000, 30_000)
    assert row["payoff_date"] and row["schedule"]


# ── the routes ───────────────────────────────────────────────────────────────

def test_a_missed_instalment_is_overdue_until_it_is_recorded(app):
    lid = add(app, draw={"date": "2026-11-10"})
    row = only(app)
    assert (row["status"], row["arrears"], row["overdue_since"]) == ("overdue", 9900.60, "2026-12-10")
    assert pay(app, lid, "2026-12-20", 9900.60).status_code == 201
    row = only(app)
    assert (row["status"], row["arrears"], row["next_date"], row["next_amount"]) == ("open", 0, "2027-01-10", 9900.60)


def test_paying_extra_ends_sooner_or_makes_the_instalment_smaller(app):
    lid = add(app, draw={"date": "2026-12-10"})
    before = only(app)
    ask = {"date": "2026-12-23", "amount": 100_000}
    sooner = app.post(f"{URL}/{lid}/payment/preview", json={**ask, "prepay_effect": "SOONER"}).json()
    api_schemas.LoanPaymentPreview.model_validate(sooner)
    assert sooner["payoff_date"] < sooner["payoff_before"] == before["payoff_date"]
    assert sooner["interest_left"] < sooner["interest_left_before"] and sooner["overpaid"] == 0
    assert only(app) == before                                 # a preview writes nothing
    pay(app, lid, **{"day": ask["date"], "amount": ask["amount"], "prepay_effect": "SMALLER"})
    after = only(app)
    assert after["installment"] < before["installment"] and after["payoff_date"] == before["payoff_date"]


def test_a_preview_shows_the_plan_and_saves_nothing(app):
    r = app.post(f"{URL}/preview", json=terms(name="")).json()
    api_schemas.LoanCostOut.model_validate(r)
    assert (r["installment"], len(r["schedule"])) == (9900.60, 60)
    assert app.get(URL).json()["items"] == []


def test_money_put_into_the_portfolio_is_one_deposit_that_only_the_loan_can_undo(app):
    lid = add(app, method="FLEXIBLE", term_months=None,
              draw={"fee": 5_000, "book_amount": 300_000, "account_id": "A1"})
    row = app.get(CASH).json()[0]
    assert (row["investment"], row["flow_type"], row["loan_id"]) == (300_000, "DEPOSIT", lid)
    assert app.delete(f"{CASH}/{row['id']}").json()["detail"]["code"] == "loan_money"
    edit = {"account_id": "A1", "date": row["date"], "flow_type": "DEPOSIT", "amount": 1}
    assert app.put(f"{CASH}/{row['id']}", json=edit).status_code == 409
    pay(app, lid, "2026-02-10", 20_000, paid_from="BOOK", account_id="A1")
    pay(app, lid, "2026-03-10", 20_000)                        # from the user's own pocket: no cash row
    assert sorted(r["investment"] for r in app.get(CASH).json()) == [-20_000, 300_000]
    paid = only(app)["entries"][1]
    assert (paid["book_amount"], paid["paid_from"], paid["interest"]) == (20_000, "BOOK", 2916.67)
    app.post(f"{URL}/{lid}/events/{paid['id']}/reverse")
    app.post(f"{URL}/{lid}/events/{paid['id']}/reverse")       # twice is once
    assert [r["investment"] for r in app.get(CASH).json()] == [300_000]
    row = only(app)
    assert [e["reversed"] for e in row["entries"]] == [False, True, False]
    assert row["paid"] == 20_000


def test_pressing_save_twice_books_once(app):
    rid = str(uuid.uuid4())
    draw = {"book_amount": 1000, "account_id": "A1"}
    assert add(app, request_id=rid, draw=draw) == add(app, request_id=rid, draw=draw)
    assert len(app.get(URL).json()["items"]) == len(app.get(CASH).json()) == 1
    assert app.post(URL, json=terms(request_id=rid, rate=9)).status_code == 409
    pid = str(uuid.uuid4())
    assert pay(app, rid, "2026-02-10", 5000, request_id=pid).json()["replayed"] is False
    assert pay(app, rid, "2026-02-10", 5000, request_id=pid).json()["replayed"] is True
    assert pay(app, rid, "2026-02-10", 6000, request_id=pid).status_code == 409


def test_a_refused_entry_leaves_nothing_behind(app):
    lid = add(app)
    assert pay(app, lid, "2026-02-10", 100, paid_from="BOOK", account_id="nobody").status_code == 404
    assert pay(app, lid, "2026-02-10", 100, paid_from="BOOK", account_id="F1").status_code == 409   # a fund's money
    assert pay(app, lid, "2026-12-24", 100).status_code == 422                                      # still to come
    assert pay(app, lid, "2026-01-09", 100).status_code == 422                                      # before the loan
    assert pay(app, lid, "2026-02-10", 0).status_code == 422
    assert len(only(app)["entries"]) == 1 and app.get(CASH).json() == []


@pytest.mark.parametrize("over", [
    {"name": " "}, {"method": "GIFT"}, {"term_months": None}, {"frequency_months": 3, "term_months": 10},
    {"frequency_months": 2}, {"rate": -1}, {"rate": 201}, {"first_payment": "2026-01-10"},
    {"method": "BULLET"}, {"draw": {"amount": 0}}, {"draw": {"fee": 500_000}}, {"draw": {"date": "10/01/2026"}},
    {"draw": {"book_amount": 10}}, {"draw": {"book_amount": 600_000, "account_id": "A1"}},
    {"draw": {"date": "2027-01-10", "book_amount": 10, "account_id": "A1"}},
])
def test_terms_that_cannot_be_are_refused(app, over):
    assert app.post(URL, json=terms(**over)).status_code == 422
    assert app.get(URL).json()["items"] == []


def test_a_new_rate_leaves_the_interest_so_far_alone(app):
    lid = add(app, method="FLEXIBLE", term_months=None)
    cost = only(app)["interest_cost"]
    assert app.post(f"{URL}/{lid}/rate", json={"rate": 8, "on": "2026-12-24"}).status_code == 200
    row = only(app)
    assert (row["interest_cost"], row["rate"], [r["rate"] for r in row["rates"]]) == (cost, 7, [7, 8])
    app.post(f"{URL}/{lid}/rate", json={"rate": 9, "on": "2026-06-10"})
    row = only(app)
    assert row["interest_cost"] > cost and [r["rate"] for r in row["rates"]] == [7, 9]
    flat = add(app, rate_basis="FLAT")
    assert app.post(f"{URL}/{flat}/rate", json={"rate": 8, "on": "2026-06-10"}).status_code == 409


def test_the_lenders_balance_is_the_one_counted_on(app):
    lid = add(app, method="FLEXIBLE", term_months=None)
    app.post(f"{URL}/{lid}/check", json={"date": "2026-12-23", "principal": 480_000, "interest": 100})
    row = only(app)
    assert (row["principal"], row["interest_due"], row["owed"]) == (480_000, 100, 480_100)
    assert row["entries"][-1]["adjusted"] < 0
    app.post(f"{URL}/{lid}/check", json={"date": "2026-12-23", "principal": 0, "confirmed": True, "interest": 0})
    assert only(app)["status"] == "closed"


def test_an_undone_first_entry_can_be_entered_again(app):
    lid = add(app)
    app.post(f"{URL}/{lid}/events/{only(app)['entries'][0]['id']}/reverse")
    assert only(app)["drawn"] == 0
    assert pay(app, lid, "2026-02-10", 100).status_code == 409
    again = {"date": "2026-01-10", "amount": 400_000}
    assert app.post(f"{URL}/{lid}/draw", json=again).status_code == 201
    assert app.post(f"{URL}/{lid}/draw", json=again).status_code == 409      # paid out once
    assert only(app)["drawn"] == 400_000


def test_editing_terms_and_deleting(app):
    lid = add(app, draw={"book_amount": 1000, "account_id": "A1"})
    body = {k: v for k, v in terms(rate=6, term_months=48).items() if k != "draw"}
    assert app.put(f"{URL}/{lid}", json=body).status_code == 200
    row = only(app)
    assert (row["rate"], row["term_months"], len(row["rates"])) == (6, 48, 1)
    pay(app, lid, "2026-02-10", 5000)
    assert app.delete(f"{URL}/{lid}").status_code == 409
    app.post(f"{URL}/{lid}/events/{only(app)['entries'][1]['id']}/reverse")
    assert app.delete(f"{URL}/{lid}").status_code == 200
    assert app.get(URL).json()["items"] == [] and app.get(CASH).json() == []


def test_loans_are_synced_and_audited():
    import db
    from sync import config as sync_config
    tables = {t for t, _ in sync_config.SYNC_TABLES}
    for table in ("loans", "loan_events"):
        assert table in tables and table in sync_config.MONEY_TABLES and table in db.AUDITED_TABLES


# ── what-if ──────────────────────────────────────────────────────────────────

def test_what_if_measures_each_case_against_carrying_on_and_writes_nothing(app):
    loan_id = add(app)
    for month in range(2, 13):
        assert pay(app, loan_id, f"2026-{month:02d}-10", 9900.60).status_code == 201
    before = app.get(URL).json()
    r = app.post(f"{URL}/{loan_id}/what-if", json={"once": 50_000, "each": 2000, "penalty": 2})
    assert r.status_code == 200, r.text
    api_schemas.LoanWhatIfOut.model_validate(r.json())
    items = r.json()["items"]
    assert [i["case"] for i in items] == ["NOW", "ONCE", "ONCE_SMALLER", "EACH", "CLOSE", *["RATE"] * 4]
    now, once, smaller, each, close, less, more = items[:7]
    assert now["saved"] is None and now["payment"] == once["payment"] == 9900.60 and each["payment"] == 11_900.60
    assert once["months_sooner"] > 0 and smaller["months_sooner"] == 0 and smaller["payment"] < now["payment"]
    assert once["saved"] > smaller["saved"]
    # What is saved is the interest no longer to come, less the penalty.
    assert close["saved"] == pytest.approx(now["interest"] - close["penalty"], abs=.01)
    assert close["to_pay"] == close["paid_now"] and close["payments"] == 0
    assert (less["rate"], more["rate"]) == (6, 8) and less["saved"] > 0 > more["saved"]
    assert [i["change"] for i in items] == [0] * 5 + [-1, 1, 2, 3]
    assert app.get(URL).json() == before


def test_what_if_on_a_flexible_loan_says_when_a_monthly_amount_ends_it(app):
    loan_id = add(app, method="FLEXIBLE", term_months=None, draw={"date": "2026-12-01", "amount": 100_000})
    r = app.post(f"{URL}/{loan_id}/what-if", json={"each": 5000}).json()["items"]
    assert (r[0]["case"], r[0]["payoff_date"]) == ("NOW", None)      # nothing paid yet: no pace
    assert [i["case"] for i in r] == ["NOW", "EACH", "CLOSE"]        # nor one to try other rates on
    each = next(i for i in r if i["case"] == "EACH")
    assert each["payment"] == 5000 and each["payoff_date"] == "2028-10-23" and each["saved"] is None
    # Less than the interest never ends it.
    r = app.post(f"{URL}/{loan_id}/what-if", json={"each": 500}).json()["items"]
    assert next(i for i in r if i["case"] == "EACH")["payoff_date"] is None


def test_what_if_needs_a_debt(app):
    loan_id = add(app)
    app.post(f"{URL}/{loan_id}/check", json={"date": "2026-12-01", "principal": 0, "confirmed": True, "interest": 0})
    assert app.post(f"{URL}/{loan_id}/what-if", json={"once": 100}).status_code == 409


# ── the part in the portfolio ────────────────────────────────────────────────

def test_the_part_in_the_portfolio_follows_the_money_that_went_there(app):
    add(app, draw={"amount": 100_000, "book_amount": 60_000, "account_id": "A1"})
    add(app, name="Another", draw={"amount": 50_000})
    body = app.get(URL).json()
    api_schemas.LoansOut.model_validate(body)
    a = next(i for i in body["items"] if i["name"] == "Example loan")
    inv = body["totals"]["invested"]
    assert a["share"] == 0.6 and inv["principal"] == 60_000 and inv["rate"] == 7
    assert inv["owed"] == pytest.approx(a["owed"] * .6, abs=.01)
    assert inv["cost"] == pytest.approx(a["interest_cost"] * .6, abs=.01)


def test_a_dearer_rate_on_a_late_loan_does_not_end_it_sooner(app):
    """The late instalment is on top of the next payment; spreading it again ended the loan a month early."""
    loan_id = add(app, draw={"date": "2026-11-10", "amount": 500_000})      # the one of 12-10 was not paid
    items = app.post(f"{URL}/{loan_id}/what-if", json={}).json()["items"]
    assert [i["months_sooner"] for i in items if i["case"] == "RATE"] == [0, 0, 0, 0]


# ── loans in periods ─────────────────────────────────────────────────────────

WAYS = ("ANNUITY", "EQUAL_PRINCIPAL", "INTEREST_ONLY", "NOTHING", "FIXED")


def period(months, rate, how, amount=None):
    return {"months": months, "rate": rate, "how": how, "amount": amount}


def designed(*periods, **over):
    return terms(method="PERIODS", term_months=None, periods=list(periods), **over)


def _random_periods(r):
    today, row = _random_loan(r)
    every = row["frequency_months"]
    periods = [period(every * r.randrange(1, 14), r.choice((0, 3.5, 7, 18)), r.choice(WAYS), 2500.0)
               for _ in range(r.randrange(1, 6))]
    draws = [e for e in row["events"] if e["kind"] == "DRAW"][:1]
    return today, {**row, "method": "PERIODS", "periods": periods, "rate_basis": "REDUCING", "due_date": None,
                   "extras": [{"month": m, "amount": 12_000.0} for m in sorted(r.sample(range(1, 40), r.randrange(0, 4)))],
                   "events": draws + [e for e in row["events"] if e["kind"] != "DRAW"], "installment": None,
                   "compound_unpaid": 0, "planned": r.random() < .2,
                   "rates": [{**row["rates"][0], "rate": periods[0]["rate"]}, *row["rates"][1:]]}


def test_rust_and_the_twin_agree_on_loans_in_periods():
    import loans
    import nav_core
    if nav_core._native is None:
        pytest.skip("bt_native not installed")
    r = random.Random(23)
    for _ in range(150):
        today, row = _random_periods(r)
        native = loans.compute([row], today)
        assert native == loans.compute([row], today, force_twin=True), (today, row)
        cost = native["items"][0]
        if cost["payoff_date"] and cost["status"] in ("open", "overdue"):
            assert sum(p["amount"] for p in cost["schedule"]) == pytest.approx(cost["owed"] + cost["interest_left"], abs=.01)
            assert cost["schedule"][-1]["balance"] == 0
        if cost["status"] == "planned":
            assert cost["owed"] == cost["interest_cost"] == native["totals"]["owed"] == native["totals"]["open"] == 0
        cases = [{"once": 4e4, "smaller": True}, {"each": 700.0}, {"rate_change": 1.0}]
        assert loans.what_if(row, cases, today) == loans.what_if(row, cases, today, force_twin=True), (today, row)


@pytest.mark.parametrize("periods, first, interest", [
    ([period(60, 0, "NOTHING"), period(60, 10, "ANNUITY")], [0, 10_623.52], 137_411),
    ([period(24, 5, "INTEREST_ONLY"), period(60, 5, "ANNUITY")], [2083.33, 9435.62], 116_137),
    ([period(12, 3, "ANNUITY"), period(12, 5, "ANNUITY"), period(36, 7, "ANNUITY")], [8984.35, 9347.61, 9630.25], 66_672),
])
def test_known_loans_in_periods(app, periods, first, interest):
    r = app.post(f"{URL}/preview", json=designed(*periods)).json()
    api_schemas.LoanCostOut.model_validate(r)
    assert [p["payment"] for p in r["parts"]] == first
    assert r["whole_cost"] == pytest.approx(interest, abs=1)
    assert app.get(URL).json()["items"] == []


def test_a_loan_in_periods_is_paid_and_edited_like_any_other(app):
    lid = app.post(URL, json=designed(period(6, 0, "NOTHING"), period(54, 6, "ANNUITY"),
                                      extras=[{"month": 24, "amount": 30_000}, {"month": 24, "amount": 5_000}])).json()["id"]
    row = only(app)
    assert (row["term_months"], row["extras"], row["rates"][0]["rate"]) == (60, [{"month": 24, "amount": 35_000}], 0)
    # Six months of nothing, then the payments of 8, 9, 10, 11 and 12-10 were not made.
    assert (row["status"], row["overdue_since"], row["parts"][0]["payment"]) == ("overdue", "2026-08-10", 0)
    assert row["arrears"] == pytest.approx(5 * row["parts"][1]["payment"], abs=.01)
    assert pay(app, lid, "2026-12-20", row["arrears"]).status_code == 201
    assert only(app)["status"] == "open"
    # The lender's change holds until the next period; editing the design keeps it.
    assert app.post(f"{URL}/{lid}/rate", json={"rate": 8, "on": "2026-12-23"}).status_code == 200
    body = {k: v for k, v in designed(period(6, 1, "NOTHING"), period(24, 6, "ANNUITY"), period(30, 7, "ANNUITY")).items()
            if k != "draw"}
    assert app.put(f"{URL}/{lid}", json=body).status_code == 200
    row = only(app)
    assert ([x["rate"] for x in row["rates"]], row["rate"], row["parts"][2]["rate"]) == ([1, 8], 8, 7)
    kinds = [i["case"] for i in app.post(f"{URL}/{lid}/what-if", json={"once": 9000}).json()["items"]]
    assert kinds[:3] == ["NOW", "ONCE", "ONCE_SMALLER"]


@pytest.mark.parametrize("over", [
    {"periods": []}, {"periods": [period(0, 5, "ANNUITY")]}, {"periods": [period(12, 5, "GIFT")]},
    {"periods": [period(12, 5, "FIXED")]}, {"periods": [period(12, -1, "ANNUITY")]},
    {"periods": [period(601, 5, "ANNUITY")]}, {"periods": [period(4, 5, "ANNUITY")], "frequency_months": 3},
    {"extras": [{"month": 12, "amount": 5}]}, {"extras": [{"month": 3, "amount": 0}]},
])
def test_periods_that_cannot_be_are_refused(app, over):
    assert app.post(URL, json={**designed(period(12, 5, "ANNUITY")), **over}).status_code == 422
    assert app.get(URL).json()["items"] == []


def test_a_planned_loan_is_not_a_debt_until_it_is_borrowed(app):
    lid = app.post(URL, json=designed(period(60, 5, "ANNUITY"), planned=True, draw={"date": "2026-12-01"})).json()["id"]
    body = app.get(URL).json()
    api_schemas.LoansOut.model_validate(body)
    row = body["items"][0]
    assert (row["status"], row["planned"], row["owed"], len(row["schedule"])) == ("planned", True, 0, 60)
    assert body["totals"]["open"] == body["totals"]["principal"] == 0
    assert pay(app, lid, "2026-12-20", 100).status_code == 409
    book = {"book_amount": 1000, "account_id": "A1"}
    assert app.post(URL, json=terms(planned=True, draw=book)).status_code == 422
    # The bank paid out later, and less.
    got = {"date": "2026-12-20", "amount": 450_000, "fee": 500, **book, "request_id": str(uuid.uuid4())}
    assert app.post(f"{URL}/{lid}/borrowed", json={**got, "date": "2026-12-24"}).status_code == 422      # still to come
    assert app.post(f"{URL}/{lid}/borrowed", json=got).json()["replayed"] is False
    assert app.post(f"{URL}/{lid}/borrowed", json=got).json()["replayed"] is True
    assert app.post(f"{URL}/{lid}/borrowed", json={**got, "request_id": None}).status_code == 409
    row = only(app)
    assert (row["status"], row["planned"], row["principal"], row["next_date"]) == ("open", False, 450_000, "2027-01-20")
    assert (row["rates"][0]["from"], len(app.get(CASH).json())) == ("2026-12-20", 1)
    assert [e["reversed"] for e in row["entries"]] == [True, False]


def test_a_planned_loan_is_in_no_reminder_and_on_no_calendar(app, monkeypatch):
    import calendar_feed
    import loan_alerts
    monkeypatch.setattr(calendar_feed, "date", _Today)  # past its day the loan reads as late
    app.post(URL, json=designed(period(2, 5, "NOTHING"), planned=True, draw={"date": "2026-11-01"}))
    app.post(URL, json=designed(period(2, 5, "NOTHING"), name="Taken", draw={"date": "2026-10-28"}))
    with app.db.get_db() as conn:
        rows = app.loans.rows(conn)
        days = calendar_feed.loan_events(conn, date(2026, 1, 1), date(2027, 12, 31))
    said = loan_alerts.wanted(rows, app.loans.compute(rows, TODAY)["items"], TODAY)
    assert [(s["rule_id"], s["snapshot"]["title"]) for s in said] == [("loan:MATURITY", "Taken · has to be paid back")]
    assert [(d["date"], "ครบกำหนดคืน" in d["title"]) for d in days] == [("2026-12-28", True)]


def test_a_planned_loan_can_be_given_another_amount_and_day(app):
    lid = add(app, planned=True, draw={"date": "2027-03-01"})
    new = {"date": "2027-05-01", "amount": 300_000, "fee": 1000}
    edit = {k: v for k, v in terms(term_months=24).items() if k != "draw"}
    assert app.put(f"{URL}/{lid}", json={**edit, "draw": new}).status_code == 200
    loan = only(app)
    kept = [e for e in loan["entries"] if not e["reversed"]]
    assert [(e["date"], e["amount"], e["fee"]) for e in kept] == [("2027-05-01", 300_000, 1000)]
    assert (loan["rates"][0]["from"], len(loan["schedule"]), loan["next_date"]) == ("2027-05-01", 24, "2027-06-01")
    # Saved again with nothing changed about the money, no entry is written.
    assert app.put(f"{URL}/{lid}", json={**edit, "draw": new}).status_code == 200
    assert len(only(app)["entries"]) == len(loan["entries"])
    assert app.put(f"{URL}/{lid}", json={**edit, "draw": {**new, "account_id": "A1", "book_amount": 10}}).status_code == 422
    taken = add(app, name="Taken")
    assert app.put(f"{URL}/{taken}", json={**edit, "draw": new}).status_code == 422
