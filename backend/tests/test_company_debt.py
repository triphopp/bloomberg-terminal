"""company_debt.py — notes from XBRL, OpenFIGI tickers, prospectus covers, and how they are put together."""
from datetime import date

import pytest

import company_debt as cd

TODAY = date(2026, 12, 11)

INSTANCE = """<?xml version="1.0" encoding="utf-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
  xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:dei="http://xbrl.sec.gov/dei/2025" xmlns:co="http://co.example/2025">
  <dei:DocumentPeriodEndDate contextRef="d">2025-12-27</dei:DocumentPeriodEndDate>
  <xbrli:context id="d"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-27</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="a27"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
    <xbrldi:explicitMember dimension="us-gaap:DebtInstrumentAxis">co:FixedRateSeniorNotes375DueMarch2027Member</xbrldi:explicitMember>
    </xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2025-12-27</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="a27prev"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
    <xbrldi:explicitMember dimension="us-gaap:DebtInstrumentAxis">co:FixedRateSeniorNotes375DueMarch2027Member</xbrldi:explicitMember>
    </xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2024-12-28</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="d16"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
    <xbrldi:explicitMember dimension="us-gaap:DebtInstrumentAxis">co:DebtInstrumentSixteenMember</xbrldi:explicitMember>
    </xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2025-12-27</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="repaid"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
    <xbrldi:explicitMember dimension="us-gaap:DebtInstrumentAxis">co:Notes340DueMarch2025Member</xbrldi:explicitMember>
    </xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2025-12-27</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="dated"><xbrli:entity><xbrli:identifier scheme="x">1</xbrli:identifier><xbrli:segment>
    <xbrldi:explicitMember dimension="us-gaap:DebtInstrumentAxis">co:TermNoteMember</xbrldi:explicitMember>
    </xbrli:segment></xbrli:entity><xbrli:period><xbrli:instant>2025-12-27</xbrli:instant></xbrli:period></xbrli:context>
  <us-gaap:DebtInstrumentInterestRateStatedPercentage contextRef="a27" unitRef="pure">0.0375</us-gaap:DebtInstrumentInterestRateStatedPercentage>
  <us-gaap:DebtInstrumentCarryingAmount contextRef="a27" unitRef="usd">1000000000</us-gaap:DebtInstrumentCarryingAmount>
  <us-gaap:DebtInstrumentCarryingAmount contextRef="a27prev" unitRef="usd">999000000</us-gaap:DebtInstrumentCarryingAmount>
  <us-gaap:DebtInstrumentInterestRateStatedPercentage contextRef="d16" unitRef="pure">0.0370</us-gaap:DebtInstrumentInterestRateStatedPercentage>
  <us-gaap:DebtInstrumentCarryingAmount contextRef="d16" unitRef="usd">2250000000</us-gaap:DebtInstrumentCarryingAmount>
  <us-gaap:DebtInstrumentInterestRateStatedPercentage contextRef="repaid" unitRef="pure">0.0340</us-gaap:DebtInstrumentInterestRateStatedPercentage>
  <us-gaap:DebtInstrumentCarryingAmount contextRef="repaid" unitRef="usd">0</us-gaap:DebtInstrumentCarryingAmount>
  <us-gaap:DebtInstrumentInterestRateStatedPercentage contextRef="dated" unitRef="pure">0.05</us-gaap:DebtInstrumentInterestRateStatedPercentage>
  <us-gaap:DebtInstrumentMaturityDate contextRef="dated">2030-06-15</us-gaap:DebtInstrumentMaturityDate>
  <us-gaap:LongTermDebt contextRef="dated" unitRef="usd">300000000</us-gaap:LongTermDebt>
</xbrli:xbrl>"""

LABELS = """<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
 <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">
  <link:loc xlink:type="locator" xlink:href="co-20251227.xsd#co_DebtInstrumentSixteenMember" xlink:label="loc_16"/>
  <link:label xlink:type="resource" xlink:label="lab_16" xlink:role="http://www.xbrl.org/2003/role/label">3.70% notes due July 2025</link:label>
  <link:label xlink:type="resource" xlink:label="lab_16" xlink:role="http://www.xbrl.org/2003/role/terseLabel">3.70% notes</link:label>
  <link:labelArc xlink:type="arc" xlink:from="loc_16" xlink:to="lab_16"/>
 </link:labelLink>
</link:linkbase>"""


def test_notes_from_an_instance():
    out = cd.parse_instance(INSTANCE, cd.parse_labels(LABELS))
    assert out["balanceDate"] == "2025-12-27"
    assert out["repaidInPeriod"] == 1  # amount 0 at the balance date
    by = {n["member"]: n for n in out["notes"]}
    assert set(by) == {"FixedRateSeniorNotes375DueMarch2027Member", "DebtInstrumentSixteenMember", "TermNoteMember"}
    n = by["FixedRateSeniorNotes375DueMarch2027Member"]
    assert (n["coupon"], n["amount"], n["maturityYear"], n["maturityMonth"]) == (3.75, 1e9, 2027, 3)
    assert n["amountTag"] == "DebtInstrumentCarryingAmount"  # the balance date's, not the year before
    s = by["DebtInstrumentSixteenMember"]
    assert s["label"] == "3.70% notes due July 2025" and (s["maturityYear"], s["maturityMonth"]) == (2025, 7)
    t = by["TermNoteMember"]
    assert t["maturityDate"] == "2030-06-15" and t["amount"] == 3e8 and t["amountTag"] == "LongTermDebt"


@pytest.mark.parametrize("text,expected", [
    ("FixedRateSeniorNotes375DueMarch2027Member", (2027, 3)),
    ("A2017SeniornotesdueDecember2047at3.73Member", (2047, 12)),
    ("4.875% notes due February 10, 2028", (2028, 2)),
    ("Oregon and Arizona Bonds Due 2035 To 2040", (2035, None)),
    ("DebtInstrumentThirtyTwoMember", (None, None)),
])
def test_maturity_from_a_name_or_label(text, expected):
    assert cd.maturity_from_text(text) == expected


def test_figi_tickers_and_issuer_filter():
    assert cd.parse_figi_ticker("INTC 4.875 02/10/28 144A") == {"root": "INTC", "coupon": 4.875, "maturity": "2028-02-10"}
    assert cd.parse_figi_ticker("INTC F 05/11/22") is None  # floater: no coupon to match on
    rows = [
        {"ticker": "INTC 4.875 02/10/28", "name": "INTEL CORP", "figi": "A"},
        {"ticker": "INTC 4.875 02/10/28 144A", "name": "INTEL CORP", "figi": "B"},  # same bond
        {"ticker": "INTEL 9.5 10/15/30", "name": "INTELSAT JACKSON HLDG", "figi": "C"},  # another issuer
        {"ticker": "INTC 3.4 03/25/25", "name": "INTEL CORP", "figi": "D"},  # matured
    ]
    out = cd.figi_bonds(rows, "INTC", "Intel Corporation", TODAY)
    assert [(b["coupon"], b["maturity"], b["figis"]) for b in out["bonds"]] == [(4.875, "2028-02-10", ["A", "B"])]
    assert out["matured"] == 1 and out["maturedBonds"][0]["coupon"] == 3.4


def test_tranches_from_a_cover_then_the_fee_exhibit():
    cover = ("$1,000,000,000 4.650% Senior Notes due 2031 $2,250,000,000 5.300% Senior Notes due 2036 "
             "$500,000,000 6.200% Senior Notes due May 15, 2066")
    t = cd.parse_tranches(cover)
    assert [(x["coupon"], x["maturityYear"], x["amount"], x["amountKind"]) for x in t] == [
        (4.65, 2031, 1e9, "principal"), (5.3, 2036, 2.25e9, "principal"), (6.2, 2066, 5e8, "principal")]
    assert t[2]["maturityMonth"] == 5
    fee = "Debt 4.650% Senior Notes due 2031 457(r) $ 997,800,000 0.0001531"
    assert cd.parse_tranches("no notes on this cover", fee)[0] == {
        "coupon": 4.65, "maturityYear": 2031, "maturityMonth": None, "amount": 997800000.0,
        "amountKind": "offering price"}
    # Fee table with the registered principal after the rule, priced columns after it (NVDA 2026-06-17).
    nv = ("1 Debt 4.250% Senior Notes due 2028 457(r) 3,500,000,000 $ 0.99957 $ 3,498,495,000.00 0.0001381 "
          "2 Debt 4.950% Senior Notes due 2036 457(r) 2,000,000,000 $ 0.99812 $ 1,996,240,000.00")
    assert [(x["coupon"], x["maturityYear"], x["amount"], x["amountKind"]) for x in cd.parse_tranches(nv, nv)] == [
        (4.25, 2028, 3.5e9, "principal"), (4.95, 2036, 2e9, "principal")]
    ap = ("Debt Floating Rate Notes due 2028 Rule 457(r) $ 500,000,000 100.000 % $ 500,000,000 0.0000870 "
          "Debt 4.650% Notes due 2028 Rule 457(r) $ 1,000,000,000 99.951 % $ 999,510,000 0.0000870")
    assert [(x["coupon"], x["amount"], x["amountKind"]) for x in cd.parse_tranches(ap, ap)] == [
        (4.65, 1e9, "principal")]  # the floater has no coupon to match on


def _note(coupon, year, month, amount, member="m"):
    return {"member": member, "label": member, "coupon": coupon, "amount": amount, "amountTag": "x",
            "maturityYear": year, "maturityMonth": month, "maturityDate": None}


def _figi(coupon, maturity, figi="F"):
    return {"coupon": coupon, "maturity": maturity, "figis": [figi], "ticker": f"X {coupon} {maturity}"}


def test_reconcile_matches_counts_and_drops():
    notes = [
        _note(3.75, 2027, 3, 1e9, "a"),
        _note(3.25, 2049, 12, 2e9, "label-says-december"),  # FIGI: 15 Nov 2049
        _note(4.88, 2026, 2, 1.5e9, "matured-this-year"),
        _note(2.6, None, None, 1e9, "no-maturity-in-name"),  # FIGI knows it only as matured
        _note(4.0, 2049, 6, 4.4e8, "municipal"),  # issued in another entity's name
    ]
    issues = [{"form": "424B5", "filed": "2026-04-29", "url": "u",
               "tranches": [{"coupon": 5.3, "maturityYear": 2036, "maturityMonth": None,
                             "amount": 2.25e9, "amountKind": "principal"}]}]
    figi = [_figi(3.75, "2027-03-25"), _figi(3.25, "2049-11-15"), _figi(5.3, "2036-05-15"),
            _figi(2.95, "2035-12-15", "redeemed?")]
    out = cd.reconcile(notes, issues, figi, TODAY, figi_matured=[_figi(2.6, "2026-05-19")])
    by = {(r["coupon"], r["maturityYear"]): r for r in out["rows"]}
    assert by[(3.75, 2027)]["status"] == "in_filing" and by[(3.75, 2027)]["maturityDate"] == "2027-03-25"
    assert by[(3.25, 2049)]["status"] == "in_filing" and by[(3.25, 2049)]["maturityMonth"] == 11
    assert by[(5.3, 2036)]["status"] == "new_issue" and by[(5.3, 2036)]["sources"] == ["new_issue", "figi"]
    assert by[(2.95, 2035)]["status"] == "figi_only" and by[(2.95, 2035)]["amount"] is None
    assert by[(4.0, 2049)]["status"] == "filing_only"
    assert (4.88, 2026) not in by and (2.6, None) not in by
    assert out["maturedSinceReport"] == 2
    # FIGI-only rows are never counted; everything else with an amount is.
    assert out["countedTotal"] == pytest.approx(1e9 + 2e9 + 2.25e9 + 4.4e8)
    assert {l["year"]: l["amount"] for l in out["ladder"]} == {2027: 1e9, 2036: 2.25e9, 2049: 2.44e9}
    assert out["counts"] == {"in_filing": 2, "filing_only": 1, "new_issue": 1, "figi_only": 1}


def test_a_deal_named_in_the_report_without_an_amount_is_filled_not_doubled():
    notes = [_note(4.65, 2031, None, None, "subsequent-event")]
    issues = [{"form": "424B5", "filed": "2026-01-10", "url": "u",
               "tranches": [{"coupon": 4.65, "maturityYear": 2031, "maturityMonth": None,
                             "amount": 1e9, "amountKind": "principal"}]}]
    out = cd.reconcile(notes, issues, [], TODAY)
    assert len(out["rows"]) == 1 and out["rows"][0]["amount"] == 1e9 and out["rows"][0]["status"] == "new_issue"


def test_without_figi_nothing_is_called_filing_only():
    out = cd.reconcile([_note(3.75, 2027, 3, 1e9)], [], [], TODAY)
    assert out["rows"][0]["status"] == "in_filing" and out["counts"]["filing_only"] == 0
