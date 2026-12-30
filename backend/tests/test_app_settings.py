"""SETTINGS (app_settings.py): what the page may read and change of backend/.env."""
import importlib
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api_schemas
import app_settings as st
import config
import env_file
from routers import app_settings as route

BACKEND = Path(__file__).resolve().parents[1]
ALL = list(st._SETTINGS.values())
STORED = {**{s.name: s.default for s in ALL if s.store == "rebalance"}, "ASK_SESSIONS_STORE": "auto"}
SECRET = "sk-THE-real-key-123456"


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text(f"# mine\nPORTFOLIO_DB=book.db\nDEEPSEEK_API_KEY={SECRET}\nRS_RATING=never\n", encoding="utf-8")
    monkeypatch.setattr(env_file, "ENV_FILE", path)
    monkeypatch.setattr(config, "ENV_OUTSIDE", frozenset())
    monkeypatch.setattr(st, "_stored", lambda: dict(STORED))
    for name in [*(s.name for s in ALL), *(k.name for k in st.KEYS)]:
        monkeypatch.setenv(name, "x")       # registered, so teardown restores what was there
        monkeypatch.delenv(name)
    # as load_dotenv leaves it at a start
    monkeypatch.setenv("DEEPSEEK_API_KEY", SECRET)
    monkeypatch.setenv("RS_RATING", "never")
    return path


@pytest.fixture
def client(env):
    app = FastAPI()
    app.include_router(route.router)
    return TestClient(app)


def row(body, name):
    return next(x for x in [*body["keys"], *(s for g in body["groups"] for s in g["settings"])] if x["name"] == name)


def post(client, name, value):
    return client.post("/api/settings", json={"name": name, "value": value})


def test_the_answer_matches_its_model_and_never_holds_a_key(client):
    got = client.get("/api/settings")
    api_schemas.SettingsOut.model_validate(got.json())
    assert SECRET not in got.text
    assert row(got.json(), "DEEPSEEK_API_KEY")["is_set"] and not row(got.json(), "FRED_API_KEY")["is_set"]
    assert row(got.json(), "RS_RATING")["value"] == "never" and got.json()["pending"] == 0


def test_a_live_setting_counts_at_once_and_leaves_the_file_alone(client, env):
    import os
    body = post(client, "EARNINGS_BRIEF", "off").json()
    assert row(body, "EARNINGS_BRIEF")["value"] == "off" and body["pending"] == 0
    assert os.environ["EARNINGS_BRIEF"] == "off"
    text = env.read_text(encoding="utf-8")
    assert text.startswith("# mine\nPORTFOLIO_DB=book.db\n") and "EARNINGS_BRIEF=off" in text
    assert [p.name for p in env.parent.iterdir()] == [".env"]


def test_the_others_wait_for_a_start_and_can_be_taken_back(client):
    import os
    body = post(client, "RS_RATING", "off").json()
    assert row(body, "RS_RATING")["pending"] and body["pending"] == 1
    assert os.environ["RS_RATING"] == "never"
    assert post(client, "RS_RATING", "never").json()["pending"] == 0


def test_a_new_key_is_saved_and_not_echoed(client, env, caplog):
    caplog.set_level("INFO")
    got = post(client, "FRED_API_KEY", "abcdef0123456789")
    assert got.status_code == 200 and "abcdef0123456789" not in got.text + caplog.text
    assert row(got.json(), "FRED_API_KEY")["is_set"] and row(got.json(), "FRED_API_KEY")["pending"]
    assert "FRED_API_KEY=abcdef0123456789" in env.read_text(encoding="utf-8")


@pytest.mark.parametrize("name, value", [
    ("RS_RATING", "maybe"), ("GUARD_DAY_LOSS_PCT", "1.25"), ("GUARD_LOSS_STREAK", "2.5"), ("GUARD_MAX_WEIGHT_PCT", "0"),
    ("GCAL_SYNC_DAYS", "3"), ("GCAL_SYNC_DAYS", "ten"), ("GCAL_SYNC_DAYS", ""),
    ("OI_SNAPSHOT_SYMBOLS", "SPY,$(x)"), ("WEBULL_SUBSCRIPTION_ENDS", "2027-13-01"),
    ("RS_RATING", "off\nPORTFOLIO_DB=other.db"), ("FRED_API_KEY", "abcdefgh\nPORTFOLIO_DB=x"),
    ("FRED_API_KEY", "short"), ("FRED_API_KEY", "'quoted-key-1234'"), ("FRED_API_KEY", "${PATH}-12345"),
])
def test_a_bad_value_is_refused_and_nothing_is_written(client, env, name, value):
    before = env.read_text(encoding="utf-8")
    assert post(client, name, value).status_code == 422
    assert env.read_text(encoding="utf-8") == before


def test_values_are_tidied(client):
    assert row(post(client, "OI_SNAPSHOT_SYMBOLS", " spy, qqq spy ").json(), "OI_SNAPSHOT_SYMBOLS")["value"] == "SPY,QQQ"
    assert row(post(client, "OI_SNAPSHOT_SYMBOLS", "").json(), "OI_SNAPSHOT_SYMBOLS")["value"] == ""


@pytest.mark.parametrize("name", [
    "PORTFOLIO_DB", "SYNC_DIR", "SYNC_ENABLED", "OPLOG_ENABLED", "CORS_ORIGINS", "NEWS_AI_CUSTOM_URL",
    "ALPACA_DATA_URL", "GCAL_TOKEN_DIR", "OPTIONS_CHAIN_KEEP", "SIP_ARCHIVE_DAYS", "SIP_KEEP_DAYS",
    "ALLOW_DANGEROUS_OPS", "NEWS_AI_READ_ANY_URL", "PATH",
])
def test_what_could_lose_or_leak_data_is_out_of_reach(client, name):
    assert post(client, name, "12345678").status_code == 404
    assert name not in client.get("/api/settings").text


def test_a_variable_of_the_machine_outranks_the_file(client, env, monkeypatch):
    monkeypatch.setattr(config, "ENV_OUTSIDE", frozenset({"RS_RATING"}))
    monkeypatch.setenv("RS_RATING", "off")
    got = row(client.get("/api/settings").json(), "RS_RATING")
    assert (got["value"], got["locked"], got["pending"]) == ("off", True, False)
    assert post(client, "RS_RATING", "auto").status_code == 409


def test_a_hand_written_value_is_read_the_way_the_code_reads_it(client, env):
    env.write_text("EARNINGS_BRIEF=False\nALERT_SCAN_INTERVAL=77\n", encoding="utf-8")
    body = client.get("/api/settings").json()
    assert row(body, "EARNINGS_BRIEF")["value"] == "off"
    assert row(body, "ALERT_SCAN_INTERVAL")["value"] == "77"


def test_every_name_is_read_by_the_backend_and_documented():
    code = "\n".join(p.read_text(encoding="utf-8") for p in BACKEND.rglob("*.py")
                     if not {"tests", "backups", "app_settings.py"} & set(p.relative_to(BACKEND).parts))
    example = (BACKEND / ".env.example").read_text(encoding="utf-8")
    names = [s.name for s in ALL if s.store != "rebalance"] + [k.name for k in st.KEYS]
    assert len(names) == len(set(names)) and len(ALL) == sum(len(group) for _, _, group in st.GROUPS)
    for name in names:
        assert re.search(rf"[\"']{name}[\"']", code), f"{name}: nothing reads it"
        assert re.search(rf"^#?\s*{name}=", example, re.M), f"{name}: not in .env.example"


@pytest.mark.parametrize("name, module", [
    ("ALERT_SCAN_INTERVAL", "alerts.scheduler"), ("TRADE_GUARD_SCAN_INTERVAL", "guard_scheduler"),
    ("MARGIN_SCAN_INTERVAL", "margin_scheduler"), ("CALENDAR_SCAN_INTERVAL", "calendar_scheduler"),
    ("WEBULL_SCAN_INTERVAL", "webull_scheduler"), ("SYSTEM_STATUS_INTERVAL", "system_status"),
    ("DIVIDEND_AUTO_INTERVAL", "dividend_auto"), ("TAIL_SNAPSHOT_INTERVAL", "tail_snapshots"),
    ("IV_SNAPSHOT_INTERVAL", "iv_scheduler"), ("OI_SNAPSHOT_INTERVAL", "option_oi"),
    ("NEWS_ARCHIVE_INTERVAL", "news_archive"),
])
def test_the_default_shown_is_the_one_the_code_uses(name, module):
    s = st._SETTINGS[name]
    assert s.default == str(importlib.import_module(module).DEFAULT_INTERVAL)


def test_a_default_is_a_value_the_page_can_pick():
    for s in ALL:
        if s.kind != "symbols" and s.default:
            assert st.checked(s, s.default) == s.default, s.name
    import tone_models
    assert {v for v, _ in st._SETTINGS["TONE_MODEL"].options} == set(tone_models._MODELS)


RULES = {                                       # name → what it is in trade_guard, on the page's scale
    "GUARD_MAX_WEIGHT_PCT": "max_weight_pct", "GUARD_MAX_SECTOR_PCT": "max_sector_pct",
    "GUARD_DAY_LOSS_PCT": "day_loss_limit_pct", "GUARD_DD_HALF_PCT": "dd_half_pct",
    "GUARD_DD_STOP_PCT": "dd_stop_pct", "GUARD_LOSS_STREAK": "loss_streak", "GUARD_STOP_ATR": "stop_atr_mult",
    "GUARD_STOP_MIN_PCT": "stop_min_pct", "GUARD_STOP_MAX_PCT": "stop_max_pct",
    "GUARD_STOP_DEFAULT_PCT": "stop_default_pct", "GUARD_TIME_STOP_DAYS": "time_stop_days",
    "GUARD_TIME_STOP_GAIN_PCT": "time_stop_min_gain_pct", "GUARD_OPTION_EXPIRY_DAYS": "option_expiry_days",
    "GUARD_HOLD_REVIEW_DAYS": "hold_review_days",
}


def test_the_risk_rules_shown_are_the_ones_in_use():
    import prebuy_check
    import rebalance
    import trade_guard as tg
    size = {f"GUARD_SIZE_{k}_PCT": v for k, v in tg.RULES["size_buckets_pct"].items()}
    used = {**{name: tg.RULES[key] for name, key in RULES.items()}, **size,
            "CHECK_EARNINGS_DAYS": prebuy_check.RULES["earnings_days"],
            "CHECK_MACRO_DAYS": prebuy_check.RULES["macro_days"],
            **{f"REBALANCE_{k.upper()}": v for k, v in rebalance.Rules().as_dict().items()}}
    group = next(g for gid, _, g in st.GROUPS if gid == "risk")
    assert {s.name: s.default for s in group} == {k: st._plain(v) for k, v in used.items()}


def test_a_rule_the_user_set_reaches_the_guard_and_check():
    import json
    import os
    import subprocess
    import sys
    code = ("import json, trade_guard as t, prebuy_check as p; print(json.dumps("
            "[t.RULES['max_weight_pct'], t.RULES['size_buckets_pct']['S'], p.RULES['max_weight_pct'],"
            " t.LOSS_STREAK, t.GUARD_EVENT_LABELS['DD_STOP'], t.MAX_SECTOR]))")
    env = {**os.environ, "GUARD_MAX_WEIGHT_PCT": "7", "GUARD_SIZE_S_PCT": "2.5", "GUARD_LOSS_STREAK": "3",
           "GUARD_DD_STOP_PCT": "12.5", "GUARD_MAX_SECTOR_PCT": "none"}
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True,
                         encoding="utf-8", check=True).stdout
    assert json.loads(out) == [7.0, 2.5, 7.0, 3, "NAV drawdown \u226512.5% \u2014 no new trades", 0.25]


def test_a_limit_cannot_pass_the_one_it_is_paired_with(client):
    got = post(client, "GUARD_DD_HALF_PCT", "10")
    assert got.status_code == 422 and "10%" in got.json()["detail"]
    assert post(client, "GUARD_DD_STOP_PCT", "20").status_code == 200
    assert post(client, "GUARD_DD_HALF_PCT", "10").status_code == 200
    assert post(client, "GUARD_DD_STOP_PCT", "10").status_code == 422
    assert post(client, "GUARD_SIZE_M_PCT", "3").status_code == 422


def test_a_blank_number_only_where_the_code_decides(client, env):
    assert post(client, "ALPACA_CALLS_PER_MIN", "150").status_code == 200
    assert row(post(client, "ALPACA_CALLS_PER_MIN", "").json(), "ALPACA_CALLS_PER_MIN")["value"] == ""
    assert post(client, "GUARD_LOSS_STREAK", "").status_code == 422


def test_rebalance_rules_go_to_their_own_row(client, env, monkeypatch):
    from fastapi import HTTPException

    from routers import risk
    got = []
    before = env.read_text(encoding="utf-8")
    monkeypatch.setattr(risk, "put_rebalance_rules", lambda body: got.append(body.model_dump(exclude_none=True)))
    assert post(client, "REBALANCE_MIN_GAIN_PCT", "35.5").status_code == 200
    assert post(client, "REBALANCE_MIN_HOLD_DAYS", "0").status_code == 200
    assert post(client, "REBALANCE_REBAL_TO", "target").status_code == 200
    assert got == [{"min_gain_pct": 35.5}, {"min_hold_days": 0}, {"rebal_to": "target"}]
    assert env.read_text(encoding="utf-8") == before

    def refuse(_body):
        raise HTTPException(400, "no")
    monkeypatch.setattr(risk, "put_rebalance_rules", refuse)
    assert post(client, "REBALANCE_REBAL_TO", "half").status_code == 422


def test_where_ask_keeps_conversations_is_set_by_its_own_module(client, monkeypatch):
    import ask_sessions
    got = []
    monkeypatch.setattr(ask_sessions, "configure", lambda store, folder: got.append((store, folder)))
    assert post(client, "ASK_SESSIONS_STORE", "local").status_code == 200
    assert got == [("local", None)]
    assert {v for v, _ in st._SETTINGS["ASK_SESSIONS_STORE"].options} == set(ask_sessions.STORES)
