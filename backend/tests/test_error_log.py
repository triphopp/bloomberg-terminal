"""error_log (kernel bt_native.errlog) and log_setup: one line per problem, each line dated."""
import json
import logging
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import requests

import error_log
import log_setup

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def sink(tmp_path):
    path = tmp_path / "errors.jsonl"
    h = error_log.ErrorLogHandler(path)
    log = logging.getLogger("t.errors")
    log.addHandler(h)
    log.propagate = False
    yield log, h, path
    log.removeHandler(h)


def rows(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _fail(log, sym):
    try:
        {}[sym]
    except KeyError as exc:
        log.warning(f"history {sym} failed: {exc}")     # as most of the backend says it


def test_same_problem_is_one_group_with_its_traceback(sink):
    log, h, path = sink
    for sym in ("NVDA", "BH.BK", "ทดสอบ"):
        _fail(log, sym)
    got = rows(path)
    assert [r["event"] for r in got] == ["first"]
    assert got[0]["error"] == "KeyError" and got[0]["where"] == "tests/test_error_log.py:_fail"
    assert "Traceback" in got[0]["trace"] and "vendor" not in got[0]
    h.log.flush(1_798_353_715.0, 0)
    last = rows(path)[-1]
    assert (last["event"], last["count"]) == ("repeat", 2) and "ทดสอบ" in last["message"]


def test_numbers_do_not_split_a_group_but_a_caller_can(sink):
    log, _, path = sink
    log.warning("retry in %ss", 5)
    log.warning("retry in %ss", 90)
    log.warning("retry in %ss", 90, extra={"group": "mine"})
    log.info("not a problem")
    assert len(rows(path)) == 2


def test_vendor_failure_is_marked_through_the_chain(sink):
    log, _, path = sink
    try:
        try:
            raise requests.HTTPError("503 for https://x/?api_key=SECRETSECRET&s=1")
        except requests.HTTPError as exc:
            raise RuntimeError("no data") from exc
    except RuntimeError:
        log.exception("pull failed")
    got = rows(path)[0]
    assert got["vendor"] is True
    assert "SECRETSECRET" not in path.read_text(encoding="utf-8")


def test_rotates_and_repeats_come_out_in_time(tmp_path):
    path = tmp_path / "e.jsonl"
    k = error_log.kernel().ErrorLog(str(path), str(BACKEND), 10, 600.0)
    say = lambda now, text: k.take(now, 0, "WARNING", "l", "f", text, [], "")  # noqa: E731
    say(0.0, "one")
    say(599.0, "one")
    assert len(rows(path)) == 1                      # counted, not written yet
    say(600.0, "two")                                # any record lets a due repeat out
    kept = rows(path.with_suffix(".jsonl.1")) + rows(path)
    assert [(r["event"], r["message"], r["time"]) for r in kept][-1] == ("repeat", "one", "1970-01-01 00:09:59")


def test_without_a_build_nothing_breaks(monkeypatch, caplog):
    import native_ext
    monkeypatch.delenv("ERROR_LOG", raising=False)
    monkeypatch.setattr(native_ext, "_required", {})
    monkeypatch.setattr(native_ext, "load", lambda *a: (None, "not installed"))
    with caplog.at_level(logging.WARNING):
        assert error_log.install() is None
    assert "logs/errors.jsonl is not written" in caplog.text and "build.py" in caplog.text


def _access(status):
    return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                             ("127.0.0.1:1", "GET", "/api/x", "1.1", status), None)


def test_access_keeps_failures_only(monkeypatch):
    f = log_setup.AccessFilter()
    monkeypatch.delenv("ACCESS_LOG", raising=False)
    assert [f.filter(_access(s)) for s in (200, 304, 404, 500)] == [False, False, True, True]
    monkeypatch.setenv("ACCESS_LOG", "all")
    assert f.filter(_access(200))


def test_a_real_process_dates_every_line():
    """uvicorn's loggers, a thread that dies, a warning and yfinance: one format."""
    code = (
        "import logging, uvicorn, threading, warnings; uvicorn.Config('x:y')\n"
        "import log_setup; log_setup.install(errors=False)\n"
        "logging.getLogger('uvicorn.error').info('started')\n"
        "logging.getLogger('yfinance').error('no earnings')\n"
        "t = threading.Thread(target=lambda: 1/0, name='job'); t.start(); t.join()\n"
        "e = ValueError('seen'); e._ceres_logged = True\n"
        "logging.getLogger('uvicorn.error').error('Exception in ASGI application', exc_info=e)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True, timeout=60)
    text = out.stderr.decode("utf-8")
    assert out.returncode == 0, text
    heads = [x for x in text.splitlines() if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ ", x)]
    assert text.splitlines()[0] == heads[0]
    assert any("INFO uvicorn.error: started" in x for x in heads)
    assert any("INFO yfinance: no earnings" in x for x in heads)
    assert any("ERROR thread: thread job ended" in x for x in heads) and "ZeroDivisionError" in text
    assert "seen" not in text


def test_no_print_in_the_backend():
    """A print() has no time, no level and never reaches errors.jsonl: use logging."""
    import ast
    found = []
    for p in BACKEND.rglob("*.py"):
        rel = p.relative_to(BACKEND)
        if rel.parts[0] in ("tests", "scripts", "native", "backups", ".venv", "venv", "cache"):
            continue
        tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        tree.body = [n for n in tree.body if not (isinstance(n, ast.If) and "__main__" in ast.unparse(n.test))]
        found += [f"{rel.as_posix()}:{n.lineno}" for n in ast.walk(tree)
                  if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"]
    assert not found


def test_report_script_reads_both_files(tmp_path):
    import time
    now = time.time()
    path = tmp_path / "e.jsonl"
    line = {"ts": now - 60, "time": "t", "event": "first", "level": "ERROR", "group": "g", "message": "พัง", "count": 1}
    path.with_suffix(".jsonl.1").write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    path.write_text(json.dumps({**line, "event": "repeat", "count": 4}) + '\n{"cut', encoding="utf-8")
    out = subprocess.run([sys.executable, str(BACKEND / "scripts" / "error_report.py"), "--file", str(path)],
                         capture_output=True, timeout=60)
    text = out.stdout.decode("utf-8")
    assert out.returncode == 0, out.stderr
    assert "1 problem(s) of ours, 0 from vendors" in text and "x5 " in text and "พัง" in text


def test_page_crash_is_filed(sink, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from routers import health
    log, _, path = sink
    monkeypatch.setattr(health, "web_logger", log)
    app = FastAPI()
    app.include_router(health.router)
    c = TestClient(app)
    body = {"kind": "crash", "where": "NEWS", "name": "TypeError", "message": "x is null", "stack": "at News\n" * 5000}
    assert c.post("/api/health/client-error", json=body).status_code == 204
    c.post("/api/health/client-error", json=body)
    got = rows(path)
    assert len(got) == 1 and got[0]["group"] == "web crash NEWS: TypeError x is null"
    assert got[0]["trace"].startswith("at News") or "at News" in got[0]["trace"]


def test_unhandled_error_keeps_its_cause(sink, monkeypatch):
    """main.py's 5xx handler logs a line without exc_info; the cause must still be kept."""
    from fastapi.testclient import TestClient

    import main
    log, _, path = sink
    monkeypatch.setattr(main, "logger", log)

    async def boom():
        from fastapi import HTTPException
        try:
            [].missing          # noqa: B018
        except AttributeError as exc:
            raise HTTPException(502, "Market data provider unavailable") from exc

    main.app.add_api_route("/api/_t/boom", boom)
    try:
        r = TestClient(main.app).get("/api/_t/boom")
    finally:
        main.app.router.routes.pop()
    assert r.status_code == 502 and r.json() == {"detail": "Internal server error"}
    got = rows(path)[0]
    assert "AttributeError" in got["trace"] and got["where"].endswith(":boom")
