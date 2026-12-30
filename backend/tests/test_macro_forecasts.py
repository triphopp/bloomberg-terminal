"""
What a release was expected to print (macro_forecasts.py).

Held here: the estimate beside a release is the last one made before its day; the
second and third GDP estimates get none; a figure is compared with an estimate of
the same period, never with the next one.
"""
from datetime import date

import pytest

import fred_release_dates as fred
import macro_forecasts as mf
from persist_cache import PersistentStore

GDP = "A191RL1Q225SBEA"
GDP_DATES = ["2026-10-29", "2026-11-25", "2026-12-23", "2027-01-28", "2027-02-26", "2027-03-26", "2027-04-29"]
GDP_VALS = {"2026-10-29": [3.4, 1.5, "Q3 2026"], "2026-11-25": [4.3, 1.5, "Q3 2026"],
            "2026-12-23": [4.3, 1.5, "Q3 2026"]}


@pytest.fixture()
def held(monkeypatch):
    for m in (mf, fred):
        monkeypatch.setattr(m, "_store", PersistentStore(None, max_age=m.KEEP_S))
    monkeypatch.setattr(fred, "_vstore", PersistentStore(None, max_age=fred.KEEP_S))
    monkeypatch.setattr(mf, "ensure", lambda force=False: None)
    # No worker: one left running writes into the machine's real cache once the
    # patches above are undone (it did, 2026-12-27).
    monkeypatch.setattr(fred, "_schedule", lambda keys: None)
    import time
    now = time.time()
    for y in (2026, 2027):
        fred._store.put(f"53:{y}", {"dates": [d for d in GDP_DATES if d[:4] == str(y)], "ts": now, "tried": now})
    fred._vstore.put(f"v:{GDP}:2026", {"vals": GDP_VALS, "ts": now, "tried": now})
    mf._store.put("gdpnow", {"hist": {GDP: {
        "Q3 2026": [["2026-10-27", 3.4119], ["2026-10-28", 3.2721]],
        "Q4 2026": [["2026-10-29", 3.2217], ["2026-12-17", 1.4654], ["2026-12-23", 0.7758]]}},
        "miss": {GDP: 0.44}, "ts": now, "tried": now, "error": None})


def test_which_period_a_release_prints():
    t = lambda d: mf.target(d, GDP_DATES, GDP_VALS, True)  # noqa: E731
    assert t("2026-10-29") == ("Q3 2026", None)
    assert t("2026-11-25") == ("Q3 2026", "revision")
    assert t("2027-01-28") == ("Q4 2026", None)
    assert t("2027-02-26") == ("Q4 2026", "revision")
    assert t("2027-03-26") == ("Q4 2026", "revision")
    assert t("2027-04-29") == ("Q1 2027", None)
    # Nothing printed is held yet: advance or revision cannot be told.
    assert mf.target("2027-01-28", GDP_DATES, {}, True) == (None, None)
    cpi = {"2026-12-10": [3.68, None, "Nov 2026"]}
    assert mf.target("2027-01-13", ["2026-12-10", "2027-01-13"], cpi, False) == ("Dec 2026", None)
    assert mf.last_completed("2027-01-13", False) == "Dec 2026"


def test_coming_gdp_carries_gdpnow_and_the_revisions_do_not(held):
    rows, note = fred.forecast(53, "2027-01-28")
    r = rows[0]
    assert (r["text"], r["period"], r["as_of"], r["prev_text"]) == ("0.78%", "Q4 2026", "2026-12-23", "4.30%")
    assert r["source"] == "Atlanta Fed GDPNow" and r["miss_text"] == "0.44 pp" and r["surprise"] is None
    assert fred.forecast(53, "2027-02-26") == ([], "revision")
    assert fred.forecast(53, "2027-04-29") == ([], "not_started")
    assert fred.forecast(50, "2027-01-08") == (None, None)      # payrolls: nobody we read estimates it


def test_a_printed_release_keeps_the_estimate_made_before_it(held):
    rows, _ = fred.forecast(53, "2026-10-29")
    # Not the 2026-10-29 estimate, which is already about the next quarter.
    assert (rows[0]["text"], rows[0]["as_of"], rows[0]["surprise_text"]) == ("3.27%", "2026-10-28", "+0.13 pp")


def test_board_gives_the_next_and_the_last(held):
    b = fred.forecast_board(date(2026, 12, 27))[GDP]
    assert (b["next"]["date"], b["next"]["text"]) == ("2027-01-28", "0.78%")
    assert (b["last"]["date"], b["last"]["surprise_text"]) == ("2026-10-29", "+0.13 pp")


def _pt(day, v):
    return {"value": str(v), "tooltext": f"x{{br}}{day}{{br}}{v}{{br}}"}


def test_cleveland_file_dates_run_past_new_year():
    chart = {"chart": {"subcaption": "2026-12"}, "dataset": [
        {"seriesname": "CPI Inflation", "data": [_pt("12/24", 3.4), {"value": ""}, _pt("01/12", 3.5)]},
        {"seriesname": "Actual CPI Inflation", "data": [{}, _pt("01/13", 3.6)]}]}
    out = mf.parse_cleveland([chart] * 8)
    assert out["hist"]["CPIAUCNS"]["Dec 2026"] == [["2026-12-24", 3.4], ["2027-01-12", 3.5]]
    assert out["miss"]["CPIAUCNS"] == pytest.approx(0.1)
    assert out["miss"]["PCEPI"] is None
    with pytest.raises(RuntimeError):
        mf.parse_cleveland([])


def test_a_failed_pull_keeps_the_last_answer(held, monkeypatch):
    def boom():
        raise RuntimeError("down")
    monkeypatch.setitem(mf._PULLS, "gdpnow", boom)
    mf._run("gdpnow")
    assert mf.status() == {"gdpnow": "RuntimeError", "cleveland": "pending"}
    assert fred.forecast(53, "2027-01-28")[0][0]["text"] == "0.78%"


def test_every_estimated_series_is_the_one_cal_prints():
    printed = {h.series for hs in fred.HEADLINES.values() for h in hs}
    assert set(mf.SOURCES) <= printed
    from routers.macro import _INDICATOR_CFG
    assert set(mf.SOURCES) <= {c["fred_id"] for c in _INDICATOR_CFG.values()}
