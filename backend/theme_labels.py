"""Which MACRO theme a headline is about — read by the model, not found by a word.

`macro_themes.py` used to count a theme by its keywords. Measured on the week of
2026-12-20: 83 of the 151 headlines of "S&P 500 year-end rally" were there for the
words "S&P 500" alone ("Did Johnson & Johnson Beat the S&P 500 Over a Decade?"),
"Palm Oil Glut" was oil, and half the headlines were in no theme, single-stock
articles among them. Here DeepSeek reads each headline once and names ONE theme,
"other" (macro news no theme covers) or "not macro" (a stock pick, personal finance).

* `get` never waits: a label comes from the cache (`backend/cache/theme_labels.json`,
  machine-local) or is None. `want` queues what is missing for a background worker.
* `label_all` waits, in parallel batches — the weekly run, which counts the whole week.
* The cache key carries the theme set (names, about, scope), the prompt and the model:
  change any and every headline is read again.

Python, not Rust: it is one HTTP call and a dictionary (CLAUDE.md, Rules).
Only public headlines are sent. A label is context, never a signal.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

OTHER = "other"
NOT_MACRO = "not-macro"
BATCH = 40
WORKERS = 4
CACHE_DAYS = 45
RETRY_AFTER_FAIL_S = 120.0
MAX_QUEUE = 3000

PROMPT = """You file headlines for a macro-market news desk. Give each headline ONE number:
the theme it is mainly about, or
 0 = news about the economy, policy, markets, trade, commodities, currencies, an industry, or
     politics, war and diplomacy between countries, that none of the themes covers
-1 = not macro news: one company's or fund's shares as an investment (a pick, a rating, "is it
     too late to buy", a valuation, "what to know"), one company's routine business, personal
     finance, lifestyle, sport, crime, a page title that says nothing ("Latest News").

Rules:
- Decide by what the headline is ABOUT, never by a word it mentions. "Palm oil" is not crude oil;
  a fund called "Silver Point" is not silver; a stock compared with the S&P 500 is -1.
- Several themes fit: take the subject — the thing that moved or the one who acted — not the
  reason given. "Gold slips after Fed remarks" is about gold.
- News of one company belongs to a theme when it is part of that theme's story, else -1.
- A country's name alone does not make a headline part of a theme about that country's
  economy or policy: read "covers".
- When you hesitate between a theme and 0, answer 0.

Return JSON only: {"labels": [[<headline number>, <theme number, 0 or -1>], ...]}, one pair per
headline, none left out.

Themes:
"""


def build_prompt(themes: list[dict], titles: list[str]) -> str:
    lines = []
    for n, t in enumerate(themes, 1):
        scope = f" Covers: {t['scope']}" if t.get("scope") else ""
        lines.append(f"{n}. {t['name']} — {t.get('about', '')}{scope}")
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(titles, 1))
    return f"{PROMPT}" + "\n".join(lines) + f"\n\nHeadlines:\n{numbered}\n"


def parse_answer(text: str, themes: list[dict], n: int) -> dict[int, str]:
    """headline number (1-based) → label. A number outside the list is left out."""
    try:
        raw = json.loads(text)
    except (TypeError, ValueError):
        return {}
    rows = raw.get("labels") if isinstance(raw, dict) else None
    out: dict[int, str] = {}
    for r in rows if isinstance(rows, list) else []:
        if not (isinstance(r, list) and len(r) == 2 and all(type(x) is int for x in r)):
            continue
        i, t = r
        if not 1 <= i <= n or i in out or not -1 <= t <= len(themes):
            continue
        out[i] = NOT_MACRO if t == -1 else OTHER if t == 0 else themes[t - 1]["name"]
    return out


class Labeller:
    """`call(prompt) -> answer text` and `model() -> name` come from macro_themes."""

    def __init__(self, call, model, store=None) -> None:
        self._call = call
        self._model = model
        self._store_ = store
        self._lock = threading.Lock()
        self._queue: dict[str, tuple[list[dict], str]] = {}
        self._worker: threading.Thread | None = None
        self._resume_at = 0.0

    @property
    def _store(self):
        if self._store_ is None:            # opened on first use, not at import
            from persist_cache import PersistentStore
            self._store_ = PersistentStore("theme_labels", max_age=CACHE_DAYS * 86_400, maxsize=30_000)
        return self._store_

    def set_id(self, themes: list[dict]) -> str:
        what = [PROMPT, self._model(), [[t["name"], t.get("about", ""), t.get("scope", "")] for t in themes]]
        return hashlib.sha1(json.dumps(what, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _key(sid: str, title: str) -> str:
        return f"{sid}|{hashlib.sha1(title.strip().encode('utf-8')).hexdigest()[:16]}"

    # ── read ────────────────────────────────────────────────────────────────
    def get_many(self, themes: list[dict], titles: list[str]) -> list[str | None]:
        sid = self.set_id(themes)
        hits = (self._store.get(self._key(sid, t)) for t in titles)
        return [h["label"] if h else None for h in hits]

    def seed(self, themes: list[dict], titles: list[str], labels: list[str | None]) -> None:
        """Labels another machine's run already paid for (the run file on the Drive)."""
        sid, now = self.set_id(themes), time.time()
        for title, label in zip(titles, labels):
            if label:
                self._store.put(self._key(sid, title), {"ts": now, "label": label})

    # ── ask ─────────────────────────────────────────────────────────────────
    def _ask(self, themes: list[dict], titles: list[str]) -> dict[str, str]:
        """One batch. Raises when the call fails; what the answer skipped is left out."""
        got = parse_answer(self._call(build_prompt(themes, titles)), themes, len(titles))
        sid, now = self.set_id(themes), time.time()
        for i, label in got.items():
            self._store.put(self._key(sid, titles[i - 1]), {"ts": now, "label": label})
        return {titles[i - 1]: label for i, label in got.items()}

    def label_all(self, themes: list[dict], titles: list[str]) -> list[str | None]:
        """Every title's label, waiting for the model. A failed batch leaves its titles
        None (they are counted by keywords and asked again later); all failed → raises."""
        if not themes:
            return [None] * len(titles)
        missing = list(dict.fromkeys(
            t for t, have in zip(titles, self.get_many(themes, titles)) if have is None))
        batches = [missing[i:i + BATCH] for i in range(0, len(missing), BATCH)]
        errors: list[Exception] = []

        def one(batch: list[str]) -> None:
            try:
                self._ask(themes, batch)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="theme-labels") as pool:
            list(pool.map(one, batches))
        if batches and len(errors) == len(batches):
            raise errors[0]
        return self.get_many(themes, titles)

    # ── behind the request ──────────────────────────────────────────────────
    def want(self, themes: list[dict], titles: list[str]) -> int:
        """Queue the titles with no label yet; returns how many are waiting."""
        if not themes:
            return 0
        sid = self.set_id(themes)
        missing = [t for t, have in zip(titles, self.get_many(themes, titles)) if have is None]
        with self._lock:
            for t in missing:
                if len(self._queue) >= MAX_QUEUE:
                    break
                self._queue.setdefault(self._key(sid, t), (themes, t))
            if self._queue and (self._worker is None or not self._worker.is_alive()):
                self._worker = threading.Thread(target=self._drain, name="theme-labels", daemon=True)
                self._worker.start()
        return len(missing)

    def drain_once(self) -> int:
        """One batch from the queue, all of one theme set. A failed call drops the rest of
        the queue and rests: whoever still needs a title asks for it again."""
        with self._lock:
            if not self._queue:
                return 0
            themes = next(iter(self._queue.values()))[0]
            batch = [(k, t) for k, (th, t) in self._queue.items() if th == themes][:BATCH]
            for k, _ in batch:
                del self._queue[k]
        return len(self._ask(themes, [t for _, t in batch]))

    def _drain(self) -> None:
        time.sleep(max(0.0, self._resume_at - time.time()))
        while True:
            try:
                self.drain_once()
            except Exception as exc:  # noqa: BLE001 - keywords stand in meanwhile
                self._resume_at = time.time() + RETRY_AFTER_FAIL_S
                logger.warning("theme labels: a batch failed (%s)", type(exc).__name__)
                with self._lock:
                    self._queue.clear()
                    self._worker = None
                return
            with self._lock:
                if not self._queue:
                    self._worker = None
                    return
