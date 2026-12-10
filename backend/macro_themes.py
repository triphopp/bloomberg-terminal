"""Macro themes — what the MACRO newswire was about, week by week.

Each run starts from nothing: the last seven days of archived MACRO headlines
(news_archive, origin "macro") go to DeepSeek (`MACRO_THEMES_MODEL`, default
deepseek-flash), which designs the themes those headlines hold — a name, a
one-sentence "about", keywords. No theme is written in this code; the set of one run
may differ from the next, and that is the point: the tab says what happened, the
history says what happened each week before.

The model only names themes and keywords. Counting is plain code: a headline belongs
to a theme when one of its keywords appears in it as a whole word (a trailing "s"/"es"
allowed, spaces or hyphens between the words of a phrase). `validate()` throws out what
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
MIN_EXAMPLES = 3              # headlines a theme must hold
BROAD_SHARE = 0.5             # a keyword in more of the week's headlines tells nothing apart
EXAMPLES_KEPT = 3
RUN_WEEKDAYS = (5, 6)         # Saturday, Sunday (UTC)
RUN_EVERY_S = 6 * 86400
RETRY_AFTER_FAIL_S = 6 * 3600
CHECK_EVERY_S = 3600
STARTUP_DELAY_S = 300
COUNTS_TTL_S = 600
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
    """[{name, about, keywords}] — what is counted: the run's themes minus what the user
    hid, minus words the user rejected since the run."""
    hidden = set(doc.get("hidden") or [])
    rejected = set(doc.get("rejected") or [])
    out = []
    for t in doc.get("themes") or []:
        if t["name"] in hidden:
            continue
        kws = [k for k in t.get("keywords", []) if norm_kw(k) not in rejected]
        if kws:
            out.append({"name": t["name"], "about": t.get("about", ""), "keywords": kws})
    return out


# ── the week's headlines ──────────────────────────────────────────────────────

def week_headlines(days: int = WEEK_DAYS, today: datetime | None = None) -> list[str]:
    """MACRO headlines archived in the last `days` UTC days, newest first, one per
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
    return [t for _, t in rows[:MAX_HEADLINES]]


# ── the model ─────────────────────────────────────────────────────────────────

def build_prompt(titles: list[str], rejected: list[str]) -> str:
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
    return f"""You read one week of macro-market headlines and say what the week was about.
Design the themes these headlines hold, starting from nothing: {MAX_THEMES // 2} to {MAX_THEMES} themes
that together cover as many headlines as possible, the busiest first. A program then counts
headlines per theme by matching keywords as whole words, so every keyword must, ON ITS OWN,
tell which theme a headline belongs to.

For each theme: a short name (2-4 words, "A / B" style allowed), a one-sentence "about",
up to {MAX_KW_PER_THEME} keywords, and the numbers of headlines it holds.

Keywords the user rejected (never use): {json.dumps(sorted(rejected), ensure_ascii=False)}

Specificity rules — a keyword that breaks one is wrong:
1. Ask "of what?": "ceo", "fund", "investment", "deal", "market", "stocks", "economy", "growth",
   "prices", "sales", "report", "data", "etfs", "attack", "shares", "10-q" are too generic. Use the
   specific phrase: "private credit fund", "bitcoin etfs", "cyber attack", "existing-home sales".
2. Prefer 2-3 word phrases. A single word only for a proper noun (nvidia, warsh, opec) or a term
   with one meaning in finance (fomc, cpi, payrolls, bitcoin).
3. A keyword belongs to exactly one theme.
4. Put a keyword under the theme it is about, not the theme of the headline it came from:
   "memory chips" is chips even in a China headline; "cpi" is inflation, not the Fed.
5. Read the whole headline: "AI-driven attacks have hit unemployment systems" is about cyber attacks.
6. At least 3 characters; the only short keyword allowed is "ai".
7. Every keyword must appear (case-insensitive, whole words) in at least one headline below.
Each theme needs >= {MIN_EXAMPLES} headlines.

Return JSON only:
{{"themes": [{{"name": "...", "about": "...", "keywords": ["..."], "example_ids": [<headline numbers>]}}]}}

Headlines:
{numbered}
"""


def call_model(prompt: str) -> tuple[str, dict, str]:
    """(answer text, token usage, model that answered). Raises on any failure."""
    key = _setting("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    body: dict = {
        "model": model_id(), "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}],
    }
    if not thinking():
        body["thinking"] = {"type": "disabled"}
    r = requests.post(f"{API_BASE}/chat/completions", json=body, timeout=600,
                      headers={"Authorization": f"Bearer {key}"})
    if r.status_code != 200:
        raise RuntimeError(f"DeepSeek HTTP {r.status_code}")
    d = r.json()
    content = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return content, d.get("usage") or {}, d.get("model") or body["model"]


# ── validation ────────────────────────────────────────────────────────────────

def validate(raw: object, titles: list[str], rejected: list[str] | tuple = ()) -> tuple[list[dict], list[str]]:
    """The themes that may be shown, and why the rest was dropped.

    theme = {name, about, keywords: [str], headlines: n, examples: [title]}, busiest first."""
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
        if not (3 <= len(name) <= 40) or name.lower() in names:
            notes.append(f"theme '{name}': empty, too long or a repeated name — dropped")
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
        out.append({"name": name, "about": about, "keywords": kept, "headlines": len(found),
                    "examples": [titles[i] for i in found[:EXAMPLES_KEPT]]})
    out.sort(key=lambda x: -x["headlines"])
    return out, notes


# ── one run ───────────────────────────────────────────────────────────────────

def run(*, reason: str = "manual") -> dict:
    """One pass: the week's headlines → new themes, replacing the old ones."""
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "error": "a run is already going"}
    _state["running"] = True
    started = _utcnow()
    record: dict = {"at": _iso(started), "reason": reason, "model": model_id(), "ok": False}
    try:
        titles = week_headlines()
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
        covered = set()
        for t in themes:
            covered.update(hits(matcher(t["keywords"]), titles))
        period = {"from": (started - timedelta(days=WEEK_DAYS - 1)).strftime("%Y-%m-%d"),
                  "to": started.strftime("%Y-%m-%d"), "headlines": len(titles), "covered": len(covered)}
        record.update(ok=True, themes=len(themes), dropped=len(notes),
                      seconds=round((_utcnow() - started).total_seconds(), 1))
        with _lock:
            doc = load()
            doc.update(themes=themes, hidden=[], period=period, last_run=record)
            save(doc)
        _write_run(started, {**record, "period": period, "themes": themes, "notes": notes,
                             "titles": titles, "raw": content})
        logger.info("macro themes: run ok — %s themes, %s/%s headlines covered, %s dropped",
                    len(themes), len(covered), len(titles), len(notes))
        return record
    except Exception as exc:  # noqa: BLE001
        record["error"] = str(exc) if isinstance(exc, RuntimeError) else news_archive.error_label(exc)
        logger.warning("macro themes: run failed (%s)", record["error"])
        try:
            with _lock:
                doc = load()
                doc["last_run"] = record
                save(doc)
        except Exception:  # noqa: BLE001
            pass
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
        except (OSError, ValueError):
            continue
        themes = d.get("themes")
        if not isinstance(themes, list) or not themes or "headlines" not in themes[0]:
            continue                      # a v1 run file (keyword proposals, not themes)
        out.append({"at": d.get("at"), "model": d.get("model"), "period": d.get("period"),
                    "themes": [{"name": t["name"], "about": t.get("about", ""), "keywords": t.get("keywords", []),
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

def count_titles(themes: list[dict], titles: list[str]) -> dict[str, int]:
    return {t["name"]: len(hits(matcher(t["keywords"]), titles)) for t in themes}


def daily_counts(days: int = WEEK_DAYS, today: datetime | None = None) -> dict:
    """Per UTC day: MACRO headlines first seen that day, and how many each shown theme
    finds. Cached 10 min, dropped when the file changes."""
    days = max(1, min(int(days), 60))
    now = today or _utcnow()
    with _lock:
        doc = load()
    themes = shown_themes(doc)
    key = (days, now.strftime("%Y-%m-%d %H"), doc.get("updated"))
    hit = _counts_cache.get("v")
    if hit and hit[0] == key and time.time() - hit[1] < COUNTS_TTL_S:
        return hit[2]
    out = []
    for back in range(days - 1, -1, -1):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        try:
            rows = news_archive.read_day("raw", day)
        except Exception:  # noqa: BLE001
            rows = []
        seen, titles = set(), []
        for r in rows:
            if r.get("origin") == "macro" and r.get("id") not in seen and r.get("title"):
                seen.add(r.get("id"))
                titles.append(r["title"])
        out.append({"day": day, "total": len(titles), "themes": count_titles(themes, titles)})
    result = {"days": out, "themes": [t["name"] for t in themes]}
    _counts_cache["v"] = (key, time.time(), result)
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
