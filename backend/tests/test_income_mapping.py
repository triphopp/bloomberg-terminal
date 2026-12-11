"""Income-statement mapping behind /api/stock/financials (FINANCIALS → INCOME).

Yahoo stopped sending "Total Revenue" and every per-share row ("Basic EPS",
"Diluted EPS", "Basic Average Shares") around 2026-12 — AAPL, MSFT and PTT.BK alike
— so revenue and EPS came back null while gross profit and net income were filled.
These frames copy the row names yfinance 1.8 returns; no network.
"""

import math

import pandas as pd
import pytest

from routers.stock import _parse_income

D26, D25, D24 = pd.Timestamp("2026-09-30"), pd.Timestamp("2025-09-30"), pd.Timestamp("2024-09-30")


def _frame(rows: dict[str, list[float]], cols=(D26, D25, D24)) -> pd.DataFrame:
    return pd.DataFrame(rows, index=list(cols)).T


# What Yahoo sends now (AAPL FY2024–26, as read 2026-12-11): no Total Revenue, no EPS.
INC_NOW = _frame({
    "Operating Revenue":              [478_834e6, 416_161e6, 391_035e6],
    "Gross Profit":                   [233_602e6, 195_201e6, 180_683e6],
    "Net Income":                     [132_175e6, 112_010e6, 93_736e6],
    "Net Income Common Stockholders": [132_175e6, 112_010e6, 93_736e6],
})
BS_NOW = _frame({
    "Ordinary Shares Number": [14_532.26e6, 14_773.26e6, 15_116.79e6],
    "Share Issued":           [14_532.26e6, 14_773.26e6, 15_116.79e6],
})


def test_revenue_falls_back_to_operating_revenue():
    rows = _parse_income(INC_NOW, BS_NOW)
    assert [r["totalRevenue"] for r in rows] == [478_834e6, 416_161e6, 391_035e6]
    assert rows[0]["grossProfit"] == 233_602e6
    assert rows[0]["netIncome"] == 132_175e6


def test_total_revenue_wins_when_sent():
    inc = INC_NOW.copy()
    inc.loc["Total Revenue"] = [500e9, 400e9, 300e9]
    assert _parse_income(inc)[0]["totalRevenue"] == 500e9


def test_eps_derived_from_mean_of_opening_and_closing_shares():
    rows = _parse_income(INC_NOW, BS_NOW)
    want = 132_175e6 / ((14_532.26e6 + 14_773.26e6) / 2)
    assert rows[0]["basicEPS"] == pytest.approx(want)
    assert rows[0]["epsSource"] == "derived"
    # The oldest column has no opening balance sheet → its closing count alone.
    assert rows[2]["basicEPS"] == pytest.approx(93_736e6 / 15_116.79e6)


def test_opening_period_found_by_date_not_column_order():
    shuffled = INC_NOW[[D24, D26, D25]]
    by_date = {r["endDate"]: r["basicEPS"] for r in _parse_income(shuffled, BS_NOW)}
    assert by_date["2026-09-30"] == pytest.approx(132_175e6 / ((14_532.26e6 + 14_773.26e6) / 2))


def test_reported_eps_is_kept_untouched():
    inc = INC_NOW.copy()
    inc.loc["Basic EPS"] = [9.01, 7.49, 6.11]
    rows = _parse_income(inc, BS_NOW)
    assert [r["basicEPS"] for r in rows] == [9.01, 7.49, 6.11]
    assert {r["epsSource"] for r in rows} == {"reported"}


def test_no_balance_sheet_or_other_dates_leaves_eps_null():
    for bs in (None, _frame({"Ordinary Shares Number": [1e9]}, cols=(pd.Timestamp("2026-06-30"),))):
        rows = _parse_income(INC_NOW, bs)
        assert all(r["basicEPS"] is None and r["epsSource"] is None for r in rows)


def test_falls_back_to_net_income_and_share_issued():
    inc = INC_NOW.drop(index="Net Income Common Stockholders")
    bs = BS_NOW.drop(index="Ordinary Shares Number")
    eps = _parse_income(inc, bs)[0]["basicEPS"]
    assert eps == pytest.approx(132_175e6 / ((14_532.26e6 + 14_773.26e6) / 2))


def test_nan_column_reads_null_not_nan():
    inc = INC_NOW.copy()
    inc[pd.Timestamp("2022-09-30")] = math.nan
    row = _parse_income(inc, BS_NOW)[-1]
    assert row["totalRevenue"] is None and row["basicEPS"] is None and row["netIncome"] is None
