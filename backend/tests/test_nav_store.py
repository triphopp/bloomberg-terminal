"""NAV in two layers: OBSERVED (append-only, first capture of the day) and
RESTATED (rebuilt from today's trades + stored closes), the Rust engine held
to its Python twin, and price bars fetched only where missing.

No network: quotes, closes and FX are stubbed; the live USD/THB rate is pinned.
"""
from __future__ import annotations

import importlib
import sqlite3
from datetime import date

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
        a = nc.mark(conn, accounts, closed, open_, prices, opts_open, opts_closed, divs, inv, LIVE)
        b = nc.mark(conn, accounts, closed, open_, prices, opts_open, opts_closed, divs, inv, LIVE, force_twin=True)
    assert a["rows"] == b["rows"]
    assert a["positions"] == b["positions"]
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
