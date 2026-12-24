"""/api/v2/portfolio/subscriptions — what the user pays for to invest (PORT → CASH).

Thin: rows are read and written here, every figure comes from `subscriptions.compute`.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import api_schemas
import subscriptions as subs
from db import get_db

router = APIRouter(prefix="/api/v2/portfolio/subscriptions")
MAX_MONTHS = 1200


class SubscriptionIn(BaseModel):
    name: str = ""
    price: float
    currency: str = "THB"
    cycle_months: int = 1   # 0 = paid once, on start_date
    start_date: str
    # Taken for this many months; None = until it is cancelled.
    months: Optional[int] = None
    note: str = ""
    # The id the form gave its entry when it opened: pressing SAVE twice makes one row.
    request_id: Optional[str] = None
    # An edit that changes the price: the first charge at the new price. None = the
    # number was typed wrong, correct it where it stands.
    price_from: Optional[str] = None


class RenewIn(BaseModel):
    on: str        # `renew_on` as it was on screen: a second press renews nothing more
    price: float


class CancelIn(BaseModel):
    on: Optional[str] = None   # the day it was cancelled; blank = today


def _day(value: Optional[str], field: str) -> str:
    text = value or ""
    try:
        ok = datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d") == text
    except ValueError:
        ok = False
    if not ok:
        raise HTTPException(422, f"{field} ต้องเป็นวันที่แบบ YYYY-MM-DD")
    return text


def _check_price(price: float) -> None:
    if not (math.isfinite(price) and 0 < price < 1e9):
        raise HTTPException(422, "ราคาต้องมากกว่า 0")


def _priced_from(prices: list[dict], start: str, price: float) -> list[dict]:
    """`prices` with this one from `start` on; what was charged before does not move."""
    return [p for p in prices if p["from"] < start] + [{"from": start, "price": price}]


def _values(b: SubscriptionIn, *, named: bool = True) -> dict:
    name = b.name.strip()
    if named and not name:
        raise HTTPException(422, "ใส่ชื่อรายการก่อน")
    _check_price(b.price)
    currency = b.currency.strip().upper()
    if currency not in subs.CURRENCIES:
        raise HTTPException(422, f"สกุลเงินต้องเป็น {' หรือ '.join(subs.CURRENCIES)}")
    if b.cycle_months not in subs.CYCLES:
        raise HTTPException(422, "รอบจ่ายต้องเป็นครั้งเดียว หรือทุก 1, 3, 6 หรือ 12 เดือน")
    if b.months is not None and not 1 <= b.months <= MAX_MONTHS:
        raise HTTPException(422, "จำนวนเดือนต้องเป็นจำนวนเต็มตั้งแต่ 1 หรือเว้นว่าง")
    start = _day(b.start_date, "วันที่จ่าย" if b.cycle_months == subs.ONCE else "วันเริ่มสมัคร")
    if not "2000-01-01" <= start <= "2100-01-01":
        raise HTTPException(422, "ตรวจปีของวันที่อีกครั้ง")
    return {"name": name, "currency": currency, "cycle_months": b.cycle_months,
            "start_date": start, "months": None if b.cycle_months == subs.ONCE else b.months, "note": b.note.strip()}


def _row(conn, sub_id: str) -> dict:
    row = next((r for r in subs.rows(conn) if r["id"] == sub_id), None)
    if row is None:
        raise HTTPException(404, "ไม่พบรายการนี้")
    return row


def _update(conn, sub_id: str, values: dict) -> None:
    conn.execute(f"UPDATE subscriptions SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                 (*values.values(), sub_id))


@router.get("", responses={200: {"model": api_schemas.SubscriptionsOut}})
def list_subscriptions():
    today = date.today()
    with get_db() as conn:
        rows = subs.rows(conn)
        cost = subs.compute(conn, rows, today)
    # Soonest charge first, then what has none.
    items = sorted(({**{k: r[k] for k in ("id", "name", "currency", "cycle_months", "start_date",
                                          "months", "cancelled_on", "prices", "note")}, **c}
                    for r, c in zip(rows, cost["items"])),
                   key=lambda i: (i["next_date"] or i["renew_on"] or "9999", i["name"]))
    return {"as_of": today.isoformat(), "items": items, "totals": cost["totals"]}


@router.post("/preview", responses={200: {"model": api_schemas.SubscriptionCostOut}})
def preview(body: SubscriptionIn):
    """What the form on screen would come to. Writes nothing."""
    v = _values(body, named=False)
    row = {**v, "id": "preview", "prices": [{"from": v["start_date"], "price": body.price}]}
    with get_db() as conn:
        return subs.compute(conn, [row], date.today())["items"][0]


@router.post("", status_code=201)
def add_subscription(body: SubscriptionIn):
    v = _values(body)
    try:
        sub_id = str(uuid.UUID(body.request_id)) if body.request_id else str(uuid.uuid4())
    except ValueError:
        raise HTTPException(422, "request_id must be a UUID")
    v["prices"] = json.dumps([{"from": v["start_date"], "price": body.price}])
    with get_db() as conn:
        new = conn.execute(
            f"INSERT INTO subscriptions (id, {', '.join(v)}) VALUES (?{', ?' * len(v)}) "
            "ON CONFLICT(id) DO NOTHING", (sub_id, *v.values())).rowcount
        if not new:
            held = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (sub_id,)).fetchone()
            if any(held[k] != x for k, x in v.items()):
                raise HTTPException(409, "รายการนี้บันทึกไปแล้วด้วยข้อมูลชุดก่อน ปิดฟอร์มแล้วแก้ที่รายการเดิม")
    return {"ok": True, "id": sub_id, "replayed": not new}


@router.put("/{sub_id}")
def edit_subscription(sub_id: str, body: SubscriptionIn):
    v = _values(body)
    with get_db() as conn:
        row = _row(conn, sub_id)
        prices = row["prices"]
        if v["cycle_months"] == subs.ONCE:
            # One payment: no price to rise, nothing to cancel.
            prices = [{"from": v["start_date"], "price": body.price}]
            v["cancelled_on"] = row["cancelled_on"] = None
        elif body.price_from:
            start = _day(body.price_from, "วันเริ่มราคาใหม่")
            if start <= v["start_date"]:
                raise HTTPException(422, "ราคาใหม่ต้องเริ่มหลังวันเริ่มสมัคร")
            prices = _priced_from(prices, start, body.price)
        else:
            prices[-1]["price"] = body.price
        # The first price is the one of the first charge, wherever that moves to.
        prices[0]["from"] = v["start_date"]
        if any(a["from"] >= b["from"] for a, b in zip(prices, prices[1:])):
            raise HTTPException(422, "วันเริ่มสมัครอยู่หลังวันที่ราคาเคยเปลี่ยน")
        if row["cancelled_on"] and row["cancelled_on"] < v["start_date"]:
            raise HTTPException(422, "วันเริ่มสมัครอยู่หลังวันที่เลิก")
        _update(conn, sub_id, {**v, "prices": json.dumps(prices)})
    return {"ok": True, "id": sub_id}


@router.post("/{sub_id}/renew")
def renew_subscription(sub_id: str, body: RenewIn):
    """Pay for one more cycle of a subscription taken for a number of months."""
    on = _day(body.on, "วันจ่ายรอบใหม่")
    _check_price(body.price)
    with get_db() as conn:
        row = _row(conn, sub_id)
        cost = subs.compute(conn, [row], date.today(), window=(date.fromisoformat(on),) * 2)
        item = cost["items"][0]
        if item["renew_on"] != on:
            charged = cost["window"]
            if charged and row["months"] and charged[0]["price"] == body.price:
                return {"ok": True, "id": sub_id, "replayed": True}
            raise HTTPException(409, "รายการนี้เปลี่ยนไปแล้ว ดูรอบจ่ายล่าสุดก่อนแล้วค่อยจ่ายต่อ")
        # Every charge of the term is made, so one more is the next multiple of the cycle.
        months = (item["charges"] + 1) * row["cycle_months"]
        if months > MAX_MONTHS:
            raise HTTPException(422, "จำนวนเดือนรวมยาวเกินไป ให้เพิ่มเป็นรายการใหม่")
        prices = row["prices"]
        if body.price != subs.price_on(prices, on):
            prices = _priced_from(prices, on, body.price)
        _update(conn, sub_id, {"months": months, "prices": json.dumps(prices)})
    return {"ok": True, "id": sub_id, "replayed": False}


@router.post("/{sub_id}/cancel")
def cancel_subscription(sub_id: str, body: CancelIn):
    today = date.today().isoformat()
    on = _day(body.on, "วันที่เลิก") if body.on else today
    with get_db() as conn:
        row = _row(conn, sub_id)
        if row["cycle_months"] == subs.ONCE:
            raise HTTPException(422, "รายการจ่ายครั้งเดียวไม่มีรอบให้เลิก")
        if on > today:
            raise HTTPException(422, "วันที่เลิกต้องไม่เกินวันนี้")
        if on < row["start_date"] <= today:
            raise HTTPException(422, "วันที่เลิกอยู่ก่อนวันเริ่มสมัคร")
        _update(conn, sub_id, {"cancelled_on": on})
    return {"ok": True, "id": sub_id, "cancelled_on": on}


@router.post("/{sub_id}/resume")
def resume_subscription(sub_id: str):
    """Undo a cancel — unless a charge would have come since: that gap was not paid,
    and clearing the date would count it as if it had been."""
    today = date.today()
    with get_db() as conn:
        row = _row(conn, sub_id)
        if row["cancelled_on"]:
            if not subs.compute(conn, [row], today)["items"][0]["can_resume"]:
                raise HTTPException(409, "หมดรอบที่จ่ายไว้แล้ว ให้เพิ่มเป็นรายการใหม่ ช่วงที่เลิกจะได้ไม่ถูกนับเป็นเงินที่จ่าย")
            _update(conn, sub_id, {"cancelled_on": None})
    return {"ok": True, "id": sub_id}


@router.delete("/{sub_id}")
def delete_subscription(sub_id: str):
    with get_db() as conn:
        if not conn.execute("DELETE FROM subscriptions WHERE id = ?", (sub_id,)).rowcount:
            raise HTTPException(404, "ไม่พบรายการนี้")
    return {"ok": True}
