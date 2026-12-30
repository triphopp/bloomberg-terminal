"""The user's risk budget: how much of the book's risk each holding, sector, thesis or account
may carry, and how much is in use (/risk/budget).

The arithmetic is risk_budget.py. Here is the saved row (one per scope, `risk_budgets`), which
thesis a holding belongs to, and the book it is held against. Python: SQLite and price reads;
moved from routers/risk.py (2026-12-30), same figures.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime
from typing import Optional

import numpy as np
import pandas as pd
from fastapi import HTTPException
from pydantic import BaseModel

import price_frames
import risk_budget
import risk_inputs
from absent import warn_unless_absent
from analytics import var_stats
from db import get_db
from portfolio_currency import report_currency

logger = logging.getLogger("book_risk_budget")


# ── What is saved ────────────────────────────────────────────────────────────

def saved(account_id: Optional[str]) -> risk_budget.Budget:
    with get_db() as conn:
        row = conn.execute("SELECT budget_json FROM risk_budgets WHERE account_id = ?",
                           (account_id or "all",)).fetchone()
    try:
        return risk_budget.Budget.from_dict(json.loads(row["budget_json"]) if row else None)
    except (ValueError, TypeError):
        logger.warning("risk_budgets row for %s is invalid — treating as unset", account_id or "all")
        return risk_budget.Budget()


class RiskBudgetIn(BaseModel):
    account_id: Optional[str] = None
    scope: Optional[str] = None                 # with `budgets`: the scope they replace
    budgets: Optional[dict[str, float]] = None  # key → % of total risk; replaces the scope's set
    vol_cap_pct: Optional[float] = None         # sent as null = clear the cap
    band_pp: Optional[float] = None


def save(body: RiskBudgetIn) -> dict:
    """`budgets` replaces the whole set of `scope`; the cap and the band change only when sent."""
    cur = saved(body.account_id).as_dict()
    if body.budgets is not None:
        if body.scope not in risk_budget.TARGET_SCOPES:
            raise HTTPException(status_code=400,
                                detail=f"scope must be one of {risk_budget.TARGET_SCOPES}")
        cur[body.scope] = {k: v for k, v in body.budgets.items() if v is not None}
    if "vol_cap_pct" in body.model_fields_set:
        cur["vol_cap_pct"] = body.vol_cap_pct
    if body.band_pp is not None:
        cur["band_pp"] = body.band_pp
    try:
        budget = risk_budget.Budget.from_dict(cur)
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    with get_db() as conn:
        conn.execute(
            "INSERT INTO risk_budgets (account_id, budget_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(account_id) DO UPDATE SET budget_json = excluded.budget_json, "
            "updated_at = excluded.updated_at",
            (body.account_id or "all", json.dumps(budget.as_dict(), ensure_ascii=False),
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    return {"budget": budget.as_dict()}


def forget(account_id: Optional[str]) -> dict:
    with get_db() as conn:
        conn.execute("DELETE FROM risk_budgets WHERE account_id = ?", (account_id or "all",))
        conn.commit()
    return {"budget": risk_budget.Budget().as_dict()}


# ── What it is held against ──────────────────────────────────────────────────

def _live_theses() -> tuple[dict[str, dict], dict[str, dict], dict[str, str]]:
    """(theses by id, the newest live one per symbol, trade id → thesis id)."""
    try:
        with get_db() as conn:
            theses = [dict(r) for r in conn.execute(
                "SELECT id, symbol, title, conviction, status FROM theses "
                "WHERE deleted_at IS NULL ORDER BY COALESCE(updated_at, created_at) DESC").fetchall()]
            links = conn.execute("SELECT thesis_id, trade_id FROM thesis_links").fetchall()
    except sqlite3.OperationalError as exc:
        warn_unless_absent(logger, exc, "theses for the risk budget")
        theses, links = [], []
    by_id = {t["id"]: t for t in theses}
    by_symbol: dict[str, dict] = {}
    for t in theses:
        if t["status"] not in ("invalidated", "closed"):
            by_symbol.setdefault(str(t["symbol"] or "").upper(), t)
    return by_id, by_symbol, {r["trade_id"]: r["thesis_id"] for r in links if r["thesis_id"] in by_id}


def theses_of(symbols: list[str], lots: dict[str, list[tuple[str, str, float]]],
              name: dict[str, str]) -> dict[str, tuple[str, str, Optional[int]]]:
    """yf symbol → (thesis id, title, conviction). An explicit thesis_links row
    wins; else the newest live thesis on the same symbol; else NONE_KEY. A
    symbol whose lots (trade id, symbol, value) point at different theses goes
    with the larger value."""
    by_id, by_symbol, linked = _live_theses()
    out: dict[str, tuple[str, str, Optional[int]]] = {}
    for yf_sym in symbols:
        tally: dict[str, float] = {}
        # Option exposure on a symbol with no stock lot: match on the underlying
        # (its label reads "NVDA (options Δ)").
        for trade_id, symbol, val in lots.get(yf_sym) or [("", name.get(yf_sym, yf_sym).split(" ")[0], 1.0)]:
            t = by_id.get(linked.get(trade_id, "")) or by_symbol.get(symbol.upper())
            tid = t["id"] if t else risk_budget.NONE_KEY
            tally[tid] = tally.get(tid, 0.0) + abs(val)
        tid = max(tally, key=tally.get)
        t = by_id.get(tid)
        out[yf_sym] = (tid, (t["title"] or t["symbol"]) if t else "ไม่มี thesis",
                       t["conviction"] if t else None)
    return out


def _buckets(scope: str, book: dict, symbols: list[str]) -> list[dict]:
    """The bucket each symbol's risk is counted in: {key, label[, meta]}."""
    if scope == "symbol":
        return [{"key": s, "label": book["name"].get(s, s)} for s in symbols]
    if scope == "sector":
        sectors = [book["sector"].get(s) or ("Options" if not book["lots"].get(s) else "Other") for s in symbols]
        return [{"key": x, "label": x} for x in sectors]
    theses = theses_of(book["symbols"], book["lots"], book["name"])
    return [{"key": tid, "label": title, "meta": {"conviction": conviction}}
            for tid, title, conviction in (theses[s] for s in symbols)]


def usage(account_id: Optional[str], scope: str, lookback: int, base_currency: str) -> dict:
    """Risk in use against the budget, per bucket and for the whole book."""
    if scope not in risk_budget.SCOPES:
        raise HTTPException(status_code=400, detail=f"scope must be one of {risk_budget.SCOPES}")
    base = report_currency(base_currency)
    budget = saved(account_id)
    book = risk_inputs.nav_book(account_id, base)
    rets, excluded = (pd.DataFrame(), [])
    if book["symbols"]:
        rets, excluded = price_frames.aligned_returns(book["symbols"], lookback, ccy_map=book["ccy"],
                                                      base_currency=base)
    valid = list(rets.columns) if not rets.empty else []
    items, cov = [], np.zeros((0, 0))
    if valid:
        cov = var_stats.ledoit_wolf(rets.values)
        items = [{"symbol": book["name"].get(s, s), "weight": float(w), "value": book["value"][s], **bucket}
                 for s, w, bucket in zip(valid, risk_inputs.nav_weights(book, valid), _buckets(scope, book, valid))]
    return {"account_id": account_id or "all", "base_currency": base,
            "as_of": date.today().isoformat(), "budget": budget.as_dict(),
            "lookback_days": int(len(rets)) if valid else 0, "excluded": excluded,
            **risk_budget.plan(items, cov, budget, scope, book["nav"])}
