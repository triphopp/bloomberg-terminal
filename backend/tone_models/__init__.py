"""Tone models — the one door to headline sentiment.

    label(title, symbol)   the active model's POS / NEG / NEU (what NEWS shows)
    active()               the active model (TONE_MODEL, default lm-moves)
    get(name)              a model by name · names() every model

Every surface that shows a tone calls `label` here (WATCHLIST, ROTATION and its
members), so they always agree and change together. Scores kept for building or
comparing models are written by `news_archive.rescore`. A new model is a module
with a ToneModel subclass and one line in `_MODELS`; it is compared with the
others on the archived headlines before it is made active.
"""
from __future__ import annotations

import os
import threading

from .base import LABELS, Score, ToneModel
from .llm_entity import LlmEntity
from .lm_moves import LmMoves

DEFAULT = "lm-moves"
_MODELS: dict[str, type[ToneModel]] = {
    LmMoves.name: LmMoves,
    LlmEntity.name: LlmEntity,   # per company, DeepSeek; compare before making it active
}
_instances: dict[str, ToneModel] = {}
_lock = threading.Lock()

__all__ = ["LABELS", "Score", "ToneModel", "active", "get", "label", "names", "score"]


def names() -> list[str]:
    return sorted(_MODELS)


def get(name: str) -> ToneModel:
    if name not in _MODELS:
        raise KeyError(f"unknown tone model {name!r} (known: {', '.join(names())})")
    with _lock:
        inst = _instances.get(name)
        if inst is None:
            inst = _instances[name] = _MODELS[name]()
        return inst


def active() -> ToneModel:
    """TONE_MODEL from the env; an unknown name falls back to the default (and says so
    in the model id every response carries)."""
    name = os.getenv("TONE_MODEL", DEFAULT).strip() or DEFAULT
    return get(name if name in _MODELS else DEFAULT)


def score(title: str, symbol: str | None = None) -> Score:
    return active().score(title, symbol)


def label(title: str, symbol: str | None = None) -> str:
    return active().score(title, symbol).label
