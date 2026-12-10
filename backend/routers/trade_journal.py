"""Trade journal routes — `/api/v2/journal/*`.

Step 1 (memory/plans/trade-journal.md): the DAY panel of PORT → ANALYTICS.
Read-only; the gathering is `backend/trade_journal.py`.

  GET /api/v2/journal/day/{day}?account_id=&base_currency=
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

import trade_journal
from db import get_db
from routers.trade_history import _check_account

router = APIRouter(prefix="/api/v2/journal")


@router.get("/day/{day}")
def get_day(day: str, account_id: Optional[str] = Query(None),
            base_currency: str = Query("THB")):
    try:
        d = trade_journal.parse_day(day)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with get_db() as conn:
        scope = _check_account(conn, account_id)
    return trade_journal.day(d, scope, base_currency)
