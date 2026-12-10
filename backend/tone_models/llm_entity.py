"""Model #2: an LLM reads each headline for ONE company (DeepSeek, `DEEPSEEK_API_KEY`).

Why: `lm-moves` counts words, one label per headline. Supply-chain news (TrendForce,
2026-12-10 sample of 300 headlines) came out ~70% NEU, and a headline naming several
companies got one label for all of them — "AMD Sees Less China AI Exposure Than
NVIDIA" read the same for AMD and NVDA. This model is asked, per (headline, company),
whether the news is good or bad for that company.

How it runs:

* `score` never waits on the network. A pair seen before comes from the cache
  (`backend/cache/tone_llm.json`, machine-local, kept `CACHE_DAYS`); a new pair is
  queued, a background worker labels the queue in batches of `BATCH`, and until then
  the pair reads NEU with `matched = ("pending",)`. The next request shows the label.
* `score_many` (the archive's `rescore`, comparisons) waits for the answers, and
  raises when the API fails — so a day is never written with labels that were not
  the model's.

The prompt, the LLM model and the thinking switch decide the output, so all three
are in `fingerprint`: change any and the model id changes, and cached labels of the
old version are not read (the cache key carries the id).

Never a signal: the label is context for reading the news, as for every tone model.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import logging
import os
import threading
import time
from functools import lru_cache
from pathlib import Path

import requests

from .base import LABELS, Score, ToneModel

logger = logging.getLogger(__name__)

API_BASE = "https://api.deepseek.com"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
DEFAULT_LLM = "deepseek-flash"
BATCH = 40                    # pairs per API call
CACHE_DAYS = 120
_RETRY_AFTER_FAIL_S = 60.0
_TIMEOUT_S = 120

PROMPT = """You read financial news headlines for investors. For each item, decide how the
headline bears on the ONE company named in that item — not on the market, not on other
companies in the same headline.

POS = good for that company's business or shares: more demand for what it sells, higher
prices it sells at, a contract or customer won, a rival or supply problem that helps it,
capacity or technology it gains, guidance or results above what was expected.
NEG = bad for that company: lost or blocked sales (export curbs that hit its products),
higher prices it must pay, delays, outages, a customer moving to a rival, legal or
regulatory trouble, weak results or guidance.
NEU = the company is only mentioned in passing, the headline is about someone else, the
effect is mixed, or the headline does not say enough to tell.

Rules:
- Judge from the headline alone. "Reportedly" does not change the direction.
- The same headline can be POS for one company and NEG for another; read each item alone.
- A price rise is POS for the seller and NEG for the buyer.
- When unsure, NEU.

Return JSON only: {"labels": [{"i": <item number>, "label": "POS"|"NEG"|"NEU", "why": "<= 12 words"}]}

Items:
"""


_settings_memo: dict[str, tuple[float, str]] = {}
_SETTINGS_TTL_S = 30.0


def _setting(name: str, default: str = "") -> str:
    """Environment first, then backend/.env (re-read at most every 30 s: the model id
    is asked for once per headline, and an edit to .env still lands without a restart)."""
    now = time.monotonic()
    memo = _settings_memo.get(name)
    if memo is not None and now - memo[0] < _SETTINGS_TTL_S:
        return memo[1] or default
    value = _read_setting(name)
    _settings_memo[name] = (now, value)
    return value or default


def _read_setting(name: str) -> str:
    value = os.getenv(name)
    if not value:
        try:
            from dotenv import dotenv_values
            value = dotenv_values(ENV_FILE).get(name)
        except Exception:  # noqa: BLE001
            value = None
    return (value or "").strip()


def llm_name() -> str:
    return _setting("TONE_LLM_MODEL", DEFAULT_LLM)


def thinking() -> bool:
    return _setting("TONE_LLM_THINKING", "off").lower() in ("on", "1", "true", "yes")


@lru_cache(maxsize=2000)
def company_of(symbol: str) -> str:
    """The company name the watchlist resolved for `symbol` (SQLite
    `sector_classifications`), else the symbol itself."""
    if not symbol:
        return ""
    try:
        from db import get_db
        with get_db() as conn:
            row = conn.execute("SELECT company_name FROM sector_classifications WHERE symbol = ? LIMIT 1",
                               (symbol,)).fetchone()
        name = (row["company_name"] if row else "") or ""
    except Exception:  # noqa: BLE001 - a name is a help to the model, never required
        name = ""
    return name.strip() or symbol


def target(symbol: str | None) -> str:
    """How the company is named to the model: "Micron Technology, Inc. (MU)"."""
    if not symbol:
        return "(none named — judge the headline's main company)"
    name = company_of(symbol)
    return symbol if name == symbol else f"{name} ({symbol})"


def build_prompt(items: list[tuple[str, str | None]]) -> str:
    lines = [json.dumps({"i": n, "company": target(sym), "headline": title}, ensure_ascii=False)
             for n, (title, sym) in enumerate(items, 1)]
    return PROMPT + "\n".join(lines)


def parse_answer(text: str, n: int) -> dict[int, tuple[str, str]]:
    """item number (1-based) → (label, why). Items the answer skipped, numbered
    outside 1..n or labelled outside POS / NEG / NEU are left out."""
    try:
        raw = json.loads(text)
    except (TypeError, ValueError):
        return {}
    rows = raw.get("labels") if isinstance(raw, dict) else None
    out: dict[int, tuple[str, str]] = {}
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        try:
            i = int(r.get("i"))
        except (TypeError, ValueError):
            continue
        label = str(r.get("label") or "").strip().upper()
        if 1 <= i <= n and label in LABELS and i not in out:
            out[i] = (label, str(r.get("why") or "").strip()[:120])
    return out


def call_llm(prompt: str) -> str:
    """The answer text. Raises on any failure."""
    key = _setting("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set")
    body: dict = {
        "model": llm_name(), "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt}],
    }
    if not thinking():
        body["thinking"] = {"type": "disabled"}
    r = requests.post(f"{API_BASE}/chat/completions", json=body, timeout=_TIMEOUT_S,
                      headers={"Authorization": f"Bearer {key}"})
    if r.status_code != 200:
        raise RuntimeError(f"DeepSeek HTTP {r.status_code}")
    d = r.json()
    return ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


@lru_cache(maxsize=1)
def _code_fingerprint() -> dict:
    code = inspect.getsource(build_prompt) + inspect.getsource(parse_answer) + inspect.getsource(target)
    return {"prompt": hashlib.sha256(PROMPT.encode("utf-8")).hexdigest(),
            "code": hashlib.sha256(code.encode("utf-8")).hexdigest()}


class LlmEntity(ToneModel):
    """An LLM labels each (headline, company) pair: POS / NEG / NEU for that company.
    Cached per pair; new pairs are labelled behind the request (NEU "pending" until then)."""

    name = "llm-entity"
    target_aware = True

    def __init__(self, store=None, caller=None) -> None:
        if store is None:
            from persist_cache import PersistentStore
            store = PersistentStore("tone_llm", max_age=CACHE_DAYS * 86_400, maxsize=60_000)
        self._store = store
        self._call = caller or call_llm
        self._lock = threading.Lock()
        self._queue: dict[str, tuple[str, str | None]] = {}
        self._worker: threading.Thread | None = None
        self._resume_at = 0.0
        self._wake = threading.Event()

    # ── identity ────────────────────────────────────────────────────────────
    def ready(self) -> bool:
        return bool(_setting("DEEPSEEK_API_KEY"))

    def fingerprint(self) -> dict:
        # Every headline asks for the model id (it is in the cache key): read the
        # source once, the two settings each time (they may change in .env).
        return {**_code_fingerprint(), "llm": llm_name(), "thinking": thinking()}

    def _key(self, mid: str, title: str, symbol: str | None) -> str:
        h = hashlib.sha1((title or "").strip().encode("utf-8")).hexdigest()[:16]
        return f"{mid}|{h}|{symbol or ''}"

    @staticmethod
    def _score(entry: dict) -> Score:
        label = entry["label"]
        return Score(label=label, pos=1.0 if label == "POS" else 0.0, neg=1.0 if label == "NEG" else 0.0,
                     matched=(entry.get("why") or "",))

    def _label_batch(self, mid: str, items: list[tuple[str, str | None]]) -> dict[int, tuple[str, str]]:
        """Ask the model about up to BATCH pairs and cache what it answered. Raises on API failure."""
        got = parse_answer(self._call(build_prompt(items)), len(items))
        now = time.time()
        for i, (label, why) in got.items():
            title, sym = items[i - 1]
            self._store.put(self._key(mid, title, sym), {"ts": now, "label": label, "why": why})
        return got

    # ── scoring ─────────────────────────────────────────────────────────────
    def score(self, title: str, symbol: str | None = None) -> Score:
        mid = self.model_id()
        key = self._key(mid, title, symbol)
        hit = self._store.get(key)
        if hit is not None:
            return self._score(hit)
        if title and self.ready():
            with self._lock:
                self._queue.setdefault(key, (title, symbol))
                self._start_worker()
            self._wake.set()
        return Score(label="NEU", matched=("pending",))

    def score_many(self, items: list[tuple[str, str | None]]) -> list[Score]:
        mid = self.model_id()
        out: list[Score | None] = [None] * len(items)
        missing: list[int] = []
        for n, (title, sym) in enumerate(items):
            hit = self._store.get(self._key(mid, title, sym))
            if hit is not None:
                out[n] = self._score(hit)
            else:
                missing.append(n)
        for start in range(0, len(missing), BATCH):
            chunk = missing[start:start + BATCH]
            got = self._label_batch(mid, [items[n] for n in chunk])
            for j, n in enumerate(chunk, 1):
                if j in got:
                    label, why = got[j]
                    out[n] = self._score({"label": label, "why": why})
                else:
                    out[n] = Score(label="NEU", matched=("unanswered",))
        return [s if s is not None else Score(label="NEU", matched=("unanswered",)) for s in out]

    # ── background worker ───────────────────────────────────────────────────
    def pending(self) -> int:
        with self._lock:
            return len(self._queue)

    def _start_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, name="tone-llm", daemon=True)
            self._worker.start()

    def _run(self) -> None:
        while True:
            self._wake.wait(timeout=30)
            self._wake.clear()
            delay = self._resume_at - time.time()
            if delay > 0:
                time.sleep(delay)
            self.drain_once()

    def drain_once(self) -> int:
        """Label one batch from the queue; returns how many pairs were answered.
        A failed call leaves the batch queued and pauses the worker for a minute."""
        with self._lock:
            batch = list(self._queue.items())[:BATCH]
        if not batch:
            return 0
        mid = self.model_id()
        try:
            got = self._label_batch(mid, [pair for _, pair in batch])
        except Exception as exc:  # noqa: BLE001 - the pairs stay NEU "pending"; retried later
            self._resume_at = time.time() + _RETRY_AFTER_FAIL_S
            logger.warning("tone llm-entity: batch of %d failed (%s)", len(batch), type(exc).__name__)
            self._wake.set()
            return 0
        with self._lock:
            for key, _ in batch:   # unanswered pairs are dropped: asked again when next seen
                self._queue.pop(key, None)
            if self._queue:
                self._wake.set()
        return len(got)
