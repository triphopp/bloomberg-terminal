"""What happened in a MACRO theme this week: a factual headline of at most 100 words.

`macro_themes.run` files every headline under a theme (`theme_labels.py`); this module
hands the headlines of ONE theme to the model and gets back sentences, each with the
numbers of the headlines it rests on. The first sentence tells the whole story by itself
(the tape shows it alone). Only headlines are read — no article text is kept here — so a
brief says what the headlines say and nothing else.

Two checks stand between the model and the page:
- Code (`checked`): a sentence goes when it cites nothing, when a figure in it — with its
  money, its % and its size — stands in no headline about the same thing, or when it names
  someone or something the theme's headlines do not name.
- A second reading (`doubted`), a call that sees only the sentences and the headlines they
  cite: it finds right words in a wrong relation ("oil cooled after the attacks" where it
  jumped). It holds every single claim of a sentence against them: asked for one verdict a
  sentence it missed 2 of the 5 sentences known to be wrong, claim by claim it caught all 5,
  twice, and doubted 0–1 of 6 right ones (2026-12-27, 71 live sentences). Measure again
  before changing CHECK or the model.
Faults go back to the model for a rewrite, which is checked the same way; what still fails
is left out. The names of the themes are held against their headlines too (`untrue_names`). The rest is cut at MAX_WORDS, whole sentences only. Nothing left → no brief, and
the page shows the theme's `about` as before. A wrong sentence can still pass: its headlines
are kept with it, so a reader can look.

Python, not Rust: a plain vendor call and text checks around it.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

MAX_WORDS = 100
TOO_LONG = f"over {MAX_WORDS} words"
MAX_LEAD_WORDS = 30
MAX_LINES = 150               # headlines of one theme sent, newest first
WORKERS = 4
REWRITES = 2

PROMPT = """You write the news desk's factual summary of one theme of the week, from its headlines alone.
A reader who saw none of the news must understand what happened from reading it once.

Theme: {name} — {about}
Today is {today}. Headlines are numbered, newest first, each with the day it was published.

Write 2 to 4 sentences, 40 to {target} words in all, never more.
- Sentence 1 is the whole story by itself, at most {lead} words: who did what, how much, when. It is also shown alone.
  It gives the state as of the newest headlines: nothing that a later headline overtakes
  (not "is weighing" when he has since said he will sign).
- The others add the facts that matter most: the figures, the cause the headlines give, what was
  decided, the latest state, what is scheduled next.
- Facts only: what happened, was decided, was published or was said. A forecast or an opinion
  only with the name of who holds it ("Goldman Sachs expects ..."), never as a fact. No adjectives of drama,
  no advice, no conclusion of your own, no cause the headlines do not state.
- Only what the headlines say. Copy figures and names as they are written there. If headlines
  disagree or the story moved during the week, give the latest state and say what changed.
- Say what a number measures ("core PCE inflation, 3.4% in November from a year earlier"). Explain a rare
  abbreviation in a word or two. Leave out a fact that needs a background the headlines do not give.
- The day beside a headline is when it was PUBLISHED; the event may be earlier. Give a date only when
  the headline itself gives it, or for a market move, a data release or a decision reported the same
  day. Otherwise give none. Never "today", "yesterday" or "recently", and add no year of your own.
- Leave out headlines that are about one stock pick, a list, or a question.
- Tell the news, not the coverage: never write "headlines", "reports said" or "was described as".
- Plain English, short sentences, past tense for what is over.
- "ids": the numbers of the headlines the sentence rests on, every one that holds a figure or a
  name you used. A sentence without them is thrown away.

Return JSON only: {{"sentences": [{{"text": "...", "ids": [<numbers>]}}]}}

Headlines:
{lines}
"""

CHECK = """You check a news summary against the headlines each sentence cites. Be strict about relations.
Split each sentence into its single claims (who did what; which figure belongs to which thing and which date; what came
before what; what caused what; who said or expects it) and hold each against the cited headlines.
A claim is "ok" when a headline says it in any words. The day in brackets is when the headline was published: it may be
used as the day of a market move, a release, a decision or a statement. Names and abbreviations may be spelled out.
A claim is not ok when no cited headline says it, when a figure is given to another thing or date than in the
headline ("X in March, then Y" is not "Y by March"), when the direction or the order is turned round, or when a
cause, a reaction or a purpose ("in response", "easing fears") is added that no headline states.
Two facts told side by side need no headline that joins them.
Return JSON only: {"checks": [{"n": <sentence number>, "claims": [{"claim": "<short>", "ok": true|false, "why": "<only when false, at most 15 words>"}]}]}

"""

NAME_CHECK = """A news desk gave one of this week's themes a short name. Below are the theme's headlines, newest first,
each with its day. Did what the name tells happen this week, by these headlines?
- The name may sum up several headlines, shorten, and put two events of the theme side by side.
- "happened" is false when the name tells an event as done that the headlines only expect, bet on, or place
  before this week ("Bank hikes" when traders only bet on a hike), when the direction is the opposite of what
  most of the headlines say, when the actor is another one, or when a figure is not in them.
- "Heads for", "set for", "vows", "split on" tell an expectation, a promise or a disagreement as what it is: true
  when the headlines hold it. A bill passes when a chamber or Congress passes it, signed or not.
- Otherwise it is true. Do not judge style.
Return JSON only: {{"why": "<at most 15 words>", "happened": true|false}}

Name: {name}
Headlines:
"""

#: A figure with what it is counted in: "$95.8 billion", "3.4%", "125bp".
_FIGURE = re.compile(r"([$¥€£]?)\s?(\d+(?:,\d{3})*(?:\.\d+)?)"
                     r"(?:\s?(%|percent\b|per cent\b|bps?\b|basis points?\b|trillion\b|billion\b|million\b|tn\b|bn\b|mn\b|[tbmk]\b))?", re.I)
_UNITS = {"%": r"(?:%|percent\b|per cent\b|pct\b)", "b": r"(?:billion\b|bn\b|b\b)", "t": r"(?:trillion\b|tn\b|t\b)",
          "m": r"(?:million\b|mn\b|m\b)", "k": r"(?:k\b|thousand\b)", "bp": r"(?:bps?\b|basis points?\b)"}
_WORDS = {str(n): w for n, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
#: A run of capitalised words: "Kevin Warsh", "Goldman Sachs", "Governor Ueda".
_NAME = re.compile(r"[A-Z][A-Za-z]*(?: [A-Z][A-Za-z]*)*")
_COVERAGE = re.compile(r"\bheadlines\b", re.I)      # "headline PCE" is a measure
#: Capitalised without naming anyone the headlines would have to name.
_FREE = frozenset("""
january february march april may june july august september october november december
jan feb mar apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday
saturday sunday christmas the and u s us american america federal reserve fed
bank chair chairman governor president
""".split())


def build_prompt(theme: dict, rows: list[dict], today: datetime) -> str:
    lines = "\n".join(f"{i}. [{_day(r)}] {r['title']}" for i, r in enumerate(rows, 1))
    return PROMPT.format(name=theme["name"], about=theme.get("about", ""), lines=lines, target=85,
                         lead=MAX_LEAD_WORDS, today=today.strftime("%a %d %b %Y"))


def _day(row: dict) -> str:
    try:
        return datetime.strptime(str(row.get("at") or "")[:10], "%Y-%m-%d").strftime("%a %d %b")
    except ValueError:
        return "?"


def _plain(text: str) -> str:
    return text.replace("’", "'").replace("‑", "-").replace("–", "-").lower()


def _line(row: dict) -> str:
    return _plain(f"{row['title']} [{_day(row)}]")


def _unit(word: str) -> str:
    word = word.lower()
    if word.startswith(("bp", "basis")):
        return "bp"
    return "%" if word.startswith("per") else word[:1]


def _has_figure(sign: str, fig: str, unit: str, line: str) -> bool:
    """The figure as written, in the same money and the same size: $95.8 billion is not
    ¥95.8 billion."""
    if re.search(rf"(?<![\d.,]){re.escape(sign)}\s?{re.escape(fig)}(?![.,]?\d)"
                 + (rf"[\s-]?{_UNITS[_unit(unit)]}" if unit else ""), line):
        return True
    return not sign and not unit and fig in _WORDS and bool(re.search(rf"\b{_WORDS[fig]}\b", line))


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]{4,}", _plain(text))}


def problem(text: str, cited: list[dict], rows: list[dict], year: int = 0) -> str | None:
    """Why this sentence may not be shown, or None. A figure that stands in another headline
    of the theme about the same thing (two words shared) adds that headline to `cited`:
    the model often leaves one out."""
    if not cited:
        return "cites no headline"
    if _COVERAGE.search(text):
        return "talks about the coverage, not the news"
    for sign, fig, unit in _FIGURE.findall(text):
        if any(_has_figure(sign, fig, unit, _line(r)) for r in cited):
            continue
        # "This year" may be written as its number; a year nobody wrote may not.
        if fig == str(year) and any(re.search(r"\bthis year|\byear to date|\byearly?\b", _line(r)) for r in cited):
            continue
        more = next((r for r in rows if _has_figure(sign, fig, unit, _plain(r["title"]))
                     and len(_stems(r["title"]) & _stems(text)) >= 2), None)
        if more is None:
            return f"'{sign}{fig}{unit and ' ' + unit}' is in no headline about this"
        cited.insert(0, more)
    everything = " ".join(_line(r) for r in rows)
    # The first word of the sentence is capitalised whatever it is.
    for name in _NAME.findall(text.split(" ", 1)[-1]):
        # One word of the run is enough: headlines write "Warsh" for "Kevin Warsh". And
        # "Chinese" is told by "China": four letters of a word are enough.
        words = [w for w in _plain(name).split(" ") if w not in _FREE]
        if words and not any(re.search(rf"\b{w[:4] if len(w) > 4 else w}", everything) for w in words):
            return f"'{name}' is in no headline of the theme"
    return None


def checked(raw: str, rows: list[dict], year: int) -> tuple[list[dict], list[str]]:
    """([{text, sources: [title]}], why sentences were thrown away)."""
    try:
        got = json.loads(raw).get("sentences")
    except (ValueError, AttributeError):
        return [], ["not the JSON asked for"]
    out, notes, words = [], [], 0
    for s in got if isinstance(got, list) else []:
        text = re.sub(r"\s+", " ", str((s or {}).get("text") or "")).strip() if isinstance(s, dict) else ""
        if not text:
            continue
        ids = s.get("ids") if isinstance(s.get("ids"), list) else []
        cited = [rows[i - 1] for i in dict.fromkeys(ids) if type(i) is int and 1 <= i <= len(rows)]
        why = problem(text, cited, rows, year)
        n = len(text.split())
        if why is None and words + n > MAX_WORDS:
            why = TOO_LONG
        if why:
            notes.append(f"{why}: {text}")
            continue
        words += n
        out.append({"text": text, "sources": [r["title"] for r in cited][:5]})
    return out, notes


def doubted(call, brief: list[dict], rows: list[dict]) -> dict[int, str]:
    """{index of a sentence: why} — those a second reading does not find in their headlines."""
    line = {r["title"]: f"- [{_day(r)}] {r['title']}" for r in reversed(rows)}
    raw = call(CHECK + "\n\n".join(
        f"Sentence {i}: {b['text']}\nCites:\n" + "\n".join(line[t] for t in b["sources"])
        for i, b in enumerate(brief, 1)))
    got = {c["n"]: c["claims"] for c in json.loads(raw)["checks"]}
    out = {}
    for i in range(1, len(brief) + 1):
        if not got.get(i) or not all(type(c.get("ok")) is bool for c in got[i]):
            raise ValueError("a sentence was left unread")
        bad = [str(c.get("why") or c.get("claim") or "not in its headlines") for c in got[i] if not c["ok"]]
        if bad:
            out[i - 1] = "; ".join(bad)
    return out


def _passed(call, raw: str, rows: list[dict], year: int) -> tuple[list[dict], list[str], bool]:
    """(what may be shown, faults, does the sentence meant to stand alone still stand)."""
    brief, notes = checked(raw, rows, year)
    if not brief:
        return brief, notes, False
    bad = doubted(call, brief, rows)
    kept = [b for i, b in enumerate(brief) if i not in bad]
    first = re.sub(r"\s+", " ", str(json.loads(raw)["sentences"][0].get("text") or "")).strip()
    return (kept, notes + [f"{why}: {brief[i]['text']}" for i, why in bad.items()],
            bool(kept) and kept[0]["text"] == first)


def write(call, theme: dict, rows: list[dict], today: datetime) -> tuple[list[dict], list[str]]:
    """The brief of one theme. `rows` = its headlines, newest first: {title, at}. One rewrite
    for a fault, another only while the first sentence, which the tape shows alone, is lost."""
    rows = rows[:MAX_LINES]
    if not rows:
        return [], []
    prompt = build_prompt(theme, rows, today)
    raw = call(prompt)
    brief, faults, leads = _passed(call, raw, rows, today.year)
    notes = list(faults)
    for go in range(REWRITES):
        if all(n.startswith(TOO_LONG) for n in faults) or (go and leads):     # too long is no fault
            break
        raw = call(prompt + "\nYour last answer:\n" + raw + "\nFaults found in it:\n- " + "\n- ".join(faults)
                   + "\nWrite the whole answer again: mend or leave out what is faulty, keep the rest as it is.\n"
                     "Sentence 1 must still tell the main event by itself; say less in it if need be.\n")
        again, faults, stands = _passed(call, raw, rows, today.year)
        notes += faults
        if again and (stands or not leads):
            brief, leads = again, stands
    return brief, notes


def untrue_names(call, themes: list[dict], rows_of: dict[str, list[dict]]) -> dict[str, str]:
    """{theme name: why} — names that tell an event their headlines do not. One call a name."""
    def one(theme: dict) -> str | None:
        rows = rows_of.get(theme["name"], [])[:MAX_LINES]
        if not rows:
            return None
        got = json.loads(call(NAME_CHECK.format(name=theme["name"])
                              + "\n".join(f"- [{_day(r)}] {r['title']}" for r in rows)))
        return str(got.get("why") or "not in its headlines") if got.get("happened") is False else None

    with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="theme-name") as pool:
        return {t["name"]: why for t, why in zip(themes, pool.map(one, themes)) if why}


def write_all(call, themes: list[dict], rows_of: dict[str, list[dict]],
              today: datetime) -> dict[str, tuple[list[dict], list[str]]]:
    """{theme name: (brief, notes)}. A theme whose call failed has an empty brief."""
    def one(theme: dict):
        try:
            return write(call, theme, rows_of.get(theme["name"], []), today)
        except Exception as exc:  # noqa: BLE001 - the theme stands without its brief
            return [], [f"no answer ({type(exc).__name__})"]

    with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="theme-brief") as pool:
        return dict(zip([t["name"] for t in themes], pool.map(one, themes)))
