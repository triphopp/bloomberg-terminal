"""TRADE GUARD override endpoints against an isolated DB (no network)."""
import importlib

import pytest
from fastapi import HTTPException

import book_risk_balance
import book_summary
import book_var
import guard_book
import position_quotes
import price_frames
import risk_inputs
import var_forecasts
from analytics import var_stats


@pytest.fixture()
def risk(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("SYNC_DEVICE_ID", "PC")
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_guard_schema(); db.init_alerts_schema(); db.init_sync_layer()
    import routers.risk as mod
    importlib.reload(mod)
    return mod


def _hold(mod, codes=("STOP_HIT",), reason="earnings next week"):
    return guard_book.hold(guard_book.GuardOverrideIn(
        account_id="dime", yf_symbol="goog", first_entry="2026-05-06T00:00:00",
        symbol="GOOG", codes=list(codes), reason=reason,
    ))


def test_create_replaces_previous_hold_and_delete_undoes(risk):
    first = _hold(risk)
    second = _hold(risk, codes=("STOP_HIT", "TIME"), reason="thesis intact")
    active = guard_book.overrides(None)
    assert [o["id"] for o in active] == [second["id"]]
    assert active[0]["codes"] == ["STOP_HIT", "TIME"]
    assert active[0]["yf_symbol"] == "GOOG" and active[0]["first_entry"] == "2026-05-06"
    history = guard_book.overrides(None, active_only=False)
    assert {o["id"] for o in history} == {first["id"], second["id"]}

    assert guard_book.undo_hold(second["id"])["deleted"] == 1
    assert guard_book.overrides(None) == []


def test_create_requires_codes(risk):
    assert _hold(risk, codes=())["ok"] is False


def test_create_requires_reason_and_stores_review_date(risk):
    assert _hold(risk, reason="  ")["error"] == "reason required"
    out = guard_book.hold(guard_book.GuardOverrideIn(
        account_id="a", yf_symbol="goog", first_entry="2026-09-01", symbol="GOOG",
        codes=["STOP_HIT"], reason="earnings", review_days=7, floor_price=150.0))
    from datetime import date, timedelta
    assert out["review_on"] == (date.today() + timedelta(days=7)).isoformat()
    row = guard_book.overrides(None)[0]
    assert row["review_on"] == out["review_on"] and row["floor_price"] == 150.0
    bad = guard_book.GuardOverrideIn(account_id="a", yf_symbol="g", first_entry="2026-09-01",
                               codes=["STOP_HIT"], reason="x", review_days=0)
    assert guard_book.hold(bad)["ok"] is False


def test_a_hold_can_run_five_years_and_no_longer(risk):
    from datetime import date, timedelta

    import risk_journal

    def hold(days):
        return guard_book.hold(guard_book.GuardOverrideIn(
            account_id="a", yf_symbol="goog", first_entry="2026-09-01",
            codes=["STOP_HIT"], reason="long-term", review_days=days))

    top = risk_journal.MAX_REVIEW_DAYS
    assert hold(top)["review_on"] == (date.today() + timedelta(days=top)).isoformat()
    assert hold(top + 1)["ok"] is False
    # The refused one did not end the hold that is live.
    assert len(guard_book.overrides(None)) == 1


def _lot(conn, tid, sl=None, acct="finansia", sym="AOT", wl="P"):
    conn.execute(
        "INSERT INTO trades (id, account_id, symbol, resolved_symbol, price_entry, volume, "
        "date_entry, win_loss, price_stoploss, currency) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (tid, acct, sym, f"{sym}.BK", 65.0, 100, "2026-08-17", wl, sl, "THB"),
    )


def test_apply_stops_writes_only_missing_atr_stops(risk, monkeypatch, tmp_path):
    import db
    with db.get_db() as conn:
        conn.execute("INSERT OR IGNORE INTO portfolio_accounts (id, name, currency) VALUES ('finansia','F','THB')")
        _lot(conn, "a1")                    # no stop → written
        _lot(conn, "a2", sl=60.0)           # manual stop → kept
        _lot(conn, "a3", wl="W")            # closed → untouched
        _lot(conn, "b1", sym="DMT")         # DEFAULT source → skipped
        conn.commit()
    snap = {"positions": [
        {"symbol": "AOT", "account_id": "finansia", "yf_symbol": "AOT.BK", "stop_source": "ATR",
         "stop": 61.75, "stop_distance_pct": 5.0, "price": 62.5, "flags": []},
        {"symbol": "DMT", "account_id": "finansia", "yf_symbol": "DMT.BK", "stop_source": "DEFAULT",
         "stop": 10.0, "stop_distance_pct": 8.0, "price": 12.1, "flags": []},
    ]}
    monkeypatch.setattr(guard_book, "snapshot", lambda a, b: snap)
    monkeypatch.setattr(guard_book, "_backup_db", lambda tag: str(tmp_path / "bak"))

    dry = guard_book.apply_stops(guard_book.GuardApplyStopsIn())
    assert dry["dry_run"] and dry["lots"] == 1 and dry["plan"][0]["lot_ids"] == ["a1"]
    assert dry["skipped"][0]["symbol"] == "DMT"

    real = guard_book.apply_stops(guard_book.GuardApplyStopsIn(dry_run=False))
    assert real["lots"] == 1 and real["backup"]
    with db.get_db() as conn:
        got = dict(conn.execute("SELECT id, price_stoploss FROM trades").fetchall())
    assert got == {"a1": 61.75, "a2": 60.0, "a3": None, "b1": None}


def test_evaluate_var_forecasts_scores_next_day_only(risk):
    import json

    import numpy as np
    import pandas as pd

    idx = pd.to_datetime(["2026-09-01", "2026-09-02", "2026-09-03"])
    rets = pd.DataFrame({"A.BK": np.log1p([0.00, -0.03, 0.01]),
                         "B": np.log1p([0.00, 0.01, np.nan])}, index=idx)
    f = lambda d, var: {"forecast_date": d, "confidence": 0.95, "var_hist_pct": var,
                        "cvar_pct": 3.0, "var_cf_pct": var, "ensemble_pct": 3.0,
                        "holdings": json.dumps({"A.BK": {"w": 0.5}, "B": {"w": 0.5}})}
    out = var_forecasts.evaluate([f("2026-09-01", 0.5), f("2026-09-02", 0.5), f("2026-09-03", 0.5)], rets)
    rows = {r["forecast_date"]: r for r in out["rows"]}
    # 09-01 is judged on 09-02: 0.5×−3% + 0.5×+1% = −1% → exception vs 0.5%, not vs cvar 3%
    assert rows["2026-09-01"]["return_date"] == "2026-09-02"
    assert rows["2026-09-01"]["realized_pct"] == pytest.approx(-1.0)
    assert rows["2026-09-01"]["hist_exception"] and not rows["2026-09-01"]["cvar_exception"]
    # 09-02 → 09-03: B has no return → A alone +1%
    assert rows["2026-09-02"]["realized_pct"] == pytest.approx(1.0)
    assert rows["2026-09-02"]["coverage_pct"] == 50.0
    assert out["pending"] == 1                    # 09-03 has no later day yet
    assert out["summary"]["hist"]["signal"] == "INSUFFICIENT_DATA"


def test_rolling_oos_backtest_is_not_tautological(risk):
    import numpy as np

    rng = np.random.default_rng(1)
    calm_then_wild = np.r_[rng.normal(0, 0.005, 150), rng.normal(0, 0.03, 100)]
    exc, n, rate, signal = var_stats.var_backtest_oos(calm_then_wild, 0.95, window=100)
    assert n == 150 and signal == "RED"          # a vol jump must be caught
    steady = rng.normal(0, 0.01, 400)
    assert var_stats.var_backtest_oos(steady, 0.95, window=126)[3] in ("GREEN", "YELLOW")


def _opt(underlying, delta_notional, worth):
    """An open option lot as portfolio_options values it, THB."""
    return {"underlying": underlying, "currency": "THB", "option_type": "call", "strike": 50.0, "expiry": "2030-01-18", "quantity": 1, "multiplier": 100,
            "delta": 0.5, "delta_notional_base": delta_notional, "market_value_base": worth,
            "cost_basis_base": worth, "cost_basis_native": worth}


def test_compute_risk_nav_basis_cash_short_and_options(risk, monkeypatch):
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2025-09-01", periods=252)
    m = rng.normal(0, 0.01, 252)
    df = pd.DataFrame({"AAA": m + rng.normal(0, 0.002, 252), "BBB": m + rng.normal(0, 0.002, 252)}, index=idx)
    monkeypatch.setattr(price_frames, "aligned_returns", lambda syms, *a, **k: (df[[s for s in syms if s in df]], []))

    def pos(sym, vol):
        return {"symbol": sym, "resolved_symbol": sym, "account_id": "x", "currency": "THB",
                "current_price": 100.0, "price_entry": 100.0, "volume": vol}

    base, _ = book_var.compute([pos("AAA", 10)], 252, 0.95, "THB")
    diluted, _ = book_var.compute([pos("AAA", 10)], 252, 0.95, "THB", cash_base=1000.0)
    hedged, _ = book_var.compute([pos("AAA", 10), pos("BBB", -10)], 252, 0.95, "THB", cash_base=1000.0)
    # An option worth 100 that moves like 1,000 of BBB
    with_opt, _ = book_var.compute([pos("AAA", 10)], 252, 0.95, "THB", cash_base=900.0,
                                   option_lots=[_opt("BBB", 1000.0, 100.0)])

    assert diluted["nav_value"] == 2000 and diluted["cash_value"] == 1000
    assert diluted["var_historical_pct"] == pytest.approx(base["var_historical_pct"] / 2, rel=0.02)
    assert hedged["short_value"] == -1000 and hedged["net_exposure_pct"] == 0
    # NAV = +1000 long −1000 short +1000 cash = 1000 → weights ±1; the shared
    # factor cancels and only the two residuals (0.2%/day each) remain.
    assert hedged["nav_value"] == 1000
    assert hedged["var_historical_pct"] < diluted["var_historical_pct"] / 1.5
    assert with_opt["option_delta_value"] == 1000
    # NAV stays 2,000 (1,000 + 900 + 100): the premium is worth, the delta is
    # exposure — 2,000 of correlated risk on it instead of 1,000 → ≈ ×2.
    assert with_opt["nav_value"] == 2000 and with_opt["option_market_value"] == 100
    assert with_opt["gross_exposure_pct"] == 100
    assert with_opt["var_historical_pct"] == pytest.approx(diluted["var_historical_pct"] * 2, rel=0.1)
    assert with_opt["cvar_mc_pct"] == pytest.approx(diluted["cvar_mc_pct"] * 2, rel=0.1)
    assert with_opt["volatility_annual_pct"] == pytest.approx(diluted["volatility_annual_pct"] * 2, rel=0.1)


def test_a_leveraged_option_book_survives_a_day_worse_than_minus_100pct(risk, monkeypatch):
    """Exposure 10× NAV on a −20% day is −200% by the linear delta: the figures
    must stay numbers (log(1 + r) has none below −100%)."""
    import math

    import numpy as np
    import pandas as pd

    r = np.random.default_rng(4).normal(0, 0.01, 252)
    r[100] = np.log(0.8)
    df = pd.DataFrame({"AAA": r}, index=pd.bdate_range("2025-09-01", periods=252))
    monkeypatch.setattr(price_frames, "aligned_returns", lambda syms, *a, **k: (df[["AAA"]], []))
    lot = {"symbol": "AAA", "resolved_symbol": "AAA", "account_id": "x", "currency": "THB",
           "current_price": 100.0, "price_entry": 100.0, "volume": 1}
    m, _ = book_var.compute([lot], 252, 0.95, "THB", cash_base=800.0,
                            option_lots=[_opt("AAA", 9900.0, 100.0)])
    assert m["nav_value"] == 1000 and m["gross_exposure_pct"] == 1000
    bad = [k for k, v in m.items() if isinstance(v, float) and not math.isfinite(v)]
    assert not bad


def test_option_worth_and_exposure_come_from_the_same_lots(risk):
    lots = [_opt("msft", 5000.0, 120.0), _opt("MSFT", -1000.0, -30.0),
            {**_opt("INTC", None, 10.0), "delta": None}]             # no quote, still worth 10
    _, totals, held = risk_inputs.book_of([], lots, 0.0, "THB")
    assert totals["options"] == totals["nav"] == 100.0
    assert {e["key"]: e["net"] for e in held} == {"MSFT": 4000.0}


def test_guard_sizes_on_the_premium_of_the_scope_it_is_asked_about(risk, monkeypatch):
    lot = {"account_id": "dime", "symbol": "AAA", "yf_symbol": "AAA", "currency": "THB", "volume": 10,
           "price_entry": 100.0, "date_entry": "2026-12-01", "sector": "Tech"}
    monkeypatch.setattr(guard_book, "lots", lambda acc, open_only: ([dict(lot)] if open_only else [], []))
    monkeypatch.setattr(guard_book, "atr", lambda *a, **k: ({}, []))
    monkeypatch.setattr(guard_book, "overrides", lambda *a, **k: [])
    monkeypatch.setattr(guard_book, "nav_drawdown", lambda *a: 0.0)
    monkeypatch.setattr(position_quotes, "batch_fetch_prices", lambda s: {x: {"price": 100.0, "prev_close": 100.0} for x in s})
    monkeypatch.setattr(book_summary, "summary", lambda base_currency="THB", account_id=None: {
        "total_cash_base": 500.0, "total_options_mv_base": 200.0,
        "accounts": [{"account": {"id": "dime"}, "cash_base": 300.0, "options_mv_base": 150.0}]})

    monkeypatch.setattr(risk_inputs, "open_positions_priced", lambda acc: [{**lot, "id": "1", "current_price": 100.0}])
    real = risk_inputs.option_lots
    monkeypatch.setattr(risk_inputs, "option_lots", lambda acc, base: [_opt("AAA", 900.0, 150.0 if acc else 200.0)])

    assert guard_book.snapshot(None, "THB")["nav_value"] == 1700        # 1,000 + 500 + 200, never the delta
    assert guard_book.snapshot("dime", "THB")["nav_value"] == 1450      # its own cash and premium
    size = guard_book.size(symbol="AAA", price=1.0, currency="THB", account_id=None, base_currency="THB",
                               stop=None, risk=None, notional=None, risk_stop=None)
    assert size["buckets"]["M"]["notional_base"] == pytest.approx(1700 * 0.06)

    # The options cannot be read: the stock is judged all the same, the NAV is not known,
    # and the answer names what was left out. A risk figure without them is refused.
    import portfolio_options
    def unread(*_):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(portfolio_options, "open_option_positions", unread)
    lots_now = risk_inputs.option_lots
    monkeypatch.setattr(risk_inputs, "option_lots", real)
    snap = guard_book.snapshot(None, "THB")
    assert [p["symbol"] for p in snap["positions"]] == ["AAA"] and snap["nav_value"] is None
    assert [s["symbol"] for s in snap["skipped"]] == ["OPTIONS"]
    with pytest.raises(HTTPException) as err:
        risk_inputs.extras(None, "THB")
    assert err.value.status_code == 503
    monkeypatch.setattr(risk_inputs, "option_lots", lots_now)

    def broken(**_):
        raise RuntimeError("no summary")

    monkeypatch.setattr(book_summary, "summary", broken)
    assert guard_book.snapshot(None, "THB")["nav_value"] is None        # unknown is not zero


def test_backtest_series_is_the_same_days_the_count_is_made_of(risk):
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(5)
    vals = np.concatenate([rng.normal(0, 0.01, 200), rng.normal(0, 0.03, 60)])
    dated = pd.Series(vals, index=pd.bdate_range("2025-10-01", periods=len(vals)))
    exc, n, _, _ = var_stats.var_backtest_oos(vals, 0.95)
    rows = var_stats.var_backtest_series(dated, 0.95)
    assert len(rows) == n and sum(r["x"] for r in rows) == exc
    assert rows[-1]["d"] == dated.index[-1].strftime("%Y-%m-%d")
    assert all(r["v"] < 0 for r in rows)                      # the line is a loss
    assert all((r["r"] < r["v"]) == r["x"] for r in rows if abs(r["r"] - r["v"]) > 0.002)
    assert var_stats.var_backtest_series(dated.iloc[:50], 0.95) == []   # too short to judge


def test_risk_parity_sizes_its_trades_at_the_last_price(risk, monkeypatch):
    from contextlib import contextmanager

    import numpy as np
    import pandas as pd

    rows = [{"symbol": s, "resolved_symbol": s, "market": "TH", "currency": "THB", "account_id": "a",
             "price_entry": 50.0, "volume": v, "acc_currency": "THB"} for s, v in (("CALM.BK", 10), ("WILD.BK", 90))]

    class _Conn:
        def execute(self, *a, **k):
            return self

        def fetchall(self):
            return rows

    @contextmanager
    def fake_db():
        yield _Conn()

    rng = np.random.default_rng(1)
    returns = pd.DataFrame({"CALM.BK": rng.normal(0, 0.005, 300), "WILD.BK": rng.normal(0, 0.03, 300)})
    monkeypatch.setattr(book_risk_balance, "get_db", fake_db)
    monkeypatch.setattr(position_quotes, "batch_fetch_prices", lambda syms: {s: {"price": 100.0} for s in syms})
    monkeypatch.setattr(price_frames, "aligned_returns", lambda symbols, lookback: (returns[symbols], None))
    acts = {a["symbol"]: a for a in book_risk_balance.parity(None, 252)["rebalance_actions"]}
    assert acts["CALM.BK"]["action"] == "BUY" and acts["WILD.BK"]["action"] == "TRIM"
    for a in acts.values():
        assert a["current_price"] == 100.0
        assert a["shares_change"] == pytest.approx(a["trade_value"] / 100.0, abs=0.01)
