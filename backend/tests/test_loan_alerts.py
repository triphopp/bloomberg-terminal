"""Loan reminders (loan_alerts.py) and loan days on the calendar. Names and amounts are made up."""
import json
from datetime import date


from test_loans import TODAY, URL, add, app, pay  # noqa: F401 — `app` is the fixture


def row(method="ANNUITY", today="2026-12-23", events=(), **over):
    """(rows, costs) of one loan, drawn 2026-01-10."""
    import loans
    draw = {"id": "d", "date": "2026-01-10", "kind": "DRAW", "amount": 120_000, "paid_from": None, "account_id": None}
    blank = {"fee": 0, "statement_interest": None, "prepay_effect": None, "reversed": False, "paid_from": "POCKET",
             "account_id": None}
    r = {"id": "0123456789abcdef", "name": "Example", "currency": "THB", "method": method, "frequency_months": 1,
         "term_months": 24, "first_payment": None, "rates": [{"from": "2026-01-10", "rate": 6}], "rate_basis": "REDUCING",
         "day_count": "MONTHLY", "compound_unpaid": 0, "installment": None, "min_payment": None, "credit_limit": None,
         "due_date": None, "events": [{**blank, **e} for e in (draw, *events)], **over}
    return [r], loans.compute([r], date.fromisoformat(today))["items"]


def paid(*days, amount=5318.47, **over):
    return [{"id": d, "date": d, "kind": "PAYMENT", "amount": amount, **over} for d in days]


def said(today, cash=None, **over):
    import loan_alerts
    rows, costs = row(today=today, **over)
    return {r["rule_id"][5:]: r for r in loan_alerts.wanted(rows, costs, date.fromisoformat(today), lambda a: cash)}


ALL_YEAR = [f"2026-{m:02d}-10" for m in range(2, 13)]


def test_a_payment_is_said_seven_days_ahead_and_again_the_day_before():
    assert said("2027-01-02", events=paid(*ALL_YEAR)) == {}
    week, last = said("2027-01-03", events=paid(*ALL_YEAR)), said("2027-01-09", events=paid(*ALL_YEAR))
    assert set(week) == set(last) == {"DUE"}
    assert week["DUE"]["bar_time"].startswith("2027-01-10#7#") and last["DUE"]["bar_time"].startswith("2027-01-10#1#")
    assert week["DUE"]["snapshot"]["detail"] == "฿5,318.47"


def test_the_day_itself_is_said_aloud_and_can_be_recorded_at_once():
    day = said("2027-01-10", events=paid(*ALL_YEAR))
    assert set(day) == {"DUE_TODAY"} and day["DUE_TODAY"]["snapshot"]["one_press"]
    from routers.alert_rules import _ruleless_notify
    assert _ruleless_notify("loan:DUE_TODAY", {}) == ["ticker", "toast"] and _ruleless_notify("loan:DUE", {}) == ["ticker"]
    late = said("2027-01-10", events=paid(*ALL_YEAR[:-1]))
    assert set(late) == {"DUE_TODAY", "OVERDUE"} and not late["DUE_TODAY"]["snapshot"]["one_press"]


def test_what_is_late_is_named_by_its_day():
    events = [*paid(*ALL_YEAR[:9]), *paid("2026-11-10", amount=4000)]
    assert said("2026-11-20", events=events)["OVERDUE"]["snapshot"]["detail"] == "10 Nov: ฿1,318.47 short of ฿5,318.47"
    detail = said("2026-12-20", events=paid(*ALL_YEAR[:8]))["OVERDUE"]["snapshot"]["detail"]
    assert detail == "10 Oct: ฿5,318.47 not recorded as paid · 10 Nov: ฿5,318.47 not recorded as paid · and 1 more, ฿15,955.41 in all"


def test_a_late_payment_is_said_until_it_is_recorded_and_again_every_week():
    first, later = said("2026-12-11", events=paid(*ALL_YEAR[:-1])), said("2026-12-18", events=paid(*ALL_YEAR[:-1]))
    assert first["OVERDUE"]["snapshot"]["date"] == "2026-12-10"
    assert first["OVERDUE"]["bar_time"] != later["OVERDUE"]["bar_time"]
    assert "OVERDUE" not in said("2026-12-18", events=paid(*ALL_YEAR))


def test_a_lump_is_said_three_months_ahead_not_as_an_ordinary_payment():
    over = {"method": "BULLET", "due_date": "2027-01-10"}
    assert said("2026-10-01", **over) == {}
    assert said("2026-10-12", **over)["MATURITY"]["bar_time"].startswith("2027-01-10#90#")
    assert set(said("2027-01-05", **over)) == {"MATURITY"}


def test_a_flexible_loan_speaks_at_the_end_of_the_month():
    over = {"method": "FLEXIBLE", "term_months": None}
    assert said("2026-12-20", **over) == {}
    assert set(said("2026-12-28", **over)) == {"UNPAID_MONTH"}
    assert set(said("2026-12-28", events=paid("2026-12-05", amount=100), **over)) == {"BELOW_INTEREST"}
    assert said("2026-12-28", events=paid("2026-12-05", amount=5000), **over) == {}
    late = said("2026-12-20", events=paid("2026-12-05", amount=700), due_date="2027-12-20", **over)
    assert set(late) == {"OFF_PACE"}


def test_cash_is_checked_only_for_payments_out_of_the_portfolio():
    book = {"events": paid(*ALL_YEAR, paid_from="BOOK", account_id="A1")}
    assert "CASH_SHORT" in said("2027-01-05", cash=1000, **book)
    assert "CASH_SHORT" not in said("2027-01-05", cash=9000, **book)
    assert "CASH_SHORT" not in said("2027-01-05", cash=0, events=paid(*ALL_YEAR))


def test_recording_the_payment_clears_the_reminder_at_once(app, monkeypatch):  # noqa: F811
    import loan_alerts
    monkeypatch.setattr(loan_alerts, "date", type("D", (date,), {"today": classmethod(lambda c: TODAY)}))

    def standing():
        with app.db.get_db() as conn:
            return [(r["rule_id"], json.loads(r["snapshot_json"])) for r in conn.execute(
                "SELECT rule_id, snapshot_json FROM alert_events WHERE acked = 0 AND rule_id LIKE 'loan:%'")]

    loan_id = add(app, draw={"date": "2026-11-10", "amount": 500_000})
    kind, snap = standing()[0]
    assert kind == "loan:OVERDUE" and snap["loan_id"] == loan_id and "9,900.60" in snap["detail"]
    pay(app, loan_id, "2026-12-15", 4000)
    assert "5,900.60 short of" in standing()[0][1]["detail"]         # the same row, with what is late now
    pay(app, loan_id, "2026-12-20", 5900.60)
    assert standing() == []


def test_the_calendar_shows_what_was_paid_what_is_late_and_what_is_agreed(app):  # noqa: F811
    import calendar_feed
    loan_id = add(app, draw={"date": "2026-10-10", "amount": 500_000})
    pay(app, loan_id, "2026-11-10", 9900.60)
    app.post(f"{URL}/{loan_id}/rate", json={"rate": 8, "on": "2027-01-01"})
    with app.db.get_db() as conn:
        conn_rows = calendar_feed.loan_events(conn, date(2026, 11, 1), date(2027, 1, 31))
    days = {(e["date"], e["title"].removesuffix(" Example loan")): e for e in conn_rows}
    assert set(days) == {("2026-11-10", "จ่ายแล้ว"), ("2026-12-10", "ค้างจ่าย"), ("2027-01-01", "ดอกเบี้ยเปลี่ยน"),
                         ("2027-01-10", "จ่ายงวด")}
    assert days["2026-11-10", "จ่ายแล้ว"]["done"] and days["2026-12-10", "ค้างจ่าย"]["due"]
    assert all(e["kind"] == "LOAN" and e["ref"] == {"type": "loan", "id": loan_id} for e in conn_rows)
    # Said by loan_alerts, not a second time by the calendar; off to Google like any PORT day.
    assert calendar_feed.alertable(conn_rows, date(2027, 1, 10)) == []
    import gcal_sync
    e = days["2027-01-10", "จ่ายงวด"]
    assert gcal_sync.event_body(e)["start"] == {"date": "2027-01-10"}
    assert gcal_sync.wanted(e, {"categories": ["PORT"], "macro_impact": "high"})
    assert not gcal_sync.wanted(e, {"categories": ["MACRO", "THESIS"], "macro_impact": "high"})
