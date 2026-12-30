"""EQUITY ANALYSIS → COMPARE (`backend/peers.py`).

GET /api/peers/{symbol}?scope=business|industry|sector   the company against its group: per measure
        its figure, the group's middle and quarter marks, its place; ratings 0-100; every company's
        figures (`companies=false` leaves the others out). `add` / `drop` = companies the user put
        in or took out, commas between
GET /api/peers?symbols=NVDA,AMD,2330.TW          the same measures for named companies
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

import native_ext
import peers
from api_schemas import CompareOut, PeersOut
from market_requests import as_http_error

router = APIRouter()


def _answer(work):
    try:
        return work()
    except peers.NotCovered as exc:
        raise HTTPException(404, f"Yahoo has no industry figures for {exc}") from exc
    except (HTTPException, native_ext.NativeUnavailable):
        raise
    except Exception as exc:
        raise as_http_error(exc) from exc


@router.get("/api/peers/{symbol}", responses={200: {"model": PeersOut}})
def get_peers(symbol: str, scope: Literal["business", "industry", "sector"] = "industry", companies: bool = True,
              add: str = Query("", max_length=300), drop: str = Query("", max_length=600)):
    names = lambda s: tuple(x for x in s.split(",") if x.strip())  # noqa: E731
    return _answer(lambda: peers.against(symbol, scope, companies, names(add), names(drop)))


@router.get("/api/peers", responses={200: {"model": CompareOut}})
def get_compare(symbols: str = Query(min_length=1, max_length=300)):
    return _answer(lambda: peers.picked(symbols.split(",")))
