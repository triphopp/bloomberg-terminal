"""Saving a synced row a second time (sync/oplog.py `install`).

The capture triggers noted a changed row with INSERT OR IGNORE. Inside an UPSERT's DO
UPDATE the outer statement's conflict rule replaces that IGNORE, and one update notes
its key twice (the updated_at trigger updates the row again), so the save failed with
`UNIQUE constraint failed: sync_pending`: the first save worked, no later one did.
Every writer that upserts a synced table is run twice here, on the production schema.
"""
import asyncio
from datetime import datetime, timezone

import pytest

import db
from sync.config import SYNC_TABLES
from test_oplog_sync import _open, _round, _w, pair  # noqa: F401 — the two-device fixture


@pytest.fixture()
def two(pair, tmp_path, monkeypatch):  # noqa: F811
    for name in ("b.db", "a.db"):       # the shared fixture lacks this table; as main.py: op-log last
        monkeypatch.setattr(db, "DB_PATH", tmp_path / name)
        db.init_etf_aum_schema()
        db.init_sync_layer()
        db.init_oplog_layer()
    return pair


def _both(two, sql):
    """The row on A, and on B once both have synced."""
    a, b, root, _ = two
    _round(a, b, root)
    rows = [[tuple(r) for r in c.execute(sql).fetchall()] for c in (a, b)]
    assert rows[0] == rows[1] and _open(a) == _open(b) == 0
    return rows[0]


@pytest.mark.parametrize("flushed_between", [False, True])
def test_cost_override_is_edited_and_reaches_the_other_machine(two, flushed_between):
    import routers.portfolio_v2 as pv2
    a, b, root, aid = two
    for cost in (10.0, 11.0, 12.0):
        pv2.set_cost_override(pv2.CostOverrideIn(account_id=aid, symbol="PTT.BK", avg_cost=cost))
        if flushed_between:
            _round(a, b, root)
    assert _both(two, "SELECT symbol, avg_cost FROM position_cost_overrides") == [("PTT.BK", 12.0)]


def test_allocation_targets_are_edited(two):
    import book_allocation
    for pct in (20, 35):
        book_allocation.save_targets([book_allocation.AllocationTargetIn(key="Energy", target_pct=pct)])
    assert _both(two, "SELECT key, target_pct FROM allocation_targets") == [("Energy", 35.0)]


def test_greeks_of_a_fill_are_stored_again(two, monkeypatch):
    import routers.options as opt
    a, *_ = two
    with _w(a):
        cid = opt._upsert_contract(a, "AAPL", "2027-06-18", 200.0, "call", 100, "USD")
        a.execute("INSERT INTO option_trades (trade_id, account_id, contract_id, action, side, quantity, price, trade_date) "
                  "VALUES ('t1', 'acct-1', ?, 'OPEN', 'BUY', 1, 5.0, '2026-12-01')", (cid,))
    for iv in (0.30, 0.31):
        monkeypatch.setattr(opt, "value_option_rows", lambda *_a, iv=iv: [
            {"spot": 200.0, "implied_volatility": iv, "delta": .5, "gamma": .01, "theta": -.1, "vega": .2, "rho": .1}])
        assert asyncio.run(opt._capture_trade_greeks("t1", "AAPL", "2027-06-18", 200.0, "call")) == "live"
    assert _both(two, "SELECT trade_id, iv FROM option_trade_greeks") == [("t1", 0.31)]


def test_etf_aum_of_a_day_is_captured_again(two, monkeypatch):
    import yfinance

    import etf_aum
    for aum in (100.0, 110.0):
        monkeypatch.setattr(yfinance, "Ticker", lambda s, aum=aum: type("T", (), {
            "info": {"totalAssets": aum, "navPrice": 10.0, "previousClose": 10.0}})())
        assert etf_aum.capture(("XLK",))["failed"] == []
    assert _both(two, "SELECT symbol, total_assets, implied_shares FROM etf_aum_snapshots") == [("XLK", 110.0, 11.0)]


def _clock(monkeypatch, opt, stamp):
    now = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    monkeypatch.setattr(opt, "_utcnow", lambda: now)


# 2026-12-23 is a Wednesday; its session is 14:30–21:00 UTC.
@pytest.mark.parametrize("second, kept", [
    ("2026-12-23 20:00", 0.27),     # later in the session: the fresher one
    ("2026-12-23 23:00", 0.27),     # two hours after the bell: closing marks
    ("2026-12-24 06:00", 0.25),     # nine hours after: Yahoo has blanked the quotes
    ("2026-12-24 14:00", 0.25),     # before the next open
])
def test_iv_of_a_session_takes_the_later_reading_while_quotes_last(two, monkeypatch, second, kept):
    import routers.options as opt
    _clock(monkeypatch, opt, "2026-12-23 16:00")
    assert opt._record_iv_snapshot("AAPL", "2027-06-18", 200.0, 200.0, .25, .25, .25)
    _clock(monkeypatch, opt, second)
    assert opt._record_iv_snapshot("AAPL", "2027-06-18", 201.0, 200.0, .27, .27, .27)   # a day is held either way
    assert _both(two, "SELECT snapshot_date, iv_mid FROM iv_snapshots") == [("2026-12-23", kept)]


def test_a_day_nobody_read_is_filed_even_late(two, monkeypatch):
    import routers.options as opt
    _clock(monkeypatch, opt, "2026-12-24 06:00")
    assert opt._record_iv_snapshot("AAPL", "2027-06-18", 200.0, 200.0, .25, .25, .25)
    assert _both(two, "SELECT snapshot_date FROM iv_snapshots") == [("2026-12-23",)]


def test_an_upsert_passes_on_every_synced_table(two):
    """At the level of the triggers: a no-op DO UPDATE of a pending key, table by table."""
    a, _, _, aid = two
    with _w(a):
        a.execute("INSERT OR IGNORE INTO sync_pending VALUES ('portfolio_accounts', ?)", (aid,))
        a.execute("INSERT INTO portfolio_accounts(id,name,currency) VALUES(?,'New','THB') "
                  "ON CONFLICT(id) DO UPDATE SET name=excluded.name", (aid,))
    assert a.execute("SELECT name FROM portfolio_accounts").fetchone()[0] == "New"
    sql = {r[0]: r[1] for r in a.execute(r"SELECT name, sql FROM sqlite_master WHERE type='trigger' "
                                         r"AND name LIKE '%\_oplog\_%' ESCAPE '\'")}
    assert len(sql) > len(SYNC_TABLES)
    assert not [n for n, s in sql.items() if "INSERT OR" in s]


def test_a_changed_key_notes_both_and_a_delete_travels(two):
    a, b, root, aid = two
    with _w(a):
        a.execute("INSERT INTO position_cost_overrides(account_id,symbol,avg_cost) VALUES(?,'X',1)", (aid,))
    _round(a, b, root)
    with _w(a):
        a.execute("UPDATE position_cost_overrides SET symbol='Y'")
    noted = {r[0] for r in a.execute("SELECT row_key FROM sync_pending WHERE table_name='position_cost_overrides'")}
    assert noted == {f"{aid}\x1fX", f"{aid}\x1fY"}
    assert _both(two, "SELECT symbol FROM position_cost_overrides") == [("Y",)]
    with _w(a):
        a.execute("DELETE FROM position_cost_overrides")
    assert _both(two, "SELECT symbol FROM position_cost_overrides") == []
