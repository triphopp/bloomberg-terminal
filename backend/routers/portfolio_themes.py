"""/api/v2/portfolio/themes — the themes of PORT → ANALYTICS → ROTATION and what is in them.

Thin: the list and its rules are in `portfolio_themes.py`. Every route answers the whole list.
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import api_schemas
import portfolio_themes as store

router = APIRouter(prefix="/api/v2/portfolio/themes")
_ANSWER = {200: {"model": api_schemas.RotationThemesOut}}


class SymbolThemeIn(BaseModel):
    symbol: str
    theme: Optional[str] = None     # null = not placed


class SymbolSectorIn(BaseModel):
    symbol: str
    sector: Optional[str] = None    # null = its stored sector


class ThemeIn(BaseModel):
    name: str
    view: str = ""


def _changed(change: Callable[[], dict]) -> dict:
    try:
        return change()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (store.Unreadable, OSError) as exc:
        raise HTTPException(503, f"บันทึกไม่ได้ ไฟล์ธีมอ่านหรือเขียนไม่ได้: {exc}") from exc


@router.get("", responses=_ANSWER)
def get_themes():
    return store.load()


@router.post("", responses=_ANSWER)
def save_theme(body: ThemeIn):
    return _changed(lambda: store.save_theme(body.name, body.view))


@router.delete("", responses=_ANSWER)
def drop_theme(name: str):
    return _changed(lambda: store.drop_theme(name))


@router.put("/symbol", responses=_ANSWER)
def place_symbol(body: SymbolThemeIn):
    return _changed(lambda: store.place(body.symbol, body.theme))


@router.put("/sector", responses=_ANSWER)
def place_sector(body: SymbolSectorIn):
    return _changed(lambda: store.place_sector(body.symbol, body.sector))
