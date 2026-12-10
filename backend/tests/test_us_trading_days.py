"""us_trading_days: the New York calendar a US trade is dated by.

Holds the computed NYSE holidays equal to the hand-kept list the UI clock uses
(components/ceres/lib/us-market-session.ts) over the years that list covers,
and pins the 2026-12-05 case: a slip read on a Thai Saturday morning is a
Friday fill in New York.
"""
import re
from datetime import date
from pathlib import Path

import pytest

from us_trading_days import (
    check_us_trade_date, et_date, is_us_trading_day, nyse_holidays, why_not_trading,
)

TS = Path(__file__).resolve().parents[2] / "components/ceres/lib/us-market-session.ts"


def _ts_holidays() -> set[str]:
    src = TS.read_text(encoding="utf-8")
    block = src.split("export const NYSE_HOLIDAYS", 1)[1].split("]);", 1)[0]
    return set(re.findall(r'"(\d{4}-\d{2}-\d{2})"', block))


@pytest.mark.parametrize("year", [2026, 2027])
def test_matches_ui_calendar(year):
    ui = {d for d in _ts_holidays() if d.startswith(str(year))}
    assert {d.isoformat() for d in nyse_holidays(year)} == ui


def test_known_past_closures():
    for d in ("2024-03-29", "2024-06-19", "2025-01-09", "2025-04-18", "2025-12-25"):
        assert not is_us_trading_day(d), d
    # Saturday New Year (2022-01-01) is not moved to Friday 2021-12-31.
    assert is_us_trading_day("2021-12-31")
    # Juneteenth only from 2022; Columbus / Veterans Day are not NYSE holidays.
    assert is_us_trading_day("2021-06-18")
    assert is_us_trading_day("2026-10-12") and is_us_trading_day("2026-11-11")


def test_weekend_reason():
    assert why_not_trading("2026-12-05") == "2026-12-05 is a Saturday"
    assert why_not_trading("2026-12-04") is None


def test_thai_saturday_morning_is_new_york_friday():
    assert et_date("2026-12-05T08:59:00+07:00") == "2026-12-04"
    msg = check_us_trade_date("2026-12-05", "2026-12-05T08:59:00+07:00")
    assert msg and "Saturday" in msg and "2026-12-04" in msg
    assert check_us_trade_date("2026-12-04", "2026-12-05T02:30:00+07:00") is None


def test_date_must_match_fill_time():
    # 21:30 Bangkok on a Monday = 09:30 New York the same Monday.
    assert check_us_trade_date("2026-12-07", "2026-12-07T21:34:00+07:00") is None
    assert "does not match" in check_us_trade_date("2026-12-08", "2026-12-07T21:34:00+07:00")


def test_future_refused():
    assert "after today" in check_us_trade_date(date(2099, 1, 5).isoformat())
