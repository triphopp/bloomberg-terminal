"""EQUITY ANALYSIS → COMPARE: a company beside its industry, its sector and companies the user picks.

Python because it is a vendor call (yfinance's session, cookie and crumb) and the shaping of its
answer; the middle, the quarter marks, the places and the nearest in size are Rust
(`bt_native.peers`, no twin).

The source is Yahoo's screener asked the way its own page asks (`includeFields` +
`useRecordsResponse`): the last twelve months of every company of an industry in one request, 250 a
page. The same query without them answers with quotes, which hold what the records lack: the forward
P/E, the two currencies, and a market value in the currency's whole unit (a record's is in pence in
London).

Who is compared with whom:
  Thailand   the SET's own sector and industry group (`sector_membership`), never Yahoo's
  US         Yahoo's industry / sector on the main exchanges, worth FLOOR_US or more; a smaller
             company is compared with every size
  elsewhere  Yahoo's industry / sector on the exchange the share is listed on

What is left out, because its number would say the opposite of what happened: growth from or into
a loss (Yahoo divides by the negative base), multiples of a loss, ratios over negative EBITDA or
negative equity.

The same business (scope "business", 2026-12-29): Yahoo gives a company one label, and under
"Software — Infrastructure" stand Microsoft, a Kazakh bank and a coin exchange. So the group is
read from what each company says it does (`business_text`, `bt_native.peers.alike`): the likest 15
of its sector and of every large company, by shared words, with a little for the same label and
less the further apart in size. The words they share go to the page, and the user can take one out
or put one in (`drop`, `add`): then every place and rating is worked out again.

Ratings (the user's call, 2026-12-29): 0-100 per factor and overall, a company's place in the
group on every measure of a factor averaged and placed again. Equal weights. A loss counts as the
worst P/E, not as a missing one. They say where a company stands today, not what its share will
do, and no word of buying or selling goes with them.
"""
from __future__ import annotations

import json
import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional

import numpy as np

import business_text
import call_origin
import native_ext
import sector_membership as sm
import symbol_names
from cache import TTLCache
from symbol_listing import _US_LISTED

logger = logging.getLogger("peers")

PEERS_KERNEL_VERSION = 2
URL = "https://query1.finance.yahoo.com/v1/finance/screener"
PAGE = 250
MAX_PAGES = 5          # a sector: the 1,250 largest
FLOOR_US = 300_000_000
NEAREST = 5
MAX_PICKED = 12
ALIKE = 15             # companies of the same business
LARGE_US = 20_000_000_000   # looked at whatever their sector: Alphabet is no "Technology"
#: Fewer companies than this with a figure and nothing is rated on it.
ENOUGH = 8

Scope = Literal["business", "industry", "sector"]
Listed = Literal["industry", "sector"]


@dataclass(frozen=True)
class Measure:
    key: str
    group: str
    label: str
    unit: Literal["times", "percent", "years", "money", "number"]
    #: Which end is the good one; None = neither.
    better: Optional[Literal["high", "low"]]
    says: str = ""


#: The one list of what is compared; the page and ASK read labels, groups and directions from it.
MEASURES = (
    Measure("marketCap", "SIZE", "Market value", "money", None),
    Measure("revenue", "SIZE", "Revenue, 12 months", "money", None, "In the currency of its statements"),
    Measure("forwardPe", "VALUATION", "P/E, next year expected", "times", "low", "Price ÷ the earnings analysts expect, which leave out what the company calls one-off. Lower than the P/E of the last 12 months for that reason too, not only for growth"),
    Measure("pe", "VALUATION", "P/E, last 12 months", "times", "low", "On earnings as reported; none for a company that made a loss"),
    Measure("peg", "VALUATION", "PEG, on 5-year growth", "times", "low", "P/E ÷ the yearly growth of earnings analysts expect over 5 years"),
    Measure("evEbitda", "VALUATION", "EV ÷ EBITDA", "times", "low", "Market value plus net debt, over EBITDA of 12 months"),
    Measure("ps", "VALUATION", "Price ÷ sales", "times", "low"),
    Measure("pb", "VALUATION", "Price ÷ book", "times", "low"),
    Measure("fcfYield", "VALUATION", "Free cash flow yield", "percent", "high", "Cash from operations less capital spending, ÷ market value; none for a bank"),
    Measure("revenueGrowth", "GROWTH", "Revenue growth, 12 months", "percent", "high", "Against the 12 months before"),
    Measure("revenueGrowthQuarter", "GROWTH", "Revenue growth, latest quarter", "percent", "high", "Against the same quarter a year before"),
    Measure("ebitdaGrowth", "GROWTH", "EBITDA growth", "percent", "high", "12 months; none from or into a loss"),
    Measure("epsGrowth", "GROWTH", "EPS growth", "percent", "high", "12 months; none from or into a loss"),
    Measure("grossMargin", "PROFITABILITY", "Gross margin", "percent", "high"),
    Measure("operatingMargin", "PROFITABILITY", "Operating margin", "percent", "high"),
    Measure("netMargin", "PROFITABILITY", "Net margin", "percent", "high"),
    Measure("fcfMargin", "PROFITABILITY", "Free cash flow margin", "percent", "high", "Cash from operations less capital spending, ÷ revenue; none for a bank"),
    Measure("roe", "PROFITABILITY", "Return on equity", "percent", "high", "Debt lifts it: read it beside debt ÷ equity"),
    Measure("roic", "PROFITABILITY", "Return on capital", "percent", "high", "On equity and debt together"),
    Measure("roa", "PROFITABILITY", "Return on assets", "percent", "high"),
    Measure("netDebtEbitda", "BALANCE SHEET", "Net debt ÷ EBITDA", "times", "low", "Below zero: more cash than debt"),
    Measure("debtEquity", "BALANCE SHEET", "Debt ÷ equity", "percent", "low"),
    Measure("interestCover", "BALANCE SHEET", "Interest cover", "times", "high", "Operating profit ÷ interest paid"),
    Measure("currentRatio", "BALANCE SHEET", "Current ratio", "times", "high", "What comes due in a year, covered this many times"),
    Measure("dividendYield", "DIVIDEND", "Dividend yield", "percent", "high", "Among the companies that pay one"),
    Measure("dividendYears", "DIVIDEND", "Years it has grown", "years", "high", "Among the companies that pay one"),
    Measure("change52w", "SHARE PRICE", "Change in 52 weeks", "percent", "high"),
    Measure("fromHigh", "SHARE PRICE", "From the 52-week high", "percent", "high"),
    Measure("beta", "SHARE PRICE", "Beta", "number", None),
    Measure("shortFloat", "SHARE PRICE", "Sold short", "percent", None, "Of the shares that trade; US only"),
)
KEYS = [m.key for m in MEASURES]

#: What a rating is made of: every measure of the group that has a good end. A dividend is a choice,
#: not a merit, so it is in none.
FACTORS = {"VALUATION": "Valuation", "GROWTH": "Growth", "PROFITABILITY": "Profitability",
           "BALANCE SHEET": "Balance sheet", "SHARE PRICE": "Momentum"}
_BETTER = [{"high": 1, "low": -1, None: 0}[m.better] for m in MEASURES]
_FACTOR = [list(FACTORS).index(m.group) if m.group in FACTORS else -1 for m in MEASURES]

#: What a record is asked for: Yahoo's request name. The answer's names differ (`_row`).
FIELDS = [
    "ticker", "companyshortname", "region", "exchange", "sector", "industry", "intradaymarketcap",
    "totalrevenues.lasttwelvemonths", "peratio.lasttwelvemonths", "pegratio_5y", "lastclosetevebitda.lasttwelvemonths",
    "lastclosemarketcaptotalrevenue.lasttwelvemonths", "pricebookratio.quarterly", "leveredfreecashflow.lasttwelvemonths",
    "cashfromoperations.lasttwelvemonths", "capitalexpenditure.lasttwelvemonths",
    "lastclosemarketcap.lasttwelvemonths", "totalrevenues1yrgrowth.lasttwelvemonths", "quarterlyrevenuegrowth.quarterly",
    "ebitda.lasttwelvemonths", "ebitda1yrgrowth.lasttwelvemonths", "dilutedepscontinuingoperations.lasttwelvemonths",
    "epsgrowth.lasttwelvemonths", "grossprofitmargin.lasttwelvemonths", "operatingincome.lasttwelvemonths",
    "netincomemargin.lasttwelvemonths", "returnonequity.lasttwelvemonths", "returnontotalcapital.lasttwelvemonths",
    "returnonassets.lasttwelvemonths", "totalequity.lasttwelvemonths", "netdebtebitda.lasttwelvemonths",
    "totaldebtequity.lasttwelvemonths", "ebitinterestexpense.lasttwelvemonths", "currentratio.lasttwelvemonths",
    "forward_dividend_yield", "consecutive_years_of_dividend_growth_count", "fiftytwowkpercentchange", "beta",
    "short_percentage_of_float.value",
]

#: Lines that are not the company's own share: on the SET an NVDR, foreign board, preferred or
#: depositary receipt; in London the foreign shares quoted under a code (0R1M.L).
_NOT_ITS_SHARE = re.compile(r"(-R|-F|-P|\d{2})\.BK$|^0[A-Z0-9]{3}\.L$")

_groups = TTLCache(ttl=1800, maxsize=80)
_last_good = TTLCache(ttl=86_400, maxsize=80)
_own = TTLCache(ttl=1800, maxsize=400)
_failed = TTLCache(ttl=60, maxsize=200)


class NotCovered(LookupError):
    """Yahoo's screener has no such company (a fund, a coin, a share listed this week)."""


# ── Yahoo ────────────────────────────────────────────────────────────────────

def _eq(field: str, value: str) -> dict:
    return {"operator": "eq", "operands": [field, value]}


def _any(field: str, values: list[str]) -> dict:
    return {"operator": "or", "operands": [_eq(field, v) for v in values]}


def _page(where: list[dict], offset: int, records: bool) -> dict:
    """One page of the screener, as records (statements) or as quotes."""
    from yfinance.data import YfData

    body = {"offset": offset, "size": PAGE, "sortField": "intradaymarketcap", "sortType": "DESC",
            "quoteType": "EQUITY", "query": {"operator": "and", "operands": where},
            "userId": "", "userIdType": "guid"}
    params = {"corsDomain": "finance.yahoo.com", "formatted": "false", "lang": "en-US", "region": "US"}
    if records:
        body["includeFields"] = FIELDS
        params["useRecordsResponse"] = "true"
    # UTF-8, never \u escapes: Yahoo finds nothing for "Banks\u2014Diversified" and says so with a 200.
    answer = YfData().post(URL, data=json.dumps(body, ensure_ascii=False).encode(), params=params)
    answer.raise_for_status()
    return answer.json()["finance"]["result"][0]


def _fetch(where: list[dict]) -> tuple[list[dict], int]:
    """(rows, how many Yahoo counts): records joined with their quotes, largest first."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        def ask(offsets) -> tuple[list[dict], list[dict]]:
            asked = [[pool.submit(call_origin.carry(_page), where, at, kind) for at in offsets] for kind in (True, False)]
            records, quotes = ([f.result() for f in half] for half in asked)
            return records, quotes

        records, quotes = ask([0])
        total = int(records[0].get("total") or 0)
        if total > PAGE:
            more = ask(range(PAGE, min(total, MAX_PAGES * PAGE), PAGE))
            records, quotes = records + more[0], quotes + more[1]
    held = {x["symbol"]: x for page in quotes for x in page.get("quotes") or []}
    return _rows([r for page in records for r in page.get("records") or []], held), total


# ── A company's row ──────────────────────────────────────────────────────────

def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else math.nan


def _above(x: float, least: float = 0.0) -> float:
    return x if x > least else math.nan


def _free_cash(r: dict) -> float:
    """Cash from operations less capital spending (sent as a negative), as FINANCIALS has it. The
    record's own "levered free cash flow" is a vendor's formula: MSFT 3.0B against 60.0B. It is
    missing for a bank, whose cash from operations is its customers' money: none there."""
    if not math.isfinite(_num(r.get("leveredFreeCashFlowLtm"))):
        return math.nan
    return _num(r.get("cashFromOperationsLtm")) + _num(r.get("capitalExpenditureLtm"))


def _no_business(r: dict, q: dict) -> bool:
    """A pot of money, not a business: Yahoo files blank-cheque shells and closed-end funds under
    Financial Services (113 and ~210 of 910 lines), where a fund's "net margin" reads 6,561%. A US
    fund is told by what it lacks: an asset manager has an earnings day or an analyst."""
    if r.get("industry") == "Shell Companies":
        return True
    return (r.get("industry") == "Asset Management" and r.get("region") == "us"
            and not any(q.get(k) for k in ("earningsTimestamp", "forwardPE", "averageAnalystRating")))


def _rows(records: list[dict], quotes: dict[str, dict]) -> list[dict]:
    """One dict per company: who it is + `values`, NaN where there is no figure or no meaning in it."""
    kernel = native_ext.require("peers", PEERS_KERNEL_VERSION)

    def share(part: list[float], whole: list[float]) -> list[float]:
        return kernel.percent(np.array(part, dtype=float), np.array(whole, dtype=float)).tolist()

    records = [r for r in records if r.get("ticker")]
    of = [quotes.get(r["ticker"], {}) for r in records]
    col = {name: [_num(r.get(name)) for r in records] for name in (
        "lastCloseMarketCapLtm", "operatingIncomeLtm", "totalRevenueLtm")}
    fcf = [_free_cash(r) for r in records]
    fcf_yield = share(fcf, col["lastCloseMarketCapLtm"])
    fcf_margin = share(fcf, col["totalRevenueLtm"])
    operating = share(col["operatingIncomeLtm"], col["totalRevenueLtm"])
    from_high = share([_num(q.get("fiftyTwoWeekHighChange")) for q in of], [_num(q.get("fiftyTwoWeekHigh")) for q in of])

    out = []
    for i, (r, q) in enumerate(zip(records, of)):
        ebitda, eps, equity = (_num(r.get(k)) for k in (
            "ebitdaLtm", "dilutedEpsContinuingOperationsLtm", "totalEquityLtm"))
        # Yahoo's growth is now ÷ before − 1 whatever the signs: after a loss a turn to profit reads
        # below −100% and a larger loss reads as growth.
        grown = lambda now, name: _above(_num(r.get(name)), -100.0) if now > 0 else math.nan  # noqa: E731
        if_equity = lambda name: _num(r.get(name)) if equity > 0 else math.nan  # noqa: E731
        values = {
            "marketCap": _above(_num(q.get("marketCap"))),
            "revenue": _above(col["totalRevenueLtm"][i]),
            "forwardPe": _above(_num(q.get("forwardPE"))),
            "pe": _above(_num(r.get("peRatioLtm"))),
            "peg": _above(_num(r.get("pegRatio5Yr"))),
            "evEbitda": _above(_num(r.get("lastCloseTevEbitdaLtm"))),
            "ps": _above(_num(r.get("priceSalesRatioLtm"))),
            "pb": _above(_num(r.get("priceBookRatioQuarterly"))),
            "fcfYield": fcf_yield[i],
            "revenueGrowth": _num(r.get("totalRevenue1YrGrowthPercentLtm")),
            "revenueGrowthQuarter": _num(r.get("revenueGrowthPercentYoYQuarterly")),
            "ebitdaGrowth": grown(ebitda, "ebitda1YrGrowthPercentLtm"),
            "epsGrowth": grown(eps, "epsGrowthPercentLtm"),
            "grossMargin": _num(r.get("grossProfitMarginPercentLtm")),
            "operatingMargin": operating[i],
            "netMargin": _num(r.get("netIncomeMarginPercentLtm")),
            "fcfMargin": fcf_margin[i],
            "roe": if_equity("returnOnEquityPercentLtm"),
            "roic": _num(r.get("returnOnTotalCapitalLtm")),
            "roa": _num(r.get("returnOnAssetsPercentLtm")),
            "netDebtEbitda": _num(r.get("netDebtEbitdaLtm")) if ebitda > 0 else math.nan,
            "debtEquity": if_equity("totalDebtEquityPercentLtm"),
            "interestCover": _num(r.get("ebitInterestExpenseLtm")),
            "currentRatio": _above(_num(r.get("currentRatioLtm"))),
            "dividendYield": _above(_num(r.get("forwardDividendYieldPercent"))),
            "dividendYears": _above(_num(r.get("consecutiveYearsOfDividendGrowthCount"))),
            "change52w": _num(r.get("fiftyTwoWeekChangePercent")),
            "fromHigh": from_high[i],
            "beta": _num(r.get("beta")),
            "shortFloat": _above(_num(r.get("shortPercentageOfFloat"))),
        }
        symbol = r["ticker"]
        out.append({
            "symbol": symbol,
            "name": symbol_names.display_name(symbol, r.get("companyName") or q.get("longName")) or symbol,
            "company": r.get("companyName") or symbol,
            "currency": q.get("currency"),
            "books": q.get("financialCurrency") or q.get("currency"),
            "region": r.get("region"), "exchange": r.get("exchange"),
            "sector": r.get("sector"), "industry": r.get("industry"), "no_business": _no_business(r, q),
            "values": [values[k] for k in KEYS],
            # No figure because of a loss: for a rating that is the worst place, not an unknown one.
            "loss": [k for k, bad in (
                ("pe", eps <= 0), ("epsGrowth", eps <= 0), ("forwardPe", _num(q.get("epsForward")) <= 0),
                ("evEbitda", ebitda <= 0), ("ebitdaGrowth", ebitda <= 0)) if bad],
        })
    return sorted(out, key=lambda c: -(c["values"][0] if c["values"][0] > 0 else 0))


# ── Who is in the group ──────────────────────────────────────────────────────

def _company(symbol: str) -> dict:
    """The company's own row. NotCovered when Yahoo's screener does not know it."""
    held = _own.get(symbol)
    if held is None:
        rows, _ = _fetch([_any("ticker", [symbol])])
        held = rows[0] if rows else False
        _own.set(symbol, held)
    if held is False:
        raise NotCovered(symbol)
    return held


def _group(own: dict, scope: Listed) -> tuple[str, dict, list[dict]]:
    """(cache key, how the page names the group, the screener's conditions)."""
    symbol = own["symbol"]
    if symbol.endswith(".BK"):
        snap = sm.load_set_snapshot()
        me = next((m for m in snap["members"] if sm.th_yahoo(m["symbol"]) == symbol), None)
        if me:
            code = me["sector" if scope == "industry" else "industry"]
            name = sm.SET_SECTORS[code][1] if scope == "industry" else sm.SET_INDUSTRIES[code]
            members = [sm.th_yahoo(m["symbol"]) for m in sm.set_members(code, snap)]
            return (f"TH:{scope}:{code}",
                    {"name": name, "by": "SET", "where": "on the SET", "floor": None, "as_of": snap["as_of"]},
                    [_any("ticker", members)])
    name = own[scope]
    if not name:
        raise NotCovered(symbol)
    where = [_eq("region", own["region"]), _eq(scope, name)]
    named = {"name": name.replace("—", " — "), "by": "Yahoo", "where": f"on {own['exchange']}", "floor": None, "as_of": None}
    if own["region"] == "us":
        named["where"] = "on the main US exchanges"
        where.append(_any("exchange", _US_LISTED))
        if own["values"][0] >= FLOOR_US:
            named["floor"] = FLOOR_US
            where.append({"operator": "gt", "operands": ["intradaymarketcap", FLOOR_US]})
    else:
        where.append(_eq("exchange", own["exchange"]))
    return f"{own['region']}:{own['exchange'] if own['region'] != 'us' else named['floor']}:{scope}:{name}", named, where


def _scopes(own: dict) -> dict:
    """The names of both groups; no sector where the SET has a single one in the industry group."""
    small, large = _group(own, "industry"), _group(own, "sector")
    return {"business": "Same business", "industry": small[1]["name"], "sector": None if small[2] == large[2] else large[1]["name"]}


def _one_line_each(rows: list[dict], keep: str) -> list[dict]:
    """A company once: its largest line, or `keep` when that is one of its lines (GOOG, not GOOGL).
    Funds and shells go, unless `keep` is one itself."""
    own = next((r for r in rows if r["symbol"] == keep), {})
    company = own.get("company")
    if not own.get("no_business"):
        rows = [r for r in rows if not r.get("no_business")]
    seen, out = set(), []
    for r in rows:
        if (r["symbol"] != keep and _NOT_ITS_SHARE.search(r["symbol"])) or (r["company"] == company and r["symbol"] != keep) or r["company"] in seen:
            continue
        seen.add(r["company"])
        out.append(r)
    return out


def _members(key: str, where: list[dict]) -> tuple[list[dict], int, bool]:
    """(rows, Yahoo's count, stale). A failed read serves the last good one for a day."""
    held = _groups.get(key)
    if held is not None:
        return (*held, False)
    if _failed.get(key) is None:
        try:
            held = _fetch(where)
            _groups.set(key, held)
            _last_good.set(key, held)
            return (*held, False)
        except Exception as exc:
            _failed.set(key, True)
            if _last_good.get(key) is None:
                raise
            logger.warning("the companies of %s could not be read, the last list is shown: %s", key, exc)
    held = _last_good.get(key)
    if held is None:
        raise RuntimeError(f"the companies of {key} could not be read a moment ago")
    return (*held, True)


# ── The same business ────────────────────────────────────────────────────────

def _pool(own: dict) -> tuple[list[dict], int, bool]:
    """Everyone who could be in the same business: the sector, and with it every large US company
    or the whole of the SET."""
    key, _, where = _group(own, "sector")
    asked = [(key, where)]
    if own["symbol"].endswith(".BK"):
        asked = [("TH:all", [_eq("region", "th"), _eq("exchange", "SET")])]
    elif own["region"] == "us":
        asked.append(("us:large", [_eq("region", "us"), _any("exchange", _US_LISTED),
                                   {"operator": "gt", "operands": ["intradaymarketcap", LARGE_US]}]))
    rows, stale = {own["symbol"]: own}, False
    for k, w in asked:
        found, _, old = _members(k, w)
        stale = stale or old
        rows.update({r["symbol"]: r for r in found})
    in_order = sorted(rows.values(), key=lambda r: -(r["values"][0] if r["values"][0] > 0 else 0))
    held = _one_line_each(in_order, own["symbol"])
    return held, len(held), stale


def _alike(own: dict) -> tuple[list[dict], dict]:
    """(the company and the likest to it, how the page names the group). `shared` = the words."""
    kernel = native_ext.require("peers", PEERS_KERNEL_VERSION)
    pool, counted, stale = _pool(own)
    size = np.array([r["values"][0] for r in pool], dtype=float)
    same = [r["industry"] == own["industry"] for r in pool]
    kin = [2 if s else 1 if r["sector"] == own["sector"] else 0 for s, r in zip(same, pool)]
    at = next(i for i, r in enumerate(pool) if r["symbol"] == own["symbol"])
    # Its own industry is read first, then whoever is nearest in size.
    with np.errstate(invalid="ignore", divide="ignore"):
        apart = np.nan_to_num(np.abs(np.log(size / size[at])), nan=99.0)
    order = sorted(range(len(pool)), key=lambda i: (i != at, not same[i], apart[i]))
    unread = business_text.want(pool[i]["symbol"] for i in order)
    found = kernel.alike([business_text.text(r["symbol"]) or "" for r in pool], [r["name"] for r in pool], size, kin, at, ALIKE)
    rows = [own, *({**pool[i], "alike": round(100 * words), "shared": shared} for i, words, shared in found)]
    # Until its description is read a company of the same label stands in, the nearest in size first.
    nothing_to_go_by = not business_text.text(own["symbol"])
    waiting = [pool[i] for i in order if same[i] and i != at and (nothing_to_go_by or business_text.text(pool[i]["symbol"]) is None)]
    rows += waiting[:ALIKE + 1 - len(rows)]
    where = "the SET" if own["symbol"].endswith(".BK") else "its sector and every US company above $20B" if own["region"] == "us" else "its sector"
    return rows, {"name": "Same business", "by": "words", "where": f"out of {counted:,}: {where}", "floor": None, "as_of": None,
                  "counted": counted, "stale": stale, "unread": unread, "resting": unread > 0 and business_text.resting()}


def _rated(rows: list[dict], table: np.ndarray) -> list[list[Optional[float]]]:
    """Overall, then a figure per factor, 0-100, for every row."""
    kernel = native_ext.require("peers", PEERS_KERNEL_VERSION)
    judged = table.copy()
    for i, r in enumerate(rows):
        for k in r["loss"]:
            c = KEYS.index(k)
            judged[i, c] = -math.inf if _BETTER[c] > 0 else math.inf
    scores = kernel.ratings(np.ascontiguousarray(judged), _BETTER, _FACTOR, ENOUGH)
    return [[None if math.isnan(x) else round(float(x), 1) for x in row] for row in scores]


# ── What the page is given ───────────────────────────────────────────────────

def _figure(x: float) -> Optional[float]:
    return round(float(x), 4) if math.isfinite(x) else None


def _shown(row: dict, ratings: Optional[list] = None, about: int = 170) -> dict:
    return {"symbol": row["symbol"], "name": row["name"], "currency": row["currency"], "books": row["books"],
            "industry": (row["industry"] or "").replace("—", " — ") or None, "about": business_text.about(row["symbol"], about),
            "alike": row.get("alike"), "shared": row.get("shared") or [],
            "ratings": ratings or [], "values": [_figure(v) for v in row["values"]]}


def _factors() -> list[dict]:
    made_of = lambda g: ", ".join(m.label for m in MEASURES if m.group == g and m.better)  # noqa: E731
    return [{"key": "overall", "group": None, "label": "Overall", "says": "The five below, equal weights"},
            *({"key": g.lower().replace(" ", "-"), "group": g, "label": label, "says": made_of(g)} for g, label in FACTORS.items())]


#: The two P/Es stand on different earnings, and for a US company both kinds have a name.
_US_BASIS = {"pe": " (GAAP)", "forwardPe": " (non-GAAP)"}


def _measures(symbols: list[str]) -> list[dict]:
    """The list for the page. A line outside the US ("PTT.BK") reports under other rules: no tag."""
    tags = _US_BASIS if symbols and all("." not in s for s in symbols) else {}
    return [{"key": m.key, "group": m.group, "label": m.label + tags.get(m.key, ""), "unit": m.unit,
             "better": m.better, "says": m.says}
            for m in MEASURES]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def against(symbol: str, scope: Scope = "industry", companies: bool = True,
            add: tuple[str, ...] = (), drop: tuple[str, ...] = ()) -> dict:
    """A company against its group: every measure's middle, quarter marks and its place, and the
    ratings. `add` / `drop`: companies the user put in or took out."""
    kernel = native_ext.require("peers", PEERS_KERNEL_VERSION)
    own = _company(symbol.strip().upper())
    if scope == "business":
        rows, named = _alike(own)
    else:
        key, named, where = _group(own, scope)
        rows, counted, stale = _members(key, where)
        named = {**named, "counted": counted, "stale": stale, "unread": 0, "resting": False}
        if all(r["symbol"] != own["symbol"] for r in rows):
            rows = [own, *rows]
        rows = _one_line_each(rows, own["symbol"])
    out = {s.strip().upper() for s in drop} - {own["symbol"]}
    rows = [r for r in rows if r["symbol"] not in out]
    held = {r["symbol"] for r in rows}
    rows += [r for r in _named(list(add)).values() if r and r["symbol"] not in held | out]
    likest = [r["symbol"] for r in rows if r["symbol"] != own["symbol"]][:NEAREST]
    rows.sort(key=lambda r: -(r["values"][0] if r["values"][0] > 0 else 0))
    at = next(i for i, r in enumerate(rows) if r["symbol"] == own["symbol"])

    table = np.array([r["values"] for r in rows], dtype=float)
    # Sizes are compared in one currency only. Revenue is in each company's own (TSM: TWD), so it
    # gets no place at all; a market value none when the line trades in another (London: TTE in euro).
    unit = (own["currency"] or "").upper()
    ranked = table.copy()
    ranked[:, KEYS.index("revenue")] = math.nan
    ranked[[(r["currency"] or "").upper() != unit for r in rows], KEYS.index("marketCap")] = math.nan
    s = kernel.standing(np.ascontiguousarray(ranked), at)
    near = kernel.nearest(ranked[:, KEYS.index("marketCap")].copy(), at, NEAREST)
    rated = _rated(rows, ranked)
    return {
        "symbol": own["symbol"],
        "scope": scope,
        "group": {**named, "companies": len(rows)},
        "scopes": _scopes(own),
        "measures": _measures([own["symbol"]]),
        "factors": _factors(),
        "ratings": rated[at],
        "standing": [
            {"key": k, "value": _figure(table[at, i]), "n": int(s["n"][i]), "low": _figure(s["low"][i]),
             "middle": _figure(s["middle"][i]), "high": _figure(s["high"][i]), "below": _figure(s["below"][i]),
             "place": int(s["place"][i]) or None}
            for i, k in enumerate(KEYS)],
        "nearest": likest if scope == "business" else [rows[i]["symbol"] for i in near],
        "companies": [_shown(r, x, 420 if r["symbol"] == own["symbol"] else 170) for r, x in zip(rows, rated)] if companies else [_shown(own, rated[at])],
        "read_at": _now(),
    }


def _named(symbols: list[str]) -> dict[str, dict]:
    """The rows of named companies, any market, in the order asked; False = Yahoo has none."""
    want = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))[:MAX_PICKED]
    missing = [s for s in want if _own.get(s) is None]
    if missing:
        found = {r["symbol"]: r for r in _fetch([_any("ticker", missing)])[0]}
        for s in missing:
            _own.set(s, found.get(s, False))
    return {s: _own.get(s) for s in want}


def picked(symbols: list[str]) -> dict:
    rows = _named(symbols)
    return {"measures": _measures([r["symbol"] for r in rows.values() if r]), "companies": [_shown(r) for r in rows.values() if r],
            "missing": [s for s, r in rows.items() if not r], "read_at": _now()}
