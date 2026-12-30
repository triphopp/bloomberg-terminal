"""
Apply a merged snapshot into the local SQLite DB.

LWW upsert: a remote row overwrites the local row only when its updated_at is
newer (`WHERE excluded.updated_at > <table>.updated_at`). Local-only / newer rows
are preserved untouched.

The `_sync_guard` flag is raised for the whole restore so the per-row
updated_at / tombstone triggers stay silent — otherwise the act of restoring
would re-stamp updated_at (breaking LWW) and manufacture false tombstones.
"""
import logging
import sqlite3
from contextlib import contextmanager

from .config import APPEND_ONLY_TABLES, SYNC_TABLES, TABLE_PK, TOMB_SEP
from absent import warn_unless_absent

logger = logging.getLogger("sync.restore")


@contextmanager
def _guarded(conn: sqlite3.Connection):
    conn.execute("UPDATE _sync_guard SET active = 1")
    try:
        yield
    finally:
        conn.execute("UPDATE _sync_guard SET active = 0")


def _upsert(conn: sqlite3.Connection, table: str, pk: list[str], rows: list[dict]) -> int:
    if not rows:
        return 0
    applied = skipped = 0
    why = ""
    for row in rows:
        # A surrogate `id` must never cross devices. When the merge key is
        # something else (trade_audit_log keys on the uuid `event_id`, not on
        # its AUTOINCREMENT id), sending the peer's id inserts a value that
        # collides with a DIFFERENT local row — the peer's id 7 is not our id 7
        # — and ON CONFLICT(event_id) cannot catch a collision on id. Dropping
        # the column lets SQLite assign a fresh local id, which is what a
        # surrogate key is for. Tables whose natural key IS `id` (trades,
        # transactions, paper_option_positions) keep it.
        cols = [c for c in row.keys() if not (c == "id" and "id" not in pk)]
        collist = ", ".join(cols)
        placeholders = ", ".join("?" for _ in cols)
        conflict = ", ".join(pk)
        # never rewrite the conflict key or a surrogate id during upsert
        skip = set(pk) | {"id"}
        setters = [c for c in cols if c not in skip]
        if not setters or table in APPEND_ONLY_TABLES:
            # append-only: add what is missing, never touch what exists
            sql = (f"INSERT INTO {table} ({collist}) VALUES ({placeholders}) "
                   f"ON CONFLICT({conflict}) DO NOTHING")
        else:
            set_clause = ", ".join(f"{c} = excluded.{c}" for c in setters)
            # `>=`, not `>`: the merged row now carries max(local, remote)
            # timestamps, so a field-level merge that took the local row's stamp
            # and a peer's field would compare EQUAL and be skipped — the peer's
            # edit would vanish at the last step after surviving the merge.
            # Strictly-newer local rows are still refused, which is what guards
            # a write that lands between the export and this restore.
            sql = (f"INSERT INTO {table} ({collist}) VALUES ({placeholders}) "
                   f"ON CONFLICT({conflict}) DO UPDATE SET {set_clause} "
                   f"WHERE excluded.updated_at >= COALESCE({table}.updated_at, '')")
        try:
            cur = conn.execute(sql, [row[c] for c in cols])
            applied += cur.rowcount or 0
        except (sqlite3.OperationalError, sqlite3.IntegrityError) as exc:
            # OperationalError = column/shape drift between schema versions.
            # IntegrityError = this row cannot be placed (a constraint the merge
            # key does not cover). Both are per-ROW problems, but `restore` wraps
            # every table in one transaction, so letting either escape discards
            # the whole merge — which is how one bad audit-log row silently
            # stopped every option trade from ever arriving. Skip the row; the
            # rest of the snapshot still lands.
            skipped += 1
            why = str(exc)
            continue
    if skipped:
        logger.warning("%s: %d row(s) of the merge not stored: %s", table, skipped, why)
    return applied


def _apply_tombstone(conn: sqlite3.Connection, table: str, pk: list[str],
                     row_id: str, deleted_at: str) -> None:
    parts = row_id.split(TOMB_SEP)
    if len(parts) != len(pk):
        return
    where = " AND ".join(f"{c} = ?" for c in pk)
    try:
        conn.execute(
            f"DELETE FROM {table} WHERE {where} "
            f"AND (updated_at IS NULL OR updated_at < ?)",
            [*parts, deleted_at],
        )
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "delete not applied, %s", table)
        return
    conn.execute(
        "INSERT INTO sync_tombstones (table_name, row_id, deleted_at) VALUES (?, ?, ?) "
        "ON CONFLICT(table_name, row_id) DO UPDATE SET deleted_at = excluded.deleted_at "
        "WHERE excluded.deleted_at > sync_tombstones.deleted_at",
        [table, row_id, deleted_at],
    )


def restore(conn: sqlite3.Connection, tables: dict, tombstones: list) -> int:
    """Upsert merged rows + apply tombstones. Returns rows-applied count."""
    applied = 0
    with _guarded(conn):
        for table, pk in SYNC_TABLES:
            applied += _upsert(conn, table, pk, tables.get(table, []))
        for t in tombstones:
            tbl = t["table_name"]
            pk = TABLE_PK.get(tbl)
            if not pk or tbl in APPEND_ONLY_TABLES:
                continue
            _apply_tombstone(conn, tbl, pk, t["row_id"], t.get("deleted_at") or "")
    return applied
