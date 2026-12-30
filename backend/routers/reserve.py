"""/api/v2/portfolio/reserve — the jar the loan instalments are paid from (PORT → CASH → Reserve).

Thin: `cash_reserve.py` puts the answer together and Rust works it out. Money is put in and
taken out here (`reserve_moves`, append-only); it is used by a loan payment, in routers/loans.py.
Nothing here touches cash, a loan or a trade.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, Field

import api_schemas
import cash_reserve
import reserve_alerts
from db import get_db


def _remind(request: Request, after: BackgroundTasks) -> None:
    """Once a write has been answered, its reminders are worked out again."""
    if request.method != "GET" and not request.url.path.endswith("/preview"):
        after.add_task(reserve_alerts.run_once)


router = APIRouter(prefix="/api/v2/portfolio/reserve", dependencies=[Depends(_remind)])
_ANSWER = {200: {"model": api_schemas.ReserveOut}}


def _calendar_day(value: str) -> str:
    if datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") != value:
        raise ValueError("a day is written YYYY-MM-DD")
    return value


Day = Annotated[str, AfterValidator(_calendar_day)]
Baht = Annotated[float, Field(gt=0, le=1e12, allow_inf_nan=False)]
Months = Annotated[Optional[int], Field(ge=1, le=600)]


class MoveIn(BaseModel):
    date: Day
    kind: Literal["SET_ASIDE", "RELEASED"]
    amount: Baht
    held_in: str = Field("", max_length=60)      # the Yahoo symbol of a share held; empty = cash
    note: str = Field("", max_length=300)
    # The id the form gave its entry when it opened: pressing SAVE twice makes one row.
    request_id: Optional[str] = Field(None, max_length=64)


class PreviewIn(BaseModel):
    months: Months = None
    move: MoveIn


def _move(b: MoveIn) -> dict:
    if b.date > date.today().isoformat():
        raise HTTPException(422, "The day has not come yet")
    if round(b.amount, 2) != b.amount:
        raise HTTPException(422, "Baht has two decimals")
    return {"date": b.date, "kind": b.kind, "amount_thb": b.amount, "held_in": b.held_in.strip().upper(), "note": b.note.strip()}


def _has_room(rows: list[dict], symbol: str, amount: float) -> None:
    room = cash_reserve.room_in(rows, symbol)
    if room is None:
        raise HTTPException(409, f"{symbol} has no price now, so what it is worth is not known. Try again later")
    if amount > room:
        raise HTTPException(409, f"{symbol} is worth ฿{room:,.2f} more than what is in the reserve already")


@router.get("", responses=_ANSWER)
def get_reserve(months: Annotated[Months, Query()] = None):
    return cash_reserve.build(months=months)


@router.post("/preview", responses=_ANSWER)
def preview(body: PreviewIn):
    """The same answer with what is being typed. Writes nothing."""
    return cash_reserve.build(months=body.months, move=_move(body.move))


@router.post("/moves", status_code=201)
def add_move(body: MoveIn):
    row, move_id = _move(body), body.request_id or str(uuid.uuid4())
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", move_id):
        raise HTTPException(422, "request_id is not an id")
    with get_db() as conn:
        held = conn.execute("SELECT * FROM reserve_moves WHERE id = ?", (move_id,)).fetchone()
        if held:
            if any(held[k] != v for k, v in row.items()):
                raise HTTPException(409, "This entry is saved already, with other figures")
            return {"ok": True, "id": move_id, "replayed": True}
        before = cash_reserve.moves(conn)
        if row["kind"] == "SET_ASIDE" and row["held_in"]:
            _has_room(before, row["held_in"], row["amount_thb"])
        rows = [*before, {**row, "id": move_id, "reversed": False}]
        if row["kind"] == "RELEASED" and cash_reserve.would_go_below_zero(rows):
            raise HTTPException(409, "That is more than was in it by then")
        conn.execute("INSERT INTO reserve_moves (id, date, kind, amount_thb, held_in, note) VALUES (?, ?, ?, ?, ?, ?)",
                     (move_id, *(row[k] for k in ("date", "kind", "amount_thb", "held_in", "note"))))
    return {"ok": True, "id": move_id, "replayed": False}


@router.post("/moves/{move_id}/reverse")
def reverse_move(move_id: str):
    with get_db() as conn:
        rows = cash_reserve.moves(conn)
        row = next((m for m in rows if m["id"] == move_id), None)
        if row is None:
            raise HTTPException(404, "No such entry")
        if row["reversed"]:
            return {"ok": True}
        if row["kind"] == "USED":
            raise HTTPException(409, "This went with a loan payment: undo or edit that payment in Loans")
        if cash_reserve.would_go_below_zero([{**m, "reversed": m["reversed"] or m is row} for m in rows]):
            raise HTTPException(409, "Some of this money was used or taken out since. Undo that first")
        cash_reserve.undo(conn, row)
    return {"ok": True}
