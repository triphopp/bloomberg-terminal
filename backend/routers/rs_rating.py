"""RS Rating routes — reads of the nightly files written by backend/rs_rating.py.

    GET  /api/rs/list              one session's rows, filtered + sorted + paged
    GET  /api/rs/symbol/{symbol}   one symbol's row, its industry, recent history
    GET  /api/rs/industries        the industry table
    GET  /api/rs/status            what the nightly job is doing / last did
    POST /api/rs/run               compute the latest session now (if this machine may)

Nothing here downloads: a route answers from the latest file or says there is none.
RS is context (momentum), never a buy / sell call.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query

import rs_rating
from api_schemas import RsListOut, RsStatusOut, RsSymbolOut

router = APIRouter(prefix="/api/rs")

_NO_FILE = "no RS session computed yet — the first run starts after the US close (RS → status)"


@router.get("/list", responses={200: {"model": RsListOut}})
def get_list(
    sort: Literal["rs", "d3m", "near_high", "mom", "fall"] = Query("rs", description="rs · d3m (RS now − 3M ago) · near_high · mom (12-1) · fall (RS dropping fastest, only names whose price is falling too: 3M return < 0 and below the 200-day average)"),
    liquid: bool = Query(True, description=f"only market cap ≥ ${rs_rating.RULES['liquid_mcap'] / 1e6:.0f}M and $ volume (50) ≥ ${rs_rating.RULES['liquid_adv'] / 1e6:.0f}M"),
    sector: Optional[str] = None,
    industry: Optional[str] = None,
    min_rs: Optional[int] = Query(None, ge=0, le=99),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
):
    doc = rs_rating.load_session(session)
    if doc is None:
        if session:
            raise HTTPException(404, f"no RS file for {session}")
        return {"session": None, "computed_at": None, "sort": sort, "liquid": liquid, "total_matching": 0,
                "returned": 0, "offset": offset, "complete": True, "counts": None, "items": [],
                "error": _NO_FILE}
    return rs_rating.listing(doc, sort=sort, liquid=liquid, sector=sector, industry=industry,
                             min_rs=min_rs, limit=limit, offset=offset)


@router.get("/symbol/{symbol}", responses={200: {"model": RsSymbolOut}})
def get_symbol(symbol: str, history: int = Query(0, ge=0, le=120, description="sessions of history")):
    out = rs_rating.for_symbol(symbol, history_sessions=history)
    if out is None:
        return {"symbol": symbol.strip().upper(), "session": None, "computed_at": None, "ranked": False,
                "counts": None, "error": _NO_FILE}
    return out


@router.get("/industries")
def get_industries(session: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$")):
    doc = rs_rating.load_session(session)
    if doc is None:
        return {"session": None, "industries": [], "error": _NO_FILE}
    return {"session": doc.get("session"), "computed_at": doc.get("computed_at"),
            "rules": {"industry_min": rs_rating.RULES["industry_min"]},
            "industries": doc.get("industries", [])}


@router.get("/status", responses={200: {"model": RsStatusOut}})
def get_status():
    return rs_rating.status()


@router.post("/run")
def post_run():
    go, why = rs_rating.due()
    if not go and not why.endswith("retry in an hour"):
        return {"started": False, "why": why}
    return rs_rating.start_run_async(reason="manual")
