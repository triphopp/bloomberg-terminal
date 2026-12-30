"""Macro themes — what the MACRO newswire was about, week by week.

Each run starts from nothing: the last seven days of archived MACRO headlines
(news_archive, origin "macro") go to DeepSeek (`MACRO_THEMES_MODEL`, default
deepseek-flash), which designs the themes those headlines hold — a name, a
one-sentence "about", a "scope", keywords. No theme is written in this code; the set of
one run may differ from the next, and that is the point: the tab says what happened, the
history says what happened each week before. A name tells the event ("US, China extend
trade truce"), not the subject area; a figure in it must stand in a headline about the
same thing, else the plain topic is shown instead (`usable_name`).

What happened in a theme is told by its `brief` (`theme_briefs.py`, 2026-12-27): a factual
headline of at most 100 words written from the theme's own headlines, each sentence kept
with the headlines it rests on and checked against them in code.

Which headline belongs to which theme is read by the model too, one headline at a time
(`theme_labels.py`, 2026-12-27): ONE theme, "other", or "not macro" — the last is left out
of every share. Counting the labels is plain code. Measured on 180 random headlines of
the week of 2026-12-20, labelled by hand first: a theme given was right 67 of 70 times
(keywords 39 of 48), and 61 of the 63 headlines of a theme were found (keywords 35).

Keywords stand in until a headline has been read, and when the model does not answer: a
whole word (a trailing "s"/"es" allowed, spaces or hyphens between the words of a
phrase), the longest match decides (`by_words`). `validate()` throws out what
breaks a rule before anything is shown — a generic word ("ceo", "fund"), a word in no
headline or in half of them, a word offered under two themes, a word another keyword of
the theme already finds, a theme with fewer than three headlines.

The user may drop a keyword (it is never proposed again: `rejected`) or hide a theme
for the rest of the week, and may switch the whole thing OFF (`set_power`): no model
call, no strip on the tab. Switching it back ON runs at once when the last run is old.

Files, never a table (under `<SYNC_DIR>/news-themes/` beside the archive, so both
machines see the same; local twin `backend/cache/news-themes/`):

    themes.json             the current themes, on/off, rejected words, the last run
    runs/<YYYY-MM-DD>.json  each run: headlines sent, the model's raw answer, the themes
                            kept with how many headlines each found, what was dropped
                            and why, token usage — this is the weekly history

Weekly while ON: a background thread runs it on Saturday or Sunday (UTC — DeepSeek's
off-peak price), on the machine that holds the news-archive lease, when the last good
run is six days old. `MACRO_THEMES=off` in backend/.env stops it for good.
Only public headlines are sent — nothing of the book or the theses.
Theme share is context — what the newswire is busy with — never a signal.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

import news_archive
import theme_briefs
import theme_labels
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

SUBDIR = "news-themes"
LOCAL_ROOT = Path(__file__).resolve().parent / "cache" / "news-themes"
ENV_FILE = Path(__file__).resolve().parent / ".env"
API_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"

WEEK_DAYS = 7
MAX_HEADLINES = 2000
MAX_THEMES = 12
MAX_KW_PER_THEME = 8
MAX_NAME = 40
MIN_EXAMPLES = 3              # headlines a theme must hold
BROAD_SHARE = 0.5             # a keyword in more of the week's headlines tells nothing apart
EXAMPLES_KEPT = 3
RUN_WEEKDAYS = (5, 6)         # Saturday, Sunday (UTC)
RUN_EVERY_S = 6 * 86400
RETRY_AFTER_FAIL_S = 6 * 3600
CHECK_EVERY_S = 3600
STARTUP_DELAY_S = 300
COUNTS_TTL_S = 600
COUNTS_PENDING_TTL_S = 60     # while headlines of the week still wait for their label
HISTORY_MAX = 52

#: Words that need another word to say what they are about ("CEO of what?").
GENERIC = frozenset("""
ceo cfo chief fund funds investment investments investor investors deal deals market markets
stock stocks share shares economy economic growth price prices sales report reports data etf
etfs attack attacks company companies firm firms bank banks billion million trillion plan plans
news update week today year month new policy rate rates risk risks business global world
trade trading money cash tech technology analyst analysts outlook forecast record high low
10-q 10-k earnings results quarter
""".split())

_KW_OK = re.compile(r"^[a-z0-9][a-z0-9 &.'/-]*[a-z0-9]$")

_lock = threading.RLock()
_run_lock = threading.Lock()
_counts_cache: dict = {}
_state: dict = {"running": False, "last_check": None, "check_error": None}
_started = False


# ── where + settings ──────────────────────────────────────────────────────────

def root() -> Path:
    """Beside the news archive on the shared folder, else the local cache."""
    base = news_archive.drive_root()
    return (base.parent / SUBDIR) if base is not None else LOCAL_ROOT


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _setting(name: str, default: str = "") -> str:
    """Environment first, then backend/.env read now (works without a restart)."""
    value = os.getenv(name)
    if not value:
        try:
            from dotenv import dotenv_values
            value = dotenv_values(ENV_FILE).get(name)
        except Exception:  # noqa: BLE001
            value = None
    return (value or default).strip()


def enabled() -> bool:
    """MACRO_THEMES=off in the environment: never runs, whatever the switch says."""
    return _setting("MACRO_THEMES", "auto").lower() not in ("off", "0", "false", "no")


def model_id() -> str:
    return _setting("MACRO_THEMES_MODEL", DEFAULT_MODEL)


def thinking() -> bool:
    """Flash thinks before it answers by default. Measured 2026-12-10 on 120 headlines:
    with thinking it found the themes the week held (crypto, BoJ / yen); with it off it
    found none and named a word no headline had."""
    return _setting("MACRO_THEMES_THINKING", "on").lower() not in ("off", "0", "false", "no")


def has_key() -> bool:
    return bool(_setting("DEEPSEEK_API_KEY"))


# ── keywords ──────────────────────────────────────────────────────────────────

def norm_kw(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _kw_pattern(kw: str) -> str:
    return r"[\s-]+".join(re.escape(w) for w in kw.split(" ")) + r"(?:e?s)?"


def matcher(keywords) -> re.Pattern | None:
    """One regex over the keywords, or None for none. Twin: views/news/macro-themes.ts."""
    kws = sorted({norm_kw(k) for k in keywords if norm_kw(k)}, key=len, reverse=True)
    if not kws:
        return None
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(_kw_pattern(k) for k in kws) + r")(?![a-z0-9])")


def hits(rx: re.Pattern | None, titles: list[str]) -> list[int]:
    if rx is None:
        return []
    return [i for i, t in enumerate(titles) if rx.search((t or "").lower())]


def keyword_problem(kw: str) -> str | None:
    """Why a keyword cannot be used on its own, or None."""
    if kw == "ai":
        return None
    if len(kw) < 3:
        return "shorter than 3 characters"
    if len(kw) > 40 or len(kw.split(" ")) > 4:
        return "longer than 4 words"
    if not _KW_OK.match(kw):
        return "characters a keyword cannot have"
    if kw in GENERIC:
        return "generic — needs another word to say what it is about"
    return None


# ── the file ──────────────────────────────────────────────────────────────────

def empty_doc() -> dict:
    return {"v": 2, "on": True, "updated": None, "last_run": None, "period": None,
            "themes": [], "hidden": [], "rejected": []}


def _migrate(doc: dict) -> dict:
    """v1 (2026-12-10 morning: seed themes + pending review) → v2. The seed was the
    code's choice, so it is not carried: only the words the user rejected and the last run."""
    out = empty_doc()
    out["last_run"] = doc.get("last_run")
    out["rejected"] = sorted({norm_kw(k["kw"]) for t in doc.get("themes", []) for k in t.get("keywords", [])
                              if isinstance(k, dict) and k.get("status") == "rejected"})
    return out


def load() -> dict:
    path = root() / "themes.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("themes"), list):
            if doc.get("v") != 2:
                return _migrate(doc)
            base = empty_doc()
            base.update(doc)
            return base
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        logger.warning("macro themes: %s unreadable (%s)", path, exc)
    return empty_doc()


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


def save(doc: dict) -> None:
    doc["updated"] = _iso(_utcnow())
    _atomic_write(root() / "themes.json", json.dumps(doc, ensure_ascii=False, indent=1))
    _counts_cache.clear()


def shown_themes(doc: dict) -> list[dict]:
    """[{name, about, brief, keywords}] — what is counted: the run's themes minus what the user
    hid, minus words the user rejected since the run."""
    hidden = set(doc.get("hidden") or [])
    rejected = set(doc.get("rejected") or [])
    out = []
    for t in doc.get("themes") or []:
        if t["name"] in hidden:
            continue
        kws = [k for k in t.get("keywords", []) if norm_kw(k) not in rejected]
        if kws:
            out.append({"name": t["name"], "about": t.get("about", ""), "brief": t.get("brief") or [],
                        "keywords": kws})
    return out


# ── the week's headlines ──────────────────────────────────────────────────────

def week_rows(days: int = WEEK_DAYS, today: datetime | None = None) -> list[dict]:
    """[{title, at}] — MACRO headlines archived in the last `days` UTC days, newest first, one per
    headline id, at most MAX_HEADLINES."""
    now = today or _utcnow()
    seen: set[str] = set()
    rows: list[tuple[str, str]] = []
    for back in range(days):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        try:
            day_rows = news_archive.read_day("raw", day)
        except Exception as exc:  # noqa: BLE001
            logger.info("macro themes: %s unreadable (%s)", day, news_archive.error_label(exc))
            continue
        for r in day_rows:
            if r.get("origin") != "macro":
                continue
            hid, title = r.get("id"), (r.get("title") or "").strip()
            if not title or hid in seen:
                continue
            seen.add(hid)
            rows.append((r.get("published_at") or r.get("first_seen") or "", title))
    rows.sort(key=lambda x: x[0], reverse=True)
    return [{"title": t, "at": at} for at, t in rows[:MAX_HEADLINES]]


# ── the model ─────────────────────────────────────────────────────────────────

def build_prompt(titles: list[str], rejected: list[str]) -> str:
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
    return f"""You read one week of macro-market headlines and say what the week was about.
Design the themes these headlines hold, starting from nothing: {MAX_THEMES // 2} to {MAX_THEMES} themes, the busiest first.
Only themes of the economy, policy, markets, trade, commodities, currencies or an industry: articles
about one stock as an investment (a pick, a rating, "is it too late to buy"), personal finance and
lifestyle are no theme, however many there are. Another reader then files every headline under one
theme by your "about" and "scope", so themes must not overlap: when two would share most of their
headlines, make them one.

For each theme:
- "name": what HAPPENED this week, as a newspaper would put it on a ticker: who or what + the verb,
  3 to 6 words, at most {MAX_NAME} characters, sentence case, plain words. Name the event, not the subject
  area: "Coffee hits record on drought" and not "Coffee & crop prices"; "Turkey holds rates" and not
  "Turkish policy cycle" (examples of form, not of this week's news). No "&" or "/" gluing two subjects, no hype ("soars", "crushed") the
  headlines do not carry. The direction and any figure must be what the headlines say at the END of
  the week, and a figure must stand in the headlines as you write it. When the headlines disagree on
  the direction, say that they are split: "Growers split on coffee". Never a question.
- "topic": the subject in 2 to 3 words ("Fed policy", "Crude oil"), for when the name cannot be used.
- "about": one sentence, what happened.
- "scope": one sentence, which headlines belong and which near ones do not.
- "keywords": up to {MAX_KW_PER_THEME}, used only until a new headline has been read, so each must on its own tell
  the theme: a 2-3 word phrase, or a single word that is a proper noun (nvidia, opec) or has one
  meaning in finance (fomc, cpi, bitcoin). Never a generic word ("ceo", "fund", "market", "stocks",
  "economy", "prices", "s&p 500"). A keyword belongs to one theme and appears in a headline below.
- "example_ids": the numbers of 5 headlines it holds. Each theme needs >= {MIN_EXAMPLES}.

Keywords the user rejected (never use): {json.dumps(sorted(rejected), ensure_ascii=False)}

Return JSON only:
{{"themes": [{{"name": "...", "topic": "...", "about": "...", "scope": "...", "keywords": ["..."], "example_ids": [<headline numbers>]}}]}}

Headlines:
{numbered}
"""


def call_model(prompt: str) -> tuple[str, dict, str]:
    """(answer text, token usage, model that answered). Raises on any failure."""
    key = _setting("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    return _post(key, prompt, think=thinking(), timeout=600)


def call_quick(prompt: str) -> str:
    """Labels and briefs: no thinking. Labels were as right as with it on the 180 headlines, 2 s
    against 39; briefs kept more checked sentences without it, 5 s against 51."""
    key = _setting("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    return _post(key, prompt, think=False, timeout=120)[0]


def _post(key: str, prompt: str, *, think: bool, timeout: int, model: str = "") -> tuple[str, dict, str]:
    body: dict = {
        "model": model or model_id(), "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}],
    }
    if not think:
        body["thinking"] = {"type": "disabled"}
    r = requests.post(f"{API_BASE}/chat/completions", json=body, timeout=timeout,
                      headers={"Authorization": f"Bearer {key}"})
    if r.status_code != 200:
        raise RuntimeError(f"DeepSeek HTTP {r.status_code}")
    d = r.json()
    content = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return content, d.get("usage") or {}, d.get("model") or body["model"]


LABELS = theme_labels.Labeller(call_quick, model_id)


# ── validation ────────────────────────────────────────────────────────────────

_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NUMBER_WORDS = {str(n): w for n, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}


def usable_name(name: str, titles: list[str]) -> bool:
    """May this name be shown: 3 to MAX_NAME characters, and every figure in it stands in a
    headline that has the name's first word too — "Oil drops 2%" is not backed by gold
    dropping 2% ("6 months" matches "Six Months")."""
    if "?" in name:                # a name says what happened, it does not ask
        return False
    if not 3 <= len(name) <= MAX_NAME or name.lower() in (theme_labels.OTHER, theme_labels.NOT_MACRO):
        return False
    first = next(iter(re.findall(r"[a-z]{3,}", name.lower())), "")
    for fig in _FIGURE.findall(name):
        word = rf"|\b{_NUMBER_WORDS[fig]}\b" if fig in _NUMBER_WORDS else ""
        rx = re.compile(rf"(?<![\d.,]){re.escape(fig)}(?![.,]?\d){word}")
        if not any(rx.search(t.lower()) and first in t.lower() for t in titles):
            return False
    return True


def validate(raw: object, titles: list[str], rejected: list[str] | tuple = ()) -> tuple[list[dict], list[str]]:
    """The themes that may be shown, and why the rest was dropped.

    theme = {name, about, scope, keywords: [str], headlines: n, examples: [title]}, busiest
    first. `headlines` and `examples` are the keywords' here; `run` replaces them by the labels'."""
    notes: list[str] = []
    if not isinstance(raw, dict):
        return [], ["answer is not a JSON object"]
    items = raw.get("themes")
    if not isinstance(items, list):
        items = raw.get("new_themes") if isinstance(raw.get("new_themes"), list) else []
    n = len(titles) or 1
    banned = {norm_kw(k) for k in rejected}

    offered: dict[str, int] = {}
    for t in items:
        for w in (t.get("keywords") if isinstance(t, dict) and isinstance(t.get("keywords"), list) else []):
            offered[norm_kw(w)] = offered.get(norm_kw(w), 0) + 1

    used: set[str] = set()
    names: set[str] = set()
    out: list[dict] = []
    for t in items[:MAX_THEMES]:
        if not isinstance(t, dict):
            continue
        name = re.sub(r"\s+", " ", str(t.get("name") or "")).strip()
        about = re.sub(r"\s+", " ", str(t.get("about") or "")).strip()[:240]
        scope = re.sub(r"\s+", " ", str(t.get("scope") or "")).strip()[:320]
        topic = re.sub(r"\s+", " ", str(t.get("topic") or "")).strip()
        if not usable_name(name, titles) and usable_name(topic, titles):
            notes.append(f"theme '{name}': too long, or a figure no headline has — shown as '{topic}'")
            name = topic
        if not usable_name(name, titles) or name.lower() in names:
            notes.append(f"theme '{name}': empty, too long, a figure no headline has, or a repeated name — dropped")
            continue
        kept: list[str] = []
        for w in (t.get("keywords") if isinstance(t.get("keywords"), list) else [])[:MAX_KW_PER_THEME]:
            kw = norm_kw(w)
            if not kw:
                continue
            why = keyword_problem(kw)
            if why is None and kw in banned:
                why = "rejected by the user"
            if why is None and (offered.get(kw, 0) > 1 or kw in used):
                why = "offered under more than one theme"
            if why is None:
                covered = matcher(kept)
                if covered is not None and covered.search(kw):
                    why = "adds nothing — another keyword of the theme already finds it"
            found = hits(matcher([kw]), titles) if why is None else []
            if why is None and not found:
                why = "in no headline"
            if why is None and len(found) > BROAD_SHARE * n and n >= 20:
                why = f"too broad — in {len(found)} of {n} headlines"
            if why:
                notes.append(f"'{name}': '{kw}' dropped — {why}")
                continue
            kept.append(kw)
        found = hits(matcher(kept), titles)
        if len(found) < MIN_EXAMPLES:
            notes.append(f"theme '{name}': its keywords find {len(found)} headlines (< {MIN_EXAMPLES}) — dropped")
            continue
        used.update(kept)
        names.add(name.lower())
        out.append({"name": name, "topic": topic, "about": about, "scope": scope, "keywords": kept, "headlines": len(found),
                    "examples": [titles[i] for i in found[:EXAMPLES_KEPT]]})
    out.sort(key=lambda x: -x["headlines"])
    return out, notes


# ── one run ───────────────────────────────────────────────────────────────────

def _true_names(themes: list[dict], rows_of: dict[str, list[dict]], titles: list[str]) -> tuple[dict, list[str]]:
    """({old name: topic}, notes): a theme takes its topic for a name when the name tells what
    its headlines do not ("Fed hikes" in a week the Fed did not)."""
    try:
        untrue = theme_briefs.untrue_names(lambda p: call_quick(p), themes, rows_of)
    except Exception as exc:  # noqa: BLE001 - names stand as `usable_name` left them
        return {}, [f"names not read against their headlines ({type(exc).__name__})"]
    new, notes, taken = {}, [], {t["name"].lower() for t in themes}
    for t in themes:
        old, topic = t["name"], t.get("topic", "")
        if old in untrue and usable_name(topic, titles) and topic.lower() not in taken:
            notes.append(f"theme '{old}': {untrue[old]} — shown as '{topic}'")
            taken.add(topic.lower())
            t["name"] = new[old] = topic
    return new, notes


def run(*, reason: str = "manual") -> dict:
    """One pass: the week's headlines → new themes, replacing the old ones."""
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "error": "a run is already going"}
    _state["running"] = True
    started = _utcnow()
    record: dict = {"at": _iso(started), "reason": reason, "model": model_id(), "ok": False}
    try:
        rows = week_rows()
        titles = [r["title"] for r in rows]
        record["headlines"] = len(titles)
        if len(titles) < 20:
            raise RuntimeError(f"only {len(titles)} MACRO headlines archived this week")
        with _lock:
            rejected = list(load().get("rejected") or [])
        content, usage, answered_by = call_model(build_prompt(titles, rejected))
        record.update(model=answered_by, usage=usage)
        try:
            raw = json.loads(content)
        except ValueError:
            raw = None
        themes, notes = validate(raw, titles, rejected)
        if not themes:
            raise RuntimeError("the answer held no theme that passed the rules")
        dropped = len(notes)
        try:
            labels = LABELS.label_all(themes, titles)
        except Exception as exc:  # noqa: BLE001 - the themes stand; keywords count them
            logger.warning("macro themes: labels failed (%s)", type(exc).__name__)
            labels = [None] * len(titles)
        filed = [lb or by_words(themes, t) for lb, t in zip(labels, titles)]
        rows_of = {t["name"]: [r for r, name in zip(rows, filed) if name == t["name"]] for t in themes}
        renamed, why = _true_names(themes, rows_of, titles)
        notes += why
        labels, filed = ([renamed.get(x, x) for x in names] for names in (labels, filed))
        rows_of = {renamed.get(name, name): held for name, held in rows_of.items()}
        for t in themes:
            mine = [title for title, name in zip(titles, filed) if name == t["name"]]
            t.update(headlines=len(mine), examples=mine[:EXAMPLES_KEPT])
        themes.sort(key=lambda t: -t["headlines"])
        briefs = theme_briefs.write_all(
            lambda p: call_quick(p), themes, rows_of, started)
        for t in themes:
            t["brief"], why = briefs[t["name"]]
            notes += [f"brief of '{t['name']}': {w}" for w in why]
        LABELS.seed(themes, titles, labels)       # kept by name and order: both just changed
        names = {t["name"] for t in themes}
        macro = sum(name != theme_labels.NOT_MACRO for name in filed)
        period = {"from": (started - timedelta(days=WEEK_DAYS - 1)).strftime("%Y-%m-%d"),
                  "to": started.strftime("%Y-%m-%d"), "headlines": len(titles), "macro": macro,
                  "covered": sum(name in names for name in filed)}
        record.update(ok=True, themes=len(themes), dropped=dropped,
                      briefs=sum(bool(t["brief"]) for t in themes),
                      seconds=round((_utcnow() - started).total_seconds(), 1))
        with _lock:
            doc = load()
            doc.update(themes=themes, hidden=[], period=period, last_run=record)
            save(doc)
        _write_run(started, {**record, "period": period, "themes": themes, "notes": notes,
                             "titles": titles, "labels": labels, "raw": content})
        logger.info("macro themes: run ok — %s themes, %s of %s macro headlines in a theme, %s dropped",
                    len(themes), period["covered"], macro, dropped)
        return record
    except Exception as exc:  # noqa: BLE001
        record["error"] = str(exc) if isinstance(exc, RuntimeError) else news_archive.error_label(exc)
        logger.warning("macro themes: run failed (%s)", record["error"])
        try:
            with _lock:
                doc = load()
                doc["last_run"] = record
                save(doc)
        except Exception as err:  # noqa: BLE001
            logger.warning("macro themes: last_run not saved: %s", err)
        return record
    finally:
        _state["running"] = False
        _run_lock.release()


def _write_run(when: datetime, payload: dict) -> None:
    path = root() / "runs" / f"{when.strftime('%Y-%m-%d')}.json"
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=1))


def history(limit: int = 12) -> list[dict]:
    """Past runs, newest first: period, headlines, themes with their headline counts."""
    folder = root() / "runs"
    out = []
    for path in sorted(folder.glob("*.json"), reverse=True)[: max(1, min(limit, HISTORY_MAX))]:
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warn_unless_absent(logger, exc, "a week of history unreadable")
            continue
        themes = d.get("themes")
        if not isinstance(themes, list) or not themes or "headlines" not in themes[0]:
            continue                      # a v1 run file (keyword proposals, not themes)
        out.append({"at": d.get("at"), "model": d.get("model"), "period": d.get("period"),
                    "themes": [{"name": t["name"], "about": t.get("about", ""), "brief": t.get("brief") or [],
                                "keywords": t.get("keywords", []),
                                "headlines": t.get("headlines", 0)} for t in themes]})
    return out


# ── the user ──────────────────────────────────────────────────────────────────

def drop(theme: str, keyword: str | None) -> dict:
    """keyword → rejected for good (never proposed again); no keyword → the theme is
    hidden until the next run. Returns the new file."""
    with _lock:
        doc = load()
        if not any(t["name"] == theme for t in doc["themes"]):
            raise KeyError(f"no theme '{theme}'")
        if keyword:
            kw = norm_kw(keyword)
            t = next(t for t in doc["themes"] if t["name"] == theme)
            if kw not in {norm_kw(k) for k in t.get("keywords", [])}:
                raise KeyError(f"'{theme}' has no keyword '{kw}'")
            doc["rejected"] = sorted(set(doc.get("rejected") or []) | {kw})
        else:
            doc["hidden"] = sorted(set(doc.get("hidden") or []) | {theme})
        save(doc)
        return doc


def set_power(on: bool) -> dict:
    """ON / OFF. Turning ON with no run in the last six days starts one now."""
    with _lock:
        doc = load()
        doc["on"] = bool(on)
        save(doc)
    if on and enabled() and has_key() and stale(doc) and not _state.get("running"):
        _state["running"] = True          # the panel shows RUNNING at once
        threading.Thread(target=run, kwargs={"reason": "switched on"}, daemon=True,
                         name="macro-themes-on").start()
    return doc


# ── counts over the archive ───────────────────────────────────────────────────

def by_words(themes: list[dict], title: str) -> str:
    """The theme whose keyword matches the most text, or "other": what stands in for a
    label the model has not given yet. Words cannot tell "not macro"."""
    best, name = 0, theme_labels.OTHER
    for t in themes:
        rx = matcher(t.get("keywords", []))
        for hit in rx.finditer((title or "").lower()) if rx else ():
            if len(hit.group()) > best:
                best, name = len(hit.group()), t["name"]
    return name


_seeded: set[str] = set()


def _seed(doc: dict, themes: list[dict]) -> None:
    """Once per theme set: take over the labels of the weekly run's file, so the machine
    that did not run it does not pay for the same week again."""
    sid = LABELS.set_id(themes)
    if sid in _seeded:
        return
    _seeded.add(sid)
    day = (doc.get("period") or {}).get("to")
    if not day:
        return
    try:
        d = json.loads((root() / "runs" / f"{day}.json").read_text(encoding="utf-8"))
        if LABELS.set_id(d.get("themes") or []) == sid and isinstance(d.get("labels"), list):
            LABELS.seed(themes, d.get("titles") or [], d["labels"])
    except (OSError, ValueError, KeyError, TypeError):
        pass


def file_titles(titles: list[str], *, ask: bool = True) -> tuple[list[tuple[str, str]], int] | None:
    """([(theme name | "other" | "not-macro", "ai" | "words")], how many wait for a label),
    or None while themes are off or there are none. Never waits: what has no label yet is
    queued (`ask`) and filed by its words meanwhile."""
    if not enabled():
        return None
    with _lock:
        doc = load()
    # Every theme of the run, hidden ones too: hiding one must not have the week read again.
    themes = doc.get("themes") or []
    if not doc.get("on", True) or not themes:
        return None
    _seed(doc, themes)
    labels = LABELS.get_many(themes, titles)
    waiting = 0
    if ask and has_key() and None in labels:
        waiting = LABELS.want(themes, [t for t, lb in zip(titles, labels) if lb is None])
    shown = shown_themes(doc)                 # without the words the user rejected
    return [(lb, "ai") if lb else (by_words(shown, t), "words") for lb, t in zip(labels, titles)], waiting


def daily_counts(days: int = WEEK_DAYS, today: datetime | None = None) -> dict:
    """Per UTC day: macro headlines first seen that day (`total`, without the ones that are
    not macro news), and how many each shown theme holds. Cached 10 min, one while labels
    are on their way, dropped when the file changes."""
    days = max(1, min(int(days), 60))
    now = today or _utcnow()
    with _lock:
        doc = load()
    names = [t["name"] for t in shown_themes(doc)]
    key = (days, now.strftime("%Y-%m-%d %H"), doc.get("updated"))
    hit = _counts_cache.get("v")
    if hit and hit[0] == key and time.time() < hit[1]:
        return hit[2]
    out, waiting = [], 0
    for back in range(days - 1, -1, -1):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        try:
            rows = news_archive.read_day("raw", day)
        except Exception as exc:  # noqa: BLE001
            logger.warning("archive day %s unreadable: %s", day, exc)
            rows = []
        seen, titles = set(), []
        for r in rows:
            if r.get("origin") == "macro" and r.get("id") not in seen and r.get("title"):
                seen.add(r.get("id"))
                titles.append(r["title"])
        # Only this week is read by the model: older days were other themes' weeks.
        filed = file_titles(titles, ask=back < WEEK_DAYS)
        rows_filed, n = filed if filed else ([], 0)
        waiting += n
        got = [name for name, _ in rows_filed if name != theme_labels.NOT_MACRO]
        out.append({"day": day, "total": len(got) if filed else len(titles),
                    "themes": {name: got.count(name) for name in names}})
    result = {"days": out, "themes": names}
    _counts_cache["v"] = (key, time.time() + (COUNTS_PENDING_TTL_S if waiting else COUNTS_TTL_S), result)
    return result


# ── status + background ───────────────────────────────────────────────────────

def stale(doc: dict, now: datetime | None = None) -> bool:
    now = now or _utcnow()
    last = doc.get("last_run") or {}
    at = _parse(last.get("at"))
    if at is None:
        return True
    wait = RUN_EVERY_S if last.get("ok") else RETRY_AFTER_FAIL_S
    return (now - at).total_seconds() >= wait


def due(doc: dict, now: datetime | None = None) -> bool:
    now = now or _utcnow()
    return bool(doc.get("on", True)) and now.weekday() in RUN_WEEKDAYS and stale(doc, now)


def status() -> dict:
    with _lock:
        doc = load()
    return {
        "on": bool(doc.get("on", True)),
        "themes": shown_themes(doc),
        "run_themes": doc.get("themes") or [],
        "hidden": doc.get("hidden") or [],
        "rejected": doc.get("rejected") or [],
        "period": doc.get("period"),
        "last_run": doc.get("last_run"),
        "updated": doc.get("updated"),
        "enabled": enabled(),
        "has_key": has_key(),
        "model": model_id(),
        "running": bool(_state.get("running")),
        "schedule": "Weekly while ON, Saturday or Sunday (UTC), on the machine that records the news archive",
    }


def _may_run_here() -> bool:
    if news_archive.drive_root() is None:
        return True
    return bool(news_archive._state.get("lease"))


def _loop() -> None:
    time.sleep(STARTUP_DELAY_S)
    while True:
        try:
            _state["last_check"] = _iso(_utcnow())
            if enabled() and has_key() and _may_run_here():
                with _lock:
                    doc = load()
                if due(doc):
                    run(reason="weekly")
            _state["check_error"] = None
        except Exception as exc:  # noqa: BLE001
            _state["check_error"] = news_archive.error_label(exc)
            logger.warning("macro themes: check failed (%s)", _state["check_error"])
        time.sleep(CHECK_EVERY_S)


def start_background() -> None:
    global _started
    if _started:
        return
    if not enabled():
        logger.info("macro themes: off (MACRO_THEMES=off)")
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="macro-themes").start()
