"""
What a company said when it reported, told in Thai: the whole in a few sentences,
the figures, the forward guidance, and what to follow next. For the CAL view and
the Google Calendar copy of it.

The words are the model's (DeepSeek, `EARNINGS_BRIEF_MODEL`), the source is the
company's own release on SEC EDGAR — the EX-99 of the 8-K item 2.02, or of a 6-K
for a foreign filer. Nothing is told that cannot be pointed at:

  * the release goes in as numbered lines (a table row = one line) and every
    sentence and figure comes back with the lines it rests on;
  * code throws away what carries a figure none of those lines has, or a name
    the release does not have (`problem`);
  * a second call holds what is left against the same lines and throws away what
    they do not say (`doubted`).

What fails is written again once with the reason, then dropped. Never loosen the
checks to fill a brief, and never show a line without its source.

The comparison of a figure with the guidance given for it a quarter earlier is not
the model's: `joined` puts the two releases side by side. Only the public release is
sent — never a thesis, a question or a position.

Files, not a table (the calendar stores nothing): one per release,
`<SYNC_DIR>/earnings-briefs/<SYMBOL>/<filed>.json`, else `backend/cache/earnings-briefs/`.
They are kept, so what a company guided to a year ago stays readable. Pulled behind
the request by one thread; a symbol without a new release is asked again after
RETRY_S. `EARNINGS_BRIEF=off` stops the writing, what is held is still shown.

Python, not Rust: a plain fetch, a vendor call and text checks around it.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

import requests

import call_origin
import macro_themes
import news_archive
from routers import company_filings as edgar

logger = logging.getLogger("earnings_briefs")

SUBDIR = "earnings-briefs"
LOCAL_ROOT = Path(__file__).resolve().parent / "cache" / SUBDIR
VERSION = 2                     # a file of an older shape is written again

RELEASES = 2                    # the newest release and the one whose guidance it is measured against
LOOKBACK_DAYS = 200             # a release older than this is not looked for
EVENT_BACK_DAYS = 100           # an earnings day older than this does not start a pull
FILED_BEFORE, FILED_AFTER = 2, 6    # days around the calendar day in which its release is filed
RETRY_FRESH_S = 3600            # a report expected in the last days: ask again soon
RETRY_S = 24 * 3600
FRESH_DAYS = 4
HELD_S = 30                     # the folder may be a cloud drive: not asked on every request
MAX_DOC_CHARS = 90_000
MAX_DOCS = 2
WORKERS = 3

KEYS = ("revenue", "gross_margin", "opex", "op_income", "op_margin", "net_income", "eps",
        "ocf", "fcf", "capex", "other")
LIMITS = {"overview": 4, "results": 8, "guidance": 10, "outlook": 4, "watch": 5}

_lock = threading.RLock()
_queue: deque[str] = deque()
_busy: set[str] = set()
_checked: dict[str, dict] = {}      # symbol → {ts, state}: when it was last looked at, and what came of it
_held: dict[str, tuple[float, tuple, list[dict]]] = {}      # symbol → (looked at, file stamps, briefs)
_workers = 0


# ── settings, files ──────────────────────────────────────────────────────────

def enabled() -> bool:
    off = macro_themes._setting("EARNINGS_BRIEF", "auto").lower() in ("off", "0", "false", "no")
    return not off and macro_themes.has_key()


def model_id() -> str:
    return macro_themes._setting("EARNINGS_BRIEF_MODEL", macro_themes.DEFAULT_MODEL)


def root() -> Path:
    base = news_archive.drive_root()
    return (base.parent / SUBDIR) if base is not None else LOCAL_ROOT


def covered(symbol: Optional[str]) -> bool:
    """A US listing by its ticker: everything else files elsewhere and has no brief."""
    return bool(symbol and edgar._US_TICKER.match(symbol.upper()))


def held(symbol: str) -> list[dict]:
    """The briefs on file for a symbol, newest first."""
    symbol = symbol.upper()
    with _lock:
        known = _held.get(symbol)
    if known and time.time() - known[0] < HELD_S:
        return known[2]
    folder = root() / symbol
    try:
        files = sorted(folder.glob("????-??-??.json"), reverse=True)
        stamp = tuple((f.name, f.stat().st_mtime_ns) for f in files)
    except OSError as exc:
        logger.warning("earnings briefs of %s: %s", symbol, exc)
        return known[2] if known else []
    if known and known[1] == stamp:
        with _lock:
            _held[symbol] = (time.time(), stamp, known[2])
        return known[2]
    out = []
    for f in files:
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            logger.warning("earnings brief %s/%s: %s", symbol, f.name, exc)
    with _lock:
        _held[symbol] = (time.time(), stamp, out)
    return out


def _save(brief: dict) -> None:
    path = root() / brief["symbol"] / f"{brief['filed']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    macro_themes._atomic_write(path, json.dumps(brief, ensure_ascii=False, indent=1))
    with _lock:
        _held.pop(brief["symbol"], None)


# ── the release ──────────────────────────────────────────────────────────────

_ROW = re.compile(r"(?is)<tr\b.*?</tr>")
#: A foreign filer's full statements carry the same words as its results, weeks later and without the outlook.
_STATEMENTS = re.compile(r"(?i)notes to (?:the )?(?:condensed )?consolidated financial statements|independent auditors")


def lines_of(raw: str) -> list[str]:
    """The document as lines a reader can point at: a table row is one line, however
    many paragraphs its cells hold."""
    one_line = _ROW.sub(lambda m: re.sub(r"(?i)</?(p|div|br|h\d)\b[^>]*>|\s+", " ", m.group(0)[:-5]) + "</tr>", raw)
    text = edgar._to_text(one_line)
    return [s for s in (re.sub(r"\s+", " ", x).strip() for x in text.split("\n")) if len(s) > 1]


def _get(url: str) -> str:
    try:
        r = edgar._SESSION.get(url, timeout=edgar._TIMEOUT)
        r.raise_for_status()
        return r.text
    except requests.RequestException as exc:
        logger.warning("earnings release %s: %s", url.rsplit("/", 1)[-1], exc)
        return ""


def _is_earnings(row: dict) -> bool:
    form = row["form"].upper()
    return (form == "8-K" and "2.02" in (row["items"] or "")) or form == "6-K"


def releases(symbol: str, today: date, limit: int = RELEASES) -> list[dict]:
    """The newest earnings releases on EDGAR: [{filed, period, url, lines}]."""
    cik = edgar._cik_for(symbol)
    if not cik:
        return []
    edgar._filings_cache.delete(cik)        # kept 6 h there; a release is looked for within the hour
    oldest = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    out: list[dict] = []
    for row in edgar._recent_filings(cik, limit=200):
        if row["filed"] < oldest or len(out) >= limit:
            break
        if not _is_earnings(row):
            continue
        scored = []
        for url in edgar._release_candidates(cik, row["folder"], row["document"]):
            if url.endswith(".txt"):
                continue                    # the whole submission again, exhibits included
            lines = lines_of(_get(url))
            text = "\n".join(lines)
            score = edgar._release_score(text)
            if row["form"].upper() == "6-K" and _STATEMENTS.search(text):
                continue
            # Any 6-K is a candidate; only one with results and an outlook in it is a report.
            if score >= (4 if row["form"].upper() == "6-K" else 1):
                scored.append((score, url, lines))
        if not scored:
            continue
        scored.sort(key=lambda s: -s[0])
        lines, url = list(scored[0][2]), scored[0][1]
        for score, _, more in scored[1:MAX_DOCS]:       # a CFO commentary beside the release
            if score >= 3 and sum(map(len, lines)) + sum(map(len, more)) <= MAX_DOC_CHARS:
                lines += more
        size, keep = 0, []
        for s in lines:
            size += len(s)
            if size > MAX_DOC_CHARS:
                break
            keep.append(s)
        out.append({"filed": row["filed"], "form": row["form"], "url": url,
                    "index_url": row["index_url"], "lines": keep})
    return out


# ── what the model is asked ──────────────────────────────────────────────────

ASK = """You read a company's earnings release and tell a Thai investor what it says. They are not an
accountant and do not read English well. Below is the release, one numbered line each.

Answer with JSON only:
{{"period": "the quarter reported, as the company names it, e.g. FQ1 FY27 or Q3 2026",
 "next_period": "the quarter the guidance is for, or \\"\\"",
 "overview": [{{"th": "...", "ids": [12, 14]}}],
 "results": [{{"key": "revenue", "basis": "", "name": "รายได้", "value": "$63.61B", "prev": "$54.23B", "year_ago": "$13.64B", "ids": [20]}}],
 "guidance": [{{"key": "revenue", "basis": "", "scope": "quarter", "period": "FQ2 FY27", "name": "รายได้", "value": "$68.0B ± $1.5B", "ids": [70]}}],
 "outlook": [{{"th": "...", "ids": [18]}}],
 "watch": [{{"th": "...", "ids": [70]}}]}}

overview — 2 to 4 short sentences in plain Thai: how the quarter went as a whole, what drove it, what
  changed most. The first sentence alone must tell the main thing.
results — the figures that matter most for THIS company, at most 8, most important first: revenue, gross margin,
  operating income, EPS, cash flow, capex, then the segments or operating numbers the company itself puts
  forward. When both GAAP and non-GAAP are given take the one its guidance uses, and say it in "basis"
  ("GAAP" or "non-GAAP", "" when there is only one). prev = the quarter before, year_ago = the same quarter
  last year; "" when the release does not give it. Never work out a figure yourself.
guidance — EVERY figure the company gives about the future: next quarter, the full year, capex, tax rate,
  share count, volumes. Keep the range or ± exactly. scope = quarter | year | later. Same basis rule.
  [] when it gives none.
outlook — what the company says about the future in words, not figures (demand, supply, prices, customers,
  capacity, new products), at most 4 sentences. Say who says it: "บริษัทคาดว่า…". [] when nothing.
watch — 3 to 5 things to follow in the next report or before it, each one sentence: what to look at, and which
  fact in this release makes it matter (cite that fact). Concrete: a named figure, product, segment, contract
  or date. Do not predict, do not say good or bad for the share, never say buy, sell or hold.

key is one of: {keys}.
Rules for everything:
- Use only the lines below. Every item names in "ids" the lines it rests on, the lines with its figures included.
- Write figures the way a reader says them: $63.61B, $415M, 87.0%, $39.93. Convert "in millions" tables.
- Easy Thai, short sentences, Thai and English letters only. Explain a technical term in a few words the first time (gross margin =
  อัตรากำไรขั้นต้น). Keep product, segment and company names in English. Years in ค.ศ. No line numbers in the text.
- Skip legal boilerplate, buy-back arithmetic and reconciliation tables.
{again}
{company} · filed {filed}
{lines}
"""

CHECK = """Below are the numbered lines of a company's earnings release, then claims written in Thai from it.
For each claim decide whether the lines say it. A claim is WRONG when any part of it is not said by the lines:
a wrong figure, period, direction, unit or segment, a cause the company does not give, a plan told as done, a
forecast told as a result. A claim that tells the reader what to look at next is judged only on the facts it
states about this release. Wording, rounding and leaving things out are not wrong.

Answer with JSON only: {{"wrong": [{{"n": 3, "why": "short reason in English"}}]}} — [] when all stand.

LINES
{lines}

CLAIMS
{claims}
"""


def _numbered(lines: list[str]) -> str:
    return "\n".join(f"{i} {s}" for i, s in enumerate(lines))


# ── what code holds against the lines ────────────────────────────────────────

_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?|(?<=[A-Za-z$€£¥])\d[\d,]*(?:\.\d+)?")
_PERIOD = re.compile(r"(?i)(?:ไตรมาส(?:ที่)?\s*|ครึ่ง(?:ปี)?(?:แรก|หลัง)?\s*|\b[FH]?[QH])\d(?!\d)(?:[-/ ]*(?:FY|ปี|ค\.ศ\.)?\s*\d{2,4})?|\bFY\s*\d{2,4}|\b(?:19|20)\d\d\b")
_WORD = re.compile(r"[A-Za-z][A-Za-z&.\-]{2,}")
_TERMS = frozenset("""gaap non-gaap eps capex opex guidance gross margin operating income net revenue free cash flow
ebitda adjusted segment billion million usd fiscal year quarter cagr""".split())
#: Said in words in the release, in digits in Thai: "in five years", "a billion users".
_SAID = {w: float(n) for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
_SAID_RE = re.compile(r"(?i)\b(" + "|".join(_SAID) + r")\b|\ba (?=[mbtr]+illion\b)")
_FOREIGN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")      # the model slips into Chinese now and then
_ADVICE = re.compile(r"(ควร|น่า|แนะนำ(?:ให้)?)\s*(ซื้อ|ขาย|ถือ|สะสม|ลงทุน)")


def _numbers(text: str) -> list[tuple[float, int]]:
    """(value, decimals written) of every figure in a text."""
    out = []
    for m in _NUM.finditer(text):
        s = m.group(0).replace(",", "").rstrip(".")
        out.append((float(s), len(s.partition(".")[2])))
    return out


def _stands(value: float, decimals: int, source: list[tuple[float, int]]) -> bool:
    """The figure is in the source, as it is or in another unit (a table in thousands or millions)."""
    half = 0.5 * 10 ** -decimals * (1 + 1e-9)
    return any(abs(s / unit - value) <= (half if unit > 1 or d > decimals else 1e-9)
               for s, d in source for unit in (1, 1e3, 1e6, 1e9))


def problem(text: str, ids: list, lines: list[str], whole: str) -> Optional[str]:
    """Why a sentence or a figure may not be shown, or None. `whole` = the release in lower case."""
    if not text.strip():
        return "empty"
    good = [i for i in ids if isinstance(i, int) and 0 <= i < len(lines)] if isinstance(ids, list) else []
    if not good:
        return "no source line"
    if _FOREIGN.search(text):
        return "not Thai or English"
    if _ADVICE.search(text):
        return "gives advice"
    # The heading of a table sits above its rows, so the neighbours of a cited line count.
    near = sorted({j for i in good for j in range(max(0, i - 2), min(len(lines), i + 3))})
    said = " ".join(lines[j] for j in near)
    source = _numbers(said) + [(_SAID.get((m.group(1) or "one").lower(), 1.0), 0) for m in _SAID_RE.finditer(said)]
    for value, decimals in _numbers(_PERIOD.sub(" ", text)):
        if not _stands(value, decimals, source):
            return f"figure {value:g} is in none of its lines"
    for w in _WORD.findall(text):
        w = w.strip(".-&").lower()
        if len(w) > 2 and w not in _TERMS and w not in whole:
            return f"'{w}' is not in the release"
    return None


def _clean_ids(ids: object) -> list[int]:
    return sorted({i for i in ids if isinstance(i, int) and not isinstance(i, bool)})[:8] if isinstance(ids, list) else []


def _s(v: object, n: int) -> str:
    if not isinstance(v, (str, int, float)):
        return ""
    text = " ".join(str(v or "").split()).replace("新高", "สูงสุดใหม่")     # its one steady slip, "a record high"
    return re.sub(r"\( | \)", lambda m: m.group(0).strip(), text)[:n]


def sift(raw: dict, lines: list[str]) -> tuple[dict, list[str]]:
    """The answer with only what its lines carry, and what was thrown away and why."""
    whole = " ".join(lines).lower()
    out: dict = {"period": _s(raw.get("period"), 24), "next_period": _s(raw.get("next_period"), 24)}
    bad: list[str] = []
    for part, most in LIMITS.items():
        rows = []
        for r in raw.get(part) if isinstance(raw.get(part), list) else []:
            if not isinstance(r, dict):
                continue
            ids = _clean_ids(r.get("ids"))
            if part in ("overview", "outlook", "watch"):
                row = {"th": _s(r.get("th"), 420), "ids": ids}
                why = problem(row["th"], ids, lines, whole)
                told = row["th"]
            else:
                row = {"key": r.get("key") if r.get("key") in KEYS else "other",
                       "basis": r.get("basis") if r.get("basis") in ("GAAP", "non-GAAP") else "",
                       "name": _s(r.get("name"), 90), "value": _s(r.get("value"), 120), "ids": ids}
                if part == "results":
                    row.update(prev=_s(r.get("prev"), 40), year_ago=_s(r.get("year_ago"), 40))
                else:
                    row.update(period=_s(r.get("period"), 24),
                               scope=r.get("scope") if r.get("scope") in ("quarter", "year", "later") else "later")
                why = None if row["name"] else "no name"
                why = why or problem(row["value"], ids, lines, whole)
                why = why or problem(row["name"], ids, lines, whole)
                for k in ("prev", "year_ago"):      # a wrong comparison goes, the figure stays
                    if row.get(k) and problem(row[k], ids, lines, whole):
                        bad.append(f"{part}: {row['name']} {k} {row[k]}")
                        row[k] = ""
                told = f"{row['name']} {row['value']}"
            if why:
                bad.append(f"{part}: {told} — {why}")
            else:
                rows.append(row)
        out[part] = rows[:most]
    return out, bad


def _claim(part: str, r: dict) -> str:
    if part in ("overview", "outlook", "watch"):
        return ("[what to look at next] " if part == "watch" else "") + r["th"]
    basis = f" ({r['basis']})" if r["basis"] else ""
    if part == "guidance":
        return f"Company guidance for {r['period'] or r['scope']}: {r['name']}{basis} = {r['value']}"
    return (f"Reported this quarter: {r['name']}{basis} = {r['value']}"
            + (f"; the quarter before {r['prev']}" if r["prev"] else "")
            + (f"; a year ago {r['year_ago']}" if r["year_ago"] else ""))


def doubted(brief: dict, lines: list[str], ask: Callable[[str], str]) -> dict[tuple[str, int], str]:
    """(part, index) → why, for what a second reading finds the lines do not say."""
    where = [(part, i) for part in LIMITS for i in range(len(brief[part]))]
    if not where:
        return {}
    claims = "\n".join(f"{n} {_claim(p, brief[p][i])}" for n, (p, i) in enumerate(where))
    answer = json.loads(ask(CHECK.format(lines=_numbered(lines), claims=claims)))
    wrong = answer["wrong"]             # no such list = the check did not happen: raise, show nothing
    out = {}
    for w in wrong:
        n = w.get("n") if isinstance(w, dict) else w
        if isinstance(n, int) and 0 <= n < len(where):
            out[where[n]] = _s(w.get("why"), 160) if isinstance(w, dict) else ""
    return out


def write(symbol: str, release: dict, ask: Callable[[str], str]) -> dict:
    """One release told, checked twice, written again once when something failed. Raises when
    the model does not answer or nothing at all stands."""
    lines = release["lines"]
    best: Optional[dict] = None
    dropped: list[str] = []
    again = ""
    for _ in range(2):
        raw = json.loads(ask(ASK.format(keys=" ".join(KEYS), again=again, company=symbol,
                                        filed=release["filed"], lines=_numbered(lines))))
        if not isinstance(raw, dict):
            raise ValueError("the answer is not an object")
        brief, bad = sift(raw, lines)
        wrong = doubted(brief, lines, ask)
        bad += [f"{p}: {_claim(p, brief[p][i])} — {why}" for (p, i), why in wrong.items()]
        for part in LIMITS:
            brief[part] = [r for i, r in enumerate(brief[part]) if (part, i) not in wrong]
        if best is None or _filled(brief) > _filled(best):
            best, dropped = brief, bad
        if not bad:
            break
        again = "\nA first try was refused for these; write them right or leave them out:\n" + "\n".join(
            f"- {b}" for b in bad[:12]) + "\n"
    if not best or not (best["overview"] or best["results"]):
        raise ValueError("nothing in the answer stood against the release")
    cited = sorted({i for part in LIMITS for r in best[part] for i in r["ids"] if i < len(lines)})
    return {
        "v": VERSION, "symbol": symbol, "filed": release["filed"], "form": release["form"],
        "url": release["url"], "index_url": release["index_url"],
        "written_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "model": model_id(),
        **best, "lines": {str(i): lines[i][:400] for i in cited}, "dropped": dropped,
    }


def _filled(b: dict) -> int:
    return sum(len(b[p]) for p in LIMITS)


def _ask(prompt: str) -> str:
    key = macro_themes._setting("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    return macro_themes._post(key, prompt, think=False, timeout=240, model=model_id())[0]


# ── two releases side by side ────────────────────────────────────────────────

def _tight(value: str) -> str:
    """"ประมาณ $2.39B" as "~$2.39B": a table column is narrow."""
    return re.sub(r"(?:ประมาณ|ราว|approximately|about)\s*(?=[^\s\d]{0,3}\d)", "~", value)


def _currency(value: str) -> str:
    m = re.search(r"([A-Z]{0,3})\$|[€£¥₩]", value)
    return "" if m is None else "$" if m.group(0) in ("$", "US$") else m.group(0)


def joined(brief: dict, before: Optional[dict]) -> dict:
    """The brief as it is shown: each result beside the guidance the release before gave for this
    quarter, each guidance beside the same figure of the quarter just reported."""
    def look(rows: list[dict], like: dict) -> str:
        """The figure of the same key: same basis, else one side does not name its basis.
        TSMC reports in NT$ and guides in US$: two currencies are not put side by side."""
        key, basis = like["key"], like["basis"]
        same = [r for r in rows if r["key"] == key and key != "other"]
        hit = next((r for r in same if r["basis"] == basis), None)
        if hit is None and len(same) == 1 and "" in (basis, same[0]["basis"]):
            hit = same[0]
        return _tight(hit["value"]) if hit and _currency(hit["value"]) == _currency(like["value"]) else ""

    def quarter(b: Optional[dict]) -> list[dict]:
        return [g for g in (b or {}).get("guidance") or [] if g["scope"] == "quarter"]

    told = {r["key"]: r["basis"] for r in brief["results"]}
    guidance: list[dict] = []
    for g in brief["guidance"]:
        # GAAP and non-GAAP of one figure are one row: the basis the results are told in, the other beside it.
        twin = next((x for x in guidance if x["name"] == g["name"] and x["period"] == g["period"]
                     and {x["basis"], g["basis"]} == {"GAAP", "non-GAAP"}), None)
        if twin is None:
            guidance.append({**g, "also": ""})
            continue
        lead = told.get(g["key"]) or "non-GAAP"
        first, second = (g, twin) if g["basis"] == lead else (twin, g)
        same = first["value"] == second["value"]
        twin.update({**first, "ids": sorted({*first["ids"], *second["ids"]}),
                     "also": "" if same else f"{second['basis']} {second['value']}"})

    def cite(r: dict) -> dict:
        out = {k: _tight(v) if k in ("value", "prev", "year_ago", "also") else v for k, v in r.items() if k != "ids"}
        out["source"] = [brief["lines"][str(i)] for i in r["ids"] if str(i) in brief["lines"]]
        return out

    return {
        "symbol": brief["symbol"], "filed": brief["filed"], "url": brief["url"], "model": brief["model"],
        "period": brief["period"], "next_period": brief["next_period"],
        "overview": [cite(r) for r in brief["overview"]],
        "results": [{**cite(r), "guided": look(quarter(before), r)} for r in brief["results"]],
        "guidance": [{**cite(g), "now": look(brief["results"], g) if g["scope"] == "quarter" else ""}
                     for g in guidance],
        "outlook": [cite(r) for r in brief["outlook"]],
        "watch": [cite(r) for r in brief["watch"]],
    }


def short(e: dict) -> dict:
    """An event's brief in few words, for agents: {} when it has none."""
    b, g = e.get("brief"), e.get("guided")

    def rows(gs: list[dict]) -> list[str]:
        return [" ".join(x for x in (r["period"], r["name"], r["basis"], r["value"]) if x) for r in gs]

    if b:
        return {"earnings_brief": {
            "period": b["period"], "overview": [r["th"] for r in b["overview"]],
            "results": [f"{r['name']} {r['value']}" + (f" (guided {r['guided']})" if r["guided"] else "")
                        for r in b["results"]],
            "guidance": rows(b["guidance"]), "watch": [r["th"] for r in b["watch"]], "source_url": b["url"]}}
    if g:
        return {"company_guidance": {"said_on": g["filed"], "rows": rows(g["rows"]), "source_url": g["url"]}}
    return {}


# ── behind the request ───────────────────────────────────────────────────────

def _pull(symbol: str, today: Optional[date] = None) -> str:
    """Write what is missing for a symbol. Returns its state: ok · none (no release found)."""
    found = releases(symbol, today or date.today())
    if not found:
        return "none"
    have = {b["filed"] for b in held(symbol) if b.get("v") == VERSION}
    for r in found:
        if r["filed"] not in have:
            _save(write(symbol, r, _ask))
            logger.info("earnings brief written: %s %s", symbol, r["filed"])
    return "ok"


def _work() -> None:
    global _workers
    while True:
        with _lock:
            if not _queue:
                _workers -= 1
                return
            symbol = _queue.popleft()
        try:
            state = _pull(symbol)
        except Exception as exc:  # noqa: BLE001 — one symbol's failure must not stop the others
            logger.warning("earnings brief of %s failed: %s", symbol, exc)
            state = "failed"
        with _lock:
            _checked[symbol] = {"ts": time.time(), "state": state}
            _busy.discard(symbol)


def _want(symbol: str, fresh: bool) -> str:
    """Queue a symbol unless it was looked at a moment ago. Returns what to say meanwhile."""
    global _workers
    with _lock:
        if symbol in _busy:
            return "pending"
        last = _checked.get(symbol)
        if last and time.time() - last["ts"] < (RETRY_FRESH_S if fresh else RETRY_S):
            return "failed" if last["state"] == "failed" else "waiting"
        _busy.add(symbol)
        _queue.append(symbol)
        if _workers < WORKERS:
            _workers += 1
            threading.Thread(target=call_origin.carry(_work), daemon=True, name="earnings-briefs").start()
        return "pending"


def idle() -> bool:
    with _lock:
        return not _busy


def _reports(e: dict) -> bool:
    return e["kind"] == "EARNINGS" or (e["kind"] == "QDATE" and e["tag"] == "EARNINGS")


def _listed_as(e: dict, elsewhere: set[str]) -> str:
    """The ticker an event is about, "" when it is not a US listing. A Thai share is shown
    without its .BK, and OR, BH or DMT is another company on EDGAR: Yahoo's row says it in its id
    (co:EARNINGS:OR.BK:…), a row of the question calendar by `elsewhere`."""
    m = re.match(r"co:EARNINGS:(.+):\d{4}-\d\d-\d\d$", e["id"])
    symbol = (m.group(1) if m else e["symbol"] or "").upper()
    return symbol if covered(symbol) and (m or symbol not in elsewhere) else ""


def attach(events: list[dict], today: date, *, fetch: bool = True, elsewhere: Optional[set[str]] = None) -> dict:
    """Put on every earnings day what the company said: `brief` once it has reported, before that
    `guided` = its own guidance for that quarter. `brief_state` says why there is none. The
    answer never waits: what is missing is written behind the request and named in `pending`.
    `elsewhere` = the short names of the calendar's symbols listed outside the US."""
    on = enabled()
    pending: set[str] = set()
    told: set[tuple[str, str]] = set()
    # The user's own row of the question calendar comes first; Yahoo's row of the same day stays short.
    for e in sorted((e for e in events if _reports(e)), key=lambda e: e["kind"] != "QDATE"):
        symbol = _listed_as(e, elsewhere or set())
        if not symbol:
            continue
        day = date.fromisoformat(e["date"][:10])
        briefs = held(symbol)
        if day <= today:
            lo, hi = (day - timedelta(days=FILED_BEFORE)).isoformat(), (day + timedelta(days=FILED_AFTER)).isoformat()
            at = next((i for i, b in enumerate(briefs) if lo <= b["filed"] <= hi), None)
            if at is not None:
                if (symbol, briefs[at]["filed"]) not in told:
                    told.add((symbol, briefs[at]["filed"]))
                    before = briefs[at + 1] if at + 1 < len(briefs) else None
                    e["brief"] = joined(briefs[at], before)
                    # A restart between the two leaves the older release unwritten, and the
                    # results with no guidance to stand beside; an older shape is written again.
                    if (before is None or briefs[at]["v"] != VERSION) and on and fetch and (today - day).days <= EVENT_BACK_DAYS \
                            and _want(symbol, False) == "pending":
                        pending.add(symbol)
                continue
            age = (today - day).days
            if age > EVENT_BACK_DAYS:
                continue
            e["brief_state"] = (_want(symbol, age <= FRESH_DAYS) if on and fetch else "off" if not on else "waiting")
        else:
            newest = briefs[0] if briefs else None
            # Guidance is for the next report only: the one after it is not what the company spoke about.
            if newest and (day - date.fromisoformat(newest["filed"])).days <= 125:
                rows = [g for g in joined(newest, None)["guidance"] if g["scope"] == "quarter"]
                if rows:
                    e["guided"] = {"period": newest["next_period"], "filed": newest["filed"],
                                   "url": newest["url"], "rows": rows}
            elif not newest and on and fetch and (day - today).days <= EVENT_BACK_DAYS:
                if _want(symbol, False) == "pending":
                    pending.add(symbol)
        if e.get("brief_state") == "pending":
            pending.add(symbol)
    return {"ok": True, "on": on, "pending": sorted(pending)}
