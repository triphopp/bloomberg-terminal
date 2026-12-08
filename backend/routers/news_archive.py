"""What the news archive holds (`backend/news_archive.py`) — read-only.

GET /api/news/archive/status            mode, Drive, recorder lease, last flush / pull, days held
GET /api/news/archive/status?day=YYYY-MM-DD   + that day's headline / pull counts
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

import news_archive

router = APIRouter()


@router.get("/api/news/archive/status")
def archive_status(day: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$",
                                    description="UTC day to count, YYYY-MM-DD")):
    try:
        return news_archive.status(day or None)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
