"""tone_models llm-entity: per-company labels from an LLM, cached, never waiting in `score`.

The LLM is replaced by a fake caller: these tests hold the prompt / parse / cache /
queue logic, not DeepSeek's judgement (that is compared on archived headlines with
`scripts/tone_rescore.py --compare`).
"""
from __future__ import annotations

import json

import pytest

import tone_models
from persist_cache import PersistentStore
from tone_models import llm_entity as le
from tone_models.llm_entity import LlmEntity

H_AMD = "AMD Sees Less China AI Exposure Than NVIDIA, Cites PC and Gaming Sales"
H_DRAM = "Samsung Reportedly Raises 4Q DRAM Prices by Around 20% QoQ"


class FakeLLM:
    """Answers from a {(headline, symbol): label} table; records each prompt."""

    def __init__(self, table: dict, fail: bool = False):
        self.table, self.fail, self.prompts = table, fail, []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("DeepSeek HTTP 503")
        rows = []
        for line in prompt.split("Items:\n", 1)[1].splitlines():
            item = json.loads(line)
            sym = item["company"].rsplit("(", 1)[-1].rstrip(")") if "(" in item["company"] else item["company"]
            label = self.table.get((item["headline"], sym))
            if label:
                rows.append({"i": item["i"], "label": label, "why": f"{label} for {sym}"})
        return json.dumps({"labels": rows})


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("TONE_LLM_MODEL", raising=False)
    monkeypatch.delenv("TONE_LLM_THINKING", raising=False)
    le._settings_memo.clear()
    monkeypatch.setattr(le, "company_of", lambda s: {"AMD": "Advanced Micro Devices", "NVDA": "NVIDIA"}.get(s, s))
    yield
    le._settings_memo.clear()


def model(table=None, fail=False) -> tuple[LlmEntity, FakeLLM]:
    fake = FakeLLM(table or {}, fail)
    return LlmEntity(store=PersistentStore(None, max_age=86_400), caller=fake), fake


# ── prompt / answer ───────────────────────────────────────────────────────────

def test_prompt_names_one_company_per_item():
    p = le.build_prompt([(H_AMD, "AMD"), (H_AMD, "NVDA"), (H_DRAM, "005930.KS")])
    items = [json.loads(x) for x in p.split("Items:\n", 1)[1].splitlines()]
    assert [i["i"] for i in items] == [1, 2, 3]
    assert items[0]["company"] == "Advanced Micro Devices (AMD)"
    assert items[1]["company"] == "NVIDIA (NVDA)"
    assert items[2]["company"] == "005930.KS"            # no name known → the symbol alone
    assert all(i["headline"] for i in items)


@pytest.mark.parametrize("text, want", [
    ('{"labels": [{"i": 1, "label": "pos", "why": "w"}, {"i": 2, "label": "NEG"}]}',
     {1: ("POS", "w"), 2: ("NEG", "")}),
    ('{"labels": [{"i": 3, "label": "POS"}, {"i": 0, "label": "NEG"}]}', {}),      # out of range
    ('{"labels": [{"i": 1, "label": "BULLISH"}]}', {}),                             # not a label
    ('{"labels": [{"i": 1, "label": "POS"}, {"i": 1, "label": "NEG"}]}', {1: ("POS", "")}),  # first wins
    ('{"labels": [{"i": "x", "label": "POS"}, "junk"]}', {}),
    ("not json", {}),
    ('["no", "object"]', {}),
])
def test_parse_answer_keeps_only_valid_rows(text, want):
    assert le.parse_answer(text, 2) == want


# ── score_many: waits, batches, caches ────────────────────────────────────────

def test_same_headline_differs_by_company():
    m, fake = model({(H_AMD, "AMD"): "POS", (H_AMD, "NVDA"): "NEG"})
    s = m.score_many([(H_AMD, "AMD"), (H_AMD, "NVDA")])
    assert [x.label for x in s] == ["POS", "NEG"]
    assert s[0].matched == ("POS for AMD",)
    assert len(fake.prompts) == 1


def test_cached_pairs_are_not_asked_again():
    m, fake = model({(H_AMD, "AMD"): "POS"})
    m.score_many([(H_AMD, "AMD")])
    assert m.score_many([(H_AMD, "AMD")])[0].label == "POS"
    assert m.score(H_AMD, "AMD").label == "POS"
    assert len(fake.prompts) == 1


def test_batches_of_batch_size(monkeypatch):
    monkeypatch.setattr(le, "BATCH", 3)
    items = [(f"headline {n}", "AMD") for n in range(7)]
    m, fake = model({(t, s): "NEU" for t, s in items})
    assert len(m.score_many(items)) == 7
    assert len(fake.prompts) == 3


def test_unanswered_pair_is_neutral_and_not_cached():
    m, fake = model({})
    s = m.score_many([(H_AMD, "AMD")])[0]
    assert (s.label, s.matched) == ("NEU", ("unanswered",))
    m.score_many([(H_AMD, "AMD")])
    assert len(fake.prompts) == 2


def test_score_many_raises_when_the_api_fails():
    m, _ = model(fail=True)
    with pytest.raises(RuntimeError):
        m.score_many([(H_AMD, "AMD")])


# ── score: never waits ────────────────────────────────────────────────────────

def test_score_queues_and_reads_pending_until_drained(monkeypatch):
    m, fake = model({(H_AMD, "NVDA"): "NEG"})
    monkeypatch.setattr(m, "_start_worker", lambda: None)    # drain by hand
    s = m.score(H_AMD, "NVDA")
    assert (s.label, s.matched) == ("NEU", ("pending",))
    assert fake.prompts == [] and m.pending() == 1
    m.score(H_AMD, "NVDA")                                    # queued once
    assert m.pending() == 1
    assert m.drain_once() == 1
    assert m.pending() == 0
    assert m.score(H_AMD, "NVDA").label == "NEG"


def test_failed_drain_keeps_the_queue(monkeypatch):
    m, _ = model(fail=True)
    monkeypatch.setattr(m, "_start_worker", lambda: None)
    m.score(H_AMD, "AMD")
    assert m.drain_once() == 0
    assert m.pending() == 1 and m._resume_at > 0


def test_without_a_key_nothing_is_queued(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    monkeypatch.setattr(le, "ENV_FILE", le.ENV_FILE.with_name("no-such.env"))
    le._settings_memo.clear()
    m, fake = model()
    assert not m.ready()
    assert m.score(H_AMD, "AMD").label == "NEU"
    assert m.pending() == 0 and fake.prompts == []


# ── identity ──────────────────────────────────────────────────────────────────

def test_model_id_follows_llm_and_thinking(monkeypatch):
    m, _ = model()
    a = m.model_id()
    assert a.startswith("llm-entity@") and m.model_id() == a
    monkeypatch.setenv("TONE_LLM_MODEL", "deepseek-pro")
    le._settings_memo.clear()
    b = m.model_id()
    monkeypatch.setenv("TONE_LLM_THINKING", "on")
    le._settings_memo.clear()
    assert len({a, b, m.model_id()}) == 3


def test_labels_of_another_version_are_not_read(monkeypatch):
    m, fake = model({(H_AMD, "AMD"): "POS"})
    m.score_many([(H_AMD, "AMD")])
    monkeypatch.setenv("TONE_LLM_MODEL", "deepseek-pro")
    le._settings_memo.clear()
    m.score_many([(H_AMD, "AMD")])
    assert len(fake.prompts) == 2


def test_registered_target_aware_and_not_the_default(monkeypatch):
    assert "llm-entity" in tone_models.names()
    assert tone_models.get("llm-entity").target_aware
    monkeypatch.delenv("TONE_MODEL", raising=False)
    assert tone_models.active().name == "lm-moves"
