"""The user's take-profit rebalance rules: one row (`rebalance_rules`), read by PORT → RISK,
SETTINGS and the guard's background scan. What the rules do is rebalance.py; the plan they
give today's book is routers/risk.py `_rebalance_plan`.

Python: one SQLite row.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel

import rebalance
from cache import TTLCache
from db import get_db

logger = logging.getLogger("rebalance_rules")

# Plans worked out from the rules, 5 min; dropped when a rule or a decision changes.
plans: TTLCache = TTLCache(ttl=300, maxsize=16)


class RebalanceRulesIn(BaseModel):
    min_gain_pct: Optional[float] = None
    band_abs_pp: Optional[float] = None
    band_rel_pct: Optional[float] = None
    rebal_to: Optional[str] = None
    min_hold_days: Optional[int] = None
    min_gap_days: Optional[int] = None
    earn_before_days: Optional[int] = None
    earn_after_days: Optional[int] = None


def load() -> rebalance.Rules:
    """The saved rules, or the defaults when none are saved or the row cannot be read."""
    with get_db() as conn:
        row = conn.execute("SELECT rules_json FROM rebalance_rules WHERE id = 1").fetchone()
    try:
        return rebalance.Rules.from_dict(json.loads(row["rules_json"]) if row else None)
    except (ValueError, TypeError):
        logger.warning("rebalance_rules row is invalid — using defaults")
        return rebalance.Rules()


def save(body: RebalanceRulesIn) -> dict:
    """Merge into the saved rules. Fields left out keep their value; 400 when one cannot be."""
    cur = load().as_dict()
    cur.update({k: v for k, v in body.model_dump().items() if v is not None})
    try:
        rules = rebalance.Rules.from_dict(cur)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    with get_db() as conn:
        conn.execute(
            "INSERT INTO rebalance_rules (id, rules_json, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET rules_json = excluded.rules_json, updated_at = excluded.updated_at",
            (json.dumps(rules.as_dict()), datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    plans.clear()
    return {"rules": rules.as_dict()}


def reset() -> dict:
    """Back to the defaults."""
    with get_db() as conn:
        conn.execute("DELETE FROM rebalance_rules")
        conn.commit()
    plans.clear()
    return {"rules": rebalance.Rules().as_dict()}
