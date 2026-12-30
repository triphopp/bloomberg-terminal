"""The user's theme list (portfolio_themes.py), its routes, and the chart that reads it."""
import importlib
import json
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import portfolio_themes as store
from tests.test_fund_isolation import book  # noqa: F401 — a small offline book: PTT (TH), MU (US)

URL = "/api/v2/portfolio/themes"


@pytest.fixture()
def drive(tmp_path, monkeypatch):
    folder = tmp_path / "drive"
    monkeypatch.setattr(store, "drive_root", lambda: folder)
    return folder / store.FILE


@pytest.fixture()
def api():
    from routers import portfolio_themes as routes
    app = FastAPI()
    app.include_router(routes.router)
    return TestClient(app)


def test_the_code_names_no_symbol_and_no_theme():
    # The whole point: an empty machine has an empty list, not somebody's portfolio.
    assert store.load() == {"v": 1, "updated": "", "themes": [], "symbols": {}, "sectors": {}}
    source = (Path(store.__file__).parent / "portfolio_rotation.py").read_text(encoding="utf-8")
    assert not re.search(r'^\s*"[A-Z0-9.=-]+": *(\(|")', source, re.M)


def test_both_copies_are_written_and_the_newer_one_is_read(drive):
    store.save_theme("chips", "AI  demand")
    store.place("nvda.bk", "CHIPS")
    local = store.LOCAL_ROOT / store.FILE
    assert drive.read_text(encoding="utf-8") == local.read_text(encoding="utf-8")
    # Another machine changed the Drive copy since.
    doc = json.loads(drive.read_text(encoding="utf-8"))
    doc.update(updated="2999-01-01", symbols={"AMD": "CHIPS"})
    drive.write_text(json.dumps(doc), encoding="utf-8")
    assert store.load()["symbols"] == {"AMD": "CHIPS"}
    drive.unlink()
    assert store.load()["symbols"] == {"NVDA": "CHIPS"}
    assert store.load()["themes"] == [{"name": "CHIPS", "view": "AI demand"}]


def test_a_copy_that_cannot_be_read_is_never_written_over(drive, api):
    store.save_theme("CHIPS", "")
    drive.write_text("{ half a fi", encoding="utf-8")
    assert store.load()["themes"], "the twin still answers"
    assert api.put(f"{URL}/symbol", json={"symbol": "MU", "theme": "CHIPS"}).status_code == 503
    assert drive.read_text(encoding="utf-8") == "{ half a fi"


def test_routes_place_move_and_take_out(api):
    api.post(URL, json={"name": "chips", "view": "why"})
    out = api.put(f"{URL}/symbol", json={"symbol": "MU", "theme": "CHIPS"})
    assert api_schemas.RotationThemesOut.model_validate(out.json()).symbols == {"MU": "CHIPS"}
    assert api.put(f"{URL}/symbol", json={"symbol": "PTT", "theme": "TH LEGACY"}).status_code == 200
    held = api.delete(URL, params={"name": "CHIPS"})
    assert held.status_code == 422 and "MU" in held.json()["detail"]
    assert api.put(f"{URL}/symbol", json={"symbol": "MU", "theme": None}).json()["symbols"] == {"PTT": "TH LEGACY"}
    assert api.delete(URL, params={"name": "CHIPS"}).json()["themes"] == []
    assert api.put(f"{URL}/sector", json={"symbol": "SOXX", "sector": "Semis"}).json()["sectors"] == {"SOXX": "Semis"}
    assert api.put(f"{URL}/sector", json={"symbol": "SOXX", "sector": ""}).json()["sectors"] == {}


@pytest.mark.parametrize("method,path,body", [
    ("post", "", {"name": "OTHER"}), ("post", "", {"name": "th legacy"}), ("post", "", {"name": " "}),
    ("post", "", {"name": "X" * 14}), ("post", "", {"name": "OK", "view": "x" * 161}),
    ("put", "/symbol", {"symbol": "MU", "theme": "NOPE"}), ("put", "/symbol", {"symbol": "<b>", "theme": "TH LEGACY"}),
    ("put", "/sector", {"symbol": "MU", "sector": "x" * 41}),
])
def test_routes_refuse(api, method, path, body):
    r = getattr(api, method)(f"{URL}{path}", json=body)
    assert r.status_code == 422 and store.load()["updated"] == ""


@pytest.mark.parametrize("group", ["theme", "sector", "account"])
def test_the_chart_answer_matches_its_model(book, group):  # noqa: F811
    app = FastAPI()
    app.include_router(book["performance"].router)
    body = TestClient(app).get(f"/api/v2/portfolio/rotation?group={group}").json()
    out = api_schemas.RotationOut.model_validate(body)
    assert out.series, "empty answer — the contract checks nothing"
    route = next(r for r in book["performance"].router.routes if r.path.endswith("/rotation"))
    assert route.responses[200]["model"].__name__ == "RotationOut"


def test_the_chart_names_what_is_held_and_not_placed(book):  # noqa: F811
    app = FastAPI()
    app.include_router(book["performance"].router)

    def read():
        body = TestClient(app).get("/api/v2/portfolio/rotation?group=theme").json()
        return body, {p["symbol"] for p in body["placements"] if p["open"] and not p["placed"]}

    body, asked = read()
    # The Thai one is asked about too: nothing falls into TH LEGACY by itself.
    assert asked == {"PTT", "MU"} and body["base_key"] is None
    store.save_theme("MEMORY", "why")
    store.place("MU", "MEMORY")
    store.place("PTT", store.BASE_THEME)
    body, asked = read()
    assert asked == set() and body["base_key"] == "TH LEGACY"
    assert [s["key"] for s in body["series"]] == ["MEMORY"] and body["views"]["MEMORY"] == "why"
