"""Research figures — pictures a finding rests on (a report's exhibit, a chart, a slide).

A zettel holds a claim in prose and quotes the sentence it relies on. Some
sources say the important part in a picture: a sell-side exhibit, a vendor's
benchmark bar chart. This keeps the picture itself beside the note, so a later
reader checks the claim against what the source actually drew.

**Where** is decided per machine, never inside the repository — the repository
is public and an exhibit is usually someone else's licensed work:

    FIGURES_DIR      an explicit folder — wins over everything below
    otherwise        <cloud folder>/research-figures (the Google Drive folder the
                     portfolio syncs through, so both machines see the same
                     pictures), else this machine's app-data folder.

**Format.** Content-addressed: `<sha256>.<ext>` + `<sha256>.json` (title,
caption, source, the zettel / theses / symbols it belongs to). No database
table: nothing has to wait for every machine to run this code, and there is no
index file two machines would both rewrite. The same picture added twice is one
figure; the second add only adds its links. Id `F-<first 10 hex>`.

Nothing is deleted from here — like a zettel, a figure is evidence, and the
archive exists to retrace what a claim was resting on.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from actor import capture_actor, current_actor
from sync import config as sync_config

router = APIRouter(prefix="/api/v2/figures", dependencies=[Depends(capture_actor)])

REPO_ROOT = Path(__file__).resolve().parent.parent
SUBDIR = "research-figures"
MAX_BYTES = 15 * 1024 * 1024

_SHA = re.compile(r"^[0-9a-f]{64}$")
_FID = re.compile(r"^F-([0-9a-f]{10,64})$")
_MAGIC = ((b"\x89PNG", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"GIF8", ".gif"))
_MEDIA = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif"}
_DATA_URL = re.compile(r"^data:image/[a-z+.-]+;base64,(.*)$", re.S)


# ── Where ────────────────────────────────────────────────────────────────────

def _local_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "BloombergTerminal" / SUBDIR
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "BloombergTerminal" / SUBDIR
    return Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "bloomberg-terminal" / SUBDIR


def _inside_repo(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPO_ROOT)
        return True
    except (ValueError, OSError):
        return False


def resolve() -> dict:
    """Where figures live on this machine, and why. Never raises."""
    explicit = (os.getenv("FIGURES_DIR") or "").strip().strip("'\"").strip()
    if explicit:
        folder = Path(explicit)
        if not folder.is_absolute():
            return {"store": "custom", "dir": None, "reason": "FIGURES_DIR must be a full path"}
        if _inside_repo(folder):
            return {"store": "custom", "dir": None,
                    "reason": "FIGURES_DIR is inside the repository (public) — figures are not kept there"}
        return {"store": "custom", "dir": str(folder), "reason": None}
    try:
        root = sync_config.sync_dir()
    except Exception:
        root = None
    if root and root.is_dir():
        return {"store": "drive", "dir": str(root / SUBDIR), "reason": None}
    return {"store": "local", "dir": str(_local_dir()), "reason": None}


def _root() -> Path:
    where = resolve()
    if not where["dir"]:
        raise HTTPException(503, where["reason"])
    folder = Path(where["dir"])
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ── Files ────────────────────────────────────────────────────────────────────

def _ext_of(data: bytes) -> Optional[str]:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    for magic, ext in _MAGIC:
        if data.startswith(magic):
            return ext
    return None


def _size_of(data: bytes) -> tuple[Optional[int], Optional[int]]:
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(data)) as im:
            return im.width, im.height
    except Exception:
        return None, None


def _write_atomic(path: Path, payload: bytes) -> None:
    """Temp file + rename: a synced folder never shows the other machine half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _write_meta(root: Path, meta: dict) -> None:
    _write_atomic(root / f"{meta['sha256']}.json",
                  json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))


def _read_meta(path: Path) -> Optional[dict]:
    try:
        meta = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) and _SHA.match(str(meta.get("sha256", ""))) else None


def _all(root: Path) -> list[dict]:
    rows = [m for p in root.glob("*.json") if (m := _read_meta(p))]
    rows.sort(key=lambda m: m.get("added_at") or "", reverse=True)
    return rows


def _find(root: Path, fid: str) -> dict:
    """`F-<hex>` or the full sha256 → its metadata, or 404."""
    m = _FID.match(fid)
    prefix = m.group(1) if m else fid.lower()
    if not re.fullmatch(r"[0-9a-f]{10,64}", prefix):
        raise HTTPException(400, "figure id is F-<hex> or a sha256")
    hits = [p for p in root.glob(f"{prefix}*.json")]
    if not hits:
        raise HTTPException(404, f"figure {fid} not found")
    if len(hits) > 1:
        raise HTTPException(409, f"figure id {fid} is ambiguous — use more of the hash")
    meta = _read_meta(hits[0])
    if meta is None:
        raise HTTPException(500, f"figure {fid}: metadata unreadable")
    return meta


def _public(meta: dict) -> dict:
    return {**meta, "raw_url": f"/api/v2/figures/{meta['id']}/raw"}


def _merge_list(old: list, new: list) -> list:
    out = list(old or [])
    for v in new or []:
        if v and v not in out:
            out.append(v)
    return out


def _resolve_zettel(refs: list[str]) -> list[str]:
    """Z-0042 / uuid → uuid. A ref is renamed after a merge collision; the uuid is not."""
    if not refs:
        return []
    from db import get_db

    out: list[str] = []
    with get_db() as conn:
        for r in refs:
            row = conn.execute("SELECT id FROM zettel WHERE id = ? OR ref = ?", (r, r)).fetchone()
            if row is None:
                raise HTTPException(404, f"zettel {r} not found")
            out.append(row["id"])
    return out


def _check_theses(ids: list[str]) -> None:
    if not ids:
        return
    from db import get_db

    with get_db() as conn:
        for t in ids:
            if conn.execute("SELECT 1 FROM theses WHERE id = ?", (t,)).fetchone() is None:
                raise HTTPException(404, f"thesis {t} not found")


def _log_on_theses(thesis_ids: list[str], meta: dict, note: str) -> None:
    """A figure attached to a thesis shows on its timeline, like a zettel or a graph."""
    if not thesis_ids:
        return
    from db import get_db
    from routers.theses import _log_event

    with get_db() as conn:
        for t in thesis_ids:
            _log_event(conn, t, "FIGURE_ADDED",
                       {"figure": meta["id"], "title": meta.get("title") or meta.get("caption", "")[:80]},
                       note=note)


def for_zettel(zettel_id: str) -> list[dict]:
    """Figures of one note (by uuid), for GET /api/v2/zettel/{id}. Never raises."""
    try:
        where = resolve()
        if not where["dir"] or not Path(where["dir"]).is_dir():
            return []
        return [_public(m) for m in _all(Path(where["dir"])) if zettel_id in (m.get("zettel_ids") or [])]
    except Exception:
        return []


# ── API ──────────────────────────────────────────────────────────────────────

def _split(s) -> list[str]:
    if isinstance(s, list):
        return [str(x).strip() for x in s if str(x).strip()]
    return [x.strip() for x in str(s or "").split(",") if x.strip()]


class FigureIn(BaseModel):
    data: str                      # base64 or a data:image/...;base64, URL
    title: str = ""
    caption: str = ""              # what the picture shows, in words — the searchable part
    source_url: str = ""
    source_publisher: str = ""
    source_title: str = ""
    source_published_at: Optional[str] = None
    zettel: list[str] | str = []   # Z-refs or uuids
    thesis_ids: list[str] | str = []
    symbols: list[str] | str = []
    tags: str = ""
    original_name: str = ""


class FigurePatch(BaseModel):
    title: Optional[str] = None
    caption: Optional[str] = None
    tags: Optional[str] = None
    add_zettel: list[str] | str = []
    add_thesis_ids: list[str] | str = []
    add_symbols: list[str] | str = []
    reason: str = ""


@router.get("/where")
def where() -> dict:
    return resolve()


@router.get("")
def list_figures(
    zettel: Optional[str] = None,
    thesis_id: Optional[str] = None,
    symbol: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
) -> dict:
    where_ = resolve()
    if not where_["dir"] or not Path(where_["dir"]).is_dir():
        return {"figures": [], "total": 0, "store": where_}
    rows = _all(Path(where_["dir"]))
    if zettel:
        zid = _resolve_zettel([zettel])[0]
        rows = [m for m in rows if zid in (m.get("zettel_ids") or [])]
    if thesis_id:
        rows = [m for m in rows if thesis_id in (m.get("thesis_ids") or [])]
    if symbol:
        rows = [m for m in rows if symbol.upper() in (m.get("symbols") or [])]
    if q:
        needle = q.lower()
        rows = [m for m in rows if needle in " ".join(
            str(m.get(k) or "") for k in ("title", "caption", "tags", "source_publisher", "source_title")
        ).lower()]
    return {"figures": [_public(m) for m in rows[:limit]], "total": len(rows), "store": where_}


@router.post("")
def add_figure(body: FigureIn) -> dict:
    raw = body.data.strip()
    if (m := _DATA_URL.match(raw)):
        raw = m.group(1)
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:
        raise HTTPException(400, "data is not base64")
    if not data:
        raise HTTPException(400, "empty image")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"image over {MAX_BYTES // (1024 * 1024)} MB")
    ext = _ext_of(data)
    if ext is None:
        raise HTTPException(415, "only PNG, JPEG, WebP or GIF")
    if not (body.caption.strip() or body.title.strip()):
        raise HTTPException(422, "say what the picture shows — title or caption is required")

    zettel_ids = _resolve_zettel(_split(body.zettel))
    thesis_ids = _split(body.thesis_ids)
    _check_theses(thesis_ids)
    symbols = [s.upper() for s in _split(body.symbols)]

    root = _root()
    sha = hashlib.sha256(data).hexdigest()
    meta_path = root / f"{sha}.json"
    existing = _read_meta(meta_path) if meta_path.exists() else None
    now = datetime.utcnow().isoformat(timespec="seconds")

    if existing:
        new_theses = [t for t in thesis_ids if t not in (existing.get("thesis_ids") or [])]
        meta = {**existing}
        for k in ("title", "caption", "source_url", "source_publisher", "source_title",
                  "source_published_at", "tags"):
            if not meta.get(k) and getattr(body, k):
                meta[k] = getattr(body, k)
        meta["zettel_ids"] = _merge_list(meta.get("zettel_ids"), zettel_ids)
        meta["thesis_ids"] = _merge_list(meta.get("thesis_ids"), thesis_ids)
        meta["symbols"] = _merge_list(meta.get("symbols"), symbols)
        meta["updated_at"] = now
        _write_meta(root, meta)
        _log_on_theses(new_theses, meta, "figure attached")
        return {"figure": _public(meta), "created": False}

    width, height = _size_of(data)
    image_path = root / f"{sha}{ext}"
    if not image_path.exists():
        _write_atomic(image_path, data)
    meta = {
        "id": f"F-{sha[:10]}", "sha256": sha, "file": image_path.name,
        "media_type": _MEDIA[ext], "bytes": len(data), "width": width, "height": height,
        "title": body.title.strip(), "caption": body.caption.strip(),
        "source_url": body.source_url.strip(), "source_publisher": body.source_publisher.strip(),
        "source_title": body.source_title.strip(), "source_published_at": body.source_published_at,
        "zettel_ids": zettel_ids, "thesis_ids": thesis_ids, "symbols": symbols,
        "tags": body.tags.strip(), "original_name": Path(body.original_name).name,
        "added_at": now, "added_by": current_actor(), "updated_at": now,
    }
    _write_meta(root, meta)
    _log_on_theses(thesis_ids, meta, "figure added")
    return {"figure": _public(meta), "created": True}


@router.get("/{fid}")
def get_figure(fid: str) -> dict:
    return {"figure": _public(_find(_root(), fid))}


@router.get("/{fid}/raw")
def raw_figure(fid: str):
    root = _root()
    meta = _find(root, fid)
    path = root / meta["file"]
    if not path.is_file():
        # The JSON can arrive through Drive before the picture does.
        raise HTTPException(404, f"figure {fid}: image not on this machine yet")
    return FileResponse(path, media_type=meta["media_type"],
                        headers={"Cache-Control": "private, max-age=86400, immutable"})


@router.patch("/{fid}")
def patch_figure(fid: str, body: FigurePatch) -> dict:
    root = _root()
    meta = _find(root, fid)
    zettel_ids = _resolve_zettel(_split(body.add_zettel))
    thesis_ids = _split(body.add_thesis_ids)
    _check_theses(thesis_ids)
    new_theses = [t for t in thesis_ids if t not in (meta.get("thesis_ids") or [])]
    for k in ("title", "caption", "tags"):
        v = getattr(body, k)
        if v is not None:
            meta[k] = v.strip()
    meta["zettel_ids"] = _merge_list(meta.get("zettel_ids"), zettel_ids)
    meta["thesis_ids"] = _merge_list(meta.get("thesis_ids"), thesis_ids)
    meta["symbols"] = _merge_list(meta.get("symbols"), [s.upper() for s in _split(body.add_symbols)])
    meta["updated_at"] = datetime.utcnow().isoformat(timespec="seconds")
    _write_meta(root, meta)
    _log_on_theses(new_theses, meta, body.reason or "figure attached")
    return {"figure": _public(meta)}
