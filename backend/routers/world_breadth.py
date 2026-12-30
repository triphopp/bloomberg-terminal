"""TAIL → BACKDROP, stock markets that are falling (`backend/world_breadth.py`).

GET /api/world-breadth   how many of 42 country funds sit below / above both their 50- and
                         200-day averages, in each market's own currency and in dollars, and
                         the count falling on each of the last 252 sessions
"""
from __future__ import annotations

from fastapi import APIRouter

import world_breadth
from api_schemas import WorldBreadthOut

router = APIRouter()


@router.get("/api/world-breadth", responses={200: {"model": WorldBreadthOut}})
def get_world_breadth():
    return world_breadth.snapshot()
