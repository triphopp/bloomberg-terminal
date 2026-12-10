"""PORT → ANALYTICS arithmetic in Rust (bt_core::perf via bt_native.acct) held
to its Python twin (perf_core), through the binding and through the endpoints.

The inputs are the golden exporter's synthetic rows (every branch the port has
to match: options folded in, sub-port notes, P&L ties, a zero-NAV reset, a
suspect day, benchmark FX holes). No network: the live USD/THB rate is pinned.
"""
from __future__ import annotations

import importlib
import json
import math

import pytest

LIVE = 35.0


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "perf.db"))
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
    import perf_core
    importlib.reload(perf_core)  # binds the reloaded portfolio_currency
    with db.get_db() as conn:
        for i, d in enumerate(["2026-01-02", "2026-01-05", "2026-01-12", "2026-01-20",
                               "2026-02-02", "2026-02-10", "2026-03-02"]):
            r = 33.5 + 0.17 * i
            conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,?,?,?, 't')",
                         (d, "USD", "THB", r))
            conn.execute("INSERT INTO fx_rates (date, base, quote, rate, source) VALUES (?,?,?,?, 't')",
                         (d, "THB", "USD", 1 / r))
    from scripts import export_core_golden as g
    _, trades = g._synthetic_lots()
    closed, open_ = g._synthetic_stat_rows(trades)
    return {"db": db, "perf": perf_core, "g": g, "closed": closed, "open": open_,
            "nav_rows": g._synthetic_nav_rows()}


def _rust(perf):
    if perf.engine() != "rust":
        pytest.skip(f"bt_native acct not current ({perf.nav_core.ENGINE})")


def test_trade_stats_by_year_split_the_closes(env):
    """Each year's stats are the closes of that year (exit date, as the heatmap
    files them), and the years add up to the whole book."""
    perf = env["perf"]
    out = perf.analytics(env["closed"], env["open"], "THB", force_twin=True)
    by_year = out["trade_stats_by_year"]
    assert by_year and list(by_year) == sorted(by_year, reverse=True)
    assert sum(s["closed"] for s in by_year.values()) == out["trade_stats"]["closed"]
    assert sum(s["wins"] for s in by_year.values()) == out["trade_stats"]["wins"]
    yr = next(iter(by_year))
    only = [r for r in env["closed"] if perf._year_of(r) == yr]
    assert by_year[yr] == perf._analytics(only, [], "THB", force_twin=True)["trade_stats"]


@pytest.mark.parametrize("base", ["THB", "USD"])
def test_analytics_rust_equals_twin(env, base):
    perf = env["perf"]
    _rust(perf)
    rust = perf.analytics(env["closed"], env["open"], base)
    twin = perf.analytics(env["closed"], env["open"], base, force_twin=True)
    assert rust == twin
    # what the fixture is there for
    assert [g["sector"] for g in rust["by_sector"] if g["sector"].startswith("Tie")] == ["Tie B", "Tie A"]
    assert any(s["subport"] and s["subport"].endswith(" (123)") for s in rust["by_subport"])
    assert rust["trade_stats"]["closed"] == twin["trade_stats"]["closed"] > 0


@pytest.mark.parametrize("base", ["THB", "USD"])
def test_nav_index_rust_equals_twin(env, base):
    perf = env["perf"]
    _rust(perf)
    rust = perf.nav_index(env["nav_rows"], base, 0.5)
    twin = perf.nav_index(env["nav_rows"], base, 0.5, force_twin=True)
    assert rust == twin
    assert rust["suspect_days"] >= 1 and rust["gap_days"] >= 1 and rust["n_days"] == 79


def test_bench_rust_equals_twin(env):
    perf = env["perf"]
    _rust(perf)
    for dates, closes, fx, twr in env["g"]._bench_cases():
        series = closes.dropna()
        assert perf.bench_rebase(dates, series, fx, twr) == perf.bench_rebase(dates, series, fx, twr, force_twin=True)


def test_a_value_json_cannot_carry_falls_back_to_the_twin(env):
    perf = env["perf"]
    rows = [dict(r) for r in env["closed"]]
    rows[0]["volume"] = float("nan")   # NaN cannot cross as JSON
    out = perf.analytics(rows, env["open"], "THB")
    twin = perf.analytics(rows, env["open"], "THB", force_twin=True)
    assert json.dumps(out, sort_keys=True) == json.dumps(twin, sort_keys=True)  # NaN != NaN


def test_endpoints_answer_the_same_on_either_engine(env, monkeypatch):
    perf = env["perf"]
    _rust(perf)
    import routers.portfolio_v2 as pv2
    importlib.reload(pv2)
    monkeypatch.setattr(pv2, "_maybe_capture_nav", lambda: None)
    monkeypatch.setattr(pv2, "capture_daily_greeks", lambda *a, **k: 0)
    monkeypatch.setattr(pv2, "open_option_positions", lambda *a, **k: [])
    monkeypatch.setattr(pv2, "closed_option_positions", lambda *a, **k: [])
    monkeypatch.setattr(pv2, "perf_core", perf)
    rows = env["nav_rows"]
    monkeypatch.setattr(pv2, "get_nav_history", lambda *a, **k: rows)

    with env["db"].get_db() as conn:
        conn.execute("INSERT INTO portfolio_accounts (id, name, currency) VALUES ('th', 'TH', 'THB')")
        conn.executemany(
            """INSERT INTO trades (id, account_id, symbol, currency, date_entry, date_exit, win_loss,
                   price_entry, volume, pnl_amount, sector, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            [("a", "th", "PTT", "THB", "2026-01-05", "2026-01-20", "W", 34.0, 100, 150.0, "Energy", "TH (77) | x"),
             ("b", "th", "SCB", "THB", "2026-01-06", "2026-02-02", "L", 120.0, 10, -80.0, "Banks", None),
             ("c", "th", "AOT", "THB", "2026-01-07", None, "P", 60.0, 50, None, "Transport", None)])

    a_rust = pv2.get_analytics(None, "THB")
    ix_rust = pv2.get_nav_index(None, 365, "", "USD", "observed")
    monkeypatch.setattr(perf.nav_core, "_native", None)
    assert perf.engine() == "python"
    assert pv2.get_analytics(None, "THB") == a_rust
    assert pv2.get_nav_index(None, 365, "", "USD", "observed") == ix_rust
    assert a_rust["trade_stats"]["wins"] == 1 and a_rust["open_by_sector"][0]["sector"] == "Transport"
    assert ix_rust["n_days"] == 79 and not math.isnan(ix_rust["port_twr_pct"])


def test_the_fx_table_crosses_once_and_again_only_when_it_changes(env):
    perf = env["perf"]
    _rust(perf)
    nat = perf.nav_core._native
    sent = []

    def spy(text):
        sent.append("fx_rows" in json.loads(text))
        return nat.trade_analytics(text)

    closed, open_ = env["closed"], env["open"]
    first = perf._call(spy, {"base_currency": "USD", "closed": [perf._stat_row(r) for r in closed],
                             "open": [perf._stat_row(r) for r in open_]})
    again = perf._call(spy, {"base_currency": "USD", "closed": [perf._stat_row(r) for r in closed],
                             "open": [perf._stat_row(r) for r in open_]})
    assert first == again
    assert sent[-1] is False                      # second call: the key alone

    # a rate edited in place (same row count, same dates): the key changes,
    # Rust refuses the key, the rows are sent again and the new rate is used
    with env["db"].get_db() as conn:
        conn.execute("UPDATE fx_rates SET rate = rate * 1.1, updated_at = '2099-01-01 00:00:00' "
                     "WHERE base = 'USD' AND quote = 'THB'")
    sent.clear()
    after = perf._call(spy, {"base_currency": "USD", "closed": [perf._stat_row(r) for r in closed],
                             "open": [perf._stat_row(r) for r in open_]})
    assert sent == [False, True]                  # miss, then the rows
    perf_twin = perf._analytics(closed, open_, "USD", force_twin=True)  # the kernel's own dict
    for field, key in perf.GROUP_KEYS.items():
        for g in after[field]:
            g[key] = g.pop("key")
    assert after == perf_twin and after != first
