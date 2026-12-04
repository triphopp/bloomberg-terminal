"""Every `_now_sync` writes the stamp SQLite's sync triggers write.

`strftime('%Y-%m-%d %H:%M:%f')` in SQLite is `2026-12-04 04:03:56.490` — its
`%f` is `SS.SSS`. Python's `%f` is microseconds only, so the same pattern in
Python wrote `2026-12-04 04:03:490`: no seconds. "The newest row stands"
(question answers, tracked forecasts and readings) compares these stamps as
strings, and within one minute a later row could sort before an earlier one —
the flaky test_tracking::test_a_revised_forecast_stands_and_the_old_one_is_kept
(fixed 2026-12-04).
"""

import re
import sqlite3
from datetime import datetime

import pytest

from routers import questions, theses, zettel

STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}$")
MODULES = [questions, theses, zettel]


@pytest.mark.parametrize("mod", MODULES, ids=lambda m: m.__name__)
def test_stamp_has_the_sqlite_trigger_shape(mod):
    assert STAMP.match(mod._now_sync()), mod._now_sync()


def test_sqlite_writes_the_same_shape():
    got = sqlite3.connect(":memory:").execute(
        "SELECT strftime('%Y-%m-%d %H:%M:%f', 'now')").fetchone()[0]
    assert STAMP.match(got), got


@pytest.mark.parametrize("mod", MODULES, ids=lambda m: m.__name__)
def test_a_later_moment_sorts_later_within_one_minute(mod, monkeypatch):
    # 04:36:10.900 then 04:36:20.100 — the old stamp gave "04:36:900" > "04:36:100".
    moments = iter([datetime(2026, 10, 8, 4, 36, 10, 900000),
                    datetime(2026, 10, 8, 4, 36, 20, 100000)])

    class Clock(datetime):
        @classmethod
        def utcnow(cls):
            return next(moments)

    monkeypatch.setattr(mod, "datetime", Clock)
    first, second = mod._now_sync(), mod._now_sync()
    assert first == "2026-10-08 04:36:10.900"
    assert second == "2026-10-08 04:36:20.100"
    assert first < second
