"""NAV in two layers: OBSERVED (append-only, first capture of the day) and
RESTATED (rebuilt from today's trades + stored closes), the Rust engine held
to its Python twin, and price bars fetched only where missing.

No network: quotes, closes and FX are stubbed; the live USD/THB rate is pinned.
"""
from __future__ import annotations

import importlib
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

LIVE = 35.0


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "nav.db"))
    monkeypatch.setenv("NAV_RESTATE_START", "2026-01-05")
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema()
    db.init_alerts_schema(); db.init_sync_layer()
    import portfolio_currency as pc
    importlib.reload(pc)
    monkeypatch.setattr(pc, "live_usd_thb", lambda: LIVE)
    monkeypatch.setattr(pc, "_ensure_history_once", lambda conn=None: None)
    import routers.portfolio_v2 as pv2
    importlib.reload(pv2)
    monkeypatch.setattr(pv2, "open_option_positions", lambda *a, **k: [])
    monkeypatch.setattr(pv2, "closed_option_positions", lambda *a, **k: [])
    import nav_core, nav_pipeline, price_bars
    importlib.reload(nav_pipeline)
    importlib.reload(price_bars)

    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO portfolio_accounts (id, name, currency, fund_id) VALUES (?, ?, ?, ?)",
            [("th", "TH", "THB", None), ("us", "US", "USD", None), ("fx", "FUND", "USD", "f1")])
        for d, r in [("2026-01-02", 33.9), ("2026-01-05", 34.1), ("2026-01-06", 34.3),
                     ("2026-01-07", 34.0), ("2026-01-08", 34.2), ("2026-01-09", 34.4)]:
            conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,?,?,?, 't')",
                         (d, "USD", "THB", r))
            conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,?,?,?, 't')",
                         (d, "THB", "USD", 1 / r))
        trades = [
            # id, account, symbol, resolved, ccy, market, entry, exit, wl, px, vol, amount, fee, pnl, xr, xxr
            ("t1", "th", "PTT", "PTT.BK", "THB", "TH", "2026-01-05", None, "P", 34.5, 1000, None, 25.7, None, 1.0, None),
            ("t2", "us", "NVDA", "NVDA", "USD", "US", "2026-01-05", None, "P", 140.0, 5, None, 1.2, None, 32.1, None),
            ("t3", "us", "AAPL", "AAPL", "USD", "US", "2026-01-05", "2026-01-08", "W", 230.0, 3, 690.0, None, 120.5, 0.0, None),
            ("t4", "fx", "MSFT", "MSFT", "USD", "US", "2026-01-06", None, "P", 410.0, 2, None, None, None, 0.9, None),
            ("t5", "th", "NOPX", "NOPX.BK", "THB", "TH", "2026-01-06", None, "P", 10.0, 50, None, None, None, 1.0, None),
        ]
        conn.executemany(
            """INSERT INTO trades (id, account_id, symbol, resolved_symbol, currency, market, date_entry,
                   date_exit, win_loss, price_entry, volume, amount, fee_entry, pnl_amount,
                   exchange_rate, exit_exchange_rate)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", trades)
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, investment) VALUES ('c1','th','2026-01-02',100000)")
        conn.execute("INSERT INTO cash_ledger (id, account_id, date, investment) VALUES ('c2','us','2026-01-02',50000)")
        conn.execute("""INSERT INTO dividends (id, account_id, asset, pay_date, total_received, currency)
                        VALUES ('d1','us','NVDA','2026-01-07', 3.5, 'USD')""")
        bars = {"PTT.BK": [34.5, 34.75, 35.0, None, 35.25], "NVDA": [141.0, 139.5, 142.25, 143.0, 144.5],
                "AAPL": [231.0, 229.0, 233.5, 240.0, 238.0], "MSFT": [None, 411.0, 409.5, 415.0, 420.0]}
        days = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
        for sym, vals in bars.items():
            for d, v in zip(days, vals):
                if v is not None:
                    conn.execute("INSERT INTO price_bars_daily (symbol, date, close) VALUES (?,?,?)", (sym, d, v))
    return {"db": db, "pv2": pv2, "pc": pc, "nav_core": nav_core, "pipe": nav_pipeline, "bars": price_bars}


def _capture(env, monkeypatch, prices: dict):
    pv2 = env["pv2"]
    monkeypatch.setattr(pv2, "_batch_fetch_prices", lambda syms: {s: {"price": prices.get(s)} for s in syms})
    pv2._maybe_capture_nav()


# ── Rust ≡ Python twin ────────────────────────────────────────────────────────

def _need_rust(env):
    if env["nav_core"]._native is None:
        pytest.skip(f"bt_native.acct not available: {env['nav_core'].ENGINE}")


def test_replay_rust_equals_python_twin(env):
    _need_rust(env)
    nc, pipe = env["nav_core"], env["pipe"]
    from routers.portfolio_v2 import _trade_yf_symbol
    with env["db"].get_db() as conn:
        books, lots = pipe._books(conn), pipe._lots(conn)
        ysym = {str(t["id"]): _trade_yf_symbol(t) for t in lots}
        closes = env["bars"].closes_for(conn, [s for s in ysym.values() if s], "2025-12-20")
        usd = [(r[0], r[1]) for r in conn.execute(
            "SELECT date, rate FROM fx_rates WHERE base='USD' AND quote='THB' ORDER BY date")]
        rust = nc.replay(conn, books, lots, ysym, closes, usd, "2026-01-05", "2026-01-09", LIVE)
        twin = nc.replay(conn, books, lots, ysym, closes, usd, "2026-01-05", "2026-01-09", LIVE, force_twin=True)
    assert rust["engine"] == "rust" and twin["engine"].startswith("python")
    assert rust["days"] == twin["days"] == ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]
    assert set(rust["books"]) == {"all", "fund:f1"}
    for b in rust["books"]:
        assert [tuple(r) for r in rust["books"][b]["rows"]] == [tuple(r) for r in twin["books"][b]["rows"]]
        assert rust["books"][b]["unpriced"] == twin["books"][b]["unpriced"]
    assert "th:NOPX" in rust["books"]["all"]["unpriced"]


def test_mark_rust_equals_python_twin(env):
    _need_rust(env)
    TODAY = "2026-01-09"
    nc = env["nav_core"]
    with env["db"].get_db() as conn:
        q = lambda wl: [dict(r) for r in conn.execute(  # noqa: E731
            f"SELECT t.*, a.currency acc_currency FROM trades t JOIN portfolio_accounts a ON a.id=t.account_id "
            f"WHERE t.win_loss {wl} 'P'")]
        closed, open_ = q("!="), q("=")
        divs = [dict(r) for r in conn.execute(
            "SELECT d.*, a.currency acc_currency FROM dividends d JOIN portfolio_accounts a ON a.id=d.account_id")]
        accounts = [{"id": "th", "fund_id": None}, {"id": "us", "fund_id": None}, {"id": "fx", "fund_id": "f1"}]
        prices = [35.0 if t["symbol"] == "PTT" else 150.0 if t["symbol"] == "NVDA" else None for t in open_]
        opts_open = [{"account_id": "us", "cost_basis_base": 1234.5, "market_value_base": 1500.25}]
        opts_closed = [{"account_id": "us", "realized": -88.5}, {"account_id": "gone", "realized": 1.0}]
        inv = {"th": 100000.0, "us": 50000.0}
        a = nc.mark(conn, accounts, closed, open_, prices, opts_open, opts_closed, divs, inv, LIVE, today=TODAY)
        b = nc.mark(conn, accounts, closed, open_, prices, opts_open, opts_closed, divs, inv, LIVE, today=TODAY,
                    force_twin=True)
        # The snapshot of the day before the pay date has not got the dividend.
        early = [nc.mark(conn, accounts, closed, open_, prices, opts_open, opts_closed, divs, inv, LIVE,
                         today="2026-01-06", force_twin=t)["rows"] for t in (False, True)]
    assert a["rows"] == b["rows"]
    assert a["positions"] == b["positions"]
    assert early[0] == early[1]
    assert [r["dividends"] for r in early[0]] == [0.0] * 5
    assert {r["account_id"]: r["dividends"] for r in a["rows"]}["us"] == 3.5 * 34.0
    assert [r["account_id"] for r in a["rows"]] == ["th", "us", "fx", "all", "fund:f1"]


# ── OBSERVED ──────────────────────────────────────────────────────────────────

def test_capture_writes_observed_once_and_it_cannot_be_edited(env, monkeypatch):
    db = env["db"]
    _capture(env, monkeypatch, {"PTT.BK": 35.0, "NVDA": 150.0, "MSFT": 400.0})
    today = date.today().isoformat()
    with db.get_db() as conn:
        obs = {r["book"]: dict(r) for r in conn.execute(
            "SELECT * FROM nav_observed WHERE snapshot_date = ?", (today,))}
        legacy = {r["account_id"] for r in conn.execute(
            "SELECT account_id FROM portfolio_nav_snapshots WHERE snapshot_date = ?", (today,))}
        pos = conn.execute("SELECT COUNT(*) FROM nav_observed_positions WHERE snapshot_date = ?", (today,)).fetchone()[0]
    assert set(obs) == {"th", "us", "fx", "all", "fund:f1"} == legacy
    assert obs["all"]["origin"] == "capture"
    assert obs["all"]["engine"] == env["nav_core"].engine() or obs["all"]["engine"].startswith("python")
    assert pos == 4  # t1, t2, t4, t5 — the open lots
    first = obs["all"]["total_value"]

    # A later capture the same day (new quotes) never replaces the observation.
    with db.get_db() as conn:
        conn.execute("DELETE FROM portfolio_nav_snapshots WHERE snapshot_date = ?", (today,))
    _capture(env, monkeypatch, {"PTT.BK": 99.0, "NVDA": 999.0, "MSFT": 999.0})
    with db.get_db() as conn:
        again = conn.execute("SELECT total_value FROM nav_observed WHERE book='all' AND snapshot_date=?",
                             (today,)).fetchone()[0]
        assert again == first
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE nav_observed SET total_value = 0 WHERE book = 'all'")
    with db.get_db() as conn, pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM nav_observed_positions")


def test_existing_live_snapshots_migrate_into_observed(env):
    db = env["db"]
    with db.get_db() as conn:
        conn.execute("""INSERT INTO portfolio_nav_snapshots (account_id, snapshot_date, total_value,
                        open_cost_basis, unrealized_pnl, realized_pnl, source) VALUES
                        ('all','2026-01-02',10,9,1,0,'live'), ('all','2026-01-01',5,5,0,0,'backfill')""")
        db._init_nav_store(conn)
        rows = conn.execute("SELECT snapshot_date, origin FROM nav_observed ORDER BY 1").fetchall()
    assert [tuple(r) for r in rows] == [("2026-01-02", "migrated")]  # backfill is not an observation


# ── RESTATED ──────────────────────────────────────────────────────────────────

def test_restate_rebuilds_when_trades_change_and_logs_it(env, monkeypatch):
    db, pipe, pv2 = env["db"], env["pipe"], env["pv2"]
    first = pipe.restate_if_stale("test")
    assert first and first["rows"] > 0
    assert pipe.restate_if_stale("test") is None  # nothing changed → no rebuild

    with db.get_db() as conn:
        before = conn.execute("SELECT total_value FROM nav_restated WHERE book='all' AND snapshot_date='2026-01-07'").fetchone()[0]
        # A buy entered late, dated in the past: the restated past picks it up.
        conn.execute("""INSERT INTO trades (id, account_id, symbol, resolved_symbol, currency, market,
                        date_entry, win_loss, price_entry, volume, exchange_rate)
                        VALUES ('t9','th','PTT','PTT.BK','THB','TH','2026-01-06','P',34.75,500,1.0)""")
    log = pipe.restate_if_stale("test")
    assert log and log["changed_rows"] > 0
    with db.get_db() as conn:
        after = conn.execute("SELECT total_value FROM nav_restated WHERE book='all' AND snapshot_date='2026-01-07'").fetchone()[0]
        n_logs = conn.execute("SELECT COUNT(*) FROM nav_restatement_log").fetchone()[0]
    assert after == pytest.approx(before + 500 * 35.0)
    assert n_logs == 2

    rows = pv2.get_nav_history(None, 365, "restated")
    assert rows and all(r["basis"] == "restated" for r in rows)
    assert [r["snapshot_date"] for r in rows][0] == "2026-01-05"
    assert all(r["observed"] is False for r in rows)  # nothing was captured on those days
    # The default stays the observed layer (funds and other readers).
    assert all(r.get("basis") == "observed" for r in pv2.get_nav_history(None, 365))


def test_restated_falls_back_to_observed_when_empty(env):
    pv2 = env["pv2"]
    with env["db"].get_db() as conn:
        conn.execute("DELETE FROM price_bars_daily")
        conn.execute("""INSERT INTO portfolio_nav_snapshots (account_id, snapshot_date, total_value,
                        open_cost_basis, unrealized_pnl, realized_pnl) VALUES ('all','2026-01-02',10,9,1,0)""")
    rows = pv2.get_nav_history(None, 365, "restated")
    assert [r["basis"] for r in rows] == ["observed"]


# ── price bars: only what is missing, never during a cooldown ─────────────────

def test_ensure_bars_fetches_only_missing_and_respects_cooldown(env, monkeypatch):
    bars, db = env["bars"], env["db"]
    calls = []

    def fake(symbols, start, end):
        calls.append((tuple(symbols), start, end))
        idx = [date(2026, 1, 12), date(2026, 1, 13)]
        return pd.DataFrame({s: [10.0, 11.0] for s in symbols}, index=idx)

    monkeypatch.setattr(bars, "_download", fake)
    today = date(2026, 1, 14)  # Wednesday → last final session = Tue 13th
    with db.get_db() as conn:
        r1 = bars.ensure_bars(conn, ["AAA", "BBB"], "2026-01-12", today=today)
        r2 = bars.ensure_bars(conn, ["AAA", "BBB"], "2026-01-12", today=today)
        stored = conn.execute("SELECT COUNT(*) FROM price_bars_daily WHERE symbol IN ('AAA','BBB')").fetchone()[0]
    assert r1["requests"] == 1 and r1["stored"] == 4
    assert r2["requested"] == 0 and r2["requests"] == 0  # covered → no request at all
    assert stored == 4 and len(calls) == 1

    import upstream_cooldown
    with db.get_db() as conn:
        upstream_cooldown.trip(conn=conn, reason="test")
        r3 = bars.ensure_bars(conn, ["CCC"], "2026-01-12", today=today)
    assert r3["skipped"].startswith("cooldown") and len(calls) == 1


def test_rate_limit_starts_the_shared_cooldown(env, monkeypatch):
    bars, db = env["bars"], env["db"]

    class YFRateLimitError(Exception):
        pass

    def boom(symbols, start, end):
        raise YFRateLimitError("Too Many Requests. Rate limited.")

    monkeypatch.setattr(bars, "_download", boom)
    import upstream_cooldown
    with db.get_db() as conn:
        r = bars.ensure_bars(conn, ["ZZZ"], "2026-01-12", today=date(2026, 1, 14))
        assert r["skipped"] == "rate limited"
        assert upstream_cooldown.active(conn=conn)


def test_refresh_fx_fetches_from_last_row_only(env, monkeypatch):
    bars, db = env["bars"], env["db"]
    seen = {}

    def fake(symbols, start, end):
        seen["start"] = start
        return pd.DataFrame({"THB=X": [34.6, 34.8]}, index=[date(2026, 1, 12), date(2026, 1, 13)])

    monkeypatch.setattr(bars, "_download", fake)
    with db.get_db() as conn:
        r = bars.refresh_fx(conn, today=date(2026, 1, 14))
        again = bars.refresh_fx(conn, today=date(2026, 1, 14))
        last = conn.execute("SELECT MAX(date) FROM fx_rates WHERE base='USD'").fetchone()[0]
    assert seen["start"] == "2026-01-06"  # last row 01-09 minus 3 days
    assert r["stored"] == 2 and last == "2026-01-13"
    assert again["skipped"] == "fresh"


def test_last_session_skips_weekends():
    import price_bars
    assert price_bars.last_session(date(2026, 12, 7)) == "2026-12-04"  # Monday → Friday
    assert price_bars.last_session(date(2026, 12, 8)) == "2026-12-07"


# ── splits: closes in the new units, lots as the broker booked them ──────────

def test_lot_in_current_units_keeps_cost_and_converts_quantity(env):
    nc = env["nav_core"]
    lot = {"id": "x", "date_entry": "2026-08-12", "volume": 2.0, "price_entry": 1394.0, "amount": 2788.0}
    fwd = nc.lot_in_current_units(lot, [("2026-11-20", 8.0)])
    assert fwd["volume"] == 16.0 and fwd["price_entry"] == pytest.approx(174.25)
    assert fwd["volume"] * fwd["price_entry"] == pytest.approx(2 * 1394.0)
    assert fwd["amount"] == 2788.0 and lot["volume"] == 2.0  # the booked row is not touched
    rev = nc.lot_in_current_units(lot, [("2026-11-19", 0.25)])
    assert rev["volume"] == 0.5 and rev["price_entry"] == pytest.approx(5576.0)
    # Bought on the split day or after: already in the new units.
    assert nc.lot_in_current_units({**lot, "date_entry": "2026-11-20"}, [("2026-11-20", 8.0)]) is not None
    assert nc.split_factor([("2026-11-20", 8.0)], "2026-11-20") == 1.0
    assert nc.split_factor([("2025-06-01", 2.0), ("2026-11-20", 8.0)], "2025-01-02") == 16.0


def test_restate_values_a_lot_held_before_a_split_at_its_real_worth(env):
    db, pipe = env["db"], env["pipe"]
    with db.get_db() as conn:
        # Booked before an 8-for-1 split; the stored closes are already in the new units.
        conn.execute("""INSERT INTO trades (id, account_id, symbol, resolved_symbol, currency, market,
                        date_entry, win_loss, price_entry, volume, exchange_rate)
                        VALUES ('s1','th','SPLT','SPLT.BK','THB','TH','2026-01-05','P',800.0,10,1.0)""")
        for d, c in [("2026-01-05", 100.0), ("2026-01-06", 101.0), ("2026-01-07", 102.0),
                     ("2026-01-08", 103.0), ("2026-01-09", 104.0)]:
            conn.execute("INSERT INTO price_bars_daily (symbol, date, close) VALUES ('SPLT.BK', ?, ?)", (d, c))
    pipe.restate_if_stale("test")
    with db.get_db() as conn:
        wrong, cost_before = conn.execute("""SELECT total_value, open_cost_basis FROM nav_restated
                                             WHERE book='th' AND snapshot_date='2026-01-07'""").fetchone()
        conn.execute("INSERT INTO price_splits (symbol, date, ratio) VALUES ('SPLT.BK','2026-03-02',8.0)")
    log = pipe.restate_if_stale("test")  # a new split changes the inputs → rebuilt
    assert log and log["splits_applied"] == {"th:SPLT.BK": 8.0}
    assert "th:SPLT.BK:2026-01-05 ×8.00" not in log["price_mismatch"]
    with db.get_db() as conn:
        right, cost = conn.execute("""SELECT total_value, open_cost_basis FROM nav_restated
                                      WHERE book='th' AND snapshot_date='2026-01-07'""").fetchone()
        booked = conn.execute("SELECT volume, price_entry FROM trades WHERE id='s1'").fetchone()
    assert right - wrong == pytest.approx(80 * 102.0 - 10 * 102.0)  # 80 shares at 102, not 10
    assert cost == pytest.approx(cost_before)  # cost = what was paid, in any units
    assert tuple(booked) == (10, 800.0)


def test_restate_reports_a_lot_far_from_its_close(env):
    db, pipe = env["db"], env["pipe"]
    with db.get_db() as conn:
        conn.execute("""INSERT INTO trades (id, account_id, symbol, resolved_symbol, currency, market,
                        date_entry, win_loss, price_entry, volume, exchange_rate)
                        VALUES ('s2','us','NVDA','NVDA','USD','US','2026-01-06','P',1116.0,1,34.3)""")
    log = pipe.restate_if_stale("test")
    assert "us:NVDA:2026-01-06 ×8.00" in log["price_mismatch"]


def test_ensure_bars_records_a_split_and_refetches_bars_in_the_old_units(env, monkeypatch):
    bars, db = env["bars"], env["db"]
    calls = []

    def fake(symbols, start, end):
        calls.append((tuple(symbols), start))
        if start == "2026-01-12":  # incremental: the split day is in this span
            df = pd.DataFrame({s: [12.5] for s in symbols}, index=[date(2026, 1, 13)])
            df.attrs["splits"] = {"AAA": [("2026-01-13", 8.0)]}
            return df
        return pd.DataFrame({s: [12.5, 12.5] for s in symbols}, index=[date(2026, 1, 12), date(2026, 1, 13)])

    monkeypatch.setattr(bars, "_download", fake)
    with db.get_db() as conn:
        # Stored before the split, in the old units.
        conn.execute("""INSERT INTO price_bars_daily (symbol, date, close, fetched_at)
                        VALUES ('AAA','2026-01-12',100.0,'2026-01-12T22:00:00')""")
        conn.execute("""INSERT INTO price_bars_coverage (symbol, covered_from, checked_through, checked_at)
                        VALUES ('AAA','2026-01-05','2026-01-12','2026-01-12T22:00:00')""")
        r = bars.ensure_bars(conn, ["AAA"], "2026-01-05", today=date(2026, 1, 14))
        rows = conn.execute("SELECT date, close FROM price_bars_daily WHERE symbol='AAA' ORDER BY date").fetchall()
        split = conn.execute("SELECT date, ratio FROM price_splits WHERE symbol='AAA'").fetchall()
        again = bars.ensure_bars(conn, ["AAA"], "2026-01-05", today=date(2026, 1, 14))
    assert [tuple(s) for s in split] == [("2026-01-13", 8.0)]
    assert r["refetched"] == ["AAA"] and calls[-1] == (("AAA",), "2026-01-05")
    assert [tuple(x) for x in rows] == [("2026-01-12", 12.5), ("2026-01-13", 12.5)]
    assert again["requests"] == 0


def test_refresh_splits_reads_each_symbol_once_and_retries_failures_later(env, monkeypatch):
    bars, db = env["bars"], env["db"]
    asked = []

    def fake(sym):
        asked.append(sym)
        if sym == "BAD":
            raise RuntimeError("boom")
        return [("2026-11-20", 8.0)] if sym == "SNDK" else []

    monkeypatch.setattr(bars, "_ticker_splits", fake)
    with db.get_db() as conn:
        r1 = bars.refresh_splits(conn, ["SNDK", "NVDA", "BAD"])
        r2 = bars.refresh_splits(conn, ["SNDK", "NVDA", "BAD"])
        got = bars.splits_for(conn, ["SNDK", "NVDA"])
    assert r1["checked"] == 2 and r1["errors"] == ["BAD: RuntimeError"]
    assert r2["checked"] == 0 and sorted(asked) == ["BAD", "NVDA", "SNDK"]  # BAD waits a day
    assert got == {"SNDK": [("2026-11-20", 8.0)]}


# ── options: lots of their own, priced from fills and stored marks ───────────

def _option_book(conn):
    conn.execute("""INSERT INTO option_contracts (contract_id, occ_symbol, underlying, expiry, strike,
                    option_type, multiplier, currency)
                    VALUES ('k1','NVDA  260220C00150000','NVDA','2026-02-20',150,'call',100,'USD')""")
    conn.executemany(
        """INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side,
               quantity, price, fees, close_reason) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        [("o1", "k1", "us", "2026-01-05", "OPEN", "BUY", 2, 5.0, 0.0, None),
         ("c1", "k1", "us", "2026-01-07", "CLOSE", "SELL", 1, 8.0, 0.0, "TRADE")])
    conn.execute("""INSERT INTO option_trade_matches (close_trade_id, open_trade_id, quantity, fees_alloc,
                    realized_pnl) VALUES ('c1','o1',1,0,300.0)""")
    # Stored Bangkok 2026-01-07, read 16:00 New York on 01-06 → the 01-06 session.
    conn.execute("""INSERT INTO option_greeks_snapshots (position_id, snapshot_date, account_id, underlying,
                    expiry, strike, option_type, quantity, multiplier, currency, mark, created_at, updated_at)
                    VALUES ('o1','2026-01-07','us','NVDA','2026-02-20',150,'call',2,100,'USD',6.0,
                            '2026-01-06 21:00:00','2026-01-06 21:00:00')""")


def test_mark_session_reads_the_new_york_session():
    import nav_options
    assert nav_options.mark_session("2026-12-08", "2026-12-07 17:02:06.433") == "2026-12-07"  # 12:02 ET
    assert nav_options.mark_session("2026-12-07", "2026-12-07 03:40:02") == "2026-12-04"  # Sun night → Fri
    assert nav_options.mark_session("2026-12-09", "2026-12-08 13:00:00") == "2026-12-07"  # 08:00 ET, pre-open
    assert nav_options.mark_session("2026-12-09", None) == "2026-12-09"


def test_restated_carries_options_like_observed(env):
    db, pipe = env["db"], env["pipe"]
    pipe.restate_if_stale("test")
    q = "SELECT snapshot_date, total_value, open_cost_basis, realized_pnl FROM nav_restated WHERE book='us' ORDER BY 1"
    with db.get_db() as conn:
        before = {r[0]: r[1:] for r in conn.execute(q)}
        _option_book(conn)
    log = pipe.restate_if_stale("test")  # an option fill changes the inputs → rebuilt
    assert log is not None
    with db.get_db() as conn:
        after = {r[0]: r[1:] for r in conn.execute(q)}
        fx = dict(conn.execute("SELECT date, rate FROM fx_rates WHERE base='USD' AND quote='THB'").fetchall())

    def delta(day):
        return tuple(a - b for a, b in zip(after[day], before[day]))

    cost2 = 2 * 100 * 5.0 * fx["2026-01-05"]  # premium at the entry-date rate
    # Entry day: worth what was paid.
    assert delta("2026-01-05") == pytest.approx((2 * 100 * 5.0 * fx["2026-01-05"], cost2, 0.0))
    # 01-06: the stored mark of that session.
    assert delta("2026-01-06") == pytest.approx((2 * 100 * 6.0 * fx["2026-01-06"], cost2, 0.0))
    # 01-07: one contract sold at 8 (realized at the exit-date rate), one still held at that fill's price.
    assert delta("2026-01-07") == pytest.approx(
        (1 * 100 * 8.0 * fx["2026-01-07"], cost2 / 2, 300.0 * fx["2026-01-07"]))
    # 01-08: no newer price → the last known one carries.
    assert delta("2026-01-08")[0] == pytest.approx(1 * 100 * 8.0 * fx["2026-01-08"])


def test_option_lots_keep_rust_equal_to_the_python_twin(env):
    _need_rust(env)
    db, nc = env["db"], env["nav_core"]
    import nav_options
    with db.get_db() as conn:
        _option_book(conn)
        lots, series = nav_options.lots_and_marks(conn)
        fx = [(r[0], r[1]) for r in conn.execute(
            "SELECT date, rate FROM fx_rates WHERE base='USD' AND quote='THB' ORDER BY date")]
        closes = {k: v for k, v in series.items()}
        closes["NVDA"] = [(r[0], r[1]) for r in conn.execute(
            "SELECT date, close FROM price_bars_daily WHERE symbol='NVDA' ORDER BY date")]
        ysym = {t["id"]: t["resolved_symbol"] for t in lots}
        books = [("all", ["us"])]
        rust = nc.replay(conn, books, lots, ysym, closes, fx, "2026-01-05", "2026-01-09", LIVE)
        twin = nc.replay(conn, books, lots, ysym, closes, fx, "2026-01-05", "2026-01-09", LIVE, force_twin=True)
    assert rust["days"] == twin["days"]
    for a, b in zip(rust["books"]["all"]["rows"], twin["books"]["all"]["rows"]):
        assert a[:2] == b[:2] and a[2:] == pytest.approx(b[2:], abs=1e-6)


# ── only a closed session has a close (2026-12-23) ────────────────────────────
# At 00:03 in Bangkok on the 23rd New York is at 12:03 on the 22nd.

MIDNIGHT = datetime(2026, 12, 22, 17, 3, tzinfo=timezone.utc)
MORNING = datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)


@pytest.fixture()
def clock(env, monkeypatch):
    """Sets the clock price_bars reads (UTC, the local date and local stamps)."""
    bars = env["bars"]
    state = {"now": MIDNIGHT}
    bkk = timezone(timedelta(hours=7))

    class D(date):
        @classmethod
        def today(cls):
            return state["now"].astimezone(bkk).date()

    class DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return state["now"].astimezone(tz) if tz else state["now"].astimezone().replace(tzinfo=None)

    monkeypatch.setattr(bars, "date", D)
    monkeypatch.setattr(bars, "datetime", DT)
    monkeypatch.setattr(bars, "_utcnow", lambda: state["now"])
    return state


def test_last_session_waits_for_the_market_of_the_symbol(env, clock):
    bars = env["bars"]
    assert bars.last_session(symbol="MSFT") == "2026-12-21"      # still trading the 22nd
    assert bars.last_session(symbol="PTT.BK") == "2026-12-22"    # closed at 17:00
    assert bars.last_session(symbol="THB=X") == "2026-12-21"
    assert bars.last_session() == "2026-12-21"
    clock["now"] = MORNING
    assert {bars.last_session(symbol=s) for s in ("MSFT", "PTT.BK", "THB=X")} == {"2026-12-22"}


def test_a_price_read_while_new_york_trades_is_never_stored_as_a_close(env, clock, monkeypatch):
    bars, db = env["bars"], env["db"]
    asked = []

    def fake(symbols, start, end):
        asked.append((tuple(symbols), end))
        days = [d for d in (date(2026, 12, 21), date(2026, 12, 22)) if d.isoformat() < end]
        return pd.DataFrame({s: [458.76, 455.64][:len(days)] for s in symbols}, index=days)

    monkeypatch.setattr(bars, "_download", fake)
    with db.get_db() as conn:
        bars.ensure_bars(conn, ["MSFT", "PTT.BK"], "2026-12-21")
        got = {s: dict(v) for s, v in bars.closes_for(conn, ["MSFT", "PTT.BK"], "2026-12-21").items()}
        assert "2026-12-22" not in got["MSFT"] and "2026-12-22" in got["PTT.BK"]
        assert not bars.plan(conn, ["MSFT"], "2026-12-21")       # nothing newer to ask for yet
        clock["now"] = MORNING
        assert list(bars.plan(conn, ["MSFT", "PTT.BK"], "2026-12-21")) == ["MSFT"]


def test_a_day_checked_before_its_close_is_read_again_after_it(env, clock, monkeypatch):
    """The rows the old rule left behind: MSFT 455.64 at 00:03, marked as checked."""
    bars, db = env["bars"], env["db"]
    stamp = MIDNIGHT.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
    monkeypatch.setattr(bars, "_download", lambda syms, s, e: pd.DataFrame(
        {x: [458.90] for x in syms}, index=[date(2026, 12, 22)]))
    with db.get_db() as conn:
        conn.execute("INSERT INTO price_bars_daily VALUES ('MSFT','2026-12-22',455.64,'yfinance',?)", (stamp,))
        conn.execute("INSERT INTO price_bars_coverage VALUES ('MSFT','2026-01-01','2026-12-22',?)", (stamp,))
        clock["now"] = MORNING
        bars.ensure_bars(conn, ["MSFT"], "2026-12-01")
        assert bars.closes_for(conn, ["MSFT"], "2026-12-22")["MSFT"] == [("2026-12-22", 458.90)]
        assert not bars.plan(conn, ["MSFT"], "2026-12-01")       # once


def test_a_blank_bar_takes_the_quote_and_an_unknown_one_is_asked_again(env, clock, monkeypatch):
    bars, db = env["bars"], env["db"]
    clock["now"] = MORNING
    monkeypatch.setattr(bars, "_download", lambda syms, s, e: pd.DataFrame(
        {x: [float("nan")] for x in syms}, index=[date(2026, 12, 22)]))
    # MSFT closed at 458.91, HOL had a holiday, UNK has no quote.
    monkeypatch.setattr(bars, "_quoted_closes", lambda syms, day: {"MSFT": 458.91, "HOL": None})
    names = ["MSFT", "HOL", "UNK"]
    with db.get_db() as conn:
        bars.ensure_bars(conn, names, "2026-12-22")
        rows = [tuple(r) for r in conn.execute(
            "SELECT symbol, close, source FROM price_bars_daily WHERE date='2026-12-22' "
            "AND symbol IN ('MSFT','HOL','UNK')")]
        assert rows == [("MSFT", 458.91, "quote")]
        assert not bars.plan(conn, names, "2026-12-22")          # not on every view
        clock["now"] = MORNING + timedelta(minutes=31)
        assert list(bars.plan(conn, names, "2026-12-22")) == ["UNK"]
        clock["now"] = MORNING + timedelta(days=1)
        assert bars.plan(conn, ["MSFT"], "2026-12-22") == {"MSFT": "2026-12-22"}  # the bar replaces the quote


def test_quoted_closes_reads_the_session_of_the_last_trade(env, monkeypatch):
    import market_snapshots
    ny = "America/New_York"
    monkeypatch.setattr(market_snapshots, "v7_quotes", lambda s: {
        "MSFT": {"regularMarketTime": 1797973201, "regularMarketPrice": 458.91, "exchangeTimezoneName": ny},
        "OLD": {"regularMarketTime": 1797973201 - 86400, "regularMarketPrice": 9.0, "exchangeTimezoneName": ny},
        "NEW": {"regularMarketTime": 1797973201 + 86400, "regularMarketPrice": 9.0, "exchangeTimezoneName": ny}})
    assert env["bars"]._quoted_closes(["MSFT", "OLD", "NEW"], "2026-12-22") == {"MSFT": 458.91, "OLD": None}


def _capture_env(env, monkeypatch):
    import portfolio_options as po
    monkeypatch.setattr(po, "get_db", env["db"].get_db)
    env["db"].init_oplog_layer()
    with env["db"].get_db() as conn:
        _option_book(conn)
        conn.execute("DELETE FROM option_greeks_snapshots")
    lot = {"id": "o1", "account_id": "us", "underlying": "TXXX", "expiry": "2027-01-15", "strike": 525.0,
           "option_type": "put", "quantity": 2, "multiplier": 100, "currency": "USD", "spot": 512.40,
           "implied_volatility": 0.175, "iv_source": "crr_american", "mark": 30.24, "mark_stale": False,
           "delta": -0.65, "gamma": 0.01, "theta": -0.2, "vega": 0.5, "market_value_usd": 6048.0}
    monkeypatch.setattr(po, "open_option_positions", lambda *a, **k: [dict(lot)])

    def rows(cols="mark, market_value_usd, spot, iv, delta"):
        with env["db"].get_db() as conn:
            return [tuple(r) for r in conn.execute(f"SELECT {cols} FROM option_greeks_snapshots")]
    return po, lot, rows


def test_option_mark_taken_mid_session_is_taken_again_after_the_close(env, clock, monkeypatch):
    po, lot, rows = _capture_env(env, monkeypatch)
    seen = "snapshot_date, mark, delta, market_value_usd, created_at, updated_at"
    assert po.capture_daily_greeks() == 1                        # 00:03 in Bangkok on the 23rd: the 22nd trades
    noon = ("2026-12-22", 30.24, -0.65, 6048.0, "2026-12-22 17:03:00", "2026-12-22 17:03:00.000")
    assert rows(seen) == [noon]
    lot.update(mark=36.0, delta=-0.7, market_value_usd=7200.0)
    clock["now"] = datetime(2026, 12, 22, 21, 10, tzinfo=timezone.utc)
    assert po.capture_daily_greeks() == 0                        # the bell has rung, the marks still move
    clock["now"] = MORNING
    assert po.capture_daily_greeks() == 1
    close = ("2026-12-22", 36.0, -0.7, 7200.0, "2026-12-23 02:00:00", "2026-12-23 02:00:00.000")
    assert rows(seen) == [close]
    monkeypatch.setattr(po, "open_option_positions", lambda *a, **k: pytest.fail("the session is done"))
    clock["now"] = datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc)
    assert po.capture_daily_greeks() == 0                        # before the next open: still the 22nd


def test_risk_line_newest_day_takes_the_delta_positions_shows(env):
    """RISK → สรุป and POSITIONS showed two multiples of NAV: one page priced the lot itself."""
    import risk_line
    db = env["db"]
    with db.get_db() as conn:
        _option_book(conn)
    env["pipe"].restate_if_stale("test")
    monday = date(2026, 1, 12)
    with db.get_db() as conn:
        def shares(today=monday, **kw):
            i = risk_line.load_inputs(conn, "us", 5000, today=today, fetch=False, **kw)
            col = i.symbols.index("NVDA")
            assert i.axis[-1] == "2026-01-09"
            return i, i.qty[:, col]
        own, a = shares()
        live, b = shares(live_delta={"o1": 0.45, "gone": 0.9})
        late, c = shares(today=date(2026, 1, 20), live_delta={"o1": 0.45})
    assert own.live_deltas == 0 and live.live_deltas == 1 and late.live_deltas == 0
    assert b[-1] == pytest.approx(5 + 100 * 0.45)      # 5 shares + the one contract left
    assert live.opt_gross[-1] == pytest.approx(45.0 * 144.5 * live.fx[-1, live.symbols.index("NVDA")])
    assert (a[:-1] == b[:-1]).all() and a[-1] != b[-1]  # the past is untouched
    assert (a == c).all()                               # today's delta says nothing about an old day


_PUT_GOOD = (30.24, 6048.0, 512.40, 0.175, -0.65)
#: No quote: the book holds the lot at its entry price, and solves an IV from that price.
_PUT_NO_QUOTE = dict(mark=14.50, mark_stale=True, market_value_usd=2900.0, spot=512.55,
                      implied_volatility=0.05, iv_source="mark", delta=-0.99)


def test_the_entry_price_is_never_stored_as_a_mark(env, monkeypatch):
    po, lot, rows = _capture_env(env, monkeypatch)
    lot.update(_PUT_NO_QUOTE)
    assert po.capture_daily_greeks() == 1
    assert rows() == [(None, None, 512.55, None, None)]
    lot.update(implied_volatility=0.18, iv_source="yahoo", delta=-0.7)   # not solved from the entry price
    assert po.capture_daily_greeks(force=True) == 1
    assert rows() == [(None, None, 512.55, 0.18, -0.7)]


def test_a_capture_without_a_quote_leaves_the_sessions_good_reading(env, clock, monkeypatch):
    po, lot, rows = _capture_env(env, monkeypatch)
    good = dict(lot)
    assert po.capture_daily_greeks() == 1
    clock["now"] = MORNING
    lot.update(_PUT_NO_QUOTE)
    assert po.capture_daily_greeks() == 0 and po.capture_daily_greeks(force=True) == 0
    assert rows() == [_PUT_GOOD]
    with env["db"].get_db() as conn:
        conn.execute("UPDATE option_greeks_snapshots SET mark = NULL, delta = NULL")
    lot.update(good)
    assert po.capture_daily_greeks() == 1                        # and the other way round it repairs
    assert rows() == [_PUT_GOOD]


def test_a_lot_bought_after_the_first_capture_is_read_the_same_session(env, clock, monkeypatch):
    po, lot, rows = _capture_env(env, monkeypatch)
    assert po.capture_daily_greeks() == 1 and po.capture_daily_greeks() == 0
    with env["db"].get_db() as conn:
        conn.execute("""INSERT INTO option_trades (trade_id, contract_id, account_id, trade_date, action, side,
                        quantity, price, fees) VALUES ('o2','k1','us','2026-12-22','OPEN','BUY',1,11.0,0)""")
    monkeypatch.setattr(po, "open_option_positions", lambda *a, **k: [dict(lot), dict(lot, id="o2")])
    assert po.capture_daily_greeks() == 1
    assert sorted(rows("position_id")) == [("o1",), ("o2",)]


def test_a_day_without_a_mark_is_skipped_by_nav_and_spanned_by_attribution(env, monkeypatch):
    import nav_options, risk_line
    po, _, _ = _capture_env(env, monkeypatch)
    d = [(date.today() - timedelta(days=n)).isoformat() for n in (9, 5, 1)]   # sessions of their own, weekend or not
    with env["db"].get_db() as conn:
        for day, mark, spot, iv in ((d[0], 6.0, 140.0, 0.30), (d[1], None, 141.0, None), (d[2], 7.0, 142.0, 0.31)):
            conn.execute("""INSERT INTO option_greeks_snapshots (position_id, snapshot_date, account_id,
                underlying, expiry, strike, option_type, quantity, multiplier, currency, spot, iv, mark,
                delta, gamma, theta, vega, updated_at) VALUES ('o1',?,'us','NVDA','2026-02-20',150,'call',1,100,
                'USD',?,?,?,0.5,0.01,-0.1,0.2,?)""", (day, spot, iv, mark, f"{day} 21:30:00"))
        _, series = nav_options.lots_and_marks(conn)
        ivs = risk_line._iv_marks(conn)["o1"]
    assert {6.0, 7.0} <= {px for _, px in series[nav_options.key_of("o1")]}
    assert all(px is not None for _, px in series[nav_options.key_of("o1")])
    assert [v for _, v in ivs] == [0.30, 0.31]
    out = po.option_pnl_attribution("us", days=30)
    assert [(s["date"], s["actual"]) for s in out["series"]] == [(d[2], 100.0)]
    assert out["steps_skipped"] == 0
