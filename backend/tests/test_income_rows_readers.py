"""The other readers of the income rows Yahoo stopped sending (2026-12-11).

yfinance 1.8 no longer returns "Total Revenue", "Basic EPS", "Diluted EPS",
"Basic Average Shares" or "Diluted Average Shares". PR #229 fixed
/api/stock/financials; these hold the three readers left over:

- FCF per share in /api/stock/pe-history divided by the average-share rows →
  every `fcf[].shares` was empty. Now: the reported average when sent, else the
  mean of the opening and closing balance-sheet share counts.
- The Beneish SGAI term read "Selling General Administrative", a row no
  statement carries (yfinance: "Selling General And Administration").
- YFinanceSource.get_financials did `df_a or df_b`, which raises on a DataFrame.

Frames copy the row names yfinance 1.8 returns; no network.
"""

from types import SimpleNamespace

import pandas as pd
import pytest

from routers import stock
from routers.stock import _fcf_share_rows

D26, D25, D24 = pd.Timestamp("2026-09-30"), pd.Timestamp("2025-09-30"), pd.Timestamp("2024-09-30")


def _frame(rows: dict[str, list[float]], cols=(D26, D25, D24)) -> pd.DataFrame:
    return pd.DataFrame(rows, index=list(cols)).T


# AAPL FY2024–26 as Yahoo sends it now: no Total Revenue, no EPS, no average shares.
INC_NOW = _frame({
    "Operating Revenue":                  [478_834e6, 416_161e6, 391_035e6],
    "Cost Of Revenue":                    [245_232e6, 220_960e6, 210_352e6],
    "Gross Profit":                       [233_602e6, 195_201e6, 180_683e6],
    "Selling General And Administration": [29_000e6, 27_601e6, 26_097e6],
    "Net Income":                         [132_175e6, 112_010e6, 93_736e6],
    "Net Income Common Stockholders":     [132_175e6, 112_010e6, 93_736e6],
})
BS_NOW = _frame({
    "Ordinary Shares Number":  [14_532.26e6, 14_773.26e6, 15_116.79e6],
    "Share Issued":            [14_532.26e6, 14_773.26e6, 15_116.79e6],
    "Total Assets":            [380_000e6, 364_980e6, 352_583e6],
    "Receivables":             [70_000e6, 66_243e6, 60_985e6],
    "Current Assets":          [160_000e6, 152_987e6, 143_566e6],
    "Net PPE":                 [48_000e6, 45_680e6, 43_715e6],
    "Long Term Debt":          [80_000e6, 85_750e6, 95_281e6],
    "Current Liabilities":     [170_000e6, 176_392e6, 145_308e6],
})
CF_NOW = _frame({
    "Free Cash Flow":                [120_000e6, 108_807e6, 99_584e6],
    "Operating Cash Flow":           [131_000e6, 118_254e6, 110_543e6],
    "Depreciation And Amortization": [11_500e6, 11_445e6, 11_519e6],
})


# ── 1. FCF per share (pe-history) ────────────────────────────────────────────

def test_fcf_shares_from_balance_sheet_mean_when_yahoo_sends_none():
    rows = {d.isoformat(): (f, sh) for d, f, sh in _fcf_share_rows(CF_NOW, INC_NOW, BS_NOW)}
    f, sh = rows["2026-09-30"]
    assert f == 120_000e6
    assert sh == pytest.approx((14_532.26e6 + 14_773.26e6) / 2)
    # The oldest column has no opening balance sheet → its closing count alone.
    assert rows["2024-09-30"][1] == pytest.approx(15_116.79e6)


def test_fcf_shares_prefer_reported_diluted_average():
    inc = INC_NOW.copy()
    inc.loc["Basic Average Shares"] = [14_900e6, 15_100e6, 15_400e6]
    inc.loc["Diluted Average Shares"] = [14_950e6, 15_150e6, 15_450e6]
    assert _fcf_share_rows(CF_NOW, inc, BS_NOW)[0][2] == 14_950e6
    inc = inc.drop(index="Diluted Average Shares")
    assert _fcf_share_rows(CF_NOW, inc, BS_NOW)[0][2] == 14_900e6


def test_fcf_shares_opening_found_by_date_not_column_order():
    shuffled = CF_NOW[[D24, D26, D25]]
    by_date = {d.isoformat(): sh for d, _, sh in _fcf_share_rows(shuffled, INC_NOW, BS_NOW)}
    assert by_date["2026-09-30"] == pytest.approx((14_532.26e6 + 14_773.26e6) / 2)


def test_fcf_shares_never_from_another_date():
    # A balance sheet dated elsewhere gives no count rather than a wrong one.
    bs = BS_NOW.copy()
    bs.columns = [pd.Timestamp("2026-06-30"), pd.Timestamp("2025-06-30"), pd.Timestamp("2024-06-30")]
    assert all(sh is None for _, _, sh in _fcf_share_rows(CF_NOW, INC_NOW, bs))
    assert all(sh is None for _, _, sh in _fcf_share_rows(CF_NOW, None, None))


def test_fcf_steps_now_get_a_per_share_figure():
    from valuation_history import fcf_steps
    rows = _fcf_share_rows(CF_NOW, INC_NOW, BS_NOW)
    steps = fcf_steps(rows, [], [D26.date(), D25.date(), D24.date()])
    assert steps and all(s["shares"] for s in steps)
    last = max(steps, key=lambda s: s["periodEnd"])
    assert last["fcfPs"] == pytest.approx(120_000e6 / ((14_532.26e6 + 14_773.26e6) / 2), abs=0.01)


# ── 2. Beneish SGAI (quality) ────────────────────────────────────────────────

def _quality(monkeypatch, inc):
    fake = SimpleNamespace(financials=inc, income_stmt=inc, cashflow=CF_NOW, balance_sheet=BS_NOW)
    monkeypatch.setattr(stock.market_data, "get_ticker", lambda _s: fake)
    monkeypatch.setattr(stock._stock_cache, "get", lambda *_a, **_k: None)
    monkeypatch.setattr(stock._stock_cache, "set", lambda *_a, **_k: None)
    return stock.get_stock_quality("FIXTURE")


def test_beneish_reads_selling_general_and_administration(monkeypatch):
    out = _quality(monkeypatch, INC_NOW)
    want = (29_000e6 / 478_834e6) / (27_601e6 / 416_161e6)
    assert out["beneish"]["variables"]["sgai"] == pytest.approx(want, abs=1e-4)


def test_beneish_old_row_name_still_read(monkeypatch):
    inc = INC_NOW.rename(index={"Selling General And Administration": "Selling General Administrative"})
    assert _quality(monkeypatch, inc)["beneish"]["variables"]["sgai"] is not None


# ── 3. YFinanceSource.get_financials ─────────────────────────────────────────

def test_source_get_financials_no_dataframe_truth_value(monkeypatch):
    from sources import yfinance_source

    fake = SimpleNamespace(income_stmt=INC_NOW, financials=INC_NOW, cashflow=CF_NOW, balance_sheet=BS_NOW)
    monkeypatch.setattr(yfinance_source, "_ticker", lambda _s: fake)
    fs = yfinance_source.YFinanceSource().get_financials("FIXTURE")
    assert fs.income[0]["totalRevenue"] == 478_834e6
    assert fs.income[0]["epsSource"] == "derived"
    assert fs.cashflow and fs.balance_sheet


def test_source_get_financials_falls_back_to_financials(monkeypatch):
    from sources import yfinance_source

    fake = SimpleNamespace(income_stmt=pd.DataFrame(), financials=INC_NOW, cashflow=CF_NOW, balance_sheet=BS_NOW)
    monkeypatch.setattr(yfinance_source, "_ticker", lambda _s: fake)
    assert yfinance_source.YFinanceSource().get_financials("FIXTURE").income[0]["netIncome"] == 132_175e6
