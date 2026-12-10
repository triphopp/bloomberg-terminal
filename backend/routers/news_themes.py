"""MACRO themes — what the newswire was about, week by week (`backend/macro_themes.py`).

GET  /api/news/themes                 current themes, ON/OFF, last run, period
GET  /api/news/themes/counts?days=7   MACRO headlines per UTC day and per shown theme
GET  /api/news/themes/history?limit=12   past runs: period + themes with headline counts
POST /api/news/themes/power           {on: bool} — OFF = no model call, no strip
POST /api/news/themes/drop            {theme, keyword?} — keyword never used again; no keyword = hide the theme this week
POST /api/news/themes/run             design the themes now (DeepSeek, ~1-2 min)
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

import macro_themes

router = APIRouter()


class PowerBody(BaseModel):
    on: bool


class DropBody(BaseModel):
    theme: str = Field(..., min_length=1, max_length=60)
    keyword: str | None = Field(None, max_length=60)


@router.get("/api/news/themes")
def themes_status():
    return macro_themes.status()


@router.get("/api/news/themes/counts")
def themes_counts(days: int = Query(7, ge=1, le=60)):
    return macro_themes.daily_counts(days)


@router.get("/api/news/themes/history")
def themes_history(limit: int = Query(12, ge=1, le=macro_themes.HISTORY_MAX)):
    return {"runs": macro_themes.history(limit)}


@router.post("/api/news/themes/power")
def themes_power(body: PowerBody):
    macro_themes.set_power(body.on)
    return macro_themes.status()


@router.post("/api/news/themes/drop")
def themes_drop(body: DropBody):
    try:
        macro_themes.drop(body.theme, body.keyword)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\"")) from exc
    return macro_themes.status()


@router.post("/api/news/themes/run")
def themes_run():
    if not macro_themes.has_key():
        raise HTTPException(409, "DEEPSEEK_API_KEY is not set in backend/.env")
    if not macro_themes.enabled():
        raise HTTPException(409, "MACRO_THEMES=off in backend/.env")
    result = macro_themes.run(reason="manual")
    return {"run": result, **macro_themes.status()}
