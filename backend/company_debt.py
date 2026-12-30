"""A US company's bonds, one row per note — stock page → DEBT (2026-12-11).

Yahoo carries the totals (total / current / long-term debt, cash, interest
expense) and nothing about what the debt is made of. Four free sources are put
together here, each for what it is good at:

  1. **The latest annual report's XBRL instance** (10-K / 20-F / 40-F, EDGAR): every note the company
     lists, with its stated coupon and carrying amount at the balance-sheet date.
     The company-facts API drops dimensional facts, so the per-note table is only
     in the filing's own instance. A note's maturity comes from
     `DebtInstrumentMaturityDate` when tagged, else from its name / label
     ("…DueMarch2027Member", "4.875% notes due February 2028").
  2. **424B2 / 424B5 prospectuses filed since that report**: notes issued after
     it, with the principal printed on the cover.
  3. **OpenFIGI** (`api.openfigi.com/v3/search`, no key: 5 searches a minute):
     every bond with an identifier under the issuer — coupon and maturity are in
     the ticker ("INTC 4.875 02/10/28"). It does NOT say which were redeemed
     early, has no amounts, and misses notes issued in another entity's name
     (municipal bonds issued for the company).
  4. **Yahoo**, quarterly: totals to check the sum against, interest expense.

Every row says where it was seen (`filing` · `new_issue` · `figi`) and a status:
  - `in_filing`   in the report (amount from the report), FIGI agrees or not;
  - `new_issue`   in a prospectus filed after the report;
  - `figi_only`   only FIGI lists it — matured early / redeemed / not yet seen:
                  never counted in a total;
  - `filing_only` in the report but not in FIGI (often a bond issued in another
                  entity's name).
A note whose maturity has passed since the report is dropped and counted.

Logged by upstream_health through `requests` (SEC, OpenFIGI). Read-only, no table.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date
from typing import Iterable

import requests

from cache import TTLCache

logger = logging.getLogger("company_debt")

_cache = TTLCache(ttl=6 * 3600, maxsize=64)
_figi_cache = TTLCache(ttl=24 * 3600, maxsize=128)
#: Failed FIGI searches are not retried for this long (negative cache).
_figi_fail = TTLCache(ttl=30 * 60, maxsize=128)
_figi_lock = threading.Lock()
_TIMEOUT = 30
FIGI_URL = "https://api.openfigi.com/v3/search"
#: Without a key OpenFIGI allows 5 searches a minute; 100 rows a page.
FIGI_MAX_PAGES = 5
#: Banks file hundreds of 424B2s (structured notes): only the newest are read.
MAX_PROSPECTUSES = 12

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
_MONTH_RE = "|".join(m.capitalize() for m in _MONTHS) + "|" + "|".join(_MONTHS)


# ── XBRL instance: notes ──────────────────────────────────────────────────────

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _camel_words(name: str) -> str:
    """'FixedRateSeniorNotes375DueMarch2027Member' → 'Fixed Rate Senior Notes 375 Due March 2027'."""
    name = re.sub(r"Member$", "", name.split(":")[-1].split("_")[-1])
    name = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|(?<=[0-9])(?=[A-Z])", " ", name)
    return name


def maturity_from_text(text: str) -> tuple[int | None, int | None]:
    """(year, month) of 'due …' in a note's name or label; (None, None) when not said."""
    words = _camel_words(text) if " " not in text else text
    m = re.search(rf"[Dd]ue\s*(?:in\s+)?(?:({_MONTH_RE})\s*(?:\d{{1,2}},?\s*)?)?((?:20|21)\d\d)", words)
    if not m:
        return None, None
    month = _MONTHS.get(m.group(1).lower()) if m.group(1) else None
    return int(m.group(2)), month


def parse_labels(label_xml: str) -> dict[str, str]:
    """Element id (e.g. 'intc_DebtInstrumentSixteenMember') → its standard label."""
    root = ET.fromstring(label_xml)
    xl = "{http://www.w3.org/1999/xlink}"
    loc: dict[str, str] = {}
    text: dict[str, str] = {}
    arcs: list[tuple[str, str]] = []
    for el in root.iter():
        name = _local(el.tag)
        if name == "loc":
            href = el.get(f"{xl}href", "")
            loc[el.get(f"{xl}label", "")] = href.split("#", 1)[-1]
        elif name == "label":
            role = el.get(f"{xl}role", "")
            if role.endswith("/label"):
                text[el.get(f"{xl}label", "")] = (el.text or "").strip()
        elif name == "labelArc":
            arcs.append((el.get(f"{xl}from", ""), el.get(f"{xl}to", "")))
    out: dict[str, str] = {}
    for frm, to in arcs:
        if frm in loc and to in text:
            out[loc[frm]] = text[to]
    return out


#: Amount tags, best first: the carrying amount is what the balance sheet adds up.
_AMOUNT_TAGS = ("DebtInstrumentCarryingAmount", "LongTermDebt", "DebtInstrumentPrincipalOutstanding",
                "DebtInstrumentFaceAmount")


def parse_instance(instance_xml: str, labels: dict[str, str] | None = None) -> dict:
    """Notes of one filing: member → coupon, amount at the balance date, maturity.

    The balance date is `dei:DocumentPeriodEndDate`, else the latest instant. A
    note whose only amount at that date is 0 was repaid during the period and is
    dropped (counted in `repaidInPeriod`)."""
    root = ET.fromstring(instance_xml)
    contexts: dict[str, dict] = {}
    period_end = None
    for el in root:
        name = _local(el.tag)
        if name == "context":
            members: dict[str, str] = {}
            instant = end = None
            for sub in el.iter():
                sn = _local(sub.tag)
                if sn == "explicitMember":
                    members[(sub.get("dimension") or "").split(":")[-1]] = (sub.text or "").strip()
                elif sn == "instant":
                    instant = (sub.text or "").strip()
                elif sn == "endDate":
                    end = (sub.text or "").strip()
            contexts[el.get("id", "")] = {"members": members, "instant": instant, "end": end}
        elif name == "DocumentPeriodEndDate":
            period_end = (el.text or "").strip()

    def note_of(ctx_id: str) -> str | None:
        c = contexts.get(ctx_id)
        if not c or not c["members"]:
            return None
        if "DebtInstrumentAxis" in c["members"]:
            return c["members"]["DebtInstrumentAxis"]
        return next(iter(c["members"].values())) if len(c["members"]) == 1 else None

    rates: dict[str, float] = {}
    maturity_dates: dict[str, str] = {}
    amounts: dict[str, dict[str, dict[str, float]]] = {}  # member → tag → instant → value
    instants: set[str] = set()
    for el in root:
        name = _local(el.tag)
        ctx = el.get("contextRef")
        if not ctx:
            continue
        c = contexts.get(ctx) or {}
        if c.get("instant"):
            instants.add(c["instant"])
        if name not in ("DebtInstrumentInterestRateStatedPercentage", "DebtInstrumentMaturityDate",
                        *_AMOUNT_TAGS):
            continue
        member = note_of(ctx)
        if not member:
            continue
        val = (el.text or "").strip()
        if not val:
            continue
        if name == "DebtInstrumentInterestRateStatedPercentage":
            try:
                rates.setdefault(member, float(val))
            except ValueError:
                pass
        elif name == "DebtInstrumentMaturityDate":
            maturity_dates.setdefault(member, val[:10])
        elif c.get("instant"):
            try:
                amounts.setdefault(member, {}).setdefault(name, {})[c["instant"]] = float(val)
            except ValueError:
                pass
    balance_date = period_end if period_end in instants else (max(instants) if instants else period_end)

    notes: list[dict] = []
    repaid = 0
    labels = labels or {}
    for member, rate in rates.items():
        amount = tag_used = None
        for tag in _AMOUNT_TAGS:
            v = amounts.get(member, {}).get(tag, {}).get(balance_date or "")
            if v is not None:
                amount, tag_used = v, tag
                break
        if amount == 0:
            repaid += 1
            continue
        label = labels.get(member.replace(":", "_")) or _camel_words(member)
        if member in maturity_dates:
            d = maturity_dates[member]
            year, month = int(d[:4]), int(d[5:7])
            mat_date = d
        else:
            year, month = maturity_from_text(labels.get(member.replace(":", "_"), ""))
            if year is None:
                year, month = maturity_from_text(member)
            mat_date = None
        notes.append({
            "member": member.split(":")[-1],
            "label": label,
            "coupon": round(rate * 100, 4),
            "amount": amount,
            "amountTag": tag_used,
            "maturityYear": year,
            "maturityMonth": month,
            "maturityDate": mat_date,
        })
    notes.sort(key=lambda n: (n["maturityYear"] or 9999, n["maturityMonth"] or 0, n["coupon"]))
    return {"balanceDate": balance_date, "notes": notes, "repaidInPeriod": repaid}


# ── OpenFIGI ──────────────────────────────────────────────────────────────────

_FIGI_TICKER = re.compile(r"^(\S+)\s+(\d+(?:\.\d+)?)\s+(\d\d)/(\d\d)/(\d\d)\b")


def parse_figi_ticker(ticker: str) -> dict | None:
    """'INTC 4.875 02/10/28 144A' → root, coupon, maturity. None for floaters / perpetuals."""
    m = _FIGI_TICKER.match(ticker or "")
    if not m:
        return None
    mm, dd, yy = int(m.group(3)), int(m.group(4)), int(m.group(5))
    year = 2000 + yy if yy < 70 else 1900 + yy
    try:
        mat = date(year, mm, dd)
    except ValueError:
        return None
    return {"root": m.group(1), "coupon": float(m.group(2)), "maturity": mat.isoformat()}


def _norm_name(name: str) -> str:
    s = re.sub(r"[^A-Z0-9 ]", " ", (name or "").upper())
    s = re.sub(r"\b(CORPORATION)\b", "CORP", s)
    s = re.sub(r"\b(INCORPORATED)\b", "INC", s)
    s = re.sub(r"\b(COMPANY)\b", "CO", s)
    s = re.sub(r"\b(LIMITED)\b", "LTD", s)
    s = re.sub(r"\b(THE)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def figi_bonds(rows: Iterable[dict], symbol: str, issuer: str, today: date) -> dict:
    """FIGI rows of this issuer → one entry per (coupon, maturity), outstanding only.

    A row belongs to the issuer when its bond ticker's root is the stock symbol or
    its name is the issuer's (normalised) — a name search also returns Intelsat for
    Intel. Duplicates (144A, Reg S, TRACE listings of one bond) collapse."""
    want_name = _norm_name(issuer)
    sym = re.split(r"[-./]", symbol.upper())[0]  # BRK-B's bonds trade as "BRK …"
    bonds: dict[tuple[float, str], dict] = {}
    matured = 0
    for r in rows:
        p = parse_figi_ticker(r.get("ticker") or "")
        if not p:
            continue
        if p["root"].upper() != sym and _norm_name(r.get("name") or "") != want_name:
            continue
        key = (p["coupon"], p["maturity"])
        if key in bonds:
            bonds[key]["figis"].append(r.get("figi"))
            continue
        if p["maturity"] < today.isoformat():
            matured += 1
            bonds[key] = {"coupon": p["coupon"], "maturity": p["maturity"], "matured": True,
                          "figis": [r.get("figi")]}
            continue
        bonds[key] = {"coupon": p["coupon"], "maturity": p["maturity"], "figis": [r.get("figi")],
                      "securityType": r.get("securityType"), "exchCode": r.get("exchCode"),
                      "ticker": r.get("ticker"), "matured": False}
    live = sorted((b for b in bonds.values() if not b["matured"]), key=lambda b: b["maturity"])
    gone = sorted((b for b in bonds.values() if b["matured"]), key=lambda b: b["maturity"])
    return {"bonds": live, "matured": len(gone), "maturedBonds": gone}


def _figi_search(query: str) -> dict:
    """All pages of one OpenFIGI corporate-bond search (≤ FIGI_MAX_PAGES)."""
    cached = _figi_cache.get(query)
    if cached is not None:
        return cached
    failed = _figi_fail.get(query)
    if failed is not None:
        return failed
    rows: list[dict] = []
    nxt = None
    complete = True
    error = None
    waited = False
    with _figi_lock:  # one search at a time: the limit is per caller
        for _ in range(FIGI_MAX_PAGES):
            body = {"query": query, "securityType2": "Corp", "marketSecDes": "Corp"}
            if nxt:
                body["start"] = nxt
            try:
                r = requests.post(FIGI_URL, json=body, timeout=_TIMEOUT)
            except requests.RequestException as exc:
                error = f"OpenFIGI unreachable: {type(exc).__name__}"
                break
            if r.status_code == 429:
                wait = int(r.headers.get("ratelimit-reset") or 99)
                if wait <= 20 and not waited:
                    waited = True
                    time.sleep(wait + 1)
                    continue
                error = "OpenFIGI rate limit (5 searches a minute without a key)"
                break
            if not r.ok:
                error = f"OpenFIGI {r.status_code}"
                break
            d = r.json()
            rows += d.get("data", [])
            nxt = d.get("next")
            if not nxt:
                break
        else:
            complete = False
    out = {"rows": rows, "complete": complete and error is None and not nxt, "error": error}
    if error:  # partial or empty: try again in a while, not tomorrow
        _figi_fail.set(query, out)
    else:
        _figi_cache.set(query, out)
    return out


# ── Prospectuses filed after the report ───────────────────────────────────────

_COVER = re.compile(
    r"\$\s?([\d,]{7,})(?:\.\d+)?\s+(?:aggregate principal amount of\s+(?:our\s+|the\s+)?)?"
    r"(\d+(?:\.\d+)?)%\s+(?:[A-Za-z-]+\s+){0,4}?Notes\s+due\s+(?:(" + _MONTH_RE + r")\s+\d{1,2},\s+)?((?:20|21)\d\d)")
#: Fee table row with the amount registered (principal) after the rule, known by the price per
#: unit that follows it: "4.250% Senior Notes due 2028 457(r) 3,500,000,000 $ 0.99957 …" (NVDA),
#: "4.650% Notes due 2028 Rule 457(r) $ 1,000,000,000 99.951 % …" (AAPL). INTC's
#: "457(r) $ 997,800,000 0.0001531" is followed by the fee rate: that figure is the offering price.
_FEE_PRINCIPAL = re.compile(
    r"(\d+(?:\.\d+)?)%\s+(?:[A-Za-z-]+\s+){0,4}?Notes\s+due\s+((?:20|21)\d\d)\s+"
    r"(?:Rule\s+)?457\s*\(\w\)(?:\s+and\s+457\s*\(\w\))?\s+(?:\$\s?)?(\d{1,3}(?:,\d{3}){2,})(?!\.\d)"
    r"(?=\s+(?:\$\s?\d{1,3}\.\d+|\d{1,3}\.\d+\s*%))")
#: Else the first large dollar figure after the title: the offering price (principal × price).
_FEE_ROW = re.compile(
    r"(\d+(?:\.\d+)?)%\s+(?:[A-Za-z-]+\s+){0,4}?Notes\s+due\s+((?:20|21)\d\d).{0,160}?\$\s?(\d{1,3}(?:,\d{3}){2,})")


def parse_tranches(cover_text: str, fee_text: str = "") -> list[dict]:
    """Notes offered in one prospectus: coupon, due year, principal.

    The cover's '$1,000,000,000 4.650% Senior Notes due 2031' is principal; the
    fee exhibit gives the offering price (principal × price), used only when the
    cover says nothing, and marked so."""
    seen: dict[tuple[float, int], dict] = {}
    for m in _COVER.finditer(cover_text[:60_000]):
        amount = float(m.group(1).replace(",", ""))
        key = (float(m.group(2)), int(m.group(4)))
        if key not in seen:
            seen[key] = {"coupon": key[0], "maturityYear": key[1],
                         "maturityMonth": _MONTHS.get(m.group(3).lower()) if m.group(3) else None,
                         "amount": amount, "amountKind": "principal"}
    if not seen and fee_text:
        for m in _FEE_PRINCIPAL.finditer(fee_text):
            key = (float(m.group(1)), int(m.group(2)))
            if key not in seen:
                seen[key] = {"coupon": key[0], "maturityYear": key[1], "maturityMonth": None,
                             "amount": float(m.group(3).replace(",", "")), "amountKind": "principal"}
    if not seen and fee_text:
        for m in _FEE_ROW.finditer(fee_text):
            key = (float(m.group(1)), int(m.group(2)))
            if key not in seen:
                seen[key] = {"coupon": key[0], "maturityYear": key[1], "maturityMonth": None,
                             "amount": float(m.group(3).replace(",", "")), "amountKind": "offering price"}
    return sorted(seen.values(), key=lambda t: (t["maturityYear"], t["coupon"]))


# ── Putting the sources together ──────────────────────────────────────────────

def _close(a: float, b: float) -> bool:
    # 3.734 in FIGI is 3.73% in the filing; 4.875 is 4.88%.
    return abs(a - b) <= 0.0101


def _matches(row: dict, coupon: float, maturity: str) -> bool:
    if not _close(row["coupon"], coupon):
        return False
    year, month = int(maturity[:4]), int(maturity[5:7])
    if row.get("maturityYear") is not None and row["maturityYear"] != year:
        return False
    if row.get("maturityMonth") is not None and row["maturityMonth"] != month:
        return False
    return True


def reconcile(notes: list[dict], new_issues: list[dict], figi: list[dict], today: date,
              figi_matured: list[dict] | None = None) -> dict:
    """One row per bond across the report, later prospectuses and FIGI."""
    rows: list[dict] = []
    matured_since = 0
    for n in notes:
        y, m = n.get("maturityYear"), n.get("maturityMonth")
        if n.get("maturityDate") and n["maturityDate"] < today.isoformat():
            matured_since += 1
            continue
        if y is not None and (y < today.year or (y == today.year and m is not None and m < today.month)):
            matured_since += 1
            continue
        rows.append({**n, "status": "in_filing", "sources": ["filing"], "figi": None})
    for issue in new_issues:
        for t in issue["tranches"]:
            # A deal priced after the balance date may already be named in the report
            # (subsequent events) with no amount at that date: fill it, do not add it twice.
            twin = next((r for r in rows if r["status"] == "in_filing" and not r["amount"]
                         and _close(r["coupon"], t["coupon"]) and r.get("maturityYear") == t["maturityYear"]), None)
            if twin:
                twin.update(amount=t["amount"], amountTag=t["amountKind"], status="new_issue",
                            filed=issue["filed"], url=issue["url"])
                twin["sources"].append("new_issue")
                continue
            rows.append({"member": None, "label": f"{t['coupon']:g}% notes due {t['maturityYear']}",
                         "coupon": t["coupon"], "amount": t["amount"], "amountTag": t["amountKind"],
                         "maturityYear": t["maturityYear"], "maturityMonth": t["maturityMonth"],
                         "maturityDate": None, "status": "new_issue", "sources": ["new_issue"],
                         "filed": issue["filed"], "url": issue["url"], "figi": None})
    # FIGI, in two passes: coupon + year + month (when the filing names one), then
    # coupon + year — a label can get the month wrong (INTC "3.25% due December 2049"
    # is 15 Nov 2049) — most specific candidates first.
    def attach(r: dict, b: dict) -> None:
        r["figi"] = b["figis"][0]
        r["maturityDate"] = r.get("maturityDate") or b["maturity"]
        r["maturityYear"], r["maturityMonth"] = int(b["maturity"][:4]), int(b["maturity"][5:7])
        r["sources"].append("figi")

    unmatched: list[dict] = []
    for b in figi:
        cands = [r for r in rows if r["figi"] is None and _matches(r, b["coupon"], b["maturity"])]
        cands.sort(key=lambda r: (r.get("maturityMonth") is None, r.get("maturityYear") is None))
        if cands:
            attach(cands[0], b)
        else:
            unmatched.append(b)
    for b in unmatched:
        y = int(b["maturity"][:4])
        cands = [r for r in rows if r["figi"] is None and _close(r["coupon"], b["coupon"])
                 and r.get("maturityYear") == y]
        if cands:
            attach(cands[0], b)
            continue
        rows.append({"member": None, "label": b.get("ticker"), "coupon": b["coupon"], "amount": None,
                     "amountTag": None, "maturityYear": int(b["maturity"][:4]),
                     "maturityMonth": int(b["maturity"][5:7]), "maturityDate": b["maturity"],
                     "status": "figi_only", "sources": ["figi"], "figi": b["figis"][0],
                     "securityType": b.get("securityType")})
    # A note the filing names without a maturity, that FIGI knows only as matured
    # (and no live bond with that coupon is left unmatched): it has been repaid.
    matured_per_figi = 0
    live_open = {round(r["coupon"], 2) for r in rows if r["status"] == "figi_only"}
    for r in list(rows):
        if r["status"] != "in_filing" or r["figi"] is not None or r.get("maturityYear") is not None:
            continue
        gone = [b for b in (figi_matured or []) if _close(b["coupon"], r["coupon"])]
        if len(gone) == 1 and round(r["coupon"], 2) not in live_open:
            rows.remove(r)
            matured_per_figi += 1
    if figi:
        for r in rows:
            if r["status"] == "in_filing" and "figi" not in r["sources"]:
                r["status"] = "filing_only"
    rows.sort(key=lambda r: (r["maturityYear"] or 9999, r["maturityMonth"] or 0, r["coupon"]))

    counted = [r for r in rows if r["status"] != "figi_only" and r["amount"]]
    ladder: dict[int, float] = {}
    for r in counted:
        if r["maturityYear"] is not None:
            ladder[r["maturityYear"]] = ladder.get(r["maturityYear"], 0.0) + r["amount"]
    no_year = sum(r["amount"] for r in counted if r["maturityYear"] is None)
    coupons = [(r["coupon"], r["amount"]) for r in counted]
    wavg = (sum(c * a for c, a in coupons) / sum(a for _, a in coupons)) if coupons else None
    return {
        "rows": rows,
        "maturedSinceReport": matured_since + matured_per_figi,
        "ladder": [{"year": y, "amount": a} for y, a in sorted(ladder.items())],
        "ladderNoYear": no_year,
        "countedTotal": sum(r["amount"] for r in counted),
        "weightedCoupon": wavg,
        "counts": {s: sum(1 for r in rows if r["status"] == s)
                   for s in ("in_filing", "filing_only", "new_issue", "figi_only")},
    }


# ── fetch ─────────────────────────────────────────────────────────────────────

def _sec_text(url: str) -> str:
    from routers.company_filings import _SESSION

    try:
        r = _SESSION.get(url, timeout=_TIMEOUT)
        time.sleep(0.11)  # SEC asks for ≤ 10 requests a second
        return r.text if r.ok else ""
    except requests.RequestException as exc:
        logger.warning("SEC text: %s", exc)
        return ""


def _sec_json(url: str) -> dict | None:
    from routers.company_filings import _SESSION

    try:
        r = _SESSION.get(url, timeout=_TIMEOUT)
        time.sleep(0.11)
        return r.json() if r.ok else None
    except (requests.RequestException, ValueError) as exc:
        logger.warning("SEC json: %s", exc)
        return None


def _folder(cik: str, filing: dict) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik.lstrip('0')}/{filing['folder']}/"


def _filing_files(cik: str, filing: dict) -> list[str]:
    idx = _sec_json(_folder(cik, filing) + "index.json") or {}
    return [i["name"] for i in idx.get("directory", {}).get("item", [])]


def _notes_from(cik: str, filing: dict) -> dict | None:
    files = _filing_files(cik, filing)
    inst = next((f for f in files if f.endswith("_htm.xml")), None)
    if not inst:
        return None
    xml = _sec_text(_folder(cik, filing) + inst)
    if not xml:
        return None
    lab = next((f for f in files if f.endswith("_lab.xml")), None)
    labels: dict[str, str] = {}
    if lab:
        try:
            labels = parse_labels(_sec_text(_folder(cik, filing) + lab))
        except ET.ParseError as exc:
            logger.warning("XBRL labels unreadable: %s", exc)
            labels = {}
    try:
        parsed = parse_instance(xml, labels)
    except ET.ParseError as exc:
        logger.warning("XBRL instance unreadable: %s", exc)
        return None
    return {**parsed, "form": filing["form"], "filed": filing["filed"], "url": filing["url"]}


def _issuer_name(cik: str) -> str:
    d = _sec_json(f"https://data.sec.gov/submissions/CIK{cik}.json") or {}
    return d.get("name") or ""


def _prospectus(cik: str, filing: dict) -> dict:
    from routers.company_filings import _to_text

    files = _filing_files(cik, filing)
    cover = _to_text(_sec_text(filing["url"]))
    fee_file = next((f for f in files if f.lower().endswith((".htm", ".html")) and (
        "filingfees" in f.lower() or "ex-fees" in f.lower() or re.search(r"ex107\.htm", f.lower()))), None)
    # Some filers make the fee table the filing's primary document (NVDA 2026-06-17).
    fee = cover if fee_file and filing["url"].endswith(fee_file) else (
        _to_text(_sec_text(_folder(cik, filing) + fee_file)) if fee_file else "")
    return {"form": filing["form"], "filed": filing["filed"], "url": filing["url"],
            "tranches": parse_tranches(cover, fee)}


def _yahoo_totals(symbol: str) -> dict | None:
    from sources import market_data

    try:
        t = market_data.get_ticker(symbol)
        bs = t.quarterly_balance_sheet
        inc = t.quarterly_income_stmt
    except Exception as exc:  # noqa: BLE001 — the totals are context; the notes stand without them
        logger.warning("Yahoo totals %s: %s", symbol, exc)
        return None

    def row(df, name, i):
        try:
            v = df.loc[name].iloc[i]
            return float(v) if v == v else None
        except Exception:  # noqa: BLE001
            return None

    quarters = []
    for i in range(min(4, bs.shape[1] if bs is not None else 0)):
        end = str(bs.columns[i])[:10]
        cash = row(bs, "Cash And Cash Equivalents", i)
        st = row(bs, "Other Short Term Investments", i)
        quarters.append({
            "end": end,
            "totalDebt": row(bs, "Total Debt", i),
            "currentDebt": row(bs, "Current Debt", i),
            "longTermDebt": row(bs, "Long Term Debt", i),
            "cash": cash,
            "shortTermInvestments": st,
            "cashAndShortTerm": (cash or 0) + (st or 0) if cash is not None or st is not None else None,
            "interestExpense": row(inc, "Interest Expense", i) if inc is not None and i < inc.shape[1] else None,
        })
    return {"quarters": quarters, "source": "Yahoo (yfinance) quarterly balance sheet / income statement"}


def build(symbol: str, today: date | None = None) -> dict:
    """The DEBT tab's data for a US-listed symbol (see module docstring)."""
    from routers.company_filings import _cik_for, _recent_filings

    symbol = symbol.upper()
    today = today or date.today()
    key = f"{symbol}:{today.isoformat()}"
    cached = _cache.get(key)
    if cached is not None:
        return cached

    cik = _cik_for(symbol)
    if not cik:
        return {"symbol": symbol, "available": False,
                "reason": "No SEC filer for this symbol — the DEBT tab reads US filings (10-K / 10-Q)."}
    filings = _recent_filings(cik, limit=300)
    notes_block = None
    notes: list[dict] = []
    notes_note = None
    # The annual report: a 10-Q often tags only the notes new that quarter, with no
    # amounts (INTC 2026-09-26: 5 of 45, none with an amount). Later issues come
    # from the prospectuses below.
    for f in [f for f in filings if f["form"] in ("10-K", "20-F", "40-F")][:2]:
        block = _notes_from(cik, f)
        if block and len(block["notes"]) >= 2:
            notes_block = block
            notes = block["notes"]
            break
        notes_note = notes_note or f"{f['form']} {f['filed']}: no note-level debt table in its XBRL."
    # After the balance date, not the filing date: a deal priced between the two is in
    # neither the report's amounts nor a "later" prospectus otherwise.
    since = notes_block["balanceDate"] if notes_block else None
    prospectuses = [f for f in filings if f["form"] in ("424B2", "424B5") and (since is None or f["filed"] > since)]
    too_many = len(prospectuses) > MAX_PROSPECTUSES
    new_issues = [_prospectus(cik, f) for f in prospectuses[:MAX_PROSPECTUSES]]

    issuer = _issuer_name(cik)
    figi_raw = _figi_search(issuer or symbol)
    figi = figi_bonds(figi_raw["rows"], symbol, issuer or symbol, today)

    merged = reconcile(notes, new_issues, figi["bonds"], today, figi["maturedBonds"])
    notes_out: list[str] = []
    if notes_note and not notes_block:
        notes_out.append(notes_note)
    if notes_block and notes_block["repaidInPeriod"]:
        notes_out.append(f"{notes_block['repaidInPeriod']} notes in the report were repaid during its period "
                         "(amount 0 at the balance date) and are left out.")
    if merged["maturedSinceReport"]:
        notes_out.append(f"{merged['maturedSinceReport']} notes in the report have matured since and are left out.")
    if too_many:
        notes_out.append(f"{len(prospectuses)} prospectuses since the report — only the newest {MAX_PROSPECTUSES} "
                         "are read (a bank's structured notes are 424B2s too).")
    if figi_raw["error"]:
        notes_out.append(figi_raw["error"] + " — the FIGI column is incomplete.")
    elif not figi_raw["complete"]:
        notes_out.append(f"OpenFIGI returned more than {FIGI_MAX_PAGES * 100} rows; the rest were not read.")
    # A report that itemises its notes in XBRL lists about as many as FIGI does; AAPL
    # tags 2 (one aggregate row) against FIGI's ~45 — there FIGI's list is the list.
    itemised = bool(notes) and len(notes) >= 0.5 * max(1, len(figi["bonds"]) - merged["counts"]["new_issue"])
    if merged["counts"]["figi_only"]:
        if itemised:
            notes_out.append(f"{merged['counts']['figi_only']} bonds only OpenFIGI lists: called / redeemed early, "
                             "or issued after the report without a 424B here. Not counted in any total.")
        else:
            notes_out.append(f"The report does not list its notes one by one in XBRL ({len(notes)} tagged against "
                             f"OpenFIGI's {len(figi['bonds'])}): FIGI's list stands in, without amounts — the "
                             "totals here cover only the notes with an amount.")
    if merged["counts"]["filing_only"]:
        notes_out.append(f"{merged['counts']['filing_only']} notes in the report are not in OpenFIGI under this "
                         "issuer — often bonds issued in another entity's name (e.g. municipal bonds for the company).")

    out = {
        "symbol": symbol,
        "available": True,
        "cik": cik,
        "issuer": issuer,
        "report": None if not notes_block else {
            "form": notes_block["form"], "filed": notes_block["filed"], "url": notes_block["url"],
            "balanceDate": notes_block["balanceDate"], "notes": len(notes)},
        "reportItemised": itemised,
        "newIssues": [{k: v for k, v in i.items()} for i in new_issues],
        "figi": {"query": issuer or symbol, "outstanding": len(figi["bonds"]), "matured": figi["matured"],
                 "complete": figi_raw["complete"], "error": figi_raw["error"]},
        **merged,
        "yahoo": _yahoo_totals(symbol),
        "notes": notes_out,
    }
    _cache.set(key, out)
    return out
