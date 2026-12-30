"""
Earnings briefs (backend/earnings_briefs.py): nothing is shown that the company's release
does not say, and a calendar event gets the brief of its own report. No SEC, no model.
"""
from __future__ import annotations

import json
from datetime import date

import pytest

import api_schemas
import earnings_briefs as eb

LINES = [
    "Results for the first quarter of fiscal 2027",
    "• Revenue of $63.61 billion versus $54.23 billion for the prior quarter",
    "(in millions, except per share amounts)",
    "Revenue $ 63,613 $ 54,229 $ 13,643",
    "Operating expenses 2,155 2,568 1,334",
    "Percent of revenue 87.0 % 87.0 % 56.8 %",
    "filler", "filler", "filler", "filler",
    "Business Outlook for the second quarter of 2027",
    "Revenue $68.0 billion ± $1.5 billion",
    "Gross margin Approximately 87%",
    "Operating expenses Approximately $2.64 billion Approximately $2.39 billion",
]
WHOLE = " ".join(LINES).lower()


def bad(text, *ids):
    return eb.problem(text, list(ids), LINES, WHOLE)


# ── the check in code ────────────────────────────────────────────────────────

def test_a_figure_must_stand_in_the_lines_it_names():
    assert bad("รายได้ $63.61B", 1) is None
    assert "63.7" in bad("รายได้ $63.7B", 1)
    assert "68" in bad("รายได้ $68.0B", 1)               # true, but not said there
    assert bad("รายได้ $68.0B ± $1.5B", 11) is None


def test_a_table_in_millions_may_be_told_in_billions_but_not_misrounded():
    assert bad("ค่าใช้จ่าย $2.16B", 4) is None            # 2,155
    assert bad("ค่าใช้จ่าย $2,155M", 4) is None
    assert bad("ค่าใช้จ่าย $2.18B", 4)
    assert bad("ค่าใช้จ่าย $21.6B", 4)


def test_quarters_and_years_are_not_figures():
    assert bad("ไตรมาส 2 ปี 2027 (FQ2 FY27) คาดรายได้ $68.0B", 11) is None


def test_a_figure_in_words_is_a_figure():
    lines = ["the 13th consecutive quarter, the highest in five years, with a billion users"]
    ok = lambda t: eb.problem(t, [0], lines, lines[0])  # noqa: E731
    assert ok("เป็นไตรมาสที่ 13 ติดต่อกัน สูงสุดในรอบ 5 ปี ผู้ใช้ 1 พันล้านคน") is None
    assert ok("สูงสุดในรอบ 6 ปี") and ok("เป็นไตรมาสที่ 14 ติดต่อกัน")


@pytest.mark.parametrize("text, ids", [
    ("รายได้ $63.61B", ()),                              # no source
    ("รายได้ $63.61B", (99,)),                           # a line that is not there
    ("รายได้จาก材料 $63.61B", (1,)),                      # Chinese slipped in
    ("ลูกค้าหลักคือ Hynix", (1,)),                        # a name the release does not have
    ("ควรซื้อ เพราะรายได้ $63.61B", (1,)),                 # advice
    ("  ", (1,)),
])
def test_what_is_refused(text, ids):
    assert bad(text, *ids)


def answer(**over):
    return {
        "period": "FQ1 FY27", "next_period": "FQ2 FY27",
        "overview": [{"th": "รายได้อยู่ที่ $63.61B", "ids": [1]}],
        "results": [{"key": "revenue", "basis": "", "name": "รายได้", "value": "$63.61B", "prev": "$54.23B",
                     "year_ago": "$13.64B", "ids": [1, 3]},
                    {"key": "gross_margin", "basis": "non-GAAP", "name": "อัตรากำไรขั้นต้น", "value": "87.0%",
                     "prev": "87.0%", "year_ago": "56.8%", "ids": [5]}],
        "guidance": [{"key": "revenue", "basis": "", "scope": "quarter", "period": "FQ2 FY27", "name": "รายได้",
                      "value": "$68.0B ± $1.5B", "ids": [11]},
                     {"key": "opex", "basis": "GAAP", "scope": "quarter", "period": "FQ2 FY27",
                      "name": "ค่าใช้จ่าย", "value": "$2.64B", "ids": [13]},
                     {"key": "opex", "basis": "non-GAAP", "scope": "quarter", "period": "FQ2 FY27",
                      "name": "ค่าใช้จ่าย", "value": "$2.39B", "ids": [13]}],
        "outlook": [], "watch": [{"th": "ดูรายได้ว่าอยู่ในกรอบ $68.0B ± $1.5B หรือไม่", "ids": [11]}], **over}


def test_a_wrong_comparison_goes_and_the_figure_stays():
    raw = answer()
    raw["results"][0]["prev"] = "$99.99B"
    got, dropped = eb.sift(raw, LINES)
    assert got["results"][0]["value"] == "$63.61B" and got["results"][0]["prev"] == ""
    assert len(dropped) == 1


def test_an_answer_of_the_wrong_shape_does_not_break():
    got, _ = eb.sift({"overview": "text", "results": [None, {"name": 3}], "guidance": {}}, LINES)
    assert all(got[p] == [] for p in eb.LIMITS)


# ── the two calls ────────────────────────────────────────────────────────────

RELEASE = {"filed": "2026-12-17", "form": "8-K", "url": "https://sec/x.htm", "index_url": "https://sec/i", "lines": LINES}


class Model:
    """Answers in turn; the second reader refuses the claims whose text holds `wrong`."""

    def __init__(self, *answers, wrong=()):
        self.answers, self.wrong, self.asked = list(answers), wrong, []

    def __call__(self, prompt):
        self.asked.append(prompt)
        if "CLAIMS" not in prompt:
            return json.dumps(self.answers.pop(0) if len(self.answers) > 1 else self.answers[0])
        claims = prompt.split("CLAIMS\n")[1].splitlines()
        return json.dumps({"wrong": [{"n": int(c.split(" ")[0]), "why": "no"} for c in claims
                                     if any(w in c for w in self.wrong)]})


def test_a_clean_answer_is_asked_for_once_and_checked_once():
    m = Model(answer())
    b = eb.write("MU", RELEASE, m)
    assert len(m.asked) == 2 and b["dropped"] == []
    assert b["lines"]["11"].startswith("Revenue $68.0 billion")


def test_what_the_second_reading_refuses_is_never_shown():
    m = Model(answer(), wrong=("ดูรายได้",))
    b = eb.write("MU", RELEASE, m)
    assert len(m.asked) == 4 and "refused" in m.asked[2]          # one more try, with the reason
    assert b["watch"] == [] and b["overview"]


def test_without_the_second_reading_nothing_is_written():
    def m(prompt):
        return json.dumps(answer()) if "CLAIMS" not in prompt else "{}"
    with pytest.raises(KeyError):
        eb.write("MU", RELEASE, m)


def test_nothing_that_stands_is_an_error_not_an_empty_brief():
    with pytest.raises(ValueError):
        eb.write("MU", RELEASE, Model(answer(overview=[], results=[])))


# ── two releases side by side ────────────────────────────────────────────────

def brief(filed="2026-12-17", **over):
    return {**eb.write("MU", {**RELEASE, "filed": filed}, Model(answer())), **over}


def test_a_result_stands_beside_the_guidance_given_a_quarter_earlier():
    before = brief("2026-09-30")
    before["guidance"] = [{**before["guidance"][0], "value": "$61.5B ± $1.5B"},
                          {**before["guidance"][0], "scope": "year", "value": "$250B"}]
    j = eb.joined(brief(), before)
    assert j["results"][0]["guided"] == "$61.5B ± $1.5B"
    assert j["results"][1]["guided"] == ""
    assert j["guidance"][0]["now"] == "$63.61B"
    api_schemas.EarningsBrief.model_validate(j)


def test_gaap_and_non_gaap_of_one_figure_are_one_row():
    opex = [g for g in eb.joined(brief(), None)["guidance"] if g["key"] == "opex"]
    assert [(g["basis"], g["value"], g["also"]) for g in opex] == [("non-GAAP", "$2.39B", "GAAP $2.64B")]


def test_about_is_said_with_a_sign():
    assert [eb._tight(v) for v in ("ประมาณ 87%", "ประมาณ $2.39B", "$68.0B ± $1.5B")] == ["~87%", "~$2.39B", "$68.0B ± $1.5B"]


def test_two_currencies_are_not_compared():
    b = brief()
    b["results"][0]["value"] = "NT$1,494.24B"
    assert eb.joined(b, None)["guidance"][0]["now"] == ""


# ── on the calendar ──────────────────────────────────────────────────────────

def ev(day, kind="EARNINGS", symbol="MU", tag=None):
    return {"id": f"{kind}:{symbol}:{day}", "date": day, "kind": kind, "symbol": symbol, "tag": tag}


TODAY = date(2026, 12, 29)


def test_a_reported_day_gets_its_brief_once_and_the_next_one_the_guidance():
    eb._save(brief())
    co, own, nxt = ev("2026-12-17"), ev("2026-12-17", "QDATE", tag="EARNINGS"), ev("2027-03-18")
    far, other = ev("2027-06-24"), ev("2026-12-17", "QDATE", tag="FILING")
    eb.attach([co, own, nxt, far, other], TODAY, fetch=False)
    assert own["brief"]["period"] == "FQ1 FY27" and "brief" not in co       # said once, on the user's own row
    assert [r["value"] for r in nxt["guided"]["rows"]] == ["$68.0B ± $1.5B", "$2.39B"]
    api_schemas.CompanyGuided.model_validate(nxt["guided"])
    assert "guided" not in far                  # nobody guided to the quarter after
    assert "brief" not in other and "brief_state" not in other


def test_a_brief_belongs_to_its_own_report_only():
    eb._save(brief())
    earlier = ev("2026-09-30")
    eb.attach([earlier], TODAY, fetch=False)
    assert "brief" not in earlier


def test_no_pull_when_off_and_none_for_what_sec_does_not_hold(monkeypatch):
    monkeypatch.setattr(eb, "_want", lambda *a: pytest.fail("asked"))
    us, thai = ev("2026-12-17"), ev("2026-12-17", symbol="CPALL.BK")
    assert eb.attach([us, thai], TODAY)["pending"] == []
    assert us["brief_state"] == "off" and "brief_state" not in thai


def test_a_thai_share_is_never_taken_for_the_us_company_of_that_ticker(monkeypatch):
    asked = []
    monkeypatch.setattr(eb, "enabled", lambda: True)
    monkeypatch.setattr(eb, "_want", lambda s, fresh: asked.append(s) or "pending")
    thai = {**ev("2026-12-17", symbol="OR"), "id": "co:EARNINGS:OR.BK:2026-12-17"}
    own = {**ev("2026-12-17", "QDATE", "OR", "EARNINGS"), "id": "qdate:1"}
    us = {**ev("2026-12-17"), "id": "co:EARNINGS:MU:2026-12-17"}
    eb.attach([thai, own, us], TODAY, elsewhere={"OR"})
    assert asked == ["MU"] and "brief_state" not in thai and "brief_state" not in own


def test_the_release_before_is_fetched_when_a_restart_left_it_out(monkeypatch):
    asked = []
    monkeypatch.setattr(eb, "enabled", lambda: True)
    monkeypatch.setattr(eb, "_want", lambda s, fresh: asked.append(s) or "pending")
    eb._save(brief())
    e = ev("2026-12-17")
    assert eb.attach([e], TODAY)["pending"] == ["MU"] and e["brief"]
    eb._save(brief("2026-09-30"))
    eb.attach([ev("2026-12-17")], TODAY)
    assert asked == ["MU"]


def test_a_failure_is_not_asked_again_at_once(monkeypatch):
    calls = []

    def pull(symbol, today=None):
        calls.append(symbol)
        raise RuntimeError("DeepSeek HTTP 500")

    monkeypatch.setattr(eb, "enabled", lambda: True)
    monkeypatch.setattr(eb, "_pull", pull)
    monkeypatch.setattr(eb, "_checked", {})
    e = ev("2026-12-17")
    assert eb.attach([e], TODAY)["pending"] == ["MU"] and e["brief_state"] == "pending"
    while not eb.idle():
        pass
    e2 = ev("2026-12-17")
    assert eb.attach([e2], TODAY)["pending"] == [] and e2["brief_state"] == "failed"
    assert calls == ["MU"]


def test_agents_get_it_in_few_words():
    eb._save(brief())
    e, nxt = ev("2026-12-17"), ev("2027-03-18")
    eb.attach([e, nxt], TODAY, fetch=False)
    assert eb.short(e)["earnings_brief"]["guidance"][0] == "FQ2 FY27 รายได้ $68.0B ± $1.5B"
    assert eb.short(nxt)["company_guidance"]["said_on"] == "2026-12-17"
    assert eb.short(ev("2026-12-17")) == {}


# ── reading the release ──────────────────────────────────────────────────────

def test_a_table_row_is_one_line():
    raw = "<p>Outlook</p><table><tr><td><p>Revenue</p></td><td><div>$68.0</div></td><td><p>billion</p></td></tr>" \
          "<tr><td>Margin</td><td>87%</td></tr></table>"
    assert eb.lines_of(raw) == ["Outlook", "Revenue $68.0 billion", "Margin 87%"]


def _edgar(monkeypatch, rows, docs):
    monkeypatch.setattr(eb.edgar, "_cik_for", lambda s: "0000000001")
    monkeypatch.setattr(eb.edgar, "_recent_filings", lambda cik, limit=0: rows)
    monkeypatch.setattr(eb.edgar, "_release_candidates", lambda cik, folder, doc="": list(docs[folder]))
    monkeypatch.setattr(eb, "_get", lambda url: next(d[url] for d in docs.values() if url in d))


def _row(filed, folder, form="8-K", items="2.02,9.01"):
    return {"form": form, "filed": filed, "items": items, "folder": folder, "document": "c.htm", "index_url": "i"}


def test_only_the_results_are_read_not_every_filing(monkeypatch):
    release = "<p>Business Outlook guidance revenue gross margin</p>"
    _edgar(monkeypatch, [_row("2026-12-20", "a", items="5.02"), _row("2026-12-17", "b"), _row("2026-01-02", "old")],
           {"a": {"a.htm": release}, "b": {"whole.txt": release, "b.htm": release}, "old": {"o.htm": release}})
    got = eb.releases("MU", TODAY)
    assert [(r["filed"], r["url"]) for r in got] == [("2026-12-17", "b.htm")]


def test_a_foreign_filers_full_statements_are_not_its_release(monkeypatch):
    results = "<p>Business outlook and guidance: revenue, gross margin</p>"
    _edgar(monkeypatch, [_row("2026-11-13", "full", "6-K", ""), _row("2026-10-20", "vote", "6-K", ""),
                         _row("2026-10-15", "q", "6-K", "")],
           {"full": {"f.htm": results + "<p>Notes to consolidated financial statements</p>"},
            "vote": {"v.htm": "<p>Notice of meeting</p>"}, "q": {"q.htm": results}})
    assert [r["filed"] for r in eb.releases("TSM", TODAY)] == ["2026-10-15"]
