"""The daily risk snapshot and its Early Warning Score — backend/risk_snapshots.py (temp DB, no network)."""
import importlib
from datetime import date

import numpy as np
import pandas as pd
import pytest

CALM = {"vol_regime": "CALM", "ensemble_signal": "STABLE", "var_historical_pct": 2.0, "var_cf_pct": 2.0,
        "cvar_ci_width_ratio": 1.0, "confidence": 0.95, "var_backtest_rate": 4.0, "breach_count": 0,
        "regime_label": "DIVERGENT", "avg_wedge": 0.9}
WORST = {"vol_regime": "STRESSED", "ensemble_signal": "FAT_TAIL_RISK", "var_historical_pct": 2.0, "var_cf_pct": 3.0,
         "cvar_ci_width_ratio": 2.5, "confidence": 0.95, "var_backtest_rate": 9.0, "breach_count": 3,
         "regime_label": "CONVERGENT", "avg_wedge": 0.1, "dcc": {"ews_contrib": 3}}


@pytest.fixture()
def snaps(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "risk.db"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db()
    db.init_portfolio_v2()
    import risk_snapshots
    importlib.reload(risk_snapshots)
    return risk_snapshots


def _sectors(days, together):
    """Closes of the sector funds: one common move under each one's own."""
    rng = np.random.default_rng(1)
    moves = rng.normal(0, 0.01, (days, 11)) + together * rng.normal(0, 0.01, (days, 1))
    end = pd.Timestamp.now().normalize() - pd.Timedelta(days=1)
    closes = pd.DataFrame(100 * np.exp(moves.cumsum(0)), index=pd.bdate_range(end=end, periods=days))
    return pd.concat({"Close": closes}, axis=1)


def test_the_score_adds_up_its_nine_signals(snaps):
    assert snaps.ews(CALM) == 0 and snaps.ews(WORST) == 21
    assert snaps.ews({**CALM, "vol_regime": "ELEVATED", "regime_label": "NEUTRAL", "avg_wedge": 0.4}) == 3
    assert snaps.ews({}) == 0                                     # nothing known is not a warning


@pytest.mark.parametrize("together, label", [(0.0, "DIVERGENT"), (4.0, "CONVERGENT")])
def test_sectors_that_move_as_one_read_convergent(snaps, monkeypatch, together, label):
    monkeypatch.setattr(snaps.yf, "download", lambda *a, **k: _sectors(63, together))
    out = snaps.market_regime()
    assert out["label"] == label and (out["avg_wedge"] < 0.45) == (label == "CONVERGENT")


def test_the_first_reading_of_a_day_is_the_one_kept(snaps):
    first = {**WORST, "breach_hist": True, "breach_cf": True, "breach_mc": True, "portfolio_value": 100.0}
    snaps.save(first, "all", {"label": "CONVERGENT", "avg_wedge": 0.1})
    snaps.save({**CALM, "portfolio_value": 999.0}, "all", {"label": "DIVERGENT", "avg_wedge": 0.9})
    [row] = snaps.rows(None, 2)
    assert (row["snapshot_date"], row["ews"], row["is_fat_tail_event"]) == (date.today().isoformat(), 21, 1)
    assert (row["cf_hist_ratio"], row["regime_label"]) == (1.5, "CONVERGENT")


def test_past_days_are_filled_and_only_an_unknown_regime_is_patched(snaps, monkeypatch):
    returns = np.random.default_rng(2).normal(0, 0.01, 60)
    monkeypatch.setattr(snaps.yf, "download", lambda *a, **k: pd.DataFrame())        # sectors could not be read
    snaps._backfill(returns, "acc", 0.95)
    before = snaps.rows("acc", 400)
    assert len(before) == 60 - 42 and {r["regime_label"] for r in before} == {"UNKNOWN"}
    known = before[0]["snapshot_date"]
    with snaps.get_db() as conn:
        conn.execute("UPDATE risk_snapshots SET regime_label = 'NEUTRAL', ews = 9 WHERE snapshot_date = ?", (known,))
        conn.commit()

    monkeypatch.setattr(snaps.yf, "download", lambda *a, **k: _sectors(260, 4.0))
    snaps._backfill(returns, "acc", 0.95)                         # once per account per session
    assert snaps.rows("acc", 400)[1]["regime_label"] == "UNKNOWN"
    snaps._backfill_done.clear()
    snaps._backfill(returns, "acc", 0.95)
    after = snaps.rows("acc", 400)
    assert (after[0]["regime_label"], after[0]["ews"]) == ("NEUTRAL", 9)
    assert {r["regime_label"] for r in after[1:]} == {"CONVERGENT"}
    assert [r["today_return_pct"] for r in after] == [r["today_return_pct"] for r in before]


def test_the_export_is_a_line_a_day(snaps):
    assert snaps.as_csv(snaps.rows("nobody", 30)) == "snapshot_date\n"
    snaps.save(CALM, "acc")
    head, line = snaps.as_csv(snaps.rows("acc", 30)).splitlines()
    assert head.startswith("snapshot_date,today_return_pct,") and line.startswith(date.today().isoformat())
    assert len(head.split(",")) == len(line.split(","))
