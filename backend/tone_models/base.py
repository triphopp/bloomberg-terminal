"""What every tone model is to the rest of the backend.

A model reads one headline (and, if it can, which symbol the headline is being
read for) and gives a label. Everything else — the NEWS view, ROTATION, the
archive's scores — goes through `tone_models`, never a model module directly, so
changing the model shown is one setting and two models can be compared on the
same archived headlines.

`model_id` is `<name>@<12 hex>`: a hash of everything that decides the output
(word lists, patterns, the scoring code, weights). Change any of it and the id
changes by itself, so stored scores of the old version are never mistaken for
the new one's.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

LABELS = ("POS", "NEG", "NEU")


@dataclass(frozen=True)
class Score:
    label: str                      # POS / NEG / NEU
    pos: float = 0.0                # evidence for POS (word count, or a probability)
    neg: float = 0.0
    matched: tuple[str, ...] = field(default_factory=tuple)   # what drove it, for reading errors

    def row(self) -> dict:
        return {"label": self.label, "pos": self.pos, "neg": self.neg, "matched": list(self.matched)}


class ToneModel:
    """Subclass and set `name`; implement `score` (and `score_many` when batching pays)."""

    name: str = ""
    #: True when the label depends on the symbol ("AAPL beats, MSFT falls").
    target_aware: bool = False

    def ready(self) -> bool:
        """Everything the model needs is loaded. A model that is not ready may still
        score (degraded), but its `model_id` says so and rescoring refuses it."""
        return True

    def fingerprint(self) -> dict:
        """Everything that decides the output — hashes, never licensed content."""
        raise NotImplementedError

    def model_id(self) -> str:
        blob = json.dumps(self.fingerprint(), sort_keys=True).encode("utf-8")
        return f"{self.name}@{hashlib.sha256(blob).hexdigest()[:12]}"

    def describe(self) -> dict:
        return {"name": self.name, "model_id": self.model_id(), "target_aware": self.target_aware,
                "ready": self.ready(), "fingerprint": self.fingerprint(),
                "doc": (type(self).__doc__ or "").strip()}

    def score(self, title: str, symbol: str | None = None) -> Score:
        raise NotImplementedError

    def score_many(self, items: list[tuple[str, str | None]]) -> list[Score]:
        """(title, symbol) pairs → scores, same order. Batch models override."""
        return [self.score(t, s) for t, s in items]
