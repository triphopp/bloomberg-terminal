"""fomc_decisions: the decision and the dot plot an FOMC day published, for CAL."""
from datetime import date

import pytest

import fomc_decisions as f
from persist_cache import PersistentStore

# Wording as the Fed writes it (2026-10-28 / 2025-12-10): a non-breaking hyphen
# in "3‑3/4", an en dash in "10 – 2", "Voting against the monetary policy action".
HOLD = """<p>The Federal Open Market Committee approved the following statement for release
by a 10 – 2 vote:</p><p>The Committee decided to maintain the target range for the federal
funds rate at 3-3/4 to 4 percent, in support of the dual mandate.</p>
<p>Voting against the monetary policy action were Lisa D. Cook and Beth M. Hammack, who preferred
to raise the target range for the federal funds rate by 1/4 percentage point at this meeting.</p>
<p>For media inquiries, please email</p>"""

CUT_ROLL = """<p>the Committee decided to lower the target range for the federal funds rate by
1/4&nbsp;percentage point to 3-1/2 to 3‑3/4 percent.</p>
<p>Voting for the monetary policy action were Jerome H. Powell, Chair; John C. Williams, Vice Chair;
Michael S. Barr; Michelle W. Bowman; Susan M. Collins; Lisa D. Cook; Philip N. Jefferson;
Alberto G. Musalem; and Christopher J. Waller. Voting against this action were Stephen I. Miran,
who preferred to lower the target range for the federal funds rate by 1/2 percentage point at this
meeting; and Austan D. Goolsbee and Jeffrey R. Schmid, who preferred no change to the target range
for the federal funds rate at this meeting.</p><p>For media inquiries</p>"""

HIKE = """<p>approved the following statement for release by a 12-0 vote: The Committee decided to
raise the target range for the federal funds rate by 1/4 percentage point to 4 to 4-1/4 percent.</p>"""


def _sep(rows: list[tuple[str, list[str]]]) -> str:
    """A Figure 2 table shaped like the Fed's: a header row, then rate | counts."""
    head = "<tr><th>Midpoint</th><th>2026</th><th>2027</th><th>Longer run</th></tr>"
    body = "".join(
        f"<tr><th class='stub'>{rate}</th>" + "".join(f"<td>{c or '&nbsp;'}</td>" for c in cells) + "</tr>"
        for rate, cells in rows)
    return f"<h4>Figure 2. FOMC participants' assessments</h4><table>{head}{body}</table>"


DEC = _sep([("4.875", ["", "8", ""]), ("4.625", ["", "9", ""]), ("4.125", ["18", "", ""]),
            ("3.625", ["", "1", "3"]), ("3.500", ["", "", "3"]), ("3.375", ["", "", "3"]),
            ("3.250", ["", "", "2"]), ("3.125", ["", "", "1"]), ("3.000", ["", "", "3"]),
            ("3.875", ["", "", "2"]), ("4.000", ["", "", "1"])])
SEPT = _sep([("4.125", ["12", "12", ""]), ("3.875", ["6", "6", "18"])])


def test_statement_hold_with_dissents():
    s = f.parse_statement(HOLD)
    assert (s["lo"], s["hi"], s["move"]) == (3.75, 4.0, 0.0)
    assert (s["for"], s["against"]) == (10, 2)
    assert s["dissent"] == ["Lisa D. Cook", "Beth M. Hammack"]


def test_statement_cut_counted_from_the_roll_call():
    s = f.parse_statement(CUT_ROLL)
    assert (s["lo"], s["hi"], s["move"]) == (3.5, 3.75, -0.25)
    assert (s["for"], s["against"]) == (9, 3)
    assert s["dissent"] == ["Stephen I. Miran", "Austan D. Goolsbee", "Jeffrey R. Schmid"]


def test_statement_not_understood_is_none():
    assert f.parse_statement("<p>The Committee will meet again.</p>") is None


def test_fractions():
    assert [f._num(x) for x in ("4", "1/4", "4-1/4", "3-3/4", "0")] == [4.0, 0.25, 4.25, 3.75, 0.0]


def test_dots_and_the_fed_median_rule():
    d = f.parse_dots(DEC)
    assert d["columns"] == ["2026", "2027", "Longer run"]
    assert f.stats(d["dots"]["2026"]) == {"n": 18, "median": 4.125, "low": 4.125, "high": 4.125}
    assert f.stats(d["dots"]["2027"])["median"] == 4.625
    # 18 dots: the mean of the 9th and 10th (3.375 and 3.5).
    assert f.stats(d["dots"]["Longer run"])["median"] == 3.4375
    assert f.parse_dots("<p>no figure</p>") is None


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(f, "_store", PersistentStore(None, max_age=f.KEEP_S))
    monkeypatch.setattr(f, "_inflight", set())
    monkeypatch.setattr(f, "_queue", type(f._queue)())
    monkeypatch.setattr(f, "_active", 0)
    pages = {
        f.STATEMENT_URL.format(d="20261209"): HIKE,
        f.SEP_URL.format(d="20261209"): DEC,
        f.STATEMENT_URL.format(d="20260916"): HIKE.replace("4 to 4-1/4", "3-3/4 to 4"),
        f.SEP_URL.format(d="20260916"): SEPT,
    }
    calls: list[str] = []

    def get(url):
        calls.append(url)
        if url not in pages:
            import requests
            resp = requests.Response()
            resp.status_code = 404
            raise requests.HTTPError("404", response=resp)
        return pages[url]

    monkeypatch.setattr(f, "_get", get)
    return calls


def _drain():
    import time
    t = time.time()
    while not f.idle():
        assert time.time() - t < 5
        time.sleep(0.005)


def test_sep_day_reads_decision_dots_and_the_sep_before(fake):
    pending = f.ensure(["2026-12-09"], today=date(2026, 12, 10))
    assert set(pending) <= {"2026-12-09", "2026-09-16"}
    _drain()
    rows = {a["series"]: a for a in f.actual("2026-12-09")}
    r = rows["FOMC:RANGE"]
    assert (r["text"], r["prev_text"], r["period"]) == ("4.00–4.25%", "3.75–4.00%", "raised 25 bp · vote 12–0")
    y27 = rows["SEP:2027"]
    assert y27["text"] == "4.625%"
    assert y27["prev_text"] == "4.125% (2026-09-16)"       # the September SEP's median
    assert "17 above, 0 at, 1 below" in y27["period"]       # vs the 4.125 midpoint just set
    assert y27["dots"] == [[4.875, 8], [4.625, 9], [3.625, 1]]
    assert rows["SEP:Longer run"]["text"] == "3.4375%"


def test_a_meeting_read_in_full_is_never_asked_again(fake):
    f.ensure(["2026-12-09"], today=date(2026, 12, 10))
    _drain()
    fake.clear()
    f.ensure(["2026-12-09"], today=date(2026, 12, 10))
    _drain()
    assert fake == []


def test_future_meeting_is_not_asked_and_a_missing_page_is_negative_cached(fake):
    assert f.ensure(["2027-01-27"], today=date(2026, 12, 10)) == []
    assert fake == []
    f.ensure(["2026-10-28"], today=date(2026, 12, 10))   # no page in the fake: 404
    _drain()
    assert f.actual("2026-10-28") == []
    assert f._store.get("2026-10-28")["error"]
    fake.clear()
    f.ensure(["2026-10-28"], today=date(2026, 12, 10))
    _drain()
    assert fake == []                                    # not before RETRY_S
