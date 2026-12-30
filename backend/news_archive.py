"""News headlines as they were seen: the raw material for a sentiment model.

The NEWS view scores tone (`headline_tone.tone_of`) when it answers and keeps
nothing: watchlist pulls live in a 72-hour cache, ROTATION pulls in memory. A
model cannot be built or replaced on that. This module keeps what the
pulls brought, apart from any model's opinion of it:

    raw       one row per sighting: headline × symbol × origin (watchlist · rotation ·
              macro — the NEWS → MACRO newswire, symbol "", priced on SPY), with the price
              of that symbol when the headline was first seen (`px`). Yahoo keeps
              1-minute bars for 7 days only, so the reaction to a headline
              cannot be measured later unless this price is taken now.
    coverage  one row per pull (symbol, source): ok / failed, items, new items.
              Without it "no news" and "not looked at" read the same.

Tone is not stored here. A model's scores go in `scores/<model_id>/` (phase 2,
`memory/plans/news-tone-archive.md`), so a new model is run over the same raw
rows and compared with the old one instead of replacing it.

Layout (under `<SYNC_DIR>/news-tone/`, local twin `backend/cache/news-tone/`):

    recorder.json                              lease: the machine that runs the background
                                               pulls and joins finished days
    <kind>/<day>/<HHMMSS>-<device>.jsonl.gz    one flush of one machine, written once
    <kind>/<day>.jsonl.gz                      the day joined, once it is over
    <kind>/<day>.json                          which pieces the joined file holds

`<day>` is the UTC date of the row (`first_seen` / `ts`). Drive has no append,
so every flush (FLUSH_S) is a new small file; a day is joined COMPACT_AFTER_DAYS
later, and a piece that arrives after that is joined on the next pass. Readers
merge raw rows on (id, symbol, origin), earliest `first_seen` first, so two
machines seeing the same headline is not a problem.

Nothing here may fail a news pull: every entry point swallows its own errors.
Rows never carry an exception message (requests puts the URL in it): only the
class name and HTTP status.

Env: NEWS_ARCHIVE = auto (local + Drive, default) · local · off.
     NEWS_ARCHIVE_INTERVAL = seconds of one background round (default 900, 0 = none;
     the NEWS view's own pulls are still recorded).
"""
from __future__ import annotations

import atexit
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from absent import warn_unless_absent

logger = logging.getLogger(__name__)

SCHEMA = 1
SUBDIR = "news-tone"
KINDS = ("raw", "coverage")
LOCAL_ROOT = Path(__file__).resolve().parent / "cache" / "news-tone"
REPO_ROOT = Path(__file__).resolve().parent.parent

FLUSH_S = 60
DEFAULT_INTERVAL = 900
STARTUP_DELAY = 180
#: Days of this machine's own rows read back at start, so a restart does not
#: write the headlines still in the feeds a second time.
SEEN_DAYS = 3
#: Day D is joined from D + this many days (UTC): a late piece has a day to arrive.
COMPACT_AFTER_DAYS = 2
#: Local pieces older than this are removed once the Drive holds them.
LOCAL_KEEP_DAYS = 14
COMPACT_EVERY_S = 3600
SUMMARY_MAX = 300

_PIECE = re.compile(r"^(\d{6})-([A-Za-z0-9_.-]{1,60})\.jsonl\.gz$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_lock = threading.Lock()
_buf: dict[str, list[dict]] = {k: [] for k in KINDS}
_seen: dict[tuple[str, str, str], str] | None = None   # (id, symbol, origin) → day
_uploaded: set[str] = set()                            # "<kind>/<day>/<name>" known on the Drive
_state: dict = {"lease": False, "last_flush": None, "last_pull": None, "last_compact": None,
                "last_rescore": None, "flush_error": None, "pull_error": None}
_started = False


# ── where ─────────────────────────────────────────────────────────────────────

def mode() -> str:
    value = os.getenv("NEWS_ARCHIVE", "auto").strip().lower()
    if value in ("off", "0", "false", "no"):
        return "off"
    return "local" if value == "local" else "auto"


def interval_seconds() -> int:
    raw = os.getenv("NEWS_ARCHIVE_INTERVAL", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_INTERVAL
    except ValueError:
        return DEFAULT_INTERVAL


def drive_root() -> Path | None:
    """`<SYNC_DIR>/news-tone` when this machine has the shared folder, else None."""
    if mode() != "auto":
        return None
    try:
        from sync import config as sync_config
        base = sync_config.sync_dir()
    except Exception:  # noqa: BLE001
        return None
    if not base or not base.is_dir():
        return None
    folder = base / SUBDIR
    try:
        folder.resolve().relative_to(REPO_ROOT)
        return None                     # never inside the repository
    except (ValueError, OSError):
        return folder


def local_root() -> Path:
    return LOCAL_ROOT


def _device() -> str:
    try:
        from sync import config as sync_config
        return sync_config.device_id()
    except Exception:  # noqa: BLE001
        return "local"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── rows ──────────────────────────────────────────────────────────────────────

def headline_id(title: str) -> str:
    """Same words → same id, whatever the case, punctuation or source."""
    norm = re.sub(r"[\W_]+", " ", (title or "").lower()).strip()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def error_label(exc: BaseException) -> str:
    """What failed, without the message: requests puts the URL (and its key) in it."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return type(exc).__name__ + (f" {status}" if status else "")


def _load_seen() -> dict[tuple[str, str, str], str]:
    """This machine's rows of the last SEEN_DAYS days (its local pieces)."""
    seen: dict[tuple[str, str, str], str] = {}
    today = _utcnow().date()
    for back in range(SEEN_DAYS):
        day = (today - timedelta(days=back)).isoformat()
        for path in _pieces(local_root() / "raw" / day):
            for row in _read_file(path):
                seen[(row.get("id"), row.get("symbol"), row.get("origin"))] = day
    return seen


def record(items: list[dict], *, origin: str, symbol: str, via: str,
           market: str | None = None, relevance=None, px_symbol: str | None = None) -> int:
    """Keep the headlines of one pull not yet kept by this machine. Returns how many
    were new. `relevance` is a str or a function of the item. Never raises."""
    global _seen
    if mode() == "off" or not items:
        return 0
    try:
        now = _utcnow()
        day, stamp = now.date().isoformat(), _iso(now)
        rows = []
        with _lock:
            if _seen is None:
                _seen = _load_seen()
            for it in items:
                title = (it.get("title") or "").strip()
                if not title:
                    continue
                hid = headline_id(title)
                key = (hid, symbol, origin)
                if key in _seen:
                    continue
                _seen[key] = day
                rel = relevance(it) if callable(relevance) else relevance
                rows.append({
                    "v": SCHEMA, "id": hid, "title": title,
                    "summary": (it.get("summary") or "").strip()[:SUMMARY_MAX] or None,
                    "url": it.get("url") or None, "source": it.get("source") or None,
                    "published_at": it.get("published_at") or None,
                    "first_seen": stamp, "device": _device(),
                    "origin": origin, "symbol": symbol, "market": market, "via": via,
                    "relevance": rel, "px_symbol": px_symbol,
                    "px": None, "px_prev_close": None, "px_at": None,
                })
            _buf["raw"].extend(rows)
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        logger.warning("news archive: record failed (%s)", error_label(exc))
        return 0


def record_pull(*, origin: str, symbol: str, via: str, ok: bool, n: int = 0, new: int = 0,
                error: str | None = None, market: str | None = None) -> None:
    """One pull's outcome. Never raises."""
    if mode() == "off":
        return
    try:
        row = {"v": SCHEMA, "ts": _iso(_utcnow()), "device": _device(), "origin": origin,
               "symbol": symbol, "market": market, "via": via, "ok": bool(ok),
               "n": int(n), "new": int(new), "error": error}
        with _lock:
            _buf["coverage"].append(row)
        if ok and new:
            _last_new[(origin, symbol, via)] = time.time()
    except Exception as exc:  # noqa: BLE001
        logger.warning("news archive: record_pull failed (%s)", error_label(exc))


def record_and_cover(items: list[dict], *, origin: str, symbol: str, via: str,
                     market: str | None = None, relevance=None,
                     px_symbol: str | None = None) -> None:
    """A successful pull: its headlines and its coverage row."""
    new = record(items, origin=origin, symbol=symbol, via=via, market=market,
                 relevance=relevance, px_symbol=px_symbol)
    record_pull(origin=origin, symbol=symbol, via=via, market=market, ok=True,
                n=len(items or []), new=new)


# ── files ─────────────────────────────────────────────────────────────────────

def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _encode(rows: list[dict]) -> bytes:
    text = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows)
    return gzip.compress(text.encode("utf-8"))


def _read_file(path: Path) -> list[dict]:
    try:
        text = gzip.decompress(path.read_bytes()).decode("utf-8")
    except (OSError, EOFError, gzip.BadGzipFile, UnicodeDecodeError) as exc:
        logger.warning("news archive: unreadable %s (%s)", path.name, error_label(exc))
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _pieces(folder: Path) -> list[Path]:
    try:
        return sorted(p for p in folder.iterdir() if _PIECE.match(p.name))
    except OSError:
        return []


def _meta(base: Path, kind: str, day: str) -> dict:
    try:
        return json.loads((base / kind / f"{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warn_unless_absent(logger, exc, "news archive: index of %s %s not read", kind, day)
        return {}


def _write_piece(kind: str, day: str, rows: list[dict], when: datetime) -> Path:
    folder = local_root() / kind / day
    stem = f"{when.strftime('%H%M%S')}-{_device()}"
    path, n = folder / f"{stem}.jsonl.gz", 2
    while path.exists():
        path, n = folder / f"{stem}.{n}.jsonl.gz", n + 1
    _atomic_write(path, _encode(rows))
    return path


def _merge(kind: str, rows: list[dict]) -> list[dict]:
    if kind == "raw":
        best: dict[tuple, dict] = {}
        for r in rows:
            key = (r.get("id"), r.get("symbol"), r.get("origin"))
            cur = best.get(key)
            if cur is None or (r.get("first_seen") or "") < (cur.get("first_seen") or ""):
                best[key] = r
        return sorted(best.values(), key=lambda r: (r.get("first_seen") or "", r.get("id") or ""))
    seen, out = set(), []
    for r in rows:
        key = (r.get("ts"), r.get("device"), r.get("origin"), r.get("symbol"), r.get("via"))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return sorted(out, key=lambda r: (r.get("ts") or "", r.get("device") or ""))


def read_day(kind: str, day: str) -> list[dict]:
    """Every row of the day this machine can see: the Drive (joined file + pieces)
    and its own local pieces, merged."""
    if kind not in KINDS or not _DAY.match(day):
        raise ValueError(f"bad kind/day {kind!r} {day!r}")
    rows: list[dict] = []
    for base in (drive_root(), local_root()):
        if base is None:
            continue
        whole = base / kind / f"{day}.jsonl.gz"
        if whole.exists():
            rows.extend(_read_file(whole))
        for path in _pieces(base / kind / day):
            rows.extend(_read_file(path))
    return _merge(kind, rows)


# ── flush, upload, join ───────────────────────────────────────────────────────

def _quotes(symbols: set[str]) -> dict[str, tuple[float, float | None]]:
    """symbol → (last price, previous regular close). Empty on any failure."""
    if not symbols:
        return {}
    try:
        from sources import registry
        res = registry.get_quotes(sorted(symbols))
    except Exception as exc:  # noqa: BLE001
        logger.warning("news archive: quotes failed (%s)", error_label(exc))
        return {}
    out = {}
    for sym, q in (res.quotes or {}).items():
        if q is not None and q.last_price is not None:
            prev = q.regular_market_previous_close or q.previous_close
            out[sym] = (float(q.last_price), float(prev) if prev is not None else None)
    return out


def flush() -> int:
    """Write what is buffered as pieces (raw rows priced first). Returns rows written."""
    with _lock:
        taken = {k: _buf[k] for k in KINDS}
        for k in KINDS:
            _buf[k] = []
    if not any(taken.values()):
        return 0
    raw = taken["raw"]
    wanted = {r["px_symbol"] for r in raw if r.get("px_symbol")}
    if wanted:
        prices = _quotes(wanted)
        at = _iso(_utcnow())
        for r in raw:
            hit = prices.get(r.get("px_symbol") or "")
            if hit:
                r["px"], r["px_prev_close"], r["px_at"] = hit[0], hit[1], at
    now = _utcnow()
    written = 0
    for kind, rows in taken.items():
        by_day: dict[str, list[dict]] = {}
        for r in rows:
            stamp = r.get("first_seen") if kind == "raw" else r.get("ts")
            by_day.setdefault((stamp or _iso(now))[:10], []).append(r)
        for day, day_rows in by_day.items():
            try:
                _write_piece(kind, day, day_rows, now)
                written += len(day_rows)
            except OSError as exc:
                _state["flush_error"] = error_label(exc)
                logger.warning("news archive: cannot write %s %s (%s)", kind, day, error_label(exc))
                with _lock:       # keep them for the next flush
                    _buf[kind][:0] = day_rows
    _state["last_flush"] = _iso(now)
    _prune_seen(now)
    return written


def _prune_seen(now: datetime) -> None:
    if _seen is None:
        return
    cutoff = (now.date() - timedelta(days=SEEN_DAYS)).isoformat()
    with _lock:
        for key in [k for k, d in _seen.items() if d < cutoff]:
            del _seen[key]


def _local_days(kind: str) -> list[str]:
    try:
        return sorted(p.name for p in (local_root() / kind).iterdir()
                      if p.is_dir() and _DAY.match(p.name))
    except OSError:
        return []


def upload() -> int:
    """Copy local pieces the Drive does not hold yet. Returns files copied."""
    base = drive_root()
    if base is None:
        return 0
    copied = 0
    for kind in KINDS:
        for day in _local_days(kind):
            held = set(_meta(base, kind, day).get("pieces") or [])
            for path in _pieces(local_root() / kind / day):
                tag = f"{kind}/{day}/{path.name}"
                if tag in _uploaded:
                    continue
                target = base / kind / day / path.name
                if path.name in held or target.exists():
                    _uploaded.add(tag)
                    continue
                try:
                    _atomic_write(target, path.read_bytes())
                except OSError as exc:
                    logger.warning("news archive: upload %s failed (%s)", tag, error_label(exc))
                    return copied
                _uploaded.add(tag)
                copied += 1
    return copied


def compact(base: Path, kind: str, day: str) -> int:
    """Join the day's pieces into `<day>.jsonl.gz` (with what it held before) and
    remove them. Returns rows in the joined file, 0 when there was nothing to join."""
    found = _pieces(base / kind / day)
    if not found:
        return 0
    whole = base / kind / f"{day}.jsonl.gz"
    rows = _read_file(whole) if whole.exists() else []
    for path in found:
        rows.extend(_read_file(path))
    merged = _merge(kind, rows)
    meta = _meta(base, kind, day)
    held = sorted(set(meta.get("pieces") or []) | {p.name for p in found})
    _atomic_write(whole, _encode(merged))
    _atomic_write(base / kind / f"{day}.json", json.dumps(
        {"v": SCHEMA, "rows": len(merged), "pieces": held, "joined_at": _iso(_utcnow()),
         "by": _device()}, ensure_ascii=False).encode("utf-8"))
    for path in found:
        try:
            path.unlink()
        except OSError:
            pass
    try:
        (base / kind / day).rmdir()
    except OSError:
        pass
    return len(merged)


def compact_due(base: Path, today: str | None = None) -> int:
    """Join every day old enough. Returns days joined."""
    today_d = datetime.strptime(today, "%Y-%m-%d").date() if today else _utcnow().date()
    last = (today_d - timedelta(days=COMPACT_AFTER_DAYS)).isoformat()
    done = 0
    for kind in KINDS:
        try:
            days = sorted(p.name for p in (base / kind).iterdir() if p.is_dir() and _DAY.match(p.name))
        except OSError:
            continue
        for day in days:
            if day <= last and compact(base, kind, day):
                done += 1
    _state["last_compact"] = _iso(_utcnow())
    return done


def prune_local(today: str | None = None) -> int:
    """Remove local day folders older than LOCAL_KEEP_DAYS whose every piece the
    Drive holds. Only when the Drive is there: otherwise local is the archive."""
    base = drive_root()
    if base is None:
        return 0
    today_d = datetime.strptime(today, "%Y-%m-%d").date() if today else _utcnow().date()
    cutoff = (today_d - timedelta(days=LOCAL_KEEP_DAYS)).isoformat()
    removed = 0
    for kind in KINDS:
        for day in _local_days(kind):
            if day >= cutoff:
                continue
            held = set(_meta(base, kind, day).get("pieces") or [])
            names = [p.name for p in _pieces(local_root() / kind / day)]
            if all(n in held or (base / kind / day / n).exists() for n in names):
                shutil.rmtree(local_root() / kind / day, ignore_errors=True)
                removed += 1
    return removed


# ── scores: one model's labels over the archived headlines ────────────────────
#
#   models/<model_id>.json             what the model is (hashes, never licensed words)
#   scores/<model_id>/<day>.jsonl.gz   {id, symbol, label, pos, neg, matched} per (id, symbol)
#
# Written whole for a finished day (a day still growing is left until it is over,
# unless asked). A scored day that has since gained rows (a late piece) is scored
# again. Never written for a model that is not ready (e.g. LM lexicon missing):
# its id differs, but its labels are not the model's.

def _score_base() -> Path:
    return drive_root() or local_root()


def scores_path(base: Path, model_id: str, day: str) -> Path:
    return base / "scores" / model_id / f"{day}.jsonl.gz"


def raw_days() -> list[str]:
    days: set[str] = set()
    for base in (drive_root(), local_root()):
        if base is None:
            continue
        try:
            for p in (base / "raw").iterdir():
                stem = p.name.split(".")[0]
                if _DAY.match(stem):
                    days.add(stem)
        except OSError:
            continue
    return sorted(days)


def read_scores(model_id: str, day: str) -> dict[tuple[str, str], dict]:
    """(id, symbol) → score row, from wherever this machine sees them."""
    out: dict[tuple[str, str], dict] = {}
    for base in (local_root(), drive_root()):
        if base is None:
            continue
        path = scores_path(base, model_id, day)
        if path.exists():
            for r in _read_file(path):
                out[(r.get("id"), r.get("symbol"))] = r
    return out


def rescore(model=None, days: list[str] | None = None, *, force: bool = False,
            include_today: bool = False) -> dict:
    """Score archived headlines with `model` (default: the active one). Returns what
    was written, skipped (already complete) and why nothing happened when it did not."""
    import tone_models
    m = model or tone_models.active()
    mid = m.model_id()
    out: dict = {"model_id": mid, "ready": m.ready(), "written": {}, "skipped": []}
    if not out["ready"]:
        out["reason"] = "model not ready — its labels would not be the model's"
        return out
    base = _score_base()
    meta = base / "models" / f"{mid}.json"
    if not meta.exists():
        _atomic_write(meta, json.dumps({**m.describe(), "created_at": _iso(_utcnow()),
                                        "by": _device()}, ensure_ascii=False, indent=1).encode("utf-8"))
    today = _utcnow().date().isoformat()
    for day in (days or raw_days()):
        if not _DAY.match(day) or (day >= today and not include_today):
            continue
        raw = read_day("raw", day)
        titles: dict[tuple[str, str], str] = {}
        for r in raw:
            titles.setdefault((r.get("id"), r.get("symbol")), r.get("title") or "")
        if not titles:
            continue
        path = scores_path(base, mid, day)
        if not force and path.exists():
            have = {(r.get("id"), r.get("symbol")) for r in _read_file(path)}
            if have >= titles.keys():
                out["skipped"].append(day)
                continue
        keys = sorted(titles)
        if m.target_aware:
            scored = m.score_many([(titles[k], k[1]) for k in keys])
        else:   # one score per headline, shared by its symbols
            title_of = {k[0]: titles[k] for k in keys}
            ids = sorted(title_of)
            by_id = dict(zip(ids, m.score_many([(title_of[h], None) for h in ids])))
            scored = [by_id[k[0]] for k in keys]
        rows = [{"id": k[0], "symbol": k[1], **s.row()} for k, s in zip(keys, scored)]
        _atomic_write(path, _encode(rows))
        out["written"][day] = len(rows)
    return out


# ── background ────────────────────────────────────────────────────────────────

def _holds_lease() -> bool:
    """Drive mounted → only the lease holder pulls and joins. No Drive → this machine does."""
    base = drive_root()
    if base is None:
        return True
    try:
        import tape_drive
        base.mkdir(parents=True, exist_ok=True)
        ours, _ = tape_drive.hold_lease(base, _device())
        return ours
    except Exception as exc:  # noqa: BLE001
        logger.warning("news archive: lease failed (%s)", error_label(exc))
        return False


def _watchlist_symbols() -> list[str]:
    """The pins, in the order the NEWS view reads them (first 30)."""
    from db import get_db
    with get_db() as conn:
        rows = conn.execute(
            "SELECT a.symbol FROM pinned_assets a LEFT JOIN pin_groups g ON g.id = a.group_id "
            "ORDER BY COALESCE(g.sort_order, 0), a.sort_order, a.added_at"
        ).fetchall()
    out: list[str] = []
    for (sym,) in rows:
        s = (sym or "").strip().upper()
        if s and s not in out:
            out.append(s)
    return out[:30]


# ── The background round ──────────────────────────────────────────────────────
# Until 2026-12-17 a round asked for everything at once: ~250 pulls inside one
# minute, every 15 minutes, 92 % of them bringing nothing new — and Google answered
# the burst with 429. Now a round is a list of small jobs spread over the interval,
# and a (symbol, source) that has been quiet is asked less often. Replayed on the
# pulls recorded 2026-12-09 … 17: 56 % fewer pulls, 84 % of new headlines still
# seen within one interval, the rest at most an hour late.

#: Nasdaq refuses this client (403) all day: not asked in the background. The NEWS
#: view still may, when the user keeps it ticked.
_NOT_IN_BACKGROUND = {"nasdaq"}
_QUIET_S = ((6 * 3600, 1), (24 * 3600, 2))   # last new headline this recent → every n rounds
_QUIET_MAX = 4
_QUIET_CAP_S = 3600
_SPREAD = 0.8                                # share of the interval the jobs are spread over

_last_new: dict[tuple[str, str, str], float] = {}     # (origin, symbol, via) → epoch
_last_asked: dict[tuple[str, str, str], float] = {}


def _load_last_new() -> None:
    """When each pair last brought something, from the recorded pulls of two days."""
    today = _utcnow().date()
    for day in (today - timedelta(days=1), today):
        for r in read_day("coverage", day.isoformat()):
            if r.get("ok") and r.get("new"):
                key = (r.get("origin"), r.get("symbol"), r.get("via"))
                at = datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).timestamp()
                _last_new[key] = max(at, _last_new.get(key, 0.0))


def _due(key: tuple[str, str, str], interval: int, now: float) -> bool:
    """Is this pair's turn in the round that starts at `now`?"""
    asked = _last_asked.get(key)
    if asked is None:
        return True
    quiet = now - _last_new.get(key, 0.0)
    rounds = next((n for limit, n in _QUIET_S if quiet < limit), _QUIET_MAX)
    every = max(interval, min(rounds * interval, _QUIET_CAP_S))
    # Half a round of slack: a job's place in the round moves as the list changes.
    return now - asked >= every - interval / 2


def round_jobs(interval: int, now: float) -> list:
    """The pulls of one background round, as functions to call one after another."""
    from routers import news, news_rotation, news_watchlist

    def watchlist(symbol: str, sources: list[str]):
        def job() -> None:
            for src in sources:
                _last_asked[("watchlist", symbol, src)] = time.time()
            news_watchlist.watchlist_news(
                symbols=symbol, per_symbol=6, per_source=6, sources=",".join(sources),
                polymarket=0, fresh=0, wait=None, settle=0,
            )
        return job

    def group(market: str, row: dict):
        def job() -> None:
            _last_asked[("rotation", row["id"], "rotation")] = time.time()
            news_rotation.background_pull(market, row)
        return job

    jobs = [lambda: news._build_feed(list(news.DEFAULT_TOPICS), 150)]
    for sym in _watchlist_symbols():
        due = [src for src in news_watchlist._SOURCES if src not in _NOT_IN_BACKGROUND
               and _due(("watchlist", sym, src), interval, now)]
        if due:
            jobs.append(watchlist(sym, due))
    for market, row in news_rotation.background_groups():
        if _due(("rotation", row["id"], "rotation"), interval, now):
            jobs.append(group(market, row))
    return jobs


def pull_round(interval: int, sleep=time.sleep) -> int:
    """One background round, through the routes' own caches (a pull still fresh is not
    repeated), spread over the interval. Returns how many jobs ran."""
    started = time.time()
    jobs = round_jobs(interval, started)
    step = interval * _SPREAD / max(1, len(jobs))
    done = 0
    for i, job in enumerate(jobs):
        sleep(max(0.0, started + i * step - time.time()))
        if not _state.get("lease"):
            break                       # another machine records now
        try:
            job()
            done += 1
        except Exception as exc:  # noqa: BLE001 - one job must not end the round
            _state["pull_error"] = error_label(exc)
            logger.warning("news archive: background pull (%s)", error_label(exc))
    _state["last_pull"] = _iso(_utcnow())
    _state["last_jobs"] = done
    return done


def _flush_loop() -> None:
    next_compact = time.monotonic() + 300
    while True:
        try:
            # Renewed every tick: the lease goes stale after tape_drive.LEASE_STALE_S
            # (180 s), far less than the pull interval.
            _state["lease"] = _holds_lease()
        except Exception as exc:  # noqa: BLE001
            logger.warning("lease check failed: %s", exc)
            _state["lease"] = False
        time.sleep(FLUSH_S)
        try:
            flush()
            upload()
            if time.monotonic() >= next_compact:
                next_compact = time.monotonic() + COMPACT_EVERY_S
                base = drive_root()
                if base is not None and _state.get("lease"):
                    compact_due(base)
                    prune_local()
                    _state["last_rescore"] = rescore().get("written")
                elif base is None and mode() == "local":
                    compact_due(local_root())
                    _state["last_rescore"] = rescore().get("written")
        except Exception as exc:  # noqa: BLE001
            _state["flush_error"] = error_label(exc)
            logger.warning("news archive: flush loop (%s)", error_label(exc))


def _pull_loop(interval: int) -> None:
    time.sleep(STARTUP_DELAY)
    try:
        _load_last_new()
    except Exception as exc:  # noqa: BLE001 - then every pair starts as quiet
        logger.warning("news archive: quiet pairs not read (%s)", error_label(exc))
    while True:
        started = time.time()
        try:
            if _state.get("lease"):
                _state["pull_error"] = None
                pull_round(interval)
        except Exception as exc:  # noqa: BLE001
            _state["pull_error"] = error_label(exc)
            logger.warning("news archive: background pull (%s)", error_label(exc))
        time.sleep(max(30.0, started + interval - time.time()))


def start_background_recorder() -> None:
    global _started
    if _started or mode() == "off":
        if mode() == "off":
            logger.info("news archive: off (NEWS_ARCHIVE=off)")
        return
    _started = True
    threading.Thread(target=_flush_loop, daemon=True, name="news-archive-flush").start()
    interval = interval_seconds()
    if interval:
        threading.Thread(target=_pull_loop, args=(interval,), daemon=True,
                         name="news-archive-pull").start()
    atexit.register(_flush_at_exit)
    logger.info("news archive: started (%s, background pulls every %ss)", mode(), interval or "—")


def _flush_at_exit() -> None:
    try:
        flush()
    except Exception as exc:  # noqa: BLE001
        logger.warning("headlines lost at exit: %s", exc)


# ── status ────────────────────────────────────────────────────────────────────

def status(day: str | None = None) -> dict:
    base = drive_root()
    lease = None
    if base is not None:
        try:
            lease = json.loads((base / "recorder.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lease = None
    with _lock:
        buffered = {k: len(_buf[k]) for k in KINDS}
    out: dict = {
        "mode": mode(), "device": _device(), "drive": base is not None,
        "interval_s": interval_seconds(), "started": _started,
        "recorder": lease.get("device") if lease else None,
        "buffered": buffered, **_state,
        "local_days": {k: _local_days(k)[-10:] for k in KINDS},
    }
    try:
        import tone_models
        m = tone_models.active()
        mid = m.model_id()
        sb = _score_base()
        scored = sorted(p.name.split(".")[0] for p in (sb / "scores" / mid).iterdir()) \
            if (sb / "scores" / mid).is_dir() else []
        out["tone_model"] = {"model_id": mid, "ready": m.ready(), "scored_days": scored[-10:]}
    except Exception as exc:  # noqa: BLE001
        out["tone_model"] = {"error": error_label(exc)}
    if base is not None:
        drive_days: dict[str, list] = {}
        for kind in KINDS:
            try:
                names = {p.name.split(".")[0] for p in (base / kind).iterdir()
                         if _DAY.match(p.name.split(".")[0])}
            except OSError:
                names = set()
            drive_days[kind] = sorted(names)[-10:]
        out["drive_days"] = drive_days
    if day:
        raw = read_day("raw", day)
        cov = read_day("coverage", day)
        out["day"] = {
            "day": day, "headlines": len({r["id"] for r in raw}), "sightings": len(raw),
            "priced": sum(1 for r in raw if r.get("px") is not None),
            "pulls": len(cov), "failed_pulls": sum(1 for r in cov if not r.get("ok")),
            "symbols": len({r["symbol"] for r in raw}),
        }
    return out
