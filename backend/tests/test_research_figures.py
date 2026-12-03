"""Research figures — the picture a zettel rests on.

What has to hold: the picture never lands inside the (public) repository, the
same picture is one figure however often it is added, a figure says in words
what it shows, and a note read back carries the figures attached to it.
"""
import base64
import importlib
import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _png(color=(255, 0, 0)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "f.db"))
    monkeypatch.setenv("SYNC_DEVICE_ID", "PC")
    monkeypatch.setenv("FIGURES_DIR", str(tmp_path / "figs"))
    import config
    importlib.reload(config)
    import db
    importlib.reload(db)
    db.init_db(); db.init_portfolio_v2(); db.init_thesis_schema(); db.init_zettel_schema()
    db.init_alerts_schema(); db.init_sync_layer()
    import sync.config as scfg
    importlib.reload(scfg)
    import routers.theses as theses
    importlib.reload(theses)
    import research_figures
    importlib.reload(research_figures)
    import routers.zettel as zettel
    importlib.reload(zettel)

    app = FastAPI()
    for r in (theses.router, zettel.router, research_figures.router):
        app.include_router(r)
    c = TestClient(app)
    c.dir = tmp_path / "figs"
    return c


F = "/api/v2/figures"


def _add(client, data: bytes, **kw):
    body = {"data": base64.b64encode(data).decode(), "caption": "a red box", **kw}
    return client.post(F, json=body)


def test_add_read_back_and_raw(client):
    r = _add(client, _png(), source_publisher="Goldman Sachs", symbols="sndk")
    assert r.status_code == 200, r.text
    fig = r.json()["figure"]
    assert fig["id"].startswith("F-") and fig["media_type"] == "image/png"
    assert (fig["width"], fig["height"]) == (4, 3)
    assert fig["symbols"] == ["SNDK"]
    assert client.get(f"{F}/{fig['id']}/raw").content == _png()
    assert client.get(F, params={"q": "goldman"}).json()["total"] == 1


def test_same_picture_is_one_figure_and_only_adds_links(client):
    z = client.post("/api/v2/zettel", json={"title": "HBF cuts system cost ~33%"}).json()["zettel"]
    a = _add(client, _png()).json()
    b = _add(client, _png(), zettel=z["ref"], caption="different words").json()
    assert a["created"] and not b["created"]
    assert b["figure"]["id"] == a["figure"]["id"]
    assert b["figure"]["caption"] == "a red box"           # first words kept
    assert b["figure"]["zettel_ids"] == [z["id"]]          # stored by uuid, not the ref
    assert len(list(client.dir.glob("*.png"))) == 1
    detail = client.get(f"/api/v2/zettel/{z['ref']}").json()
    assert [f["id"] for f in detail["figures"]] == [a["figure"]["id"]]


def test_refuses_what_is_not_an_image_or_says_nothing(client):
    assert client.post(F, json={"data": base64.b64encode(b"hello").decode(), "caption": "x"}).status_code == 415
    assert _add(client, _png(), caption="").status_code == 422
    assert _add(client, _png(), zettel="Z-9999").status_code == 404


def test_folder_inside_repo_is_refused(client, monkeypatch):
    import research_figures

    monkeypatch.setenv("FIGURES_DIR", str(research_figures.REPO_ROOT / "research" / "figs"))
    assert research_figures.resolve()["dir"] is None
    assert _add(client, _png()).status_code == 503


def test_attach_to_thesis_writes_timeline_event(client):
    t = client.post("/api/v2/theses", json={"symbol": "SNDK", "title": "HBF"}).json()["thesis"]
    fig = _add(client, _png()).json()["figure"]
    r = client.patch(f"{F}/{fig['id']}", json={"add_thesis_ids": t["id"], "reason": "exhibit 4"})
    assert r.status_code == 200 and r.json()["figure"]["thesis_ids"] == [t["id"]]
    import db

    with db.get_db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM thesis_events WHERE thesis_id = ? AND event_type = 'FIGURE_ADDED'",
                         (t["id"],)).fetchone()[0]
    assert n == 1
