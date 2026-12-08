"""routers.stock._dated_values: the vectorised dividend/split rows equal the
per-row Timestamp.strftime loop they replaced, for naive and tz-aware indexes
(the wall-clock date, also late in the day where UTC is already tomorrow)."""
import numpy as np
import pandas as pd
import pytest

from routers.stock import _dated_values


@pytest.mark.parametrize("tz", [None, "America/New_York", "Asia/Bangkok"])
def test_rows_equal_the_per_row_loop(tz):
    idx = pd.date_range("1990-01-01 23:30", periods=150, freq="QS", tz=tz)
    s = pd.Series(np.random.default_rng(1).random(150), index=idx)
    loop = [{"date": dt.strftime("%Y-%m-%d"), "dividend": float(v)} for dt, v in s.items()]
    assert _dated_values(s, "dividend") == loop


def test_nothing_to_list():
    assert _dated_values(None, "ratio") == []
    assert _dated_values(pd.Series(dtype=float), "ratio") == []
