"""Model #1: market-move words + Loughran–McDonald + phrases (`headline_tone.py`).

Counts words, one label per headline whatever the symbol. The word lists and
the rules stay in `headline_tone.py`; this only gives them the ToneModel shape.
"""
from __future__ import annotations

import hashlib
import inspect

import headline_tone as ht

from .base import Score, ToneModel


class LmMoves(ToneModel):
    """Word count: market moves + Loughran–McDonald (minus headline-skip words) + phrases.
    POS when positive words outnumber negative, NEG the reverse, NEU on a tie."""

    name = "lm-moves"
    target_aware = False

    def ready(self) -> bool:
        return ht.lm_ready()

    def __init__(self) -> None:
        self._fp: tuple[object, dict] | None = None

    def fingerprint(self) -> dict:
        # Every response carries the model id: hash the lists once per loaded lexicon,
        # not per call (the LM lists are ~2,700 words).
        ht._lm_sets()
        key = ht._lm
        if self._fp is not None and self._fp[0] is key:
            return self._fp[1]
        code = inspect.getsource(ht.tone_detail) + ht._WORD.pattern
        fp = {**ht.fingerprint(), "code": hashlib.sha256(code.encode("utf-8")).hexdigest()}
        self._fp = (key, fp)
        return fp

    def score(self, title: str, symbol: str | None = None) -> Score:
        pos, neg, matched = ht.tone_detail(title or "")
        label = "POS" if pos > neg else "NEG" if neg > pos else "NEU"
        return Score(label=label, pos=float(pos), neg=float(neg), matched=tuple(matched))
