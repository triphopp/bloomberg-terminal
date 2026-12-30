"""Instalments paid with one press, entries corrected afterwards, and what is asked about
before it is saved (routers/loans.py, loan_checks.py). Names and amounts are made up."""
import pytest

import api_schemas
from test_loans import CASH, URL, add, app, only, pay  # noqa: F401 — `app` is the fixture; today = 2026-12-23

PAY = 9900.60                                             # 500,000 at 7%, 60 instalments


def months(row):
    return {i["date"][5:7]: (i["status"], i["left"], i["days_late"]) for i in row["installments"]}


def replace(app, loan_id, entry_id, **body):
    return app.post(f"{URL}/{loan_id}/events/{entry_id}/replace", json=body)


def ask(r):
    """The questions a write was held back with."""
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "confirm"
    return r.json()["detail"]["message"]


# ── one press ────────────────────────────────────────────────────────────────

def test_paid_records_the_oldest_instalment_short(app):
    lid = add(app, draw={"date": "2026-10-10"})
    paid = lambda due, **b: app.post(f"{URL}/{lid}/paid", json={"due": due, **b})  # noqa: E731
    assert months(only(app)) == {"11": ("missed", PAY, 43), "12": ("missed", PAY, 13), "01": ("next", PAY, 0)}
    assert "2026-11-10" in paid("2026-12-10").json()["detail"]             # the older one first
    first = paid("2026-11-10", on="DUE_DAY").json()
    assert (first["date"], first["amount"], first["replayed"]) == ("2026-11-10", PAY, False)
    assert paid("2026-11-10").json()["id"] == first["id"]                  # pressed twice is one payment
    pay(app, lid, "2026-12-12", 5000)
    assert paid("2026-12-10").json()["amount"] == 4900.60                  # only what is left of it
    assert months(only(app)) == {"11": ("paid", 0, 0), "12": ("late", 0, 13), "01": ("next", PAY, 0)}
    assert paid("2027-01-10", on="DUE_DAY").status_code == 422             # its day is still to come
    assert paid("2027-01-10").status_code == 201
    assert months(only(app))["01"] == ("paid", 0, 0)
    assert paid("2027-02-10").status_code == 409
    # Undone, what was paid since goes to the older ones: the newest is short, and can be pressed again.
    app.post(f"{URL}/{lid}/events/{first['id']}/reverse")
    assert [i["left"] for i in only(app)["installments"]] == [0, 0, PAY]
    assert paid("2027-01-10").json()["replayed"] is False
    assert [i["left"] for i in only(app)["installments"]] == [0, 0, 0]


def test_paid_comes_from_where_the_last_payment_came(app):
    lid = add(app, draw={"date": "2026-11-10"})
    assert only(app)["pays_from"] is None
    pay(app, lid, "2026-12-10", PAY, paid_from="BOOK", account_id="A1")
    assert only(app)["pays_from"] == "A1"
    app.post(f"{URL}/{lid}/paid", json={"due": "2027-01-10"})
    assert [r["investment"] for r in app.get(CASH).json()] == [-PAY, -PAY]


# ── a correction ─────────────────────────────────────────────────────────────

def test_an_old_payment_is_corrected_and_everything_after_it_follows(app):
    right, wrong = add(app, name="Right"), add(app, name="Wrong")
    for m in range(2, 13):
        pay(app, right, f"2026-{m:02d}-10", PAY)
        r = pay(app, wrong, f"2026-{m:02d}-10", 990.06 if m == 3 else PAY)
        march = r.json()["id"] if m == 3 else march if m > 3 else None
    body = {"date": "2026-03-10", "amount": PAY}
    shown = app.post(f"{URL}/{wrong}/payment/preview", json={**body, "replaces": march}).json()
    api_schemas.LoanPaymentPreview.model_validate(shown)
    assert (shown["arrears_before"], shown["arrears"]) == (8910.54, 0)
    new = replace(app, wrong, march, **body)
    assert new.status_code == 201
    assert replace(app, wrong, march, **body).json() == {"ok": True, "id": new.json()["id"], "replayed": True}
    a, b = sorted(app.get(URL).json()["items"], key=lambda i: i["name"])
    for k in ("owed", "arrears", "interest_cost", "installments", "schedule"):
        assert a[k] == b[k]
    api_schemas.LoanOut.model_validate(b)
    old = next(e for e in b["entries"] if e["id"] == march)
    now = next(e for e in b["entries"] if e["replaces"] == march)
    assert (old["reversed"], old["amount"], now["amount"]) == (True, 990.06, PAY)
    # A correction can be corrected; the one it replaced cannot.
    assert replace(app, wrong, march, date="2026-03-11", amount=PAY).status_code == 409
    assert replace(app, wrong, now["id"], date="2026-03-11", amount=PAY).status_code == 201


def test_the_cash_entry_follows_the_correction(app):
    lid = add(app, draw={"date": "2026-11-10"})
    e = pay(app, lid, "2026-12-10", 9000, paid_from="BOOK", account_id="A1").json()["id"]
    assert replace(app, lid, e, date="2026-12-11", amount=PAY, account_id="A1").status_code == 201
    assert [(r["date"][:10], r["investment"]) for r in app.get(CASH).json()] == [("2026-12-11", -PAY)]
    e = only(app)["entries"][-1]["id"]
    assert replace(app, lid, e, date="2026-12-11", amount=PAY).status_code == 201    # from the pocket after all
    assert app.get(CASH).json() == []


def test_the_money_received_can_be_corrected(app):
    lid = add(app, draw={"date": "2026-11-10", "amount": 50_000})
    pay(app, lid, "2026-12-10", 990.06)
    e = only(app)["entries"][0]["id"]
    assert replace(app, lid, e, date="2026-12-11", amount=500_000).status_code == 422       # after a payment
    assert replace(app, lid, e, date="2026-11-08", amount=500_000).status_code == 201
    row = only(app)
    assert (row["drawn"], row["rates"][0]["from"], row["installment"]) == (500_000, "2026-11-08", PAY)


def test_a_correction_that_cannot_be_changes_nothing(app):
    lid = add(app, draw={"date": "2026-11-10"})
    e = pay(app, lid, "2026-12-10", PAY).json()["id"]
    before = only(app)
    assert replace(app, lid, e, date="2026-12-24", amount=PAY).status_code == 422            # still to come
    assert replace(app, lid, e, date="2026-11-01", amount=PAY).status_code == 422            # before the loan
    assert replace(app, lid, e, date="2026-12-10", amount=0).status_code == 422
    assert replace(app, lid, e, date="2026-12-10", amount=PAY, account_id="nobody").status_code == 404
    assert replace(app, lid, "00000000-0000-0000-0000-000000000000", date="2026-12-10", amount=1).status_code == 404
    assert replace(app, lid, e, date="2026-12-10", amount=PAY).json()["replayed"]            # nothing was changed
    assert only(app) == before


# ── what looks like a slip ───────────────────────────────────────────────────

@pytest.mark.parametrize("amount, asks", [
    (PAY, None), (12_000, None), (5_000, None), (500_000, None),
    (990.06, "The instalment is ฿9,900.60"), (99_006, "The instalment is ฿9,900.60"), (900_000, "was owed that day")])
def test_an_amount_far_from_the_instalment_is_asked_about(app, amount, asks):
    lid = add(app, draw={"date": "2026-11-10"})
    sent = {"date": "2026-12-10", "amount": amount, "confirmed": False}
    r = app.post(f"{URL}/{lid}/payment", json=sent)
    if asks is None:
        assert r.status_code == 201, r.text
        return
    assert asks in ask(r)
    assert len(only(app)["entries"]) == 1                      # nothing was saved
    assert app.post(f"{URL}/{lid}/payment", json={**sent, "confirmed": True}).status_code == 201


def test_what_is_recorded_already_is_asked_about(app):
    rid = "11111111-1111-4111-8111-111111111111"
    lid = add(app, draw={"date": "2026-11-10"})
    sent = {"date": "2026-12-10", "amount": PAY, "confirmed": False, "request_id": rid}
    for _ in range(2):                                         # one press sent twice is no second payment
        assert app.post(f"{URL}/{lid}/payment", json=sent).status_code == 201
    assert "already recorded" in ask(app.post(f"{URL}/{lid}/payment", json={**sent, "request_id": None}))
    loan = {"name": "Again", "method": "ANNUITY", "term_months": 60, "rate": 7, "draw": {"date": "2026-11-10", "amount": 500_000}}
    assert "Example loan is already recorded" in ask(app.post(URL, json=loan))


def test_rates_days_and_balances_that_look_wrong_are_asked_about(app):
    loan = {"name": "New", "method": "ANNUITY", "term_months": 60, "rate": 0.07, "draw": {"date": "2062-12-10", "amount": 500_000}}
    said = ask(app.post(URL, json=loan))
    assert "For 7% a year, type 7" in said and "10 Dec 2062 is more than a year away" in said
    free = {**loan, "rate": 0, "draw": {"date": "2026-11-10", "amount": 500_000}}
    lid = app.post(URL, json=free).json()["id"]                # no interest at all is an ordinary loan
    check = {"date": "2026-12-01", "principal": 50_000}
    assert "฿500,000.00 of principal" in ask(app.post(f"{URL}/{lid}/check", json=check))
    assert "very low" in ask(app.post(f"{URL}/{lid}/rate", json={"rate": 0.05, "on": "2026-12-01"}))
    e = only(app)["entries"][0]["id"]
    assert "more than a year ago" in ask(replace(app, lid, e, date="2016-11-10", amount=500_000))


def test_the_lenders_balance_is_asked_for_every_six_months(app):
    lid = add(app, draw={"date": "2026-06-24"})
    assert (only(app)["check_due"], only(app)["checked_on"]) == (False, None)
    add(app, name="Older", draw={"date": "2026-06-23"})
    older = next(i for i in app.get(URL).json()["items"] if i["name"] == "Older")
    assert older["check_due"]
    app.post(f"{URL}/{older['id']}/check", json={"date": "2026-12-20", "principal": 480_000})
    older = next(i for i in app.get(URL).json()["items"] if i["name"] == "Older")
    assert (older["check_due"], older["checked_on"]) == (False, "2026-12-20")
    assert lid
