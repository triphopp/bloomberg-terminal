"""Which money rows differ between two machines that sync through the op-log?

The op-log publishes only a fingerprint per table (sync/oplog.py publish_state),
so it can say THAT two machines differ, never WHERE — and it says even that only
while both have applied exactly the same ops. This script answers where.

    # on the other machine (alvis), from the repo root; the backend may keep running
    python backend/scripts/compare_devices.py export

    # on this machine, after Google Drive has carried the file over
    python backend/scripts/compare_devices.py diff            # add --full for every row

Read-only on both machines: the database is opened read-only, nothing is
resolved, repaired or sent to the other side. `export` writes one file, to
<SYNC_DIR>/device-compare/<device>.json. It holds the portfolio in plain text,
so a path inside the repository (it is public) is refused; delete the file when
the question is settled.

How a difference is read — each row is compared with what the op-log says the
other machine should hold at the point it has reached:
  WAITING     the other machine has not received our newest edit yet, or we have
              not received theirs: syncing settles it
  DRIFTED     both have seen the same edits of the row and still hold different
              content: syncing will never settle it. The report says which side
              no longer matches the log
  STAMP ONLY  only updated_at differs
  TYPE ONLY   same value, stored as another type (1 / 1.0 / "1")

Python, not Rust: a one-off diagnostic over the FastAPI app's own SQLite code.
The file can also be copied out of the repo and run from its root.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def _find_backend() -> Path:
    here = Path(__file__).resolve()
    for p in (here.parents[1], Path.cwd(), Path.cwd() / "backend"):
        if (p / "sync" / "oplog.py").exists():
            return p.resolve()
    raise SystemExit("run this from the repository root (backend/sync/oplog.py not found)")


BACKEND = _find_backend()
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from config import DB_PATH  # noqa: E402
from db import connect  # noqa: E402
from sync import oplog  # noqa: E402
from sync.config import MONEY_TABLES, TABLE_PK, TOMB_SEP, sync_dir  # noqa: E402

FORMAT = 1
STAMPS = {"updated_at"}
#: What identifies a row to a person, per table (only columns that exist are shown).
LABEL = {
    "trades": ("account_id", "symbol", "date_entry", "date_exit", "volume"),
    "ledger_events": ("account_id", "wallet", "trade_date", "type", "symbol", "net_cash", "source_key"),
    "option_trades": ("account_id", "trade_date", "side", "quantity", "price"),
    "cash_ledger": ("account_id", "date", "entry_type", "investment"),
    "dividends": ("account_id", "asset", "ex_date", "total_received"),
}


# ── reading one machine ──────────────────────────────────────────────────────
def db_file() -> Path:
    """The file the backend opens. It runs from backend/, so a relative name is
    read from there whatever the current folder is: a portfolio.db left in the
    repo root is another, empty database."""
    return (BACKEND / DB_PATH).resolve()


def device_name(db: Path) -> str:
    """oplog.device_id() without its side effect of writing the identity file."""
    explicit = os.getenv("OPLOG_DEVICE_ID", "").strip()
    if explicit:
        return explicit
    try:
        return db.with_name(f".oplog_device_{db.stem}").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


def _commit() -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _key(table: str, row: dict) -> str:
    return TOMB_SEP.join(str(row[c]) for c in TABLE_PK[table])


def snapshot(conn: sqlite3.Connection, device: str) -> dict:
    """Every money row plus how far this machine has read the op-log, as of one
    moment (a read transaction: the backend may be writing)."""
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")
    try:
        tables = {}
        for t in sorted(MONEY_TABLES):
            cols = oplog._columns(conn, t)
            if not cols or t not in TABLE_PK:
                continue
            rows = {}
            for r in conn.execute(f"SELECT * FROM {t}"):
                d = dict(r)
                rows[_key(t, d)] = d
            heads = {r[0]: [r[1], r[2]] for r in conn.execute(
                "SELECT h.row_key, o.device, o.seq FROM sync_row_head h JOIN sync_oplog o ON o.op_id = h.op_id "
                "WHERE h.table_name = ?", (t,))}
            tables[t] = {"columns": cols, "rows": rows, "heads": heads}
        conflicts = [dict(r) for r in conn.execute(
            "SELECT table_name, row_key, reason, kept_device, other_device, detected_at, resolved_at, resolution "
            "FROM sync_conflicts ORDER BY detected_at")]
        return {
            "format": FORMAT, "device": device, "at": datetime.now(timezone.utc).isoformat(),
            "commit": _commit(), "vector": oplog.vector(conn, device),
            "fingerprint": oplog.fingerprint(conn),
            "pending": conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0],
            "conflicts": conflicts, "tables": tables,
        }
    finally:
        conn.execute("ROLLBACK")


# ── comparing ────────────────────────────────────────────────────────────────
def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return v
    return v


def changed(a: dict | None, b: dict | None, cols) -> list[str]:
    """Columns whose stored values are not identical (1 and 1.0 are not: the
    fingerprint tells them apart)."""
    a, b = a or {}, b or {}
    return [c for c in cols if json.dumps(a.get(c), default=str) != json.dumps(b.get(c), default=str)]


def _seen(op, vector: dict) -> bool:
    return op["seq"] <= vector.get(op["device"], 0)


def diff_table(table: str, here: dict, there: dict, ops: dict[str, list], vhere: dict, vthere: dict) -> list[dict]:
    """One entry per row that is not identical. `ops`: our op-log by row key, oldest first."""
    cols = [c for c in here["columns"] if c in there["columns"]]
    out = []
    for key in sorted(set(here["rows"]) | set(there["rows"])):
        mine, theirs = here["rows"].get(key), there["rows"].get(key)
        fields = changed(mine, theirs, cols)
        if (mine is None) == (theirs is None) and not fields:
            continue
        log = ops.get(key, [])
        shared = [o for o in log if _seen(o, vthere)]
        newest = shared[-1] if shared else None
        expected = json.loads(newest["row_json"]) if newest and newest["row_json"] else None

        def follows_log(row) -> bool | None:
            """Does this side hold what the newest op both have seen says?"""
            if newest is None:
                return None
            if row is None or expected is None:
                return row is None and expected is None
            return not changed(row, expected, [c for c in cols if c in expected and c not in STAMPS])

        head = there["heads"].get(key)
        ahead = bool(head) and head[1] > vhere.get(head[0], 0)  # they hold an edit we have not read
        unsent = len(shared) < len(log)
        present = mine is not None and theirs is not None
        if ahead:
            kind = "WAITING"
        elif unsent and (follows_log(theirs) or (newest is None and theirs is None)):
            kind = "WAITING"
        elif present and set(fields) <= STAMPS:
            kind = "STAMP ONLY"
        elif present and all(_num(mine[c]) == _num(theirs[c]) for c in fields if c not in STAMPS):
            kind = "TYPE ONLY"
        else:
            kind = "DRIFTED"
        out.append({
            "kind": kind, "key": key, "mine": mine, "theirs": theirs,
            "fields": [c for c in fields if c not in STAMPS] if present else [],
            # with an edit still travelling our row is meant to be past the shared op
            "mine_ok": None if unsent else follows_log(mine), "theirs_ok": follows_log(theirs),
            "expected": expected, "last_op": [newest["device"], newest["seq"]] if newest else None,
        })
    return out


def read_ops(conn: sqlite3.Connection, table: str) -> dict[str, list]:
    ops: dict[str, list] = {}
    for r in conn.execute("SELECT row_key, device, seq, row_json FROM sync_oplog WHERE table_name = ? "
                          "ORDER BY hlc, device, op_id", (table,)):
        ops.setdefault(r["row_key"], []).append(r)
    return ops


def compare(conn: sqlite3.Connection, here: dict, there: dict) -> dict[str, list[dict]]:
    conn.row_factory = sqlite3.Row
    return {t: diff_table(t, here["tables"][t], there["tables"][t], read_ops(conn, t), here["vector"], there["vector"])
            for t in here["tables"] if t in there["tables"]}


# ── printing ─────────────────────────────────────────────────────────────────
def _label(table: str, row: dict) -> str:
    names = LABEL.get(table) or tuple(TABLE_PK[table])
    return " · ".join(str(row[c]) for c in names if row.get(c) not in (None, ""))


def _short(v) -> str:
    s = "—" if v is None else repr(v) if isinstance(v, str) else str(v)
    return s if len(s) <= 60 else s[:57] + "..."


def _verdict(d: dict, here: str, there: str) -> str:
    if d["mine_ok"] and d["theirs_ok"] is False:
        return f"{there} no longer matches the log"
    if d["theirs_ok"] and d["mine_ok"] is False:
        return f"{here} no longer matches the log"
    if d["mine_ok"] is False and d["theirs_ok"] is False:
        return "neither side matches the log"
    if d["mine_ok"] is None and d["theirs_ok"] is False:
        return f"{there} does not match the log (and has not read our newest edit)"
    return "the log cannot tell which side is right"


def report(here: dict, there: dict, result: dict[str, list[dict]], full: bool = False) -> int:
    """Print it. Returns how many rows have drifted."""
    a, b = here["device"], there["device"]
    print(f"here : {a}  commit {here['commit']}  op-log {here['vector']}")
    print(f"there: {b}  commit {there['commit']}  op-log {there['vector']}  exported {there['at'][:19]} UTC")
    if there["pending"]:
        print(f"  {b} had {there['pending']} edit(s) not yet written to its op-log")
    drifted = 0
    for t in sorted(result):
        rows = result[t]
        ca, cb = set(here["tables"][t]["columns"]), set(there["tables"][t]["columns"])
        if ca != cb:
            print(f"\n{t}: columns differ — only here {sorted(ca - cb)}, only there {sorted(cb - ca)}")
        n = Counter(d["kind"] for d in rows)
        drifted += n["DRIFTED"]
        total = f"{len(here['tables'][t]['rows'])} here / {len(there['tables'][t]['rows'])} there"
        print(f"\n{t} ({total}): " + (", ".join(f"{v} {k}" for k, v in sorted(n.items())) or "identical"))
        shown = [d for d in rows if full or d["kind"] in ("DRIFTED", "TYPE ONLY")]
        for d in shown if full else shown[:20]:
            print(f"  [{d['kind']}] {_label(t, d['mine'] or d['theirs'])}   id {d['key'].replace(TOMB_SEP, '|')}")
            if d["mine"] is None or d["theirs"] is None:
                print(f"      only on {b if d['mine'] is None else a}")
            for c in d["fields"]:
                print(f"      {c}: here {_short(d['mine'][c])} | there {_short(d['theirs'][c])}")
            if d["kind"] == "DRIFTED":
                print(f"      → {_verdict(d, a, b)}")
        if not full and len(shown) > 20:
            print(f"  … {len(shown) - 20} more (--full)")
    bad = [c for c in there["conflicts"] if c["table_name"] in MONEY_TABLES or str(c["reason"]).startswith("apply failed")]
    if bad:
        print(f"\nconflicts recorded on {b} that touch money tables or failed to apply:")
        for c in bad:
            print(f"  {c['detected_at'][:19]} {c['table_name']} {c['row_key'].replace(TOMB_SEP, '|')} — {c['reason']}"
                  f" ({c['resolution'] or 'open'})")
    print(f"\n{drifted} row(s) drifted — " + ("syncing will not settle these" if drifted else "nothing is lost between the two"))
    return drifted


# ── commands ─────────────────────────────────────────────────────────────────
def _inside_repo(p: Path) -> bool:
    try:
        p.resolve().relative_to(REPO)
        return True
    except ValueError:
        return False


def _folder() -> Path | None:
    base = sync_dir()
    return base / "device-compare" if base else None


def take(db: Path) -> dict:
    if not db.exists():
        raise SystemExit(f"no database at {db}")
    conn = connect(db, readonly=True)
    try:
        if not oplog._columns(conn, "sync_oplog"):
            raise SystemExit(f"{db} has never synced through the op-log — is this the database the backend uses?")
        return snapshot(conn, device_name(db))
    finally:
        conn.close()


def cmd_export(a) -> int:
    db = db_file()
    snap = take(db)
    folder = _folder()
    if not a.out and folder is None:
        print("no SYNC_DIR on this machine — say where to write with --out <file.json>")
        return 1
    out = Path(a.out) if a.out else folder / f"{snap['device']}.json"
    if _inside_repo(out):
        print(f"refused: {out} is inside the repository, and this file holds the portfolio")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.tmp")
    tmp.write_text(json.dumps(snap, default=str, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out)
    print(f"read {db} (read-only)")
    print(f"wrote {out}")
    print(f"  device {snap['device']} · commit {snap['commit']} · "
          f"{sum(len(t['rows']) for t in snap['tables'].values())} rows of {len(snap['tables'])} tables")
    print("now run `diff` on the other machine once Google Drive has synced the file")
    return 0


def cmd_diff(a) -> int:
    db = db_file()
    here = take(db)
    if a.file:
        files = [Path(a.file)]
    else:
        folder = _folder()
        files = [f for f in sorted(folder.glob("*.json")) if f.stem != here["device"]] if folder and folder.exists() else []
    if not files:
        print("no export from another machine yet — run `export` there first, then wait for Google Drive")
        return 1
    drifted = 0
    for f in files:
        there = json.loads(f.read_text(encoding="utf-8"))
        if there.get("format") != FORMAT:
            print(f"{f.name}: written by another version of this script — export it again")
            return 1
        if there["device"] == here["device"]:
            print(f"{f.name}: this is this machine's own export — nothing to compare")
            return 1
        conn = connect(db, readonly=True)
        try:
            drifted += report(here, there, compare(conn, here, there), a.full)
        finally:
            conn.close()
    return 2 if drifted else 0


def main() -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="write this machine's money rows for the other one to compare")
    e.add_argument("--out", help="file to write (default <SYNC_DIR>/device-compare/<device>.json)")
    e.set_defaults(fn=cmd_export)
    d = sub.add_parser("diff", help="compare this machine with an export (exit 2 = rows have drifted)")
    d.add_argument("file", nargs="?", help="default: every other machine's file in <SYNC_DIR>/device-compare")
    d.add_argument("--full", action="store_true", help="every row, the waiting ones too")
    d.set_defaults(fn=cmd_diff)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
