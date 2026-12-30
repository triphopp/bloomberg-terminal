"""EPS by quarter, GAAP beside non-GAAP (`eps_series.py`, kernel `bt_native.eps`). No network."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException

import eps_series as es
from api_schemas import EpsSeriesOut

if es.native_ext.load("eps", es.EPS_KERNEL_VERSION)[0] is None:  # pragma: no cover
    pytest.fail("bt_native has no current `eps` kernel: python backend/native/bt_native/build.py", pytrace=False)

QUARTER_ENDS = ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"]


def fact(start: str, end: str, val: float, late: int = 30) -> dict:
    filed = (date.fromisoformat(end) + timedelta(days=late)).isoformat()
    return {"start": start, "end": end, "filed": filed, "val": val}


def year(q1: float, q2: float, q3: float, whole: float) -> list[dict]:
    return [
        fact("2025-01-01", "2025-03-31", q1), fact("2025-04-01", "2025-06-30", q2),
        fact("2025-01-01", "2025-06-30", q1 + q2), fact("2025-07-01", "2025-09-30", q3),
        fact("2025-01-01", "2025-09-30", q1 + q2 + q3), fact("2025-01-01", "2025-12-31", whole, 45),
    ]


def told(*eps) -> list[dict]:
    return [{"date": (date.fromisoformat(e) + timedelta(days=25)).isoformat(), "eps": v, "expected": 1.0}
            for e, v in zip(QUARTER_ENDS, eps)]


def answer(**kw) -> dict:
    args = {"eps": year(1.0, 1.1, 1.2, 4.8), "shares": [], "splits": [], "told": told(1.5, 1.6, 1.7, 2.0),
            "today": "2026-03-01", **kw}
    return es.combine("AAA", **args)


def test_both_figures_stand_side_by_side_and_sum_to_the_year():
    a = answer()
    EpsSeriesOut(**a, gaap="SEC", note=None)
    assert [q["end"] for q in a["quarters"]] == QUARTER_ENDS
    assert [round(q["gaap"], 9) for q in a["quarters"]] == [1.0, 1.1, 1.2, 1.5]
    assert [q["worked"] for q in a["quarters"]] == [False, False, False, True]
    assert [q["street"] for q in a["quarters"]] == [1.5, 1.6, 1.7, 2.0]
    assert a["quarters"][0]["reported"] == "2025-04-25" and a["quarters"][0]["expected"] == 1.0
    assert a["year_gaap"] == {"value": pytest.approx(4.8), "to": "2025-12-31"}
    assert a["year_street"] == {"value": pytest.approx(6.8), "to": "2026-01-25"}
    assert a["years"][0]["street"] == pytest.approx(6.8) and a["years"][0]["filed"] == "2026-02-14"
    assert (a["basis"], a["compared"], a["agreed"]) == ("non-GAAP", 4, 0)


def test_a_split_after_the_filings_and_a_spin_off_listed_as_one():
    count = lambda v, late: fact("2025-01-01", "2025-03-31", v, late)  # noqa: E731
    a = answer(shares=[count(100.0, 30), count(100.0, 200)], splits=[("2025-08-01", 1.281), ("2026-02-20", 8.0)],
               told=told(1.5 / 8, 1.6 / 8, 1.7 / 8, 2.0 / 8))
    assert [s["counted"] for s in a["splits"]] == [False, True]
    assert [round(q["gaap"] * 8, 9) for q in a["quarters"]] == [1.0, 1.1, 1.2, 1.5]
    assert a["basis"] == "non-GAAP"


def test_a_report_still_to_come_is_not_a_figure():
    coming = {"date": "2026-04-25", "eps": None, "expected": 2.1}
    assert len(answer(told=[*told(1.5, 1.6, 1.7, 2.0), coming])["quarters"]) == 4
    assert len(answer(told=[*told(1.5, 1.6, 1.7, 2.0), {**coming, "eps": 9.0}])["quarters"]) == 4


def test_no_filings_leaves_the_reports_and_no_claim_about_them():
    a = answer(eps=[])
    assert (a["basis"], a["year_gaap"], a["years"]) == ("unknown", None, [])
    assert [q["street"] for q in a["quarters"]] == [1.5, 1.6, 1.7, 2.0]
    assert a["year_street"]["value"] == pytest.approx(6.8)
    empty = answer(eps=[], told=[])
    assert empty["quarters"] == [] and empty["year_street"] is None


@pytest.fixture
def wired(monkeypatch):
    es._cache.clear()
    asked: list[str] = []
    monkeypatch.setattr(es, "reports", lambda s: told(1.5, 1.6, 1.7, 2.0))
    monkeypatch.setattr(es.edgar, "_cik_map", lambda: {"AAA": "1", "FORN": "2"})
    monkeypatch.setattr(es.price_bars, "_ticker_splits", lambda s: [])

    def facts(cik, tag, unit):
        asked.append(tag)
        return year(1.0, 1.1, 1.2, 4.8) if (cik, tag) == ("1", es._EPS_TAGS[0]) else []

    monkeypatch.setattr(es, "_facts", facts)
    yield asked
    es._cache.clear()


def test_a_share_not_listed_in_the_us_never_asks_the_sec(wired):
    for symbol in ("PTT.BK", "7203.T", "^GSPC"):
        a = es.for_symbol(symbol)
        assert (a["gaap"], a["basis"], len(a["quarters"])) == ("none", "unknown", 4)
    assert wired == []


def test_a_company_without_eps_on_file_says_none(wired):
    assert es.for_symbol("forn")["gaap"] == "none"
    assert es.for_symbol("AAA")["gaap"] == "SEC"
    n = len(wired)
    assert es.for_symbol("aaa")["symbol"] == "AAA" and len(wired) == n


@pytest.mark.parametrize("what", ["facts", "splits", "list"])
def test_a_failed_half_is_named_and_asked_again(wired, monkeypatch, what):
    def broken(*_a):
        raise ConnectionError("no answer")

    with monkeypatch.context() as m:
        if what == "facts":
            m.setattr(es, "_facts", broken)
        elif what == "splits":
            m.setattr(es.price_bars, "_ticker_splits", broken)
        else:
            m.setattr(es.edgar, "_cik_map", dict)
        a = es.for_symbol("AAA")
        EpsSeriesOut(**a)
        assert (a["gaap"], a["basis"]) == ("failed", "unknown") and a["note"]
        assert a["year_street"]["value"] == pytest.approx(6.8)
    monkeypatch.setattr(es, "_PARTIAL_TTL", 0)
    assert es.for_symbol("AAA")["gaap"] == "SEC"


def test_yahoo_refusing_is_an_error_not_an_empty_answer(wired, monkeypatch):
    def refused(_s):
        raise ConnectionError("no answer")

    monkeypatch.setattr(es, "reports", refused)
    with pytest.raises(HTTPException) as e:
        es.for_symbol("AAA")
    assert e.value.status_code == 502
