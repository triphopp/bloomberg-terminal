"""Trade journal DAY panel (trade_journal.day) against an isolated DB, no network.

The day's total must be the heatmap cell it was opened from (perf_core by_day,
both engines), every list must equal plain SQL, and a fund's day never shows in
the personal book's.
"""
import importlib
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

import book_analytics

# (id, account, symbol, ccy, entry, exit, px_in, px_out, vol, pnl, flag)
_LOTS = [
    ("t-aaa-w", "fin", "AAA", "THB", "2026-03-02", "2026-03-05", 10.0, 12.0, 100, 200.0, "W"),
    ("t-bbb-l", "fin", "BBB", "THB", "2026-03-03", "2026-03-05", 20.0, 18.0, 100, -200.0, "L"),
    ("t-mu-l", "dime", "MU", "USD", "2026-03-04", "2026-03-05", 100.0, 95.0, 10, -50.0, "L"),
    ("t-ccc-o", "fin", "CCC", "THB", "2026-03-05", None, 5.0, None, 300, None, "P"),
    ("t-ddd-w", "fin", "DDD", "THB", "2026-03-09", "2026-03-10", 7.0, 8.0, 100, 100.0, "W"),
    # a fund's lot closing the same day — must stay out of the personal book
    ("t-fund-w", "kongsi", "EEE", "THB", "2026-03-01", "2026-03-05", 1.0, 2.0, 1000, 1000.0, "W"),
]


@pytest.fixture()
def tj(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "journal.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    for init in (db.init_db, db.init_portfolio_v2, db.init_thesis_schema, db.init_guard_schema, db.init_fund_schema):
        init()
    import portfolio_currency
    importlib.reload(portfolio_currency)
    import portfolio_options
    importlib.reload(portfolio_options)
    import routers.portfolio_v2 as pv2
    importlib.reload(pv2)
    import trade_journal
    importlib.reload(trade_journal)
    with db.get_db() as conn:
        conn.execute("INSERT INTO funds (id, name) VALUES ('f1', 'กงสี')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('fin','Finansia','THB')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('dime','Dime','USD')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES ('kongsi','Kongsi','THB','f1')")
        for (tid, acc, sym, ccy, d_in, d_out, px_in, px_out, vol, pnl, flag) in _LOTS:
            usd = ccy == "USD"
            conn.execute(
                "INSERT INTO trades (id, account_id, symbol, currency, date_entry, date_exit, price_entry, "
                "price_exit, volume, pnl_amount, win_loss, entry_trigger, exchange_rate, exit_exchange_rate) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tid, acc, sym, ccy, d_in, d_out, px_in, px_out, vol, pnl, flag, f"why {sym}",
                 33.0 if usd else 1.0, (34.0 if usd else 1.0) if d_out else None))
        # an option bought on 03-05 and sold on 03-10
        conn.execute("INSERT INTO option_contracts (contract_id, occ_symbol, underlying, expiry, strike, option_type) "
                     "VALUES ('k1', 'MU  260417C00120000', 'MU', '2026-04-17', 120, 'call')")
        conn.execute("INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side, quantity, price) "
                     "VALUES ('o-open', 'k1', 'dime', '2026-03-05', 'OPEN', 'BUY', 2, 1.0)")
        conn.execute("INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side, quantity, price, close_reason) "
                     "VALUES ('o-close', 'k1', 'dime', '2026-03-10', 'CLOSE', 'SELL', 2, 1.5, 'TRADE')")
        conn.execute("INSERT INTO option_trade_matches (close_trade_id, open_trade_id, quantity, realized_pnl) "
                     "VALUES ('o-close', 'o-open', 2, 100.0)")
    return trade_journal, pv2, db


def _day(tj, d, account_id=None, **kw):
    mod, pv2, _ = tj
    kw.setdefault("with_calendar", False)
    kw.setdefault("fetch_market", False)
    return mod.day(d, account_id, "THB", **kw)


# ── the heatmap cell ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("scope", [None, "fin", "dime", "fund:f1"])
def test_each_day_sums_to_the_heatmap_cell(tj, scope):
    mod, pv2, _ = tj
    import perf_core
    closed, open_ = book_analytics.analytics_rows(scope, "THB")
    cells = {c["date"]: c for c in perf_core._analytics_twin(closed, open_, "THB")["by_day"]}
    assert cells, "fixture has closed rows in every scope"
    for d, cell in cells.items():
        out = mod.day(d, scope, "THB", closed_rows=closed, with_calendar=False, fetch_market=False)
        s = out["summary"]
        assert s["pnl"] == pytest.approx(cell["pnl"], abs=0.005)
        assert (s["closed"], s["wins"]) == (cell["cnt"], cell["wins"])


def test_option_close_is_in_the_day_with_its_contract(tj):
    out = _day(tj, "2026-03-10")
    by = {r["label"]: r for r in out["closed"]}
    assert set(by) == {"DDD", "MU 2026-04-17 120C"}
    opt = by["MU 2026-04-17 120C"]
    assert opt["instrument"] == "option" and opt["id"] == "o-close" and opt["price_exit"] == 1.5
    assert opt["pnl_native"] == 100.0


def test_closed_rows_carry_the_why_fields_and_holding_days(tj):
    out = _day(tj, "2026-03-05")
    by = {r["symbol"]: r for r in out["closed"]}
    assert by["AAA"]["entry_trigger"] == "why AAA" and by["AAA"]["held_days"] == 3
    # worst first, in the report currency: MU −50 USD × 34 = −1,700 THB < BBB −200 THB
    assert [r["symbol"] for r in out["closed"]] == ["MU", "BBB", "AAA"]


# ── opened ───────────────────────────────────────────────────────────────────

def test_opened_equals_plain_sql(tj):
    _, _, db = tj
    out = _day(tj, "2026-03-05")
    with db.get_db() as conn:
        stock = {r[0] for r in conn.execute(
            "SELECT t.id FROM trades t JOIN portfolio_accounts a ON a.id = t.account_id "
            "WHERE substr(date_entry,1,10)='2026-03-05' AND a.fund_id IS NULL")}
        opts = {r[0] for r in conn.execute(
            "SELECT trade_id FROM option_trades WHERE action='OPEN' AND trade_date='2026-03-05'")}
    assert {r["id"] for r in out["opened"]} == stock | opts
    ccc = next(r for r in out["opened"] if r["symbol"] == "CCC")
    assert ccc["status"] == "OPEN" and ccc["entry_trigger"] == "why CCC"
    opt = next(r for r in out["opened"] if r["instrument"] == "option")
    assert opt["label"] == "MU 2026-04-17 120C" and opt["side"] == "BUY" and opt["volume"] == 2


# ── books ────────────────────────────────────────────────────────────────────

def test_a_funds_day_never_shows_in_the_personal_book(tj):
    personal = _day(tj, "2026-03-05")
    assert "EEE" not in {r["symbol"] for r in personal["closed"]}
    fund = _day(tj, "2026-03-05", "fund:f1")
    assert [r["symbol"] for r in fund["closed"]] == ["EEE"] and fund["opened"] == []
    one = _day(tj, "2026-03-05", "dime")
    assert {r["symbol"] for r in one["closed"]} == {"MU"}


def test_decisions_are_the_ones_written_that_day_in_that_book(tj):
    mod, _, db = tj
    import risk_journal
    with db.get_db() as conn:
        a = risk_journal.record(conn, kind="STOP", decision="CHANGE", reason="widen", account_id="fin", symbol="AAA")
        risk_journal.record(conn, kind="STOP", decision="HOLD", reason="fund", account_id="kongsi", symbol="EEE")
        conn.execute("UPDATE risk_decisions SET created_at = '2026-03-05T10:00:00'")
        risk_journal.record(conn, kind="OTHER", decision="NOTE", reason="another day", symbol="AAA")
    assert [d["id"] for d in _day(tj, "2026-03-05")["decisions"]] == [a]
    assert [d["reason"] for d in _day(tj, "2026-03-05", "fund:f1")["decisions"]] == ["fund"]


# ── theses (stamped UTC, the day is local) ───────────────────────────────────

def test_thesis_notes_land_on_their_local_day(tj):
    _, _, db = tj
    local_noon = datetime(2026, 3, 5, 12, 0).astimezone()
    stamp = local_noon.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")
    with db.get_db() as conn:
        conn.execute("INSERT INTO theses (id, symbol, title) VALUES ('th1', 'AAA', 'AAA thesis')")
        conn.execute("INSERT INTO thesis_notes (id, thesis_id, kind, title, body, created_at, updated_at) "
                     "VALUES ('n1', 'th1', 'RISK', 'margin', 'body', ?, ?)", (stamp, stamp))
        conn.execute("INSERT INTO thesis_notes (id, thesis_id, kind, title, body, created_at, updated_at, deleted_at) "
                     "VALUES ('n2', 'th1', 'RISK', 'gone', '', ?, ?, ?)", (stamp, stamp, stamp))
        conn.execute("INSERT INTO thesis_events (id, thesis_id, event_type, note, occurred_at) "
                     "VALUES ('e1', 'th1', 'REVIEW', 'still holds', ?)",
                     (local_noon.astimezone(timezone.utc).replace(tzinfo=None).isoformat(),))
    out = _day(tj, "2026-03-05")
    assert {(t["type"], t["id"]) for t in out["thesis"]} == {("note", "n1"), ("event", "e1")}
    assert _day(tj, "2026-03-04")["thesis"] == [] and _day(tj, "2026-03-06")["thesis"] == []


# ── market ───────────────────────────────────────────────────────────────────

def test_market_change_holiday_and_missing(tj):
    mod, _, db = tj
    with db.get_db() as conn:
        conn.executemany("INSERT INTO price_bars_daily (symbol, date, close, source, fetched_at) VALUES (?,?,?,?,?)",
                         [("SPY", "2026-03-04", 100.0, "t", "t"), ("SPY", "2026-03-05", 99.0, "t", "t"),
                          ("^VIX", "2026-03-04", 20.0, "t", "t"), ("^VIX", "2026-03-06", 22.0, "t", "t")])
    by = {m["symbol"]: m for m in _day(tj, "2026-03-05")["market"]}
    assert by["SPY"]["status"] == "ok" and by["SPY"]["change_pct"] == pytest.approx(-1.0)
    assert by["^VIX"]["status"] == "closed" and by["^VIX"]["change_pct"] is None
    assert by["QQQ"]["status"] == "missing"            # never fetched
    with db.get_db() as conn:                           # checked past the day, no bar → no session
        conn.execute("INSERT INTO price_bars_coverage (symbol, covered_from, checked_through, checked_at) "
                     "VALUES ('QQQ', '2026-02-20', '2026-03-06', 't')")
    by = {m["symbol"]: m for m in _day(tj, "2026-03-05")["market"]}
    assert by["QQQ"]["status"] == "closed"


def test_market_fetch_runs_behind_the_request_once(tj, monkeypatch):
    mod, _, db = tj
    import price_bars
    import threading
    calls, release = [], threading.Event()

    def fake_ensure(conn, symbols, start, **kw):
        calls.append((tuple(symbols), start))
        release.wait(5)
        return {}
    monkeypatch.setattr(price_bars, "ensure_bars", fake_ensure)
    with db.get_db() as conn:
        assert mod.kick_market_fetch(conn, "2026-03-05") is True
        assert mod.kick_market_fetch(conn, "2026-03-05") is True   # already running: no second thread
        assert mod.kick_market_fetch(conn, "2999-01-01") is False  # the future has no close
    release.set()
    for _ in range(50):
        if not mod._fetching:
            break
        threading.Event().wait(0.05)
    assert len(calls) == 1 and calls[0][1] == "2026-02-23"


# ── calendar ─────────────────────────────────────────────────────────────────

def test_calendar_keeps_the_day_and_drops_port_for_a_fund(tj, monkeypatch):
    import calendar_feed
    seen = {}

    def fake_build(start, end, today=None, *, fetch=True, force=False):
        seen["fetch"] = fetch
        ev = lambda c, k, d: {"id": f"{c}:{k}", "date": d, "category": c, "kind": k, "title": k}  # noqa: E731
        return {"events": [ev("MACRO", "CPI", "2026-03-05"), ev("PORT", "EXPIRY", "2026-03-05"),
                           ev("MACRO", "NFP", "2026-03-06")], "sources": {"macro": {"ok": True}}}
    monkeypatch.setattr(calendar_feed, "build", fake_build)
    personal = _day(tj, "2026-03-05", with_calendar=True)
    assert seen["fetch"] is False
    assert [e["kind"] for e in personal["calendar"]] == ["CPI", "EXPIRY"]
    assert [e["kind"] for e in _day(tj, "2026-03-05", "fund:f1", with_calendar=True)["calendar"]] == ["CPI"]


# ── route ────────────────────────────────────────────────────────────────────

def test_route_refuses_a_bad_day_or_an_unknown_account(tj):
    import routers.trade_history as th
    importlib.reload(th)
    import routers.trade_journal as route
    importlib.reload(route)
    with pytest.raises(HTTPException) as e:
        route.get_day("2026-3-5")
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        route.get_day("2026-03-05", account_id="nope")
    assert e.value.status_code == 422
