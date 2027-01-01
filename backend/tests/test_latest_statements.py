"""The stock page reads the newest figures there are, not the last fiscal year (2026-12-29).

Fixed answers worked by hand on small tables shaped as Yahoo sends them.
"""
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

import latest_statements as ls
from analytics.ir_stress import exposure
from routers import company_filings as cf
from routers import dcf

NAN = float("nan")


def table(ends: list[str], rows: dict[str, list[float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, index=[pd.Timestamp(e) for e in ends]).T


QUARTERS = ["2026-07-31", "2026-04-30", "2026-01-31", "2025-10-31", "2025-07-31"]
YEARS = ["2026-01-31", "2025-01-31"]


@pytest.fixture
def ticker():
    """A company that borrowed heavily after its fiscal year ended."""
    return SimpleNamespace(
        info={"currency": "USD", "financialCurrency": "USD", "currentPrice": 10.0, "sharesOutstanding": 100.0,
              "marketCap": 1000.0, "beta": 1.0, "sector": "Technology"},
        income_stmt=table(YEARS, {"Total Revenue": [200, 100], "Operating Income": [80, 30], "Pretax Income": [80, 30],
                                  "Tax Provision": [16, 6], "Net Income": [64, 24], "Interest Expense": [2, 2]}),
        cashflow=table(YEARS, {"Depreciation And Amortization": [5, 4], "Capital Expenditure": [-10, -8],
                               "Change In Working Capital": [-3, -2], "Free Cash Flow": [60, 20]}),
        balance_sheet=table(YEARS, {"Total Debt": [11, 10], "Cash And Cash Equivalents": [60, 40],
                                    "Stockholders Equity": [150, 80], "Invested Capital": [161, 90]}),
        # Yahoo's trailing column under another revenue name, without the interest row.
        ttm_income_stmt=table(["2026-10-31"], {"Operating Revenue": [360], "Operating Income": [240],
                                               "Pretax Income": [250], "Tax Provision": [50], "Net Income": [200]}),
        ttm_cashflow=table(["2026-10-31"], {"Depreciation And Amortization": [9], "Capital Expenditure": [-20],
                                            "Change In Working Capital": [-30], "Free Cash Flow": [150]}),
        quarterly_income_stmt=table(QUARTERS, {"Interest Expense": [2.0, 1.0, 0.5, 0.5, 0.5]}),
        quarterly_cashflow=None,
        quarterly_balance_sheet=table(["2026-10-31", *QUARTERS], {
            "Total Debt": [NAN, 38, 12, 11, 10, 9], "Cash And Cash Equivalents": [NAN, 62, 80, 60, 50, 40],
            "Stockholders Equity": [NAN, 230, 190, 150, 120, 100], "Invested Capital": [NAN, 268, 202, 161, 130, 109]}),
    )


def test_flows_are_the_latest_twelve_months(ticker):
    flows = ls.Flows(ticker)
    assert flows.value("income", ("Total Revenue", "Operating Revenue")) == (360.0, "Operating Revenue", "2026-10-31", "TTM")
    # Missing from the trailing column: the four quarters, none of the fifth.
    assert flows.value("income", ("Interest Expense",)) == (4.0, "Interest Expense", "2026-07-31", "4Q")


def test_no_trailing_column_means_the_fiscal_year(ticker):
    ticker.ttm_cashflow = None  # one statement alone is not enough: the two must cover the same months
    flows = ls.Flows(ticker)
    assert not flows.is_trailing
    assert flows.value("income", ("Total Revenue",)) == (200.0, "Total Revenue", "2026-01-31", "FY")


def test_a_fiscal_year_that_has_just_ended_is_the_newest(ticker):
    for name in ("ttm_income_stmt", "ttm_cashflow"):
        setattr(ticker, name, getattr(ticker, name).rename(columns=lambda _: pd.Timestamp("2026-01-31")))
    assert not ls.Flows(ticker).is_trailing


def test_four_quarters_need_all_four_in_a_row():
    row = {"Interest Expense": [2.0, 1.0, NAN, 0.5, 0.5]}
    assert ls.four_quarters(table(QUARTERS, row), ("Interest Expense",))[0] is None
    gap = ["2026-07-31", "2026-04-30", "2025-10-31", "2025-07-31"]
    assert ls.four_quarters(table(gap, {"Interest Expense": [1, 1, 1, 1]}), ("Interest Expense",))[0] is None


def test_balance_is_the_newest_quarter_with_the_row(ticker):
    sheet = ls.newest_balance(ticker)
    assert ls.value_of(sheet, ("Total Debt",)) == (38.0, "Total Debt", "2026-07-31")
    ticker.quarterly_balance_sheet = None
    assert ls.value_of(ls.newest_balance(ticker), ("Total Debt",))[2] == "2026-01-31"


def test_quoted_totals_only_when_a_quarter_newer_and_no_bank():
    stamp = datetime(2026, 10, 25, tzinfo=UTC).timestamp()
    info = {"mostRecentQuarter": stamp, "totalDebt": 39, "totalCash": 77, "sector": "Technology"}
    assert ls.quoted_totals(info, "2026-07-31") == {"debt": 39.0, "cash": 77.0, "end": "2026-10-25"}
    assert ls.quoted_totals(info, "2026-10-31") is None
    assert ls.quoted_totals({**info, "sector": "Financial Services"}, "2026-07-31") is None


def test_dcf_inputs_use_them(monkeypatch, ticker):
    monkeypatch.setattr(dcf.market_data, "get_ticker", lambda _s: ticker)
    monkeypatch.setattr(dcf, "_latest_risk_free", lambda: (0.04, "test", None))
    out = dcf._normalize_inputs("TEST")
    assert (out["revenue"], out["ebit"], out["net_income"]) == (360.0, 240.0, 200.0)
    assert (out["debt"], out["cash"], out["book_equity"]) == (38.0, 62.0, 230.0)
    # 240 × (1 − 50/250) + 9 − 20 − 30
    assert out["fcff"] == pytest.approx(151.0)
    assert out["as_of"] == "2026-10-31"
    assert out["revenue_growth"] == pytest.approx(1.0)  # history stays on whole years: 100 → 200
    basis = {row["key"]: row.get("basis") for row in out["lineage"]}
    assert (basis["revenue"], basis["interest_expense"], basis["debt"]) == ("TTM", "4Q", "BALANCE")


def test_exposure_reads_the_newest_quarter_and_the_bonds(monkeypatch, ticker):
    import company_debt
    from analytics.ir_stress import curve
    from routers import market

    monkeypatch.setattr(market.market_data, "get_ticker", lambda _s: ticker)
    monkeypatch.setattr(exposure, "_cik_for", lambda _s: "0000000001")
    monkeypatch.setattr(exposure, "_latest_instant", lambda _c, _t: None)  # no maturity tag filed
    monkeypatch.setattr(curve, "get_curve", lambda: {"refi_rate": 0.05})
    # Counted in days: "15 January next year" is over 12 months away for the first half of a January.
    soon = (date.today() + timedelta(days=200)).isoformat()
    later = (date.today() + timedelta(days=1100)).isoformat()
    monkeypatch.setattr(company_debt, "build", lambda _s: {
        "available": True, "report": {"balanceDate": "2026-01-25", "filed": "2026-02-25"},
        "rows": [{"amount": 10, "maturityDate": soon}, {"amount": 22, "maturityDate": later},
                 {"amount": None, "maturityDate": later}]})
    exposure._cache.delete("exposure:TESTX")
    out = exposure.get_exposure("TESTX")
    assert (out["debt"]["total"], out["debt"]["as_of"]) == (38.0, "2026-07-31")
    assert (out["ladder_source"], out["ladder_total"], out["wall_12m"]) == ("bonds", 32.0, 10.0)
    assert out["ladder_usable"] and out["ladder_completeness"] == pytest.approx(32 / 38)
    # 4 of interest over the mean of 38, 12, 11, 10 and 9 of debt
    assert out["cost"]["r_eff"] == pytest.approx(4 / 16)


def test_bonds_fall_into_years_from_today():
    today = date(2026, 12, 29)
    rows = [{"amount": 1, "maturityDate": "2026-06-01"},  # already due
            {"amount": 2, "maturityDate": "2027-12-01"}, {"amount": 3, "maturityDate": "2028-01-15"},
            {"amount": 4, "maturityYear": 2031, "maturityMonth": None}, {"amount": 5, "maturityDate": "2050-04-01"}]
    assert exposure.bucket_bonds(rows, today) == {"y1": 2.0, "y2": 3.0, "y5": 4.0, "beyond": 5.0}


# ── As-reported figures (SEC XBRL) ────────────────────────────────────────────

def fact(start: str, end: str, val: float, filed: str = "2026-01-01") -> dict:
    return {"start": start, "end": end, "val": val, "filed": filed, "form": "10-Q", "fy": 2026, "fp": "Q1"}


YEAR = [fact("2026-01-01", "2026-03-31", 10), fact("2026-01-01", "2026-06-30", 25),
        fact("2026-01-01", "2026-09-30", 45), fact("2026-01-01", "2026-12-31", 80)]


def test_quarters_missing_from_a_filing_come_from_year_to_date():
    got = cf._by_period_end(YEAR, "quarterly")
    assert {e: r["val"] for e, r in got.items()} == {
        "2026-03-31": 10, "2026-06-30": 15, "2026-09-30": 20, "2026-12-31": 35}
    assert "derived" not in got["2026-03-31"] and got["2026-12-31"]["derived"]
    assert got["2026-12-31"]["start"] == "2026-10-01"
    assert {e: r["val"] for e, r in cf._by_period_end(YEAR, "annual").items()} == {"2026-12-31": 80}


def test_a_filed_quarter_beats_the_difference_and_the_latest_filing_wins():
    rows = [*YEAR, fact("2026-04-01", "2026-06-30", 14, "2026-08-01"), fact("2026-04-01", "2026-06-30", 16, "2027-08-01")]
    assert cf._by_period_end(rows, "quarterly")["2026-06-30"]["val"] == 16


def test_quarters_of_eps_are_never_subtracted():
    assert list(cf._by_period_end(YEAR, "quarterly", per_share=True)) == ["2026-03-31"]


def test_the_tag_still_in_use_wins(monkeypatch):
    today = date.today()
    recent = today.replace(day=1).isoformat()
    start = (pd.Timestamp(recent) - pd.Timedelta(days=90)).date().isoformat()
    by_tag = {"PaymentsToAcquirePropertyPlantAndEquipment": [fact("2020-01-01", "2020-03-31", 1)],
              "PaymentsToAcquireProductiveAssets": [fact(start, recent, 2)]}
    monkeypatch.setattr(cf, "_concept_series", lambda _c, tag: by_tag.get(tag, []))
    tag, rows = cf._current_series("1", "capex", "quarterly")
    assert tag == "PaymentsToAcquireProductiveAssets" and list(rows) == [recent]
    by_tag["PaymentsToAcquireProductiveAssets"] = []
    assert cf._current_series("1", "capex", "quarterly")[0] == "PaymentsToAcquirePropertyPlantAndEquipment"
