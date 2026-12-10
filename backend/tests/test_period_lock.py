"""A closed period reaches trades / option_trades / matches (period_lock.py).

The failure this guards against: `ledger_period_close` agreed a year with the
broker, yet a trade dated inside it could still be typed, edited or deleted —
and every year-end figure built from `trades` moved with no trace. The routers
refuse with a readable 409; DB triggers refuse every other writer; a peer's
rows replayed by sync are never refused; `ledger.reopen_period` is the way back.
"""
import importlib
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

CLOSED = "2025-12-31"
IN = "2025-06-02"      # Monday, inside the closed year
OUT = "2026-03-02"     # Monday, after it


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "period_lock.db"))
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
    import avco_replay
    importlib.reload(avco_replay)
    import routers.portfolio_v2 as pv2
    importlib.reload(pv2)
    with db.get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('fin','Finansia','THB')")
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('open','Other','THB')")
    return db, ledger, pv2, period_lock


def _close(db, account="fin", wallet="THB", through=CLOSED):
    # The close itself is ledger.close_period's job (tested in test_ledger_v2);
    # here only the line matters, so the row is written as close_period writes it.
    with db.get_db() as c:
        c.execute("INSERT INTO ledger_period_close (id, account_id, wallet, currency, action, closed_through,"
                  " balance, source_ref) VALUES (?, ?, ?, 'THB', 'CLOSE', ?, '0', 'statement')",
                  (f"close-{account}-{wallet}-{through}", account, wallet, through))


def _buy(pv2, date=IN, account="fin", volume=1000, price=34.25, symbol="PTT"):
    return pv2.create_trade(pv2.TradeIn(account_id=account, symbol=symbol, date_entry=date,
                                        price_entry=price, volume=volume, currency="THB",
                                        market="TH", fee_entry=0))["id"]


def _row(db, tid):
    with db.get_db() as c:
        return dict(c.execute("SELECT * FROM trades WHERE id = ?", (tid,)).fetchone())


def _locked(exc, P):
    return isinstance(exc.value, P.PeriodLocked) and exc.value.code == "PERIOD_LOCKED" \
        and exc.value.status == 409


# ── the line ─────────────────────────────────────────────────────────────────
def test_line_is_the_latest_close_of_any_wallet_and_a_reopen_moves_it(env):
    db, L, _, P = env
    _close(db, wallet="THB", through="2025-06-30")
    _close(db, wallet="SAVE", through=CLOSED)
    with db.get_db() as c:
        assert P.closed_through(c, "fin") == CLOSED
        assert P.closed_through(c, "open") is None
        c.execute("INSERT INTO ledger_wallets (account_id, wallet, currency) VALUES ('fin','SAVE','THB')")
        L.reopen_period(c, account_id="fin", wallet="SAVE", reason="statement revised")
        assert P.closed_through(c, "fin") == "2025-06-30"


# ── routers: readable 409 ────────────────────────────────────────────────────
def test_typed_trade_inside_the_period_is_refused(env):
    db, _, pv2, P = env
    _close(db)
    with pytest.raises(P.PeriodLocked) as exc:
        _buy(pv2, date=IN)
    assert _locked(exc, P) and CLOSED in exc.value.message and "Reopen" in exc.value.message
    _buy(pv2, date=OUT)                       # after the line: fine
    _buy(pv2, date=IN, account="open")        # another account: fine


def test_edit_and_delete_of_a_closed_trade_are_refused_but_notes_are_not(env):
    db, _, pv2, P = env
    tid = _buy(pv2)
    _close(db)
    for patch in (dict(price_entry=34.5), dict(volume=900), dict(date_entry="2026-03-03"),
                  dict(fee_entry=10.0), dict(lot_price=30.0)):
        with pytest.raises(P.PeriodLocked):
            pv2.patch_trade(tid, pv2.TradePatch(**patch))
    with pytest.raises(P.PeriodLocked):
        pv2.delete_trade(tid)
    assert _row(db, tid)["price_entry"] == 34.25
    # what the period did not agree on stays editable
    pv2.patch_trade(tid, pv2.TradePatch(note="takeover lot", price_stoploss=30.0))
    assert _row(db, tid)["note"] == "takeover lot"


def test_selling_an_old_lot_after_the_line_works_but_a_sale_inside_it_does_not(env):
    db, _, pv2, P = env
    a = _buy(pv2, volume=1000, price=30)
    b = _buy(pv2, date="2025-07-01", volume=1000, price=40)
    _close(db)
    with pytest.raises(P.PeriodLocked):
        pv2.sell_position(pv2.SellIn(trade_id=a, sell_volume=100, sell_price=50, sell_date="2025-12-30",
                                     commission=0))
    # a partial sale splits a lot bought in the closed year: allowed
    out = pv2.sell_position(pv2.SellIn(trade_id=a, sell_volume=400, sell_price=50, sell_date=OUT,
                                       commission=0))
    sold = _row(db, out["sold_trade_id"])
    assert sold["date_entry"] == IN and sold["date_exit"] == OUT and sold["volume"] == 400
    assert _row(db, a)["volume"] == 600
    # a full sale of the other lot too
    pv2.sell_position(pv2.SellIn(trade_id=b, sell_volume=0, sell_price=50, sell_date=OUT, commission=0))
    assert _row(db, b)["date_exit"] == OUT


def test_option_writes_inside_the_period_are_refused(env):
    db, _, _, P = env
    import option_fills
    importlib.reload(option_fills)
    _close(db)
    fill = dict(account_id="fin", underlying="SPY", expiry="2026-06-19", strike=500, option_type="call",
                multiplier=100, currency="USD", action="OPEN", side="BUY", quantity=1, price=2.5, fees=0,
                trade_date=IN)
    with db.get_db() as c, pytest.raises(P.PeriodLocked):
        option_fills.plan(c, fill)              # the preview says so too
    with db.get_db() as c:
        option_fills.book(c, {**fill, "trade_date": OUT})


# ── DB triggers: every other writer ──────────────────────────────────────────
def test_raw_sql_is_refused_by_the_database(env):
    db, _, pv2, _ = env
    tid = _buy(pv2)
    _close(db)
    stmts = [
        ("UPDATE trades SET price_exit = 40, date_exit = ? WHERE id = ?", ("2025-07-01", tid)),
        ("UPDATE trades SET date_entry = ? WHERE id = ?", (OUT, tid)),
        ("UPDATE trades SET volume = 2000 WHERE id = ?", (tid,)),
        ("DELETE FROM trades WHERE id = ?", (tid,)),
        ("INSERT INTO trades (id, account_id, symbol, date_entry, price_entry, volume, currency, win_loss)"
         " VALUES ('x', 'fin', 'AOT', ?, 60, 100, 'THB', 'P')", (IN,)),
        ("INSERT INTO trades (id, account_id, symbol, date_entry, date_exit, price_entry, price_exit, volume,"
         " currency, win_loss) VALUES ('y', 'fin', 'AOT', ?, ?, 60, 70, 100, 'THB', 'W')", (IN, OUT)),
    ]
    for sql, args in stmts:
        with pytest.raises(sqlite3.IntegrityError, match="PERIOD_LOCKED"), db.get_db() as c:
            c.execute(sql, args)
    # derived / memo columns a replay or a script fills are not frozen
    with db.get_db() as c:
        c.execute("UPDATE trades SET price_entry = 33, note = 'x', sector = 'Energy' WHERE id = ?", (tid,))


def test_raw_option_and_match_writes_are_refused(env):
    db, _, _, _ = env
    with db.get_db() as c:
        c.execute("INSERT INTO option_contracts (contract_id, occ_symbol, underlying, expiry, strike, "
                  "option_type, multiplier, currency) VALUES ('k','SPY260619C00500000','SPY','2026-06-19',"
                  "500,'call',100,'USD')")
        for tid, act, side, d, reason in (("o1", "OPEN", "BUY", IN, None), ("c1", "CLOSE", "SELL", IN, "TRADE"),
                                          ("o2", "OPEN", "BUY", OUT, None)):
            c.execute("INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side,"
                      " quantity, price, close_reason) VALUES (?, 'k', 'fin', ?, ?, ?, 1, 2.5, ?)",
                      (tid, d, act, side, reason))
        c.execute("INSERT INTO option_trade_matches (close_trade_id, open_trade_id, quantity, realized_pnl)"
                  " VALUES ('c1','o1',1,0)")
    _close(db)
    for sql in ("UPDATE option_trades SET price = 3 WHERE trade_id = 'o1'",
                "DELETE FROM option_trades WHERE trade_id = 'c1'",
                "UPDATE option_trade_matches SET realized_pnl = 5 WHERE close_trade_id = 'c1'",
                "DELETE FROM option_trade_matches WHERE close_trade_id = 'c1'",
                f"INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side,"
                f" quantity, price) VALUES ('o3','k','fin','{IN}','OPEN','BUY',1,1)"):
        with pytest.raises(sqlite3.IntegrityError, match="PERIOD_LOCKED"), db.get_db() as c:
            c.execute(sql)
    with db.get_db() as c:
        c.execute("UPDATE option_trades SET note = 'fine' WHERE trade_id = 'o1'")
        c.execute("UPDATE option_trades SET price = 3 WHERE trade_id = 'o2'")   # after the line


def test_rows_replayed_from_a_peer_are_never_refused(env):
    db, _, pv2, _ = env
    tid = _buy(pv2)
    _close(db)
    with db.get_db() as c:
        c.execute("UPDATE _sync_guard SET active = 1")      # as the op-log apply does
        try:
            c.execute("UPDATE trades SET price_entry = 1, lot_price = 1 WHERE id = ?", (tid,))
            c.execute("INSERT INTO trades (id, account_id, symbol, date_entry, price_entry, volume, currency,"
                      " win_loss) VALUES ('peer', 'fin', 'AOT', ?, 60, 100, 'THB', 'P')", (IN,))
        finally:
            c.execute("UPDATE _sync_guard SET active = 0")
    assert _row(db, "peer")["date_entry"] == IN


def test_reopen_is_the_way_back(env):
    db, L, pv2, P = env
    tid = _buy(pv2)
    _close(db)
    with pytest.raises(P.PeriodLocked):
        pv2.patch_trade(tid, pv2.TradePatch(price_entry=34.5))
    with db.get_db() as c:
        c.execute("INSERT INTO ledger_wallets (account_id, wallet, currency) VALUES ('fin','THB','THB')")
        L.reopen_period(c, account_id="fin", wallet="THB", reason="2025 hand-entered price was wrong",
                        reopen_to="2025-03-31")
    pv2.patch_trade(tid, pv2.TradePatch(price_entry=34.5))
    assert _row(db, tid)["lot_price"] == 34.5


def test_a_correction_reason_unlocks_only_what_the_ledger_books_today(env):
    """SHADOW + after the cutover: X-Ledger-Correction (the existing flow) passes the
    triggers. LEGACY, or before the cutover: nothing would record it, so it does not."""
    db, L, pv2, P = env
    tid = _buy(pv2)
    with db.get_db() as c:
        c.execute("UPDATE portfolio_accounts SET ledger_mode = 'SHADOW', ledger_cutover = '2025-01-31' "
                  "WHERE id = 'fin'")
    _close(db)
    with pytest.raises(L.PeriodClosed) as exc:       # correctable → PORT asks for the reason
        pv2.patch_trade(tid, pv2.TradePatch(note="x", price_stoploss=1.0, lot_price=35.0))
    assert exc.value.code == "LEDGER_PERIOD_CLOSED"
    with L.correction("contract note says 35"), db.get_db() as c:
        c.execute("UPDATE trades SET lot_price = 35 WHERE id = ?", (tid,))
    with db.get_db() as c:
        assert c.execute("SELECT active FROM _period_correction").fetchone()[0] == 0  # transaction-local
        c.execute("UPDATE portfolio_accounts SET ledger_cutover = '2025-12-31' WHERE id = 'fin'")
    with L.correction("reason"), pytest.raises(sqlite3.IntegrityError, match="PERIOD_LOCKED"), \
            db.get_db() as c:
        c.execute("UPDATE trades SET lot_price = 36 WHERE id = ?", (tid,))


def test_replay_leaves_a_closed_sale_as_it_was_agreed(env):
    db, _, pv2, _ = env
    import avco_replay
    a = _buy(pv2, volume=100, price=10)
    pv2.sell_position(pv2.SellIn(trade_id=a, sell_volume=0, sell_price=12, sell_date="2025-07-01",
                                 commission=0))
    _close(db)
    with db.get_db() as c:                  # a peer's copy carried a different figure
        c.execute("UPDATE _sync_guard SET active = 1")
        c.execute("UPDATE trades SET pnl_amount = 999 WHERE id = ?", (a,))
        c.execute("UPDATE _sync_guard SET active = 0")
    with db.get_db() as c:
        out = avco_replay.replay(c, "fin", "PTT")
    assert out["locked"] == 1 and any(CLOSED in w for w in out["warnings"])
    assert _row(db, a)["pnl_amount"] == 999


# ── HTTP ─────────────────────────────────────────────────────────────────────
def test_http_409_body_is_readable(env):
    db, L, pv2, P = env
    app = FastAPI()
    app.include_router(pv2.router)
    app.add_exception_handler(L.LedgerError, lambda req, exc: JSONResponse(status_code=exc.status,
                                                                           content=exc.as_dict()))
    client = TestClient(app)
    tid = _buy(pv2)
    _close(db)
    r = client.patch(f"/api/v2/portfolio/trades/{tid}", json={"price_entry": 34.5})
    assert r.status_code == 409
    body = r.json()
    assert body["code"] == "PERIOD_LOCKED" and body["evidence"]["closed_through"] == CLOSED
    assert "closed through 2025-12-31" in body["detail"] and IN in body["detail"]
    assert client.delete(f"/api/v2/portfolio/trades/{tid}").status_code == 409
    assert P.is_lock_error(sqlite3.IntegrityError("PERIOD_LOCKED"))
    assert not P.is_lock_error(sqlite3.IntegrityError("UNIQUE constraint failed"))
