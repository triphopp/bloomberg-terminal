"""Fund fact sheet: NAV-index figures, LaTeX helpers, output folder, monthly schedule (no xelatex, no network)."""
import math
from datetime import date, timedelta

import pytest

from fact_sheet import builder as fs_build
from fact_sheet import metrics as fm
from fact_sheet import tex
import fact_sheet_scheduler as sched


def _days(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def _pts(dates, port, bench=None):
    bench = bench or [None] * len(port)
    return [{"date": d.isoformat(), "port_index": p, "bench_index": b, "nav": p * 1000}
            for d, p, b in zip(dates, port, bench)]


# ── period returns ───────────────────────────────────────────────────────────

def test_ytd_runs_from_the_last_point_of_the_prior_year():
    dates = [date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 2), date(2026, 3, 31)]
    r = fm.period_returns(dates, [100.0, 110.0, 111.0, 121.0])
    assert r["YTD"] == pytest.approx(10.0)          # 121 / 110, not 121 / 111
    assert r["SI"] == pytest.approx(21.0)           # under a year: not annualised
    assert r["1Y"] is None and r["3Y"] is None      # history does not reach back that far


def test_periods_over_a_year_are_annualised():
    dates = [date(2023, 1, 31), date(2025, 1, 31), date(2026, 1, 31)]
    r = fm.period_returns(dates, [100.0, 121.0, 133.1])
    assert r["1Y"] == pytest.approx(10.0)
    assert r["3Y"] == pytest.approx(10.0, abs=1e-9)        # 1.331 over 3 years = 10%/yr
    assert r["SI"] == pytest.approx(10.0, abs=0.01)


def test_period_start_falls_on_last_point_before_it():
    dates = [date(2026, 1, 1), date(2026, 6, 5), date(2026, 6, 12), date(2026, 12, 9)]
    r = fm.period_returns(dates, [100.0, 105.0, 107.0, 112.35])
    assert r["6M"] == pytest.approx(112.35 / 105.0 * 100 - 100)   # 6M back = 9 Jun → 5 Jun point


def test_months_back_clamps_to_month_end():
    assert fm.months_back(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert fm.months_back(date(2026, 1, 15), 3) == date(2025, 10, 15)


def test_monthly_and_calendar_returns_chain():
    dates = [date(2026, 1, 2), date(2026, 1, 30), date(2026, 2, 27), date(2026, 3, 13)]
    idx = [100.0, 110.0, 99.0, 108.9]
    m = fm.monthly_returns(dates, idx)
    assert [x["month"] for x in m] == ["2026-01", "2026-02", "2026-03"]
    assert [round(x["pct"], 6) for x in m] == [10.0, -10.0, 10.0]
    c = fm.calendar_returns(dates, idx)
    assert c[0]["pct"] == pytest.approx(8.9) and c[0]["partial"]


# ── risk ─────────────────────────────────────────────────────────────────────

def test_drawdown_and_recovery():
    dates = _days(date(2026, 1, 5), 6)
    dd = fm.drawdown(dates, [100.0, 120.0, 90.0, 100.0, 121.0, 110.0])
    assert dd["max_pct"] == pytest.approx(-25.0)
    assert dd["peak"] == dates[1].isoformat() and dd["trough"] == dates[2].isoformat()
    assert dd["recovered"] == dates[4].isoformat()
    assert dd["recovery_days"] == (dates[4] - dates[2]).days


def test_drawdown_not_recovered():
    dates = _days(date(2026, 1, 5), 3)
    dd = fm.drawdown(dates, [100.0, 90.0, 95.0])
    assert dd["recovered"] is None and dd["recovery_days"] is None


def test_risk_against_itself_is_beta_one_no_tracking_error():
    idx = [100.0]
    for i in range(60):
        idx.append(idx[-1] * (1 + (0.01 if i % 3 else -0.012)))
    r = fm.risk_stats(idx, idx, 0.02)
    assert r["beta"] == pytest.approx(1.0)
    assert r["alpha"] == pytest.approx(0.0, abs=1e-9)
    assert r["te"] is None and r["ir"] is None        # no tracking error → no IR
    daily = [b / a - 1 for a, b in zip(idx[:-1], idx[1:])]
    mean = sum(daily) / len(daily)
    sd = math.sqrt(sum((x - mean) ** 2 for x in daily) / (len(daily) - 1))
    assert r["sd"] == pytest.approx(sd * math.sqrt(252) * 100)
    assert r["sharpe"] == pytest.approx((mean * 252 - 0.02) / (sd * math.sqrt(252)))


def test_benchmark_gaps_are_paired_out():
    idx = [100.0 + i for i in range(40)]
    bench = [None if i % 7 == 0 else 100.0 + i * 0.5 for i in range(40)]
    r = fm.risk_stats(idx, bench, 0.0)
    assert r["beta"] is not None and r["n"] == 39


def test_compute_without_benchmark():
    dates = _days(date(2026, 1, 5), 30)
    out = fm.compute(_pts(dates, [100 + i * 0.3 for i in range(30)]), 0.01)
    assert out["has_bench"] is False
    assert out["risk"]["beta"] is None
    assert all(v is None for v in out["bench_periods"].values())


# ── LaTeX helpers ────────────────────────────────────────────────────────────

def test_numbers_use_a_true_minus_and_never_negative_zero():
    assert tex.pct(-1.5) == "−1.50\\%"
    assert tex.pct(2.0) == "+2.00\\%"
    assert tex.pct(None) == r"\na{}"
    assert tex.ratio(-0.001) == "0.00"
    assert tex.num(-1234567.891) == "−1,234,567.89"


def test_escape_and_thai_date():
    assert tex.esc("A&B_C 5%") == r"A\&B\_C 5\%"
    assert tex.thdate("2026-12-09") == "9 ธ.ค. 2569"


def test_fill_refuses_a_missing_value():
    with pytest.raises(ValueError):
        tex.fill("a <<X>> b <<Y>>", {"X": "1"})
    assert tex.fill("a <<X>>", {"X": "1"}) == "a 1"


def test_template_placeholders_are_the_ones_build_fills():
    import re
    import inspect
    names = set(re.findall(r"<<([A-Z0-9_]+)>>", tex.TEMPLATE))
    src = inspect.getsource(fs_build._render)
    filled = set(re.findall(r'"([A-Z0-9_]+)":', src))
    assert names <= filled, names - filled


# ── allocation, output folder, schedule ──────────────────────────────────────

def test_allocation_residual_is_the_rest_of_nav():
    hold = {"rows": [
        {"symbol": "AOT", "sector": "TRANS", "asset": "หุ้นไทย", "currency": "THB", "value": 600.0},
        {"symbol": "SGOV", "sector": "ETF", "asset": "ETF ตั๋วเงินคลังสหรัฐ", "currency": "USD", "value": 300.0},
        {"symbol": "AOT", "sector": "TRANS", "asset": "หุ้นไทย", "currency": "THB", "value": 50.0},
    ]}
    a = fs_build.allocation(hold, 1000.0)
    assert dict(a["asset"])[fs_build.RESIDUAL] == pytest.approx(5.0)
    assert sum(v for _, v in a["asset"]) == pytest.approx(100.0)
    assert a["top5"][0] == ("AOT", "หุ้นไทย", pytest.approx(65.0))
    assert a["usd_pct"] == pytest.approx(30.0)


def test_output_folder_inside_the_repo_is_refused(monkeypatch):
    monkeypatch.setenv("FACT_SHEET_DIR", str(fs_build.REPO_ROOT / "memory" / "x"))
    with pytest.raises(fs_build.FactSheetError):
        fs_build.output_root()


def test_output_folder_outside_the_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("FACT_SHEET_DIR", str(tmp_path / "sheets"))
    assert fs_build.output_root() == tmp_path / "sheets"
    assert fs_build.pdf_name("fund:abc", "2026-11-30") == "fact-sheet_fund-abc_2026-11-30.pdf"


def test_schedule_builds_last_month_once_it_has_closed():
    assert sched.due(date(2026, 12, 1), set(), "all") is None            # month-end close not in yet
    assert sched.due(date(2026, 12, 2), set(), "all") == date(2026, 11, 30)
    # a sheet dated on the last NAV day before month-end counts as built
    assert sched.due(date(2026, 12, 9), {"fact-sheet_all_2026-11-27.pdf"}, "all") is None
    assert sched.due(date(2026, 12, 9), {"fact-sheet_all_2026-11-27.pdf"}, "fund:x") == date(2026, 11, 30)
    assert sched.due(date(2027, 1, 5), set(), "all") == date(2026, 12, 31)


def test_schedule_off_switch(monkeypatch):
    monkeypatch.setenv("FACT_SHEET_AUTO", "0")
    assert sched.enabled() is False
    monkeypatch.setenv("FACT_SHEET_SCOPES", "all, fund:x")
    assert sched.scopes() == ["all", "fund:x"]


def test_run_once_builds_missing_month_and_skips_after_failure(tmp_path, monkeypatch):
    import fact_sheet
    from fact_sheet import builder

    monkeypatch.setenv("FACT_SHEET_DIR", str(tmp_path))
    monkeypatch.setenv("FACT_SHEET_SCOPES", "all,fund:x")
    monkeypatch.setattr(builder, "xelatex", lambda: "xelatex")
    monkeypatch.setattr(sched, "_failed_at", {})
    calls = []

    def fake_build(as_of, account_id):
        calls.append((as_of, account_id))
        if account_id == "fund:x":
            raise builder.FactSheetError("no NAV")
        p = tmp_path / builder.pdf_name(account_id, "2026-11-27")
        p.write_bytes(b"%PDF")
        return {"pdf": str(p)}

    monkeypatch.setattr(fact_sheet, "build", fake_build)
    assert sched.run_once(date(2026, 12, 9)) == [str(tmp_path / "fact-sheet_all_2026-11-27.pdf")]
    assert calls == [(date(2026, 11, 30), "all"), (date(2026, 11, 30), "fund:x")]
    calls.clear()
    assert sched.run_once(date(2026, 12, 9)) == []        # built once; the failed fund waits a day
    assert calls == []


def test_a_written_sheet_is_never_overwritten(tmp_path):
    assert fs_build.next_version(tmp_path, "all", "2026-11-30") == 1
    (tmp_path / "fact-sheet_all_2026-11-30.pdf").write_bytes(b"%PDF")
    assert fs_build.next_version(tmp_path, "all", "2026-11-30") == 2
    (tmp_path / "fact-sheet_all_2026-11-30_v2.pdf").write_bytes(b"%PDF")
    assert fs_build.next_version(tmp_path, "all", "2026-11-30") == 3
    assert fs_build.pdf_name("all", "2026-11-30", 3) == "fact-sheet_all_2026-11-30_v3.pdf"
