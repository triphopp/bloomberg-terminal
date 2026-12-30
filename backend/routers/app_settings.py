"""
GET  /api/settings — the settings of this machine the page may change (app_settings.py).
POST /api/settings — change one: {name, value}. A key goes in and never comes out.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import api_schemas
import app_settings

router = APIRouter()
_OUT = {200: {"model": api_schemas.SettingsOut}}


class SettingIn(BaseModel):
    name: str = Field(max_length=60)
    value: str = Field(max_length=1000)


@router.get("/api/settings", responses=_OUT)
def get_settings():
    return app_settings.view()


@router.post("/api/settings", responses=_OUT)
def set_setting(body: SettingIn, request: Request):
    client = request.client.host if request.client else ""
    if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "settings can only be changed from this machine")
    try:
        return app_settings.save(body.name, body.value)
    except app_settings.SettingError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
