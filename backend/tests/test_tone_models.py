"""tone_models: the registry, model #1 = headline_tone unchanged, rescoring the archive."""
from __future__ import annotations

import pytest

import headline_tone as ht
import news_archive as na
import tone_models
from tone_models.base import Score, ToneModel
from tone_models.lm_moves import LmMoves

TITLES = [
    "Why AMD Stock Fell on Thursday",
    "Valero Energy Q3 earnings on refining strength",
    "InnovestX cuts target to THB 60.00 for CP ALL stock",
    "Analyst raises price target on Nvidia",
    "Jobless claims at 230,000",
    "Intel stock surges, raising valuation concerns",
    "Rosemont names Fallon as chief executive",
    "Can Midstream Energy Firms Weather a Volatile Energy Market?",
]


@pytest.fixture(autouse=True)
def lm(monkeypatch):
    monkeypatch.setattr(ht, "_lm", (
        frozenset({"strength", "attractive", "winner"}),
        frozenset({"volatile", "bankruptcy", "concerns", "losing"}),
    ))


@pytest.mark.parametrize("title", TITLES)
def test_lm_moves_is_headline_tone(title):
    s = LmMoves().score(title)
    assert s.label == ht.tone_of(title)
    assert (s.pos, s.neg) == tuple(float(x) for x in ht.tone_counts(title))
    assert len(s.matched) == s.pos + s.neg


def test_matched_says_why():
    s = LmMoves().score("Stocks hit a record high as Intel surges")
    assert "+record high" in s.matched and "+surges" in s.matched and s.label == "POS"


def test_model_id_is_stable_and_follows_the_lists(monkeypatch):
    a, b = LmMoves().model_id(), LmMoves().model_id()
    assert a == b and a.startswith("lm-moves@") and len(a.split("@")[1]) == 12
    monkeypatch.setattr(ht, "_HEADLINE_SKIP", ht._HEADLINE_SKIP | {"stock"})
    assert LmMoves().model_id() != a
    monkeypatch.setattr(ht, "_lm", (frozenset({"strength"}), frozenset({"volatile"})))
    assert LmMoves().model_id() != a


def test_model_id_says_when_the_lexicon_is_missing(monkeypatch):
    ready = LmMoves()
    rid = ready.model_id()
    monkeypatch.setattr(ht, "_lm", None)
    monkeypatch.setattr(ht, "_lm_failed_at", 10**12)     # no fetch from the test
    missing = LmMoves()
    assert not missing.ready() and missing.model_id() != rid


def test_registry(monkeypatch):
    assert "lm-moves" in tone_models.names()
    with pytest.raises(KeyError):
        tone_models.get("nope")
    monkeypatch.setenv("TONE_MODEL", "nope")
    assert tone_models.active().name == "lm-moves"     # unknown → default
    monkeypatch.setenv("TONE_MODEL", "lm-moves")
    assert tone_models.label(TITLES[0], "AMD") == "NEG"
    assert tone_models.get("lm-moves") is tone_models.get("lm-moves")


# ── rescoring the archive ─────────────────────────────────────────────────────

class Fake(ToneModel):
    """Labels by symbol, so a test can see the symbol reached it."""
    name = "fake"
    target_aware = True

    def __init__(self, ready=True):
        self._ready = ready
        self.calls = 0

    def ready(self):
        return self._ready

    def fingerprint(self):
        return {"v": 1}

    def score(self, title, symbol=None):
        self.calls += 1
        return Score(label="POS" if symbol == "AAPL" else "NEG", pos=1.0, matched=("x",))


@pytest.fixture
def arch(tmp_path, monkeypatch):
    local, drive = tmp_path / "local", tmp_path / "drive"
    drive.mkdir()
    monkeypatch.setenv("NEWS_ARCHIVE", "auto")
    monkeypatch.setattr(na, "LOCAL_ROOT", local)
    monkeypatch.setattr(na, "drive_root", lambda: drive)
    monkeypatch.setattr(na, "_device", lambda: "pc1")
    return local, drive


def _raw(drive, day, rows, name="010000-pc1.jsonl.gz"):
    (drive / "raw" / day).mkdir(parents=True, exist_ok=True)
    (drive / "raw" / day / name).write_bytes(na._encode(rows))


def _r(hid, sym, title="Apple beats", t="01:00"):
    return {"id": hid, "symbol": sym, "origin": "watchlist", "title": title,
            "first_seen": f"2026-12-01T{t}:00Z"}


def test_rescore_writes_scores_and_model_card(arch):
    _, drive = arch
    _raw(drive, "2026-12-01", [_r("h1", "AAPL"), _r("h1", "MSFT"), _r("h2", "AAPL")])
    m = Fake()
    res = na.rescore(m)
    assert res["written"] == {"2026-12-01": 3}
    assert (drive / "models" / f"{m.model_id()}.json").exists()
    got = na.read_scores(m.model_id(), "2026-12-01")
    assert got[("h1", "AAPL")]["label"] == "POS" and got[("h1", "MSFT")]["label"] == "NEG"
    assert got[("h1", "AAPL")]["matched"] == ["x"]


def test_rescore_skips_complete_days_and_redoes_grown_ones(arch):
    _, drive = arch
    _raw(drive, "2026-12-01", [_r("h1", "AAPL")])
    m = Fake()
    na.rescore(m)
    assert na.rescore(m)["skipped"] == ["2026-12-01"]
    _raw(drive, "2026-12-01", [_r("h9", "AAPL", t="23:00")], name="230000-pc2.jsonl.gz")
    assert na.rescore(m)["written"] == {"2026-12-01": 2}
    assert na.rescore(m, force=True)["written"] == {"2026-12-01": 2}


def test_rescore_leaves_today_unless_asked(arch):
    _, drive = arch
    today = na._utcnow().date().isoformat()
    _raw(drive, today, [{**_r("h1", "AAPL"), "first_seen": f"{today}T01:00:00Z"}])
    assert na.rescore(Fake())["written"] == {}
    assert na.rescore(Fake(), include_today=True)["written"] == {today: 1}


def test_rescore_refuses_a_model_not_ready(arch):
    _, drive = arch
    _raw(drive, "2026-12-01", [_r("h1", "AAPL")])
    res = na.rescore(Fake(ready=False))
    assert not res["ready"] and res["written"] == {} and not (drive / "scores").exists()


def test_untargeted_model_scores_each_headline_once(arch):
    _, drive = arch
    _raw(drive, "2026-12-01", [_r("h1", "AAPL"), _r("h1", "MSFT"), _r("h1", "NVDA")])
    m = Fake()
    m.target_aware = False
    na.rescore(m)
    assert m.calls == 1
    assert len(na.read_scores(m.model_id(), "2026-12-01")) == 3


def test_lm_moves_rescore_matches_live_labels(arch):
    _, drive = arch
    rows = [_r(f"h{i}", "AAPL", title=t) for i, t in enumerate(TITLES)]
    _raw(drive, "2026-12-01", rows)
    m = LmMoves()
    na.rescore(m)
    got = na.read_scores(m.model_id(), "2026-12-01")
    assert [got[(r["id"], "AAPL")]["label"] for r in rows] == [ht.tone_of(t) for t in TITLES]
