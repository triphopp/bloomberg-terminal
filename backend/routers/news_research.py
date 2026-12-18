"""NEWS → RESEARCH (`backend/research_feed.py`).

GET /api/news/research[?fresh=1]   SPF + NY Fed survey medians against the survey before, and
                                   headlines about BofA FMS / Markets Pulse / JPM clients / Goldman
"""
from __future__ import annotations

from fastapi import APIRouter, Query

import research_feed
from api_schemas import ResearchOut

router = APIRouter()


@router.get("/api/news/research", responses={200: {"model": ResearchOut}})
def news_research(fresh: bool = Query(False)):
    return research_feed.snapshot(force=fresh)
