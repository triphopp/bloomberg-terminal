"""`seq` on GET /api/alerts/events — a TRADE GUARD condition's place among its
own recent events. The client pops a condition only for its first three and
lists the rest in PORT → RISK (components/bloomberg/lib/guard-inbox.ts), so a
wrong count either nags again or hides a new problem."""
import sqlite3
from contextlib import contextmanager


def _conn():
    from alerts.schema import create_alert_tables

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    create_alert_tables(conn)
    return conn


def _add(conn, rule_id, symbol, fired_at, bar_time):
    conn.execute(
        "INSERT INTO alert_events (rule_id, symbol, fired_at, bar_time, snapshot_json) "
        "VALUES (?, ?, ?, ?, '{}')",
        (rule_id, symbol, fired_at, bar_time),
    )


def test_seq_counts_per_condition_and_restarts_after_a_quiet_month(monkeypatch):
    from routers import alert_rules

    conn = _conn()
    for day in ("01", "02", "03", "04"):
        _add(conn, "guard:NEAR_STOP", "AAA", f"2026-11-{day}T03:00:00+00:00", f"2026-11-{day}")
    _add(conn, "guard:NEAR_STOP", "BBB", "2026-11-04T03:00:00+00:00", "2026-11-04")
    _add(conn, "guard:STOP_HIT", "AAA", "2026-11-04T03:00:00+00:00", "2026-11-04")
    # Gone for over 30 days, then back: starts again at 1.
    _add(conn, "guard:NEAR_STOP", "AAA", "2026-12-20T03:00:00+00:00", "2026-12-20")
    conn.commit()

    @contextmanager
    def fake_db():
        yield conn

    monkeypatch.setattr(alert_rules, "get_db", fake_db)
    out = alert_rules.list_events(limit=100, acked=False, rule_id=None)
    seq = {(e["ruleId"], e["symbol"], e["barTime"]): e["seq"] for e in out}
    assert [seq[("guard:NEAR_STOP", "AAA", f"2026-11-0{d}")] for d in (1, 2, 3, 4)] == [1, 2, 3, 4]
    assert seq[("guard:NEAR_STOP", "BBB", "2026-11-04")] == 1
    assert seq[("guard:STOP_HIT", "AAA", "2026-11-04")] == 1
    assert seq[("guard:NEAR_STOP", "AAA", "2026-12-20")] == 1
    # The rule_id filter still binds to its own placeholder.
    only = alert_rules.list_events(limit=100, acked=None, rule_id="guard:STOP_HIT")
    assert [e["symbol"] for e in only] == ["AAA"]
