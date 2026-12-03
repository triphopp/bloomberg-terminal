"""valuation_history — the numbers behind the chart's P/E / PEG / ERP / FCF pane."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import valuation_history as vh  # noqa: E402


def _q(n, eps=1.0, start=2020):
    # quarterly reports on the 1st of Feb/May/Aug/Nov
    months = [2, 5, 8, 11]
    return [(date(start + i // 4, months[i % 4], 1), eps) for i in range(n)]


def test_eps_steps_ttm_and_growth():
    quarters = _q(4, 1.0) + _q(4, 1.5, start=2021)
    steps = vh.eps_steps(quarters)
    assert len(steps) == 5
    assert steps[0] == {"date": "2020-11-01", "ttmEps": 4.0, "growth": None}
    # 8th quarter: TTM 6.0 vs 4.0 a year earlier → +50 %
    assert steps[-1]["ttmEps"] == 6.0
    assert steps[-1]["growth"] == 50.0


def test_growth_undefined_when_base_not_positive():
    quarters = [(d, -1.0) for d, _ in _q(4)] + _q(4, 2.0, start=2021)
    steps = vh.eps_steps(quarters)
    assert steps[-1]["ttmEps"] == 8.0
    assert steps[-1]["growth"] is None  # base TTM was −4 → growth meaningless


def test_fcf_available_on_next_report_not_period_end():
    reports = [date(2023, 2, 1), date(2024, 1, 30)]
    pts = vh.fcf_steps([(date(2023, 12, 31), 1000.0, 100.0)], [], reports)
    assert pts == [{
        "date": "2024-01-30", "periodEnd": "2023-12-31", "basis": "FY",
        "fcfTtm": 1000.0, "shares": 100.0, "fcfPs": 10.0,
    }]


def test_fcf_quarterly_needs_four_consecutive():
    q = [(date(2024, 3, 31), 10.0, 10.0), (date(2024, 6, 30), 10.0, 10.0),
         (date(2024, 9, 30), None, 10.0), (date(2024, 12, 31), 10.0, 10.0)]
    assert vh.fcf_steps([], q, []) == []
    q[2] = (date(2024, 9, 30), 10.0, 10.0)
    pts = vh.fcf_steps([], q, [])
    assert len(pts) == 1 and pts[0]["fcfPs"] == 4.0 and pts[0]["basis"] == "TTM"
    assert pts[0]["date"] == "2025-02-14"  # no report → period end + 45 d


def test_weekly_history_metrics():
    eps = [{"date": "2024-01-01", "ttmEps": 5.0, "growth": 25.0}]
    fcf = [{"date": "2024-01-01", "fcfPs": 4.0}]
    rates = [(date(2024, 1, 5), 4.0)]
    closes = [(date(2023, 12, 1), 90.0), (date(2024, 1, 5), 100.0), (date(2024, 1, 12), 100.0),
              (date(2024, 1, 19), 100.0), (date(2024, 1, 26), 100.0)]
    rows, bands = vh.weekly_history(closes, eps, fcf, rates)
    assert len(rows) == 4  # the bar before any EPS report is dropped
    r = rows[0]
    assert r["pe"] == 20.0
    assert r["peg"] == 0.8
    assert r["ey"] == 5.0
    assert r["erp"] == 1.0
    assert r["fcfYield"] == 4.0
    assert bands["pe"]["median"] == 20.0


def test_negative_eps_leaves_gaps():
    eps = [{"date": "2024-01-01", "ttmEps": -1.0, "growth": None}]
    rows, bands = vh.weekly_history([(date(2024, 1, 5), 10.0)], eps, [], [])
    assert rows[0]["pe"] is None and rows[0]["peg"] is None and rows[0]["erp"] is None
    assert bands["pe"] is None


def test_stale_rate_not_used():
    eps = [{"date": "2024-01-01", "ttmEps": 5.0, "growth": None}]
    rows, _ = vh.weekly_history([(date(2024, 6, 7), 100.0)], eps, [], [(date(2024, 1, 5), 4.0)])
    assert rows[0]["y10"] is None and rows[0]["erp"] is None
