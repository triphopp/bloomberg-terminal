"""Each calendar year of a book on one row: NAV at both ends, money in, return beside an
index, realized profit, win rate, dividends (GET /api/v2/portfolio/years, the table under
the figures of PORT → ANALYTICS).

Worked out in Rust (`bt_core::years`, where the rules are written), from what the page's own
charts use: the curve of `nav_history.index` in the layer asked for, the closed rows of
`book_analytics.analytics_rows`, the dividends of `dividend_core`. A year with no NAV on
record has none; when its days are rebuilt the figures come by themselves.

Python because it is the shell: SQLite reads that hand rows to the kernel. No twin —
without the build the route answers 503 with the command.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Optional

import account_scope
import book_analytics
import dividend_core
import native_ext
import nav_core
import nav_history
from db import get_db
from portfolio_currency import live_usd_thb, report_currency

_CURVE = ("date", "nav", "capital_flow", "adjustment_flow", "port_index", "bench_index", "estimated")


def years(account_id: Optional[str] = None, base_currency: str = "THB", benchmark: str = "SPY",
          basis: str = "observed") -> dict:
    kernel = native_ext.require("acct", nav_core.KERNEL_VERSION)
    base = report_currency(base_currency)
    curve = nav_history.index(account_id, nav_history.EVERY_DAY, benchmark, base, basis)
    closed, opened = book_analytics.analytics_rows(account_id, base)
    scope, params = account_scope.where(account_id, "d.account_id")
    with get_db() as conn:
        dividends = [dict(r) for r in conn.execute(f"{dividend_core.ROWS_SQL} WHERE {scope}", params)]
        body = {"years": {
            "base_currency": base,
            "today": date.today().isoformat(),
            "closed": [_lot(r) for r in closed],
            "open": [_lot(r) for r in opened],
            "dividends": [dividend_core.row_json(r) for r in dividends],
            "curve": [{k: p[k] for k in _CURVE} for p in curve["points"]],
        }}
        out = json.loads(nav_core.call_native(kernel.book_years, body, conn, live_usd_thb()))
    return {**out, "basis": curve["basis"], "benchmark": curve["benchmark"],
            "benchmark_available": curve["benchmark_available"]}


def _lot(row: dict) -> dict:
    # An option row stands for a close matched to an opening and has no id of its own.
    return nav_core.lot_json({**row, "id": row.get("id") or ""}, None)
